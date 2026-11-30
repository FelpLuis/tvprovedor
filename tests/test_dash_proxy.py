import httpx
import pytest
from conftest import activate_device, dev

from app.api import dash_proxy

SEEN = {}


def upstream(request: httpx.Request) -> httpx.Response:
    SEEN["last"] = request
    path = request.url.path
    if path == "/login" and request.method == "POST":
        return httpx.Response(302, headers=[("Location", "http://bi.local:8080/painel"),
                                            ("Set-Cookie", "sid=abc; Domain=bi.local; Path=/; HttpOnly")])
    if path == "/painel":
        html = ('<html><head><title>BI</title><link href="/static/app.css" rel="stylesheet"></head>'
                '<body><img src="/img/logo.png"><a href="//cdn.x/y.js">cdn</a><form action="/login"></form></body></html>')
        return httpx.Response(200, html=html, headers={"X-Frame-Options": "DENY",
                                                       "Content-Security-Policy": "frame-ancestors 'none'"})
    if path == "/static/app.css":
        return httpx.Response(200, text="body{background:url(/img/bg.png)}", headers={"Content-Type": "text/css"})
    return httpx.Response(404)


@pytest.fixture()
def mock_upstream():
    dash_proxy.set_client(httpx.AsyncClient(transport=httpx.MockTransport(upstream), follow_redirects=False))
    yield
    dash_proxy.set_client(None)


