// Efeito de Natal nas telas do BI: neve caindo e um varal de luzes piscando no topo.
// Liga sozinho de 1º de dezembro a 6 de janeiro. Forçar: ?natal=1 (liga) ou ?natal=0 (desliga).
(function () {
  const forcado = new URLSearchParams(location.search).get("natal");
  const hoje = new Date(), mes = hoje.getMonth(), dia = hoje.getDate();
  const epoca = mes === 11 || (mes === 0 && dia <= 6);
  if (forcado === "0" || (forcado !== "1" && !epoca)) return;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;

  const sorteio = (min, max) => min + Math.random() * (max - min);

  const neve = document.createElement("div");
  neve.className = "neve"; neve.setAttribute("aria-hidden", "true");
  for (let i = 0; i < 36; i++) {
    const f = document.createElement("i");
    f.textContent = i % 3 ? "•" : "❄";
    f.style.left = sorteio(0, 100) + "vw";
    f.style.fontSize = (i % 3 ? sorteio(1.2, 2.2) : sorteio(2.2, 3.4)) + "vh";
    f.style.setProperty("--x", sorteio(-6, 6) + "vw");
    f.style.animationDuration = sorteio(12, 24) + "s";
    f.style.animationDelay = -sorteio(0, 24) + "s"; // já começa com neve espalhada na tela
    neve.appendChild(f);
  }

  const luzes = document.createElement("div");
  luzes.className = "luzes"; luzes.setAttribute("aria-hidden", "true");
  const cores = ["#e5384f", "#12b76a", "#ffc94d", "#0BBBEF", "#9B00FF"];
  for (let i = 0; i < 40; i++) {
    const b = document.createElement("i");
    b.style.setProperty("--c", cores[i % cores.length]);
    b.style.animationDelay = (i % 4) * .45 + "s";
    luzes.appendChild(b);
  }

  document.body.append(neve, luzes);
})();
