"""Proxy de dashboards: exibe páginas de BI dentro do player (iframe) pelo próprio servidor.

    /dash/{id}/<caminho>  ->  <origem do dashboard>/<caminho>

- remove os bloqueios de incorporação (X-Frame-Options / CSP frame-ancestors);
- reescreve redirecionamentos, cookies e links absolutos para continuarem sob /dash/{id}/;
- um service worker (escopo /dash/{id}/) redireciona as requisições que a página monta em
  JavaScript (ex.: fetch('/api/…')) para o proxy;
- como a página fica na mesma origem do player, o player consegue preencher o login sozinho.

Acesso: TVs ativadas (cookie de sessão assinado, emitido pela API do player) ou usuários logados
no painel. O destino é sempre a origem cadastrada no dashboard (nunca uma URL arbitrária).
"""
import asyncio
import hashlib
import json
import logging
import hmac
import re
import time
from typing import Optional
from urllib.parse import quote, unquote, urljoin, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from starlette.background import BackgroundTask
from websockets.asyncio.client import connect as ws_connect
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.permissions import get_current_screen
from app.core.security import decode_session_token
from app.database import SessionLocal, get_db
from app.models import Dashboard, Screen, User

log = logging.getLogger("updown.dash_proxy")
router = APIRouter(tags=["dashboards-proxy"])

COOKIE_PREFIX = "uds_dash_"
SESSION_TTL = 24 * 3600
MAX_BODY = 50 * 1024 * 1024
HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
               "transfer-encoding", "upgrade", "host", "content-length", "accept-encoding"}
DROP_RESPONSE = {"x-frame-options", "content-security-policy", "content-security-policy-report-only",
                 "content-length", "transfer-encoding", "content-encoding", "connection", "keep-alive",
                 "strict-transport-security", "set-cookie", "location"}

_client: Optional[httpx.AsyncClient] = None


def get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(follow_redirects=False, timeout=httpx.Timeout(30.0, connect=10.0), verify=True)
    return _client


def set_client(client: Optional[httpx.AsyncClient]) -> None:
    """Testes: injeta um cliente com transporte simulado."""
    global _client
    _client = client


# ---------------------------------------------------------------- sessão (cookie assinado)

def _sig(dash_id: int, exp: int) -> str:
    msg = f"dash:{dash_id}:{exp}".encode()
    return hmac.new(get_settings().secret_key.encode(), msg, hashlib.sha256).hexdigest()[:40]


def make_session(dash_id: int) -> str:
    exp = int(time.time()) + SESSION_TTL
    return f"{exp}.{_sig(dash_id, exp)}"


def _valid_session(dash_id: int, value: Optional[str]) -> bool:
    try:
        exp_s, sig = (value or "").split(".", 1)
        exp = int(exp_s)
    except ValueError:
        return False
    return exp > time.time() and hmac.compare_digest(_sig(dash_id, exp), sig)


def _authorized(request: Request, db: Session, dash_id: int) -> bool:
    if _valid_session(dash_id, request.cookies.get(f"{COOKIE_PREFIX}{dash_id}")):
        return True
    token = request.cookies.get(get_settings().cookie_name)  # painel (pré-visualização)
    payload = decode_session_token(token) if token else None
    if payload:
        user = db.get(User, int(payload["sub"]))
        return bool(user and user.is_active and user.session_version == payload.get("sv"))
    return False


def proxied_url(d: Dashboard, url: Optional[str] = None) -> str:
    """URL do dashboard através do proxy (caminho + consulta da URL cadastrada)."""
    parts = urlsplit(url or d.url)
    path = parts.path or "/"
    return (f"/dash/{d.id}{path}" + (f"?{parts.query}" if parts.query else "")
            + (f"#{parts.fragment}" if parts.fragment else ""))


@router.post("/api/player/dashboards/{dash_id}/session")
def player_session(dash_id: int, response: Response, screen: Screen = Depends(get_current_screen),
                   db: Session = Depends(get_db)):
    """A TV pede acesso ao proxy do seu dashboard; recebe um cookie válido por 24 h."""
    d = db.get(Dashboard, dash_id)
    if d is None or screen.dashboard_id != d.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dashboard não vinculado a esta TV")
    response.set_cookie(f"{COOKIE_PREFIX}{d.id}", make_session(d.id), max_age=SESSION_TTL, httponly=True,
                        secure=get_settings().secure_cookies, samesite="lax", path=f"/dash/{d.id}/")
    from app.services.screens import build_dashboard_url

    return {"url": proxied_url(d, build_dashboard_url(d))}


# ---------------------------------------------------------------- sites permitidos (SSO)

_TWO_LEVEL = {"com", "net", "org", "gov", "edu", "art", "eng", "ind", "inf", "app", "dev", "tec"}


def _base_domain(host: str) -> str:
    """Domínio da empresa: updown.com.br para monitoramento.updown.com.br."""
    labels = host.lower().split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _TWO_LEVEL:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else host.lower()


def _is_ip(host: str) -> bool:
    return bool(re.fullmatch(r"[\d.]+|\[[0-9a-f:]+\]", host))


