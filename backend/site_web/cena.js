// A cena 3D entra em qualquer aparelho com WebGL, inclusive celular, por cima de uma foto dela mesma:
// a página já abre com o terminal na tela e a cena viva assume quando termina de carregar.
// Sem WebGL (ou se a cena falhar) a foto fica. Movimento reduzido mostra o terminal parado.
(function () {
  "use strict";

  const palco = document.querySelector(".palco");
  const canvas = document.getElementById("hero-canvas");
  if (!palco || !canvas) return;

  // A mesma versão do endereço deste arquivo vai no da cena, para os dois trocarem juntos no cache.
  const eu = document.currentScript;
  const versao = eu && eu.src.indexOf("?") > 0 ? eu.src.slice(eu.src.indexOf("?")) : "";
  const reduzido = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function temWebGL() {
    try {
      const teste = document.createElement("canvas");
      const gl = teste.getContext("webgl2") || teste.getContext("webgl");
      if (!gl) return false;
      const perder = gl.getExtension("WEBGL_lose_context");
      if (perder) perder.loseContext();
      return true;
    } catch (erro) {
      return false;
    }
  }

  // Só a falta de WebGL tira a cena. Nada de escolher por memória, núcleos ou economia de dados:
  // o dono já ficou sem ver o 3D no próprio aparelho por causa de filtro assim.
  if (!temWebGL()) {
    palco.classList.add("sem-cena");
    return;
  }

  function carregar() {
    import("/site/cena-webgl.js" + versao)
      .then((mod) => mod.iniciar(canvas, palco, { reduzido: reduzido }))
      .catch(() => {
        palco.classList.remove("cena-pronta");
        palco.classList.add("sem-cena");
      });
  }

  // Primeiro a página (texto, letra e foto); a cena viva entra depois, sem disputar a rede com eles.
  if (document.readyState === "complete") carregar();
  else window.addEventListener("load", carregar, { once: true });
})();
