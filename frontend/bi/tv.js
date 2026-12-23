// Cada TV abre este arquivo com ?tv=analistas, ?tv=cobranca ou ?tv=lideranca
const I = { // ícones em traço, no estilo do portal
  x:      '<path d="M18 6 6 18M6 6l12 12"/>',
  volta:  '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
  alerta: '<path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z"/>',
  ok:     '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  escudo: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><path d="m9 12 2 2 4-4"/>',
  fone:   '<path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.7a2 2 0 0 1-.5 2.1L8 9.8a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.7.7a2 2 0 0 1 1.7 2Z"/>',
  carrinho:'<circle cx="9" cy="21" r="1"/><circle cx="20" cy="21" r="1"/><path d="M1 1h4l2.7 13.4a2 2 0 0 0 2 1.6h9.7a2 2 0 0 0 2-1.6L23 6H6"/>',
  raio:   '<path d="M13 2 3 14h9l-1 8 10-12h-9l1-8Z"/>',
  mais:   '<path d="M12 5v14M5 12h14"/>',
  casa:   '<path d="m3 10 9-7 9 7v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/><path d="M9 22V12h6v10"/>',
  corte:  '<path d="M7 7h10M7 17h10"/><path d="m9 3-2 18M17 3l-2 18"/>',
  fatura: '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20"/><path d="m15 14 4 4M19 14l-4 4"/>',
  menos:  '<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>',
  estrela:'<path d="m12 2 3.1 6.3 6.9 1-5 4.9 1.2 6.8L12 17.8 5.8 21l1.2-6.8-5-4.9 6.9-1Z"/>',
};
const TVS = {
  analistas: { titulo: "Analistas + CS", id: "1HD3vMZ1eK21Np0ewRp8fgHmg1T7jyi9nXTBRPu84-gE", cards: [
    ["Cancelamentos realizados", "x"], ["Cancelamentos por inadimplência", "fatura"], ["Outros cancelamentos", "menos"], ["Revertidos", "volta"],
    ["Chamados LOSS", "alerta"], ["PRONAV", "escudo"],
    ["Avaliações", "estrela"] ],
    // "Desistiu" da planilha de Cobrança soma no card Outros cancelamentos
    soma: [{ id: "1KkqbQ3__WxtK_pAItg6ps_Tka4OGscoq66YvB0EG6hs", de: "Desistiu", para: "Outros cancelamentos" }] },
  cobranca: { titulo: "Cobrança", id: "1KkqbQ3__WxtK_pAItg6ps_Tka4OGscoq66YvB0EG6hs", cards: [
    ["Cobranças feitas", "fone"], ["Cobranças recuperadas", "ok"], ["Vendas realizadas", "carrinho"],
    ["Aceleradores vendidos", "raio"] ] },
  lideranca: { titulo: "Liderança", id: "1VajBnNZyJQZoD8fu6WkvRonNCeHaOwiI0R92Lh_dua0", cards: [
    ["Vendas", "carrinho"], ["Cobranças recuperadas", "ok"], ["Adição líquida", "mais"], ["Cancelamentos", "x"],
    ["Revertidos", "volta"], ["Instalações realizadas", "casa"],
    ["Rompimentos", "corte"], ["Avaliações", "estrela"] ] },
};
// cores da identidade visual: tons de azul em sequência; lilás só quando faltam azuis (8º card)
const CORES = ["#0B0FEE", "#06648f", "#140075", "#1d4ed8", "#0b5c96", "#3730a3", "#0369a1", "#7e22ce"]; // todas com contraste ≥ 4,5:1 no branco
// as mesmas cores, mais claras, para quando a tela escurece (noite, chuva)
const CORES_ESCURO = ["#6f7bff", "#38c6f4", "#a6a8ff", "#7aa2ff", "#4fb3f0", "#8b85ff", "#5fd6fa", "#c780ff"];
const MESES = ["Janeiro","Fevereiro","Março","Abril","Maio","Junho","Julho","Agosto","Setembro","Outubro","Novembro","Dezembro"];
const ATUALIZA_MS = 10 * 1000; // busca a planilha a cada 10 s

const tv = TVS[new URLSearchParams(location.search).get("tv")] || TVS.lideranca;
const nomes = tv.cards.map(c => c[0]);
document.title = "TV " + tv.titulo + " · UPDOWN";
const n = tv.cards.length, colunas = n === 3 ? 3 : n <= 4 ? 2 : n <= 6 ? 3 : 4;
const grade = document.getElementById("grade");
grade.style.gridTemplateColumns = `repeat(${colunas}, minmax(0,1fr))`;
grade.innerHTML = tv.cards.map(([nome, ico], i) => `
  <div class="kpi" style="animation-delay:${i*70}ms; --i:${i}; --kc:${CORES[i % CORES.length]}; --kd:${CORES_ESCURO[i % CORES_ESCURO.length]}">
    <div class="top"><div class="ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">${I[ico]}</svg></div>
      <small>${nome}</small></div>
    <strong data-k="${i}">–</strong>
  </div>`).join("");