def _crop_options(d: Dashboard) -> Optional[dict]:
    """Recorte configurado no gerenciador (somente valores simples, nada de código)."""
    crop = (d.options or {}).get("crop")
    if not isinstance(crop, dict):
        return None
    sel = lambda xs: [x[:300] for x in (xs or []) if isinstance(x, str) and x.strip()][:20]  # noqa: E731
    out = {"keep": sel(crop.get("keep")), "hide": sel(crop.get("hide"))}
    if crop.get("arrange") in ("original", "grid", "columns", "rows"):
        out["arrange"] = crop["arrange"]
    if isinstance(crop.get("css"), str):
        out["css"] = crop["css"][:5000]
    bg = crop.get("background")
    if isinstance(bg, str) and re.fullmatch(r"#[0-9a-fA-F]{3,8}|[a-z]+", bg):
        out["background"] = bg
    if not out["keep"] and not out["hide"] and not out.get("css"):
        return None
    return out


class Site:
    """Mapeia URLs dos sites do dashboard (o principal e os de login/SSO) para o proxy."""

    def __init__(self, d: Dashboard):
        self.d = d
        base = urlsplit(d.url)
        self.scheme = base.scheme
        self.netloc = base.netloc.lower()
        self.origin = f"{self.scheme}://{self.netloc}"
        self.prefix = f"/dash/{d.id}"
        host = base.hostname or ""
        self.domain = None if _is_ip(host) else _base_domain(host)
        self.extra = {h.strip().lower() for h in ((d.options or {}).get("extra_hosts") or []) if isinstance(h, str)}

    def allowed(self, netloc: str) -> bool:
        netloc = netloc.lower()
        host = netloc.rsplit(":", 1)[0] if not netloc.startswith("[") else netloc
        if netloc == self.netloc or netloc in self.extra or host in self.extra:
            return True
        return bool(self.domain) and (host == self.domain or host.endswith("." + self.domain))

    def base_for(self, scheme: str, netloc: str) -> str:
        """Prefixo no proxy para uma origem: /dash/{id} (principal) ou /dash/{id}/~/{scheme}/{host}."""
        if scheme == self.scheme and netloc.lower() == self.netloc:
            return self.prefix
        return f"{self.prefix}/~/{scheme}/{netloc.lower()}"

    def to_proxy(self, url: str) -> Optional[str]:
        """URL absoluta de um site permitido -> caminho no proxy (ou None)."""
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc or not self.allowed(parts.netloc):
            return None
        out = self.base_for(parts.scheme, parts.netloc) + (parts.path or "/")
        return out + (f"?{parts.query}" if parts.query else "")

    def upstream(self, path: str) -> Optional[str]:
        """Caminho após /dash/{id}/ -> URL de destino (None se o site não for permitido)."""
        if path.startswith("~/"):
            pieces = path.split("/", 3)
            if len(pieces) < 3 or pieces[1] not in ("http", "https") or not self.allowed(pieces[2]):
                return None
            rest = pieces[3] if len(pieces) > 3 else ""
            return f"{pieces[1]}://{pieces[2]}/{rest}"
        return f"{self.origin}/{path}"

    def page_base(self, path: str) -> str:
        """Prefixo da página atual (para links que começam com /)."""
        if path.startswith("~/"):
            pieces = path.split("/", 3)
            if len(pieces) >= 3:
                return f"{self.prefix}/~/{pieces[1]}/{pieces[2]}"
        return self.prefix


# ---------------------------------------------------------------- reescritas

def _rewrite_location(loc: str, site: Site, base: str) -> str:
    if loc.startswith("/") and not loc.startswith("//"):
        return base + loc
    return site.to_proxy(loc) or loc


def _rewrite_cookie(raw: str, prefix: str) -> str:
    """Cookies de todos os sites do dashboard ficam sob /dash/{id}/ (como um domínio compartilhado)."""
    parts = [p.strip() for p in raw.split(";")]
    keep = [parts[0]]
    for p in parts[1:]:
        k = p.split("=", 1)[0].strip().lower()
        if k in ("domain", "path"):
            continue
        keep.append(p)
    keep.append(f"Path={prefix}/")
    return "; ".join(keep)


_ATTR = re.compile(r"""(\s(?:href|src|action|poster|data-src)\s*=\s*)(["'])/(?!/)""", re.I)
_ATTR_ABS = re.compile(r"""(\s(?:href|src|action|poster|data-src)\s*=\s*)(["'])(https?://[^"'\s>]+)""", re.I)
_META_REFRESH = re.compile(r"""(<meta[^>]+http-equiv\s*=\s*["']?refresh["']?[^>]*content\s*=\s*["'][^"']*?url=)([^"'>]+)""", re.I)
_CSS_URL = re.compile(r"""url\(\s*(["']?)/(?!/)""", re.I)


# caminhos do próprio UpDown Digital: a página do dashboard não pode assumir esses endereços
# marcador que o player põe no endereço a cada abertura (?__uds=<hora>): o navegador da TV nunca usa
# uma cópia antiga da página guardada em cache. Removido antes de repassar ao painel.
BUST_PARAM = "__uds"
_BUST_RE = re.compile(r"(?:^|&)" + BUST_PARAM + r"=[^&]*")


