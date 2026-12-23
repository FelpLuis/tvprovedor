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
  for (let i = 0; i < 22; i++) {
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
  const cores = ["#0BBBEF", "#0B0FEE", "#5b8cff", "#140075", "#0BBBEF", "#3b6cf6", "#b06bff"]; // azuis da marca, lilás por último
  for (let i = 0; i < 28; i++) {
    const b = document.createElement("i");
    b.style.setProperty("--c", cores[i % cores.length]);
    b.style.animationDelay = (i % 4) * .45 + "s";
    luzes.appendChild(b);
  }

  document.body.append(neve, luzes);

  // gorro de Papai Noel em cima do "u" do logo
  const logo = document.querySelector(".brand-box") || document.querySelector(".brand");
  if (logo) {
    const caixa = document.createElement("span");
    caixa.className = "brand-natal";
    logo.replaceWith(caixa);
    caixa.appendChild(logo);
    caixa.insertAdjacentHTML("beforeend",
      '<svg class="gorro" viewBox="0 0 100 80" aria-hidden="true">' +
      '<path d="M12 60 C24 26 52 4 86 16 C76 22 70 32 67 44 L84 60 Z" fill="#d62845"/>' +
      '<path d="M86 16 C76 22 70 32 67 44 L84 60 L70 60 C66 44 70 28 86 16 Z" fill="#a51c33"/>' +
      '<circle cx="87" cy="16" r="9" fill="#fff" stroke="#dfe3ee" stroke-width="1.5"/>' +
      '<rect x="4" y="53" width="84" height="17" rx="8.5" fill="#fff" stroke="#dfe3ee" stroke-width="1.5"/>' +
      '</svg>');
  }
})();
