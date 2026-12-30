// Movimento do site, sem biblioteca: a escolha do negócio troca a cor e o conteúdo do topo, a chave de internet
// mostra a venda sem rede, a barra de baixo aparece só depois do primeiro botão sair da tela (e some em cima do
// formulário de teste) e as demonstrações tocam uma vez quando chegam na tela.
(function () {
  "use strict";

  const raiz = document.documentElement;
  const corpo = document.body;
  raiz.classList.add("js");
  const reduzido = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const temObservador = "IntersectionObserver" in window;

  // 0. Qual é o seu negócio: o data-edicao do body comanda cor, preço, texto e venda de exemplo (estilo.css).
  // O formulário de teste acompanha, até a pessoa escolher o programa nele.
  const PROGRAMA = { adega: "willadega", restaurante: "willrestaurante", variedades: "willvariedades",
    hotel: "willhotel", boate: "willpdv" };
  const escolhas = Array.prototype.slice.call(document.querySelectorAll("[data-escolher]"));
  const programa = document.querySelector('#form-teste select[name="edicao"]');
  let programaDaPessoa = false;
  if (programa) programa.addEventListener("change", function () { programaDaPessoa = true; });
  escolhas.forEach(function (botao) {
    botao.addEventListener("click", function () {
      const edicao = botao.dataset.escolher;
      corpo.dataset.edicao = edicao;
      corpo.classList.add("trocou");
      escolhas.forEach(function (b) { b.setAttribute("aria-pressed", b === botao ? "true" : "false"); });
      if (programa && !programaDaPessoa) programa.value = PROGRAMA[edicao];
    });
  });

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

  // A internet da loja: o caixa vende sempre; a nuvem só acompanha com a rede ligada. Conta só enquanto está na tela.
  (function () {
    const queda = document.getElementById("queda");
    const chave = document.getElementById("queda-chave");
    if (!queda || !chave) return;
    const no = function (id) { return document.getElementById(id); };
    const legenda = no("queda-legenda");
    let vendas = 14;
    let nuvem = 11;
    let rede = false;
    let relogio = 0;
    function escrever() {
      no("queda-vendas").textContent = String(vendas);
      no("queda-nuvem").textContent = String(nuvem);
      const forte = document.createElement("strong");
      const fila = vendas - nuvem;
      forte.textContent = rede ? "As vendas subiram sozinhas."
        : fila === 0 ? "O caixa segue vendendo." : fila === 1 ? "1 venda esperando a rede." : fila + " vendas esperando a rede.";
      legenda.replaceChildren(forte, rede ? " Já aparecem no painel do dono." : " A fila nem percebe.");
    }
    function vender() {
      if (vendas >= 60) { vendas = 14; nuvem = rede ? 14 : 11; }
      vendas += 1;
      if (rede) nuvem = vendas;
      escrever();
    }
    chave.addEventListener("click", function () {
      rede = !rede;
      queda.dataset.rede = rede ? "voltou" : "caiu";
      chave.setAttribute("aria-checked", rede ? "true" : "false");
      no("queda-estado").textContent = rede ? "voltou" : "caiu";
      if (rede) nuvem = vendas;
      escrever();
    });
    if (!temObservador) return;
    new IntersectionObserver(function (entradas) {
      window.clearInterval(relogio);
      if (entradas[entradas.length - 1].isIntersecting) relogio = window.setInterval(vender, 1900);
    }, { threshold: 0.3 }).observe(queda);
  })();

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