def strip_bust(query: str) -> str:
    return _BUST_RE.sub("", query or "").lstrip("&")


def with_bust(url: str) -> str:
    """Acrescenta ?__uds=<hora> (antes do #) para a página não sair do cache do navegador."""
    base, sep, frag = url.partition("#")
    base = base + ("&" if "?" in base else "?") + f"{BUST_PARAM}={int(time.time() * 1000)}"
    return base + sep + frag


RESERVED_PATHS = ("/api", "/player", "/dash", "/js/", "/css/", "/app/", "/apk", "/docs", "/redoc", "/openapi.json")
CTX_COOKIE = "uds_dash_ctx"


def _original_path(path_query: str) -> Optional[str]:
    """Endereço original da página (ex.: /tv-isp) para aplicações que escolhem a tela pela URL."""
    path = path_query.split("?", 1)[0]
    if any(path == r or path.startswith(r if r.endswith("/") else r + "/") or path == r.rstrip("/")
           for r in RESERVED_PATHS):
        return None
    return path_query


def _rewrite_html(html: str, site: Site, base: str, original: Optional[str] = None) -> str:
    html = _ATTR.sub(lambda m: f"{m.group(1)}{m.group(2)}{base}/", html)
    html = _ATTR_ABS.sub(lambda m: f"{m.group(1)}{m.group(2)}{site.to_proxy(m.group(3)) or m.group(3)}", html)
    html = _META_REFRESH.sub(lambda m: m.group(1) + _rewrite_location(m.group(2).strip(), site, base), html)
    html = _CSS_URL.sub(lambda m: f"url({m.group(1)}{base}/", html)
    ctx = json.dumps({"base": base, "orig": original}).replace("</", "<\\/")
    shim = f'<script>window.__udsProxy={ctx};</script><script src="{site.prefix}/__uds_shim.js"></script>'
    m = re.search(r"<head[^>]*>", html, re.I)
    return html[:m.end()] + shim + html[m.end():] if m else shim + html


def _rewrite_css(css: str, base: str) -> str:
    return _CSS_URL.sub(lambda m: f"url({m.group(1)}{base}/", css)


