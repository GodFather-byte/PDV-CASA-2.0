// Movimento do site, sem biblioteca: a barra de baixo aparece só depois do primeiro botão sair da tela
// (e some em cima do formulário de teste), e as demonstrações tocam uma vez quando chegam na tela.
(function () {
  "use strict";

  const raiz = document.documentElement;
  const corpo = document.body;
  raiz.classList.add("js");
  const reduzido = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const temObservador = "IntersectionObserver" in window;

  // 1. Barra de baixo: fora enquanto o botão do topo ou o formulário de teste estão na tela.
  const doca = document.querySelector(".doca");
  const painel = document.getElementById("atendente-painel");
  const escondem = [document.querySelector(".hero .acoes"), document.getElementById("form-teste"),
    document.getElementById("teste-pronto")].filter(Boolean);
  if (doca && temObservador && escondem.length) {
    const naTela = new Set();
    const aplicar = function () {
      const conversando = painel && !painel.hidden;
      corpo.classList.toggle("doca-fora", naTela.size > 0 && !conversando);
    };
    const vigia = new IntersectionObserver(function (entradas) {
      entradas.forEach(function (e) {
        if (e.isIntersecting) naTela.add(e.target);
        else naTela.delete(e.target);
      });
      aplicar();
    }, { threshold: 0 });
    escondem.forEach(function (el) { vigia.observe(el); });
    corpo.classList.add("doca-fora");          // a página abre no topo: começa fora, sem piscar
    // Fechar a conversa em cima do formulário ou do topo devolve a barra para fora.
    ["atendente-abrir", "atendente-fechar"].forEach(function (id) {
      const botao = document.getElementById(id);
      if (botao) botao.addEventListener("click", function () { window.setTimeout(aplicar, 0); });
    });
  }

  // 2. Demonstrações: tocam uma vez, quando pelo menos um terço delas aparece.
  const demos = Array.prototype.slice.call(document.querySelectorAll(".demo"));
  function tocar(demo) {
    demo.classList.add("visto");
    if (demo.classList.contains("demo-balanca")) pesar();
  }
  if (!temObservador) {
    demos.forEach(tocar);
  } else {
    const olho = new IntersectionObserver(function (entradas) {
      entradas.forEach(function (e) {
        if (!e.isIntersecting) return;
        olho.unobserve(e.target);
        tocar(e.target);
      });
    }, { threshold: 0.35 });
    demos.forEach(function (demo) { olho.observe(demo); });
  }

  // 3. A balança "pesa": o número sobe até o peso e estabiliza, como no visor de verdade.
  function pesar() {
    const visor = document.getElementById("peso-demo");
    if (!visor || reduzido) return;
    const alvo = 0.434;
    const inicio = performance.now();
    const duracao = 1100;
    function quadro(agora) {
      const t = Math.min(1, (agora - inicio) / duracao);
      const suave = 1 - Math.pow(1 - t, 3);
      const oscila = t < 1 ? Math.sin(t * 18) * 0.012 * (1 - t) : 0;
      visor.textContent = Math.max(0, alvo * suave + oscila).toFixed(3).replace(".", ",");
      if (t < 1) window.requestAnimationFrame(quadro);
    }
    visor.textContent = "0,000";
    window.requestAnimationFrame(quadro);
  }
})();