def _dash(admin, **kw):
    r = admin.post("/api/dashboards", json={"name": "BI UpDown", "kind": "updown_bi", "url": "http://bi.local:8080/painel?x=1",
                                           "display_mode": "proxy", **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_proxy_requires_session(client, admin, mock_upstream):
    d = _dash(admin)
    token, _ = activate_device(admin, client, identifier="TV-OUTRA")
    client.cookies.clear()
    assert client.get(f"/dash/{d['id']}/painel").status_code == 401
    # TV de outro dashboard não ganha acesso
    assert client.post(f"/api/player/dashboards/{d['id']}/session", headers=dev(token)).status_code == 404


def test_proxy_flow_for_tv(client, admin, mock_upstream):
    d = _dash(admin)
    token, screen = activate_device(admin, client, profile="UPDOWN_BI_PLAYER", dashboard_id=d["id"])
    cfg = client.get("/api/player/config", headers=dev(token)).json()["dashboard"]
    assert cfg["url"] == f"/dash/{d['id']}/painel?x=1"
    client.cookies.clear()
    r = client.post(f"/api/player/dashboards/{d['id']}/session", headers=dev(token))
    assert r.status_code == 200 and r.json()["url"] == cfg["url"]
    assert f"uds_dash_{d['id']}" in client.cookies

    r = client.get(f"/dash/{d['id']}/painel?x=1")
    assert r.status_code == 200
    assert "x-frame-options" in r.headers and r.headers["x-frame-options"] == "SAMEORIGIN"
    assert "content-security-policy" not in r.headers
    body = r.text
    p = f"/dash/{d['id']}"
    assert f'href="{p}/static/app.css"' in body and f'src="{p}/img/logo.png"' in body and f'action="{p}/login"' in body
    assert 'href="//cdn.x/y.js"' in body  # URL de outro domínio não é alterada
    assert f'<script src="{p}/__uds_shim.js"></script>' in body
    assert str(SEEN["last"].url) == "http://bi.local:8080/painel?x=1"
    assert "uds_dash" not in SEEN["last"].headers.get("cookie", "")  # cookie do proxy não vaza para o BI

    css = client.get(f"/dash/{d['id']}/static/app.css").text
    assert f"url({p}/img/bg.png)" in css

    r = client.post(f"/dash/{d['id']}/login", data={"u": "a"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == f"{p}/painel"
    sc = r.headers["set-cookie"]
    assert "sid=abc" in sc and "Domain" not in sc and f"Path={p}/" in sc

    sw = client.get(f"/dash/{d['id']}/__uds_sw.js")
    assert sw.status_code == 200 and sw.headers["service-worker-allowed"] == f"{p}/"


def test_admin_can_preview_and_fallback_redirect(client, admin, mock_upstream):
    d = _dash(admin)
    assert admin.get(f"/dash/{d['id']}/painel").status_code == 200  # sessão do painel
    # link absoluto vindo de uma página do proxy volta para /dash/{id}/
    r = admin.get("/inexistente/rota?a=1", headers={"Referer": f"http://testserver/dash/{d['id']}/painel"},
                  follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == f"/dash/{d['id']}/inexistente/rota?a=1"


def sso_upstream(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    logged = "sso=ok" in request.headers.get("cookie", "")
    if host == "monitoramento.updown.com.br" and path == "/tv-isp":
        if not logged:
            return httpx.Response(302, headers={"Location": "https://portal.updown.com.br/login?sistema=tv-isp"
                                                            "&volta=https://monitoramento.updown.com.br:9443/tv-isp"})
        return httpx.Response(200, html="<html><head></head><body>Painel TV ISP</body></html>")
    if host == "portal.updown.com.br" and path == "/login" and request.method == "GET":
        return httpx.Response(200, html='<html><head></head><body><form method="post" action="/login">'
                                        '<input name="u"><input type="password" name="p"></form>'
                                        '<a href="https://monitoramento.updown.com.br:9443/tv-isp">voltar</a></body></html>',
                              headers={"X-Frame-Options": "DENY"})
    if host == "portal.updown.com.br" and path == "/login" and request.method == "POST":
        volta = request.url.params.get("volta")
        return httpx.Response(302, headers=[("Location", volta),
                                            ("Set-Cookie", "sso=ok; Domain=.updown.com.br; Path=/; Secure; HttpOnly")])
    return httpx.Response(404)


def test_proxy_follows_sso_across_company_sites(client, admin):
    dash_proxy.set_client(httpx.AsyncClient(transport=httpx.MockTransport(sso_upstream), follow_redirects=False))
    try:
        d = admin.post("/api/dashboards", json={"name": "TV ISP", "kind": "updown_bi", "display_mode": "proxy",
                                                "url": "https://monitoramento.updown.com.br:9443/tv-isp"}).json()
        p = f"/dash/{d['id']}"
        r = admin.get(f"{p}/tv-isp", follow_redirects=False)
        portal = (f"{p}/~/https/portal.updown.com.br/login?sistema=tv-isp"
                  "&volta=https://monitoramento.updown.com.br:9443/tv-isp")
        assert r.status_code == 302 and r.headers["location"] == portal  # portal passa pelo proxy (não é bloqueado)

        page = admin.get(portal)
        assert page.status_code == 200 and page.headers["x-frame-options"] == "SAMEORIGIN"
        assert f'action="{p}/~/https/portal.updown.com.br/login"' in page.text      # "/login" do portal
        assert f'href="{p}/tv-isp"' in page.text                                    # link absoluto do monitoramento

        r = admin.post(portal, data={"u": "tv", "p": "x"}, follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == f"{p}/tv-isp"     # volta para o dashboard
        assert "Domain" not in r.headers["set-cookie"] and f"Path={p}/" in r.headers["set-cookie"]
        admin.c.cookies.set("sso", "ok", path=f"{p}/")
        assert "Painel TV ISP" in admin.get(f"{p}/tv-isp").text                     # cookie SSO vale para os 2 sites

        # sites fora do domínio da empresa não passam pelo proxy
        assert admin.get(f"{p}/~/https/evil.example.com/x").status_code == 403

        # script injetado: navegações por JavaScript para o portal (sessão expirada) voltam ao proxy
        shim = admin.get(f"{p}/__uds_shim.js").text
        assert 'MAIN = "https://monitoramento.updown.com.br:9443"' in shim
        assert 'DOMAIN = "updown.com.br"' in shim and "addEventListener('navigate'" in shim
    finally:
        dash_proxy.set_client(None)


def pon_upstream(request: httpx.Request) -> httpx.Response:
    """Painel atrás do Portal NOC (nginx auth_request): sem sessão, tudo vira 302 para o portal."""
    if "sso=ok" not in request.headers.get("cookie", ""):
        volta = f"https://monitoramento.updown.com.br:8446{request.url.path}"
        return httpx.Response(302, headers={"Location": f"https://portal.updown.com.br/login?sistema=pon&volta={volta}"})
    if request.url.path == "/api/old":
        return httpx.Response(302, headers={"Location": "/api/state"})              # mesmo site: segue normal
    if request.url.path == "/api/cdn":
        return httpx.Response(302, headers={"Location": "https://cdn.example.com/x.json"})  # fora da empresa
    return httpx.Response(200, json={"ok": True})


def test_expired_site_session_on_data_request_becomes_401(client, admin):
    """Sessão do portal vencida: a consulta de dados recebe 401 + X-Uds-Login (não um 302 que o
    navegador transforma em "Failed to fetch"); a página continua indo para o login normalmente."""
    dash_proxy.set_client(httpx.AsyncClient(transport=httpx.MockTransport(pon_upstream), follow_redirects=False))
    try:
        d = admin.post("/api/dashboards", json={"name": "Alertas PON", "kind": "other", "display_mode": "proxy",
                                                "url": "https://monitoramento.updown.com.br:8446/"}).json()
        p = f"/dash/{d['id']}"
        fetch_h = {"Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors"}
        r = admin.get(f"{p}/api/state", headers=fetch_h, follow_redirects=False)
        assert r.status_code == 401 and r.headers["x-uds-login"] == "1" and r.json()["error"] == "login"

        # navegação da página (iframe): continua indo para o portal pelo proxy
        r = admin.get(f"{p}/", headers={"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Mode": "navigate"}, follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"].startswith(f"{p}/~/https/portal.updown.com.br/login")
        # navegador antigo (sem Sec-Fetch-*): página pede HTML -> 302; consulta (JSON) -> 401
        r = admin.get(f"{p}/", headers={"Accept": "text/html,*/*"}, follow_redirects=False)
        assert r.status_code == 302
        r = admin.get(f"{p}/api/state", headers={"Accept": "application/json"}, follow_redirects=False)
        assert r.status_code == 401
        # envio de formulário/POST nunca é trocado
        r = admin.post(f"{p}/api/state", headers=fetch_h, follow_redirects=False)
        assert r.status_code == 302

        # com sessão: redirecionamento no mesmo site ou para fora da empresa segue como antes
        admin.c.cookies.set("sso", "ok", path=f"{p}/")
        assert admin.get(f"{p}/api/state", headers=fetch_h).json() == {"ok": True}
        r = admin.get(f"{p}/api/old", headers=fetch_h, follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == f"{p}/api/state"
        r = admin.get(f"{p}/api/cdn", headers=fetch_h, follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "https://cdn.example.com/x.json"

        shim = admin.get(f"{p}/__uds_shim.js").text
        assert "udsDash: 'login'" in shim and "X-Uds-Login" in shim
    finally:
        dash_proxy.set_client(None)


def test_page_never_served_from_tv_cache(client, admin, mock_upstream):
    """A TV não pode ficar com uma cópia antiga da página: HTML sem cache, marcador de abertura
    (?__uds=) removido antes de ir ao painel, recarga pelo endereço original também com marcador."""
    d = _dash(admin)
    p = f"/dash/{d['id']}"
    r = admin.get(f"{p}/painel?x=1&__uds=1712345678901")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert "last-modified" not in r.headers and "etag" not in r.headers
    assert str(SEEN["last"].url) == "http://bi.local:8080/painel?x=1"          # marcador não vai ao painel
    admin.get(f"{p}/painel?__uds=1")
    assert str(SEEN["last"].url) == "http://bi.local:8080/painel"
    css = admin.get(f"{p}/static/app.css")
    assert css.headers["cache-control"] == "no-cache"                          # sem regra do site: confere

    # página do dashboard recarregada pelo endereço original (iframe): volta ao proxy com marcador
    admin.c.cookies.set("uds_dash_ctx", p)
    r = admin.get("/painel?x=1", headers={"Sec-Fetch-Dest": "iframe"}, follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"].startswith(f"{p}/painel?x=1&__uds=")
    assert dash_proxy.strip_bust("a=1&__uds=9&b=2") == "a=1&b=2" and dash_proxy.strip_bust("__uds=9") == ""