SHIM_JS = """(function(){
  var ctx = window.__udsProxy || {};
  // aplicações que escolhem a tela pelo endereço (React/Vue/Angular) precisam ver o caminho
  // original (ex.: /tv-isp) e não /dash/{id}/tv-isp; recarregar/links voltam ao proxy pelo servidor
  if (ctx.orig) {
    try { history.replaceState(history.state, '', ctx.orig + location.hash); } catch (e) {}
  }
  // navegações por script para os sites permitidos (ex.: sessão expirou e a página manda para o
  // portal de login com o endereço completo) voltam para o proxy; fora dele o portal recusa o iframe
  var PREFIX = %(prefix_json)s, MAIN = %(main)s, DOMAIN = %(domain)s, EXTRA = %(extra)s;
  function allowed(u) {
    var host = u.hostname.toLowerCase();
    return u.origin === MAIN || EXTRA.indexOf(u.host.toLowerCase()) >= 0 || EXTRA.indexOf(host) >= 0 ||
      (DOMAIN && (host === DOMAIN || host.slice(-DOMAIN.length - 1) === '.' + DOMAIN));
  }
  function proxied(u) {
    if (u.origin === MAIN) return PREFIX + u.pathname + u.search + u.hash;
    return PREFIX + '/~/' + u.protocol.replace(':', '') + '/' + u.host.toLowerCase() + u.pathname + u.search + u.hash;
  }
  function external(href) {
    try { var u = new URL(href, location.href); } catch (e) { return null; }
    if (u.origin === location.origin || !/^https?:$/.test(u.protocol) || !allowed(u)) return null;
    return proxied(u);
  }
  if (window.navigation && navigation.addEventListener) {
    navigation.addEventListener('navigate', function (e) {
      var to = e.destination && external(e.destination.url);
      if (!to || !e.cancelable || e.downloadRequest) return;
      e.preventDefault();
      location.assign(to);
    });
  }
  document.addEventListener('click', function (e) {
    var a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
    var to = a && (!a.target || a.target === '_self') && external(a.href);
    if (to) { e.preventDefault(); location.assign(to); }
  }, true);
  document.addEventListener('submit', function (e) {
    var f = e.target, to = f && f.action && external(f.action);
    if (to) f.action = to;
  }, true);
  var openOrig = window.open;
  window.open = function (href, name, feat) {
    var to = href && external(String(href));
    if (to && (!name || name === '_self' || name === '_top' || name === '_parent')) { location.assign(to); return window; }
    return openOrig.apply(window, arguments);
  };
  // controle ao vivo: eventos sintéticos não têm "ponteiro real"; setPointerCapture lançaria erro e
  // interromperia controles 3D (ex.: OrbitControls). Sem captura, o player mantém o alvo do arrasto.
  ['setPointerCapture', 'releasePointerCapture'].forEach(function (m) {
    var orig = Element.prototype[m];
    if (!orig || orig.__uds) return;
    var wrapped = function () { try { return orig.apply(this, arguments); } catch (e) { return undefined; } };
    wrapped.__uds = true;
    Element.prototype[m] = wrapped;
  });

  // endereço montado pela página -> caminho no proxy: "/api/x" -> /dash/N/api/x;
  // https://site-permitido/x -> /dash/N/~/https/site/x
  function toProxy(u) {
    try {
      var x = new URL(u, location.href);
      if (x.origin === location.origin) {
        if (!ctx.base || x.pathname.indexOf('/dash/') === 0) return null;
        return ctx.base + x.pathname + x.search + x.hash;
      }
      return /^https?:$/.test(x.protocol) && allowed(x) ? proxied(x) : null;
    } catch (e) { return null; }
  }

  // painéis "ao vivo": WebSocket e EventSource nunca passam pelo service worker; vão pelo proxy
  // do UpDown Digital (wss://tv.../dash/N/...), que repassa a conexão ao servidor do painel
  (function () {
    var OWS = window.WebSocket;
    if (OWS && !OWS.__uds) {
      var wsFix = function (u) {
        try {
          var x = new URL(String(u), location.href);
          if (!/^wss?:$/.test(x.protocol)) return null;
          var hx = new URL(x.href.replace(/^ws/, 'http'));
          var path = hx.host === location.host ? (x.pathname.indexOf('/dash/') === 0 ? null : (ctx.base ? ctx.base + x.pathname + x.search : null))
            : (allowed(hx) ? proxied(hx) : null);
          return path ? (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + path : null;
        } catch (e) { return null; }
      };
      var W = function (url, protocols) {
        var to = wsFix(url) || url;
        var sock = protocols === undefined ? new OWS(to) : new OWS(to, protocols);
        var opened = false;
        sock.addEventListener('open', function () { opened = true; });
        sock.addEventListener('close', function (ev) {
          if (!opened && window.__udsNetReport) window.__udsNetReport(to, 'WebSocket não conectou (código ' + ev.code + ')');
        });
        return sock;
      };
      W.prototype = OWS.prototype;
      W.CONNECTING = 0; W.OPEN = 1; W.CLOSING = 2; W.CLOSED = 3; W.__uds = true;
      window.WebSocket = W;
    }
    var OES = window.EventSource;
    if (OES && !OES.__uds) {
      var E = function (url, opts) { return new OES(toProxy(url) || url, opts); };
      E.prototype = OES.prototype;
      E.CONNECTING = 0; E.OPEN = 1; E.CLOSED = 2; E.__uds = true;
      window.EventSource = E;
    }
  })();

  // saúde dos dados: a página consulta APIs (Zabbix etc.) sem recarregar. Se as consultas pararem de
  // funcionar (sessão vencida, erro, consulta que nunca responde), avisa o player, que reabre o dashboard.
  (function () {
    if (window.parent === window) return;
    var started = 0, lastOk = Date.now(), fails = 0, loadedAt = Date.now(), warned = 0;
    var mine = function (u) {
      try {
        var x = new URL(u, location.href);
        if (x.origin === location.origin) return x.pathname.indexOf('/__uds') < 0;
        return /^https?:$/.test(x.protocol) && allowed(x);  // APIs do próprio sistema chamadas com o endereço completo
      } catch (e) { return false; }
    };
    var lastReport = 0;
    var report = function (url, why) {
      var now = Date.now();
      if (now - lastReport < 60000) return;   // no máximo um aviso por minuto
      lastReport = now;
      try { window.parent.postMessage({ udsDash: 'neterr', url: String(url).slice(0, 200), why: String(why).slice(0, 160) }, location.origin); } catch (e) {}
    };
    window.__udsNetReport = report;
    // o proxy marcou a resposta: a sessão do site venceu (ex.: portal de login). Avisa o player na hora,
    // que reabre o dashboard e entra de novo (sem esperar os minutos do aviso de "sem dados")
    var lastLogin = 0;
    var loginExpired = function (url) {
      var now = Date.now();
      if (now - lastLogin < 60000) return;
      lastLogin = now;
      try { window.parent.postMessage({ udsDash: 'login', url: String(url).slice(0, 200) }, location.origin); } catch (e) {}
    };
    var done = function (ok, url, why) { if (ok) { lastOk = Date.now(); fails = 0; } else { fails += 1; report(url, why); } };
    var good = function (st) { return st > 0 && st < 400; };
    // endereço montado pela página -> caminho no proxy (não depende do service worker, que o
    // navegador da TV pode encerrar): "/api/x" -> /dash/N/api/x; https://site-permitido/x -> /dash/N/~/...
    var fix = function (u) {
      // com o service worker ativo, ele mesmo faz esse desvio (comportamento de sempre)
      try { if (navigator.serviceWorker && navigator.serviceWorker.controller) return null; } catch (e) {}
      return toProxy(u);
    };
    var of = window.fetch;
    if (of) {
      window.fetch = function (input, init) {
        var url = typeof input === 'string' ? input : (input && input.url) || String(input || '');
        var to = fix(url);
        if (to) {
          try { input = typeof input === 'string' || !input.url ? to : new Request(to, input); } catch (e) { input = to; }
        }
        if (!mine(url)) return of.call(this, input, init);
        started = Date.now();
        var sent = typeof input === 'string' ? input : (input && input.url) || url;
        return of.call(this, input, init).then(function (r) {
          if (r.status === 401 && r.headers && r.headers.get('X-Uds-Login')) loginExpired(sent);
          done(good(r.status), sent, 'HTTP ' + r.status); return r; },
          function (e) { if (!(e && e.name === 'AbortError')) done(false, sent, (e && e.message) || e); throw e; });
      };
    }
    var XO = XMLHttpRequest.prototype.open, XS = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function (m, u) {
      this.__udsMine = mine(u);
      var to = fix(u);
      this.__udsUrl = to || u;
      if (to) { var a = [].slice.call(arguments); a[1] = to; return XO.apply(this, a); }
      return XO.apply(this, arguments);
    };
    XMLHttpRequest.prototype.send = function () {
      if (this.__udsMine) {
        started = Date.now();
        var x = this;
        x.addEventListener('loadend', function () {
          try { if (x.status === 401 && x.getResponseHeader('X-Uds-Login')) loginExpired(x.__udsUrl); } catch (e) {}
          done(good(x.status), x.__udsUrl, x.status ? 'HTTP ' + x.status : 'XHR sem resposta'); });
      }
      return XS.apply(this, arguments);
    };
    setInterval(function () {
      var now = Date.now();
      if (now - loadedAt < 120000 || !started) return;            // página acabou de abrir
      var stuck = started - lastOk > 180000 && now - lastOk > 180000; // tenta há 3 min e nada dá certo
      if (stuck && now - warned > 60000) {
        warned = now;
        try { window.parent.postMessage({ udsDash: 'stale', fails: fails, since: Math.round((now - lastOk) / 1000) }, location.origin); } catch (e) {}
      }
    }, 20000);
  })();

  // recorte: mostra só as partes escolhidas da página (ex.: o 3D e o resumo)
  var CROP = %(crop)s;
  function cropOff() { try { return !!(window.parent && window.parent !== window && window.parent.__udsNoCrop); } catch (e) { return false; } }
  if (CROP && !cropOff()) {
    var keep = CROP.keep || [], hide = CROP.hide || [], arrange = CROP.arrange || 'original';
    var style = document.createElement('style');
    var css = '';
    if (keep.length) {
      css += 'html,body{background:' + (CROP.background || '#0b0730') + '!important}' +
        'body>:not([data-uds-path]):not([data-uds-keep]),[data-uds-path]>:not([data-uds-path]):not([data-uds-keep]){display:none!important}' +
        '[data-uds-path]{visibility:visible!important}';
    }
    if (hide.length) css += hide.join(',') + '{display:none!important}';
    if (CROP.css) css += CROP.css;
    style.textContent = css;
    var marked = [];
    var lastSig = '';
    var apply = function () {
      if (!document.body) return;
      if (!style.parentNode) (document.head || document.documentElement).appendChild(style);
      var found = [];
      keep.forEach(function (sel) {
        try { var el = document.querySelector(sel); if (el) found.push(el); } catch (e) {}
      });
      var sig = found.map(function (e) { return e.tagName + (e.id || '') + e.className; }).join('|') + found.length;
      if (found.length && sig === lastSig && found.every(function (e) { return e.hasAttribute('data-uds-keep'); })) return;
      lastSig = sig;
      marked.forEach(function (e) { e.removeAttribute('data-uds-keep'); e.removeAttribute('data-uds-path'); e.style.removeProperty('position');
        ['top', 'left', 'width', 'height', 'z-index', 'margin', 'max-width', 'max-height', 'box-sizing'].forEach(function (k) { e.style.removeProperty(k); }); });
      marked = [];
      if (keep.length && !found.length) { style.disabled = true; return; }  // nada encontrado ainda: não esconde tudo
      style.disabled = false;
      var n = found.length;
      var cols = arrange === 'columns' ? n : arrange === 'rows' ? 1 : Math.ceil(Math.sqrt(n));
      var rows = Math.ceil(n / cols);
      var gap = 0.6;  // %%
      found.forEach(function (el, i) {
        el.setAttribute('data-uds-keep', '');
        marked.push(el);
        for (var p = el.parentElement; p && p !== document.documentElement; p = p.parentElement) {
          if (!p.hasAttribute('data-uds-path')) { p.setAttribute('data-uds-path', ''); marked.push(p); }
        }
        if (arrange !== 'original') {
          var c = i %% cols, r = Math.floor(i / cols);
          var w = (100 - gap * (cols + 1)) / cols, hgt = (100 - gap * (rows + 1)) / rows;
          var set = function (k, v) { el.style.setProperty(k, v, 'important'); };
          set('position', 'fixed'); set('box-sizing', 'border-box'); set('margin', '0'); set('z-index', '2147483000');
          set('left', (gap + c * (w + gap)) + 'vw'); set('top', (gap + r * (hgt + gap)) + 'vh');
          set('width', w + 'vw'); set('height', hgt + 'vh'); set('max-width', 'none'); set('max-height', 'none');
        }
      });
      // gráficos/3D recalculam o tamanho ao receber "resize"
      setTimeout(function () { window.dispatchEvent(new Event('resize')); }, 50);
    };
    var timer = null;
    var schedule = function () { clearTimeout(timer); timer = setTimeout(apply, 250); };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', apply); else apply();
    window.addEventListener('load', apply);
    new MutationObserver(schedule).observe(document.documentElement, { childList: true, subtree: true });
  }

  if (!('serviceWorker' in navigator)) return;
  var p = '%(prefix)s/';
  function announce() {
    if (navigator.serviceWorker.controller && ctx.base) navigator.serviceWorker.controller.postMessage({ udsBase: ctx.base });
  }
  announce();
  navigator.serviceWorker.register(p + '__uds_sw.js', { scope: p }).then(function () {
    if (!navigator.serviceWorker.controller) {
      navigator.serviceWorker.addEventListener('controllerchange', function () {
        if (!sessionStorage.getItem('uds_sw_reload')) { sessionStorage.setItem('uds_sw_reload', '1'); location.reload(); }
      });
    }
  }).catch(function () {});
})();"""

