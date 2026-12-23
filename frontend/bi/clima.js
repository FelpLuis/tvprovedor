// Tempo em Cubatão (Open-Meteo, sem chave) e tema claro/escuro gradual.
// t vai de 0 (sol: claro) a 1 (noite, chuva: escuro); --quente vai de 0 (15 °C) a 1 (33 °C).
// Forçar para testes: ?tema=0.7 (fixa o t).
(function () {
  const URL_TEMPO = "https://api.open-meteo.com/v1/forecast?latitude=-23.8953&longitude=-46.4253" +
    "&current=temperature_2m,weather_code,cloud_cover,is_day&hourly=precipitation_probability" +
    "&daily=sunrise,sunset&timezone=America%2FSao_Paulo&forecast_days=1";
  const ATUALIZA_MS = 10 * 60 * 1000;
  const CREPUSCULO_MIN = 45; // escurece/clareia aos poucos em torno do pôr e do nascer do sol
  const raiz = document.documentElement;
  const caixa = document.getElementById("clima");
  const forcado = parseFloat(new URLSearchParams(location.search).get("tema"));
  const limita = v => Math.min(1, Math.max(0, v));

  const ICONES = {
    sol: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    lua: '<path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5Z"/>',
    solNuvem: '<path d="M12 3v1.5M5.6 5.6l1 1M3 12h1.5M18.4 5.6l-1 1"/><path d="M8.5 11a4 4 0 0 1 7.6-1.6"/><path d="M17 20H8a4 4 0 1 1 1-7.9 5 5 0 0 1 9.4 1.9A3 3 0 0 1 17 20Z"/>',
    luaNuvem: '<path d="M13 3.5A5 5 0 0 0 19.5 10"/><path d="M17 20H8a4 4 0 1 1 1-7.9 5 5 0 0 1 9.4 1.9A3 3 0 0 1 17 20Z"/>',
    nuvem: '<path d="M17.5 19H8a5 5 0 1 1 1.2-9.9 6 6 0 0 1 11.3 2.6A3.7 3.7 0 0 1 17.5 19Z"/>',
    neblina: '<path d="M4 9h16M3 13h18M5 17h14"/>',
    chuva: '<path d="M17.5 15H8a5 5 0 1 1 1.2-9.9 6 6 0 0 1 11.3 2.6A3.7 3.7 0 0 1 17.5 15Z"/><path d="M8 18l-1 3M12 18l-1 3M16 18l-1 3"/>',
    tempestade: '<path d="M17.5 14H8a5 5 0 1 1 1.2-9.9 6 6 0 0 1 11.3 2.6A3.7 3.7 0 0 1 17.5 14Z"/><path d="m12 14-2 4h4l-2 4"/>',
  };

  // código WMO -> [ícone de dia, de noite, quanto escurece, descrição]
  function condicao(cod) {
    if (cod === 0) return ["sol", "lua", 0, "Céu limpo"];
    if (cod === 1) return ["sol", "lua", .08, "Poucas nuvens"];
    if (cod === 2) return ["solNuvem", "luaNuvem", .2, "Parcialmente nublado"];
    if (cod === 3) return ["nuvem", "nuvem", .4, "Nublado"];
    if (cod === 45 || cod === 48) return ["neblina", "neblina", .45, "Neblina"];
    if (cod >= 51 && cod <= 57) return ["chuva", "chuva", .55, "Garoa"];
    if ((cod >= 61 && cod <= 67) || (cod >= 80 && cod <= 82)) return ["chuva", "chuva", .7, "Chuva"];
    if (cod >= 95) return ["tempestade", "tempestade", .9, "Tempestade"];
    return ["nuvem", "nuvem", .4, "Nublado"];
  }

  const minutos = iso => { const [h, m] = iso.slice(11, 16).split(":").map(Number); return h * 60 + m; };

  // 0 = dia pleno, 1 = noite; rampa de CREPUSCULO_MIN minutos em volta do nascer e do pôr do sol
  function noite(agoraMin, nascerMin, porMin) {
    const dia = Math.min((agoraMin - nascerMin) / CREPUSCULO_MIN, (porMin - agoraMin) / CREPUSCULO_MIN);
    return 1 - limita(dia + .5);
  }

  // t (0..1) vira dois controles: --e escolhe o tema (claro/escuro) e --d escurece aos poucos dentro dele.
  // Troca de tema com folga (escurece acima de 0,55, volta ao claro abaixo de 0,45) para não ficar piscando.
  let escuro = false;
  function tema(t) {
    if (!escuro && t > .55) escuro = true; else if (escuro && t < .45) escuro = false;
    return { e: escuro ? 1 : 0, d: escuro ? limita((t - .5) / .5) : limita(t / .5) };
  }
  // leva cada variável do valor atual ao novo em poucos passos: cada passo é um único recálculo de estilo,
  // bem mais leve para a TV que uma transição contínua de CSS.
  const atual = { e: 0, d: 0, quente: .5 }, passos = {};
  function anima(nome, alvo, duracaoMs) {
    clearTimeout(passos[nome]);
    const de = atual[nome], n = Math.abs(alvo - de) < .02 || primeira ? 1 : 12;
    let k = 0;
    (function passo() {
      k++;
      atual[nome] = de + (alvo - de) * (k / n);
      raiz.style.setProperty("--" + nome, atual[nome].toFixed(3));
      if (k < n) passos[nome] = setTimeout(passo, duracaoMs / n);
    })();
  }
  let primeira = true; // ao abrir a tela já entra no tema certo, sem animar
  function aplica(t, quente) {
    const { e, d } = tema(isNaN(forcado) ? t : limita(forcado));
    anima("e", e, 6000);
    anima("d", d, 20000);
    if (quente !== undefined) anima("quente", quente, 20000);
    primeira = false;
  }

  function agoraMin() { const d = new Date(); return d.getHours() * 60 + d.getMinutes(); }

  // sem dados do tempo: escurece só pela hora (nascer/pôr aproximados de Cubatão)
  let ultimo = null;
  function semDados() { aplica(noite(agoraMin(), 5 * 60 + 30, 18 * 60 + 40)); }

  function calcula(dados) {
    const cur = dados.current, agora = agoraMin();
    const [diaIco, noiteIco, nuvens, texto] = condicao(cur.weather_code);
    const n = noite(agora, minutos(dados.daily.sunrise[0]), minutos(dados.daily.sunset[0]));
    // chuva chegando: maior chance de chuva nas próximas 3 horas
    const h = new Date().getHours();
    const chance = Math.max(0, ...dados.hourly.precipitation_probability.slice(h, h + 4)) / 100;
    const t = limita(Math.max(n, nuvens, chance * .5));
    const quente = limita((cur.temperature_2m - 15) / (33 - 15));
    return { t, quente, icone: n > .5 ? noiteIco : diaIco, texto, temp: Math.round(cur.temperature_2m) };
  }

  function mostra(c) {
    aplica(c.t, c.quente);
    if (!caixa) return;
    caixa.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${ICONES[c.icone]}</svg>` +
      `<div><b>${c.temp}°</b><span>${c.texto}</span></div>`;
    caixa.title = `Cubatão: ${c.texto}, ${c.temp} °C`;
  }

  async function atualiza() {
    try {
      const r = await fetch(URL_TEMPO, { cache: "no-store" });
      if (!r.ok) throw new Error("HTTP " + r.status);
      ultimo = await r.json();
      mostra(calcula(ultimo));
    } catch (e) {
      if (ultimo) mostra(calcula(ultimo)); else semDados(); // mantém o último tempo, só recalcula a hora
    }
  }

  window.UPDOWN_CLIMA = { calcula, noite, condicao, tema }; // usado nos testes
  atualiza(); setInterval(atualiza, ATUALIZA_MS);
  setInterval(() => { if (ultimo) mostra(calcula(ultimo)); else semDados(); }, 60 * 1000); // acompanha o anoitecer
})();