const sobra = colunas - ((n - 1) % colunas); // o último card ocupa o espaço que sobra na última linha
if (sobra > 1) { grade.lastElementChild.style.gridColumn = `span ${sobra}`; grade.lastElementChild.classList.add("wide"); }

// CSV simples do Google (campos entre aspas, vírgula como separador)
function parseCSV(txt) {
  const linhas = []; let campo = "", linha = [], aspas = false;
  for (let i = 0; i < txt.length; i++) {
    const ch = txt[i];
    if (aspas) { if (ch === '"' && txt[i+1] === '"') { campo += '"'; i++; } else if (ch === '"') aspas = false; else campo += ch; }
    else if (ch === '"') aspas = true;
    else if (ch === ",") { linha.push(campo); campo = ""; }
    else if (ch === "\n") { linha.push(campo); linhas.push(linha); linha = []; campo = ""; }
    else if (ch !== "\r") campo += ch;
  }
  if (campo || linha.length) { linha.push(campo); linhas.push(linha); }
  return linhas;
}
// Data no formato da planilha (dd/mm/aaaa)
function dataBR(s) { const m = /^(\d{1,2})\/(\d{1,2})\/(\d{4})/.exec((s || "").trim()); return m ? { d:+m[1], m:+m[2], a:+m[3] } : null; }
function num(s) { const v = parseFloat(String(s).replace(/\./g, "").replace(",", ".")); return isNaN(v) ? 0 : v; }

function totaisDoMes(linhas, cards, mes, ano) {
  const cab = linhas[0].map(h => h.trim());
  const idx = cards.map(c => cab.indexOf(c));
  const tot = cards.map(() => 0);
  for (const l of linhas.slice(1)) {
    const d = dataBR(l[0]);
    if (!d || d.m !== mes || d.a !== ano) continue;
    idx.forEach((j, k) => { if (j >= 0) tot[k] += num(l[j]); });
  }
  return { tot, faltando: cards.filter((c, k) => idx[k] < 0) };
}

function status(ok, txt) {
  const el = document.getElementById("status");
  el.className = "pill " + (ok ? "ok" : "stale");
  document.getElementById("statusTxt").textContent = txt;
}

async function lancamentos(id) {
  const url = `https://docs.google.com/spreadsheets/d/${id}/gviz/tq?tqx=out:csv&headers=1&sheet=${encodeURIComponent("Lançamentos")}&range=A5:Z505&t=${Date.now()}`;
  const r = await fetch(url, { cache: "no-store" });
  if (!r.ok) throw new Error("HTTP " + r.status);
  const txt = await r.text();
  if (txt.trim().startsWith("<")) throw new Error("planilha não compartilhada");
  return parseCSV(txt);
}

let buscando = false;
async function atualizar() {
  if (buscando) return; // a busca anterior ainda não voltou
  buscando = true;
  try {
    const hoje = new Date(), mes = hoje.getMonth() + 1, ano = hoje.getFullYear();
    const { tot, faltando } = totaisDoMes(await lancamentos(tv.id), nomes, mes, ano);
    for (const x of tv.soma || []) {
      const extra = totaisDoMes(await lancamentos(x.id), [x.de], mes, ano);
      if (extra.faltando.length) faltando.push(x.de);
      tot[nomes.indexOf(x.para)] += extra.tot[0];
    }
    tot.forEach((v, k) => {
      const el = grade.querySelector(`[data-k="${k}"]`), novo = v.toLocaleString("pt-BR");
      if (el.textContent !== novo) { el.textContent = novo; el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash"); }
    });
    document.getElementById("upd").textContent = "atualizado " + hoje.toLocaleTimeString("pt-BR", { hour:"2-digit", minute:"2-digit" });
    if (faltando.length) throw new Error("coluna não encontrada: " + faltando.join(", "));
    status(true, "Ao vivo");
  } catch (e) {
    status(false, "Sem atualização"); document.getElementById("upd").textContent = e.message; // mantém os últimos números na tela
  } finally {
    buscando = false;
  }
}

function relogio() {
  const d = new Date();
  document.getElementById("hora").textContent = d.toLocaleTimeString("pt-BR", { hour:"2-digit", minute:"2-digit" });
  document.getElementById("mes").textContent = MESES[d.getMonth()] + " " + d.getFullYear();
  document.getElementById("periodo").textContent = "01/" + String(d.getMonth()+1).padStart(2,"0") + " a " + d.toLocaleDateString("pt-BR", { day:"2-digit", month:"2-digit" });
}
relogio(); setInterval(relogio, 10000);
atualizar(); setInterval(atualizar, ATUALIZA_MS);
setTimeout(() => location.reload(), 6 * 60 * 60 * 1000); // recarrega a cada 6h para não travar o navegador da TV