SW_JS = """'use strict';
// leva para o proxy as requisições que a página do dashboard faz para caminhos absolutos ("/api/...")
// e para os outros sites permitidos (ex.: portal de login)
var PREFIX = %(prefix)s;
var MAIN = %(main)s;
var DOMAIN = %(domain)s;
var EXTRA = %(extra)s;
function allowed(u) {
  var host = u.hostname.toLowerCase();
  return u.origin === MAIN || EXTRA.indexOf(u.host.toLowerCase()) >= 0 || EXTRA.indexOf(host) >= 0 ||
    (DOMAIN && (host === DOMAIN || host.slice(-DOMAIN.length - 1) === '.' + DOMAIN));
}
function proxied(u) {
  if (u.origin === MAIN) return PREFIX + u.pathname + u.search;
  return PREFIX + '/~/' + u.protocol.replace(':', '') + '/' + u.host.toLowerCase() + u.pathname + u.search;
}
function basePath(clientUrl) {
  var m = /^(\\/dash\\/\\d+(?:\\/~\\/https?\\/[^\\/]+)?)/.exec(clientUrl ? new URL(clientUrl).pathname : '');
  return m ? m[1] : PREFIX;
}
// página -> prefixo dela no proxy (a URL visível pode ter sido trocada para o caminho original)
var BASES = {};
self.addEventListener('message', function (e) {
  if (e.data && e.data.udsBase && e.source && e.source.id) BASES[e.source.id] = e.data.udsBase;
});
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (e) { e.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', function (event) {
  var req = event.request;
  var url = new URL(req.url);
  var sameOrigin = url.origin === self.location.origin;
  if (sameOrigin && url.pathname.indexOf(PREFIX + '/') === 0) {
    if (req.mode === 'navigate' && event.resultingClientId) {
      BASES[event.resultingClientId] = basePath(req.url);
    }
    return;
  }
  if (!sameOrigin && !allowed(url)) return;
  event.respondWith((async function () {
    var target;
    if (sameOrigin) {
      var client = event.clientId ? await self.clients.get(event.clientId) : null;
      var b = (event.clientId && BASES[event.clientId]) || basePath(client && client.url);
      target = b + url.pathname + url.search;
    } else {
      target = proxied(url);
    }
    if (req.mode === 'navigate') return Response.redirect(target, 302);
    var body = (req.method === 'GET' || req.method === 'HEAD') ? undefined : await req.clone().arrayBuffer();
    return fetch(target, { method: req.method, headers: req.headers, body: body, credentials: 'include', redirect: 'manual' });
  })());
});
"""


# ---------------------------------------------------------------- sessão do site expirada

LOGIN_HEADER = "X-Uds-Login"


def login_redirect(request: Request, up: httpx.Response, target: str, site: "Site") -> bool:
    """Consulta de dados (fetch/XHR) que o site mandou para OUTRO site da empresa = sessão vencida.

    Ex.: painel atrás do Portal NOC (nginx auth_request): sem sessão, GET /api/state responde 302 para
    https://portal.../login. O navegador não segue esse redirecionamento numa consulta (vira "Failed
    to fetch" e a página fica "sem conexão" até alguém reabrir). Em vez disso o proxy responde 401 com
    o cabeçalho X-Uds-Login: a página vê um erro claro e o player reabre o dashboard (login automático).
    Navegações (a própria página, o login do portal) nunca entram aqui.
    """
    if request.method not in ("GET", "HEAD") or not (300 <= up.status_code < 400) or "location" not in up.headers:
        return False
    dest = request.headers.get("sec-fetch-dest")
    if dest:
        if dest != "empty" or request.headers.get("sec-fetch-mode") == "navigate":
            return False
    else:  # navegador antigo (sem Sec-Fetch-*): só o que é claramente consulta de dados
        accept = request.headers.get("accept", "")
        if "text/html" in accept or not ("json" in accept or request.headers.get("x-requested-with")):
            return False
    dest_url = urlsplit(urljoin(target, up.headers["location"]))
    here = urlsplit(target).netloc.lower()
    return bool(dest_url.netloc) and dest_url.netloc.lower() != here and site.allowed(dest_url.netloc)


# ---------------------------------------------------------------- rota do proxy

@router.api_route("/dash/{dash_id}/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
                  include_in_schema=False)
async def proxy(dash_id: int, path: str, request: Request, db: Session = Depends(get_db)):
    d = db.get(Dashboard, dash_id)
    if d is None or not d.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dashboard não encontrado")
    if not _authorized(request, db, dash_id):
        return HTMLResponse("<h3>Acesso não autorizado ao dashboard.</h3>", status_code=401)
    site = Site(d)
    if path == "__uds_shim.js":
        js = SHIM_JS % {"prefix": site.prefix, "prefix_json": json.dumps(site.prefix), "main": json.dumps(site.origin),
                        "domain": json.dumps(site.domain), "extra": json.dumps(sorted(site.extra)),
                        "crop": json.dumps(_crop_options(d)).replace("</", "<\\/")}
        return Response(js, media_type="application/javascript",
                        headers={"Cache-Control": "no-cache"})
    if path == "__uds_sw.js":
        js = SW_JS % {"prefix": json.dumps(site.prefix), "main": json.dumps(site.origin),
                      "domain": json.dumps(site.domain), "extra": json.dumps(sorted(site.extra))}
        return Response(js, media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": site.prefix + "/"})

    target = site.upstream(path)
    if target is None:
        return HTMLResponse("<h3>Endereço fora dos sites permitidos para este dashboard.</h3>", status_code=403)
    query = strip_bust(request.url.query)
    if query:
        target += f"?{query}"
    tparts = urlsplit(target)
    t_origin = f"{tparts.scheme}://{tparts.netloc}"
    base = site.page_base(path)

    headers = {}
    for k, v in request.headers.items():
        lk = k.lower()
        if lk in HOP_HEADERS or lk.startswith("x-forwarded") or lk in ("cookie", "origin", "referer"):
            continue
        headers[k] = v
    # cookies dos sites do dashboard (os do UpDown Digital ficam no servidor)
    upstream_cookies = "; ".join(f"{k}={v}" for k, v in request.cookies.items()
                                 if not k.startswith(COOKIE_PREFIX) and k != get_settings().cookie_name)
    if upstream_cookies:
        headers["Cookie"] = upstream_cookies
    if request.headers.get("origin"):
        headers["Origin"] = t_origin
    m = re.search(r"/dash/\d+/(.*)$", request.headers.get("referer", ""))
    if m:
        ref_target = site.upstream(m.group(1))
        if ref_target:
            headers["Referer"] = ref_target
    headers["Accept-Encoding"] = "identity"

    body = await request.body()
    client = get_client()
    # fluxo de eventos (SSE) fica aberto: sem limite de espera entre um dado e outro
    sse = "text/event-stream" in request.headers.get("accept", "")
    try:
        req = client.build_request(request.method, target, headers=headers, content=body or None,
                                   timeout=httpx.Timeout(30.0, connect=10.0, read=None) if sse else None)
        up = await client.send(req, stream=True)
    except httpx.HTTPError as e:
        return HTMLResponse(f"<h3>Não foi possível acessar o dashboard ({type(e).__name__}).</h3>", status_code=502)

    if login_redirect(request, up, target, site):
        await up.aclose()
        log.info("dashboard %s: sessão do site expirou (%s -> login)", dash_id, tparts.path)
        return JSONResponse({"error": "login", "detail": "A sessão do site do dashboard expirou"}, status_code=401,
                            headers={LOGIN_HEADER: "1", "Cache-Control": "no-store", "X-Frame-Options": "SAMEORIGIN"})

    ctype = up.headers.get("content-type", "")
    if "text/html" not in ctype and "text/css" not in ctype:
        # demais respostas (dados, imagens, SSE, arquivos grandes) passam conforme chegam
        resp = StreamingResponse(_body_iter(up), status_code=up.status_code, background=BackgroundTask(up.aclose))
        _copy_response_headers(resp, up, site, base)
        if "text/event-stream" in ctype:
            resp.headers["X-Accel-Buffering"] = "no"
            resp.headers["Cache-Control"] = "no-cache"
        return resp
    try:
        content = (await up.aread())[:MAX_BODY]
    finally:
        await up.aclose()
    if "text/html" in ctype:
        enc = up.encoding or "utf-8"
        original = _original_path(tparts.path + (f"?{tparts.query}" if tparts.query else ""))
        content = _rewrite_html(content.decode(enc, errors="replace"), site, base, original).encode(enc, errors="replace")
    elif "text/css" in ctype:
        enc = up.encoding or "utf-8"
        content = _rewrite_css(content.decode(enc, errors="replace"), base).encode(enc, errors="replace")

    resp = Response(content=content, status_code=up.status_code)
    _copy_response_headers(resp, up, site, base)
    if "text/html" in ctype:
        # a página é reescrita pelo proxy a cada vez: nunca guardar (a TV fica dias com a mesma
        # aba aberta e, com cópia em cache, não via a versão nova do painel)
        resp.headers["Cache-Control"] = "no-store"
        for h in ("ETag", "Last-Modified", "Expires"):
            if h in resp.headers:
                del resp.headers[h]
        # lembra de qual dashboard é a página exibida (para recarregar no endereço original)
        resp.set_cookie(CTX_COOKIE, quote(base, safe="/~"), httponly=True, samesite="lax", path="/",
                        secure=get_settings().secure_cookies)
    return resp


async def _body_iter(up: httpx.Response):
    try:
        async for chunk in up.aiter_raw():
            yield chunk
    except httpx.StreamConsumed:  # resposta já lida (ex.: transporte de testes)
        yield up.content


def _copy_response_headers(resp: Response, up: httpx.Response, site: "Site", base: str) -> None:
    for k, v in up.headers.multi_items():
        if k.lower() not in DROP_RESPONSE:
            resp.headers.append(k, v)
    if "location" in up.headers:
        resp.headers["Location"] = _rewrite_location(up.headers["location"], site, base)
    for raw in up.headers.get_list("set-cookie"):
        resp.headers.append("Set-Cookie", _rewrite_cookie(raw, site.prefix))
    resp.headers["X-Frame-Options"] = "SAMEORIGIN"
    if "cache-control" not in up.headers and "expires" not in up.headers:
        # sem regra do site: o navegador confere se mudou (sem isso ele "adivinha" e guarda por dias)
        resp.headers["Cache-Control"] = "no-cache"


# ---------------------------------------------------------------- WebSocket (painéis "ao vivo")

@router.websocket("/dash/{dash_id}/{path:path}")
async def proxy_ws(ws: WebSocket, dash_id: int, path: str):
    """Repassa o WebSocket da página do dashboard para o servidor dela (ex.: painel ao vivo)."""
    origin = ws.headers.get("origin")
    if origin and urlsplit(origin).netloc.lower() != (ws.headers.get("host") or "").lower():
        await ws.close(code=4403)
        return
    db = SessionLocal()
    try:
        d = db.get(Dashboard, dash_id)
        ok = d is not None and d.is_active and _authorized(ws, db, dash_id)
        site = Site(d) if ok else None
    finally:
        db.close()
    if not ok:
        await ws.close(code=4401)
        return
    target = site.upstream(path)
    if target is None:
        await ws.close(code=4403)
        return
    if strip_bust(ws.url.query):
        target += f"?{strip_bust(ws.url.query)}"
    tp = urlsplit(target)
    up_url = ("wss" if tp.scheme == "https" else "ws") + target[len(tp.scheme):]
    headers = []
    cookies = "; ".join(f"{k}={v}" for k, v in ws.cookies.items()
                        if not k.startswith(COOKIE_PREFIX) and k != get_settings().cookie_name and k != CTX_COOKIE)
    if cookies:
        headers.append(("Cookie", cookies))
    for h in ("user-agent", "accept-language"):
        if ws.headers.get(h):
            headers.append((h, ws.headers[h]))
    protocols = [p.strip() for p in (ws.headers.get("sec-websocket-protocol") or "").split(",") if p.strip()]
    try:
        upstream = await ws_connect(up_url, additional_headers=headers, origin=f"{tp.scheme}://{tp.netloc}",
                                    subprotocols=protocols or None, open_timeout=15, max_size=MAX_BODY,
                                    ping_interval=25)
    except Exception as e:  # servidor do painel fora do ar, recusou etc.
        log.info("websocket do dashboard %s: falha ao conectar em %s (%s)", dash_id, tp.netloc, type(e).__name__)
        await ws.close(code=1011)
        return
    await ws.accept(subprotocol=upstream.subprotocol)

    async def client_to_upstream():
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("text") is not None:
                await upstream.send(msg["text"])
            elif msg.get("bytes") is not None:
                await upstream.send(msg["bytes"])

    async def upstream_to_client():
        async for data in upstream:
            if isinstance(data, bytes):
                await ws.send_bytes(data)
            else:
                await ws.send_text(data)

    tasks = [asyncio.create_task(client_to_upstream()), asyncio.create_task(upstream_to_client())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        await upstream.close()
        try:
            await ws.close()
        except Exception:
            pass


def referer_dash_prefix(request: Request) -> Optional[str]:
    """Se a requisição veio de uma página do proxy, devolve o prefixo dela (para corrigir links absolutos)."""
    m = re.search(r"(/dash/\d+(?:/~/https?/[^/?#]+)?)/", request.headers.get("referer", ""))
    return m.group(1) if m else None


def iframe_redirect(request: Request) -> Optional[RedirectResponse]:
    """Página de dashboard (no iframe) recarregada pelo endereço original: volta para o proxy.

    O painel e o player nunca são abertos em iframe (X-Frame-Options), então uma navegação de
    iframe fora de /dash/ com o cookie de contexto só pode ser de um dashboard.
    """
    if request.headers.get("sec-fetch-dest") != "iframe" or request.url.path.startswith("/dash/"):
        return None
    ctx = unquote(request.cookies.get(CTX_COOKIE, ""))
    if not re.fullmatch(r"/dash/\d+(?:/~/https?/[^/?#]+)?", ctx):
        return None
    target = ctx + request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(with_bust(target), status_code=307)


def fallback_redirect(request: Request) -> Optional[RedirectResponse]:
    prefix = referer_dash_prefix(request)
    if prefix and not request.url.path.startswith("/dash/"):
        target = prefix + request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(target, status_code=307)
    return None
