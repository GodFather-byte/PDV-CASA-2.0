// A cena 3D entra em qualquer aparelho com WebGL, inclusive celular.
// A foto do balcão só fica se o navegador não tiver WebGL ou a cena falhar.
// Movimento reduzido ainda mostra o terminal, parado, sem o giro contínuo.
(function () {
  "use strict";

  const palco = document.querySelector(".palco");
  const canvas = document.getElementById("hero-canvas");
  if (!palco || !canvas) return;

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

  if (!temWebGL()) {
    palco.classList.add("sem-cena");
    return;
  }

  import("/site/cena-webgl.js")
    .then((mod) => mod.iniciar(canvas, palco, { reduzido: reduzido }))
    .then(() => inclinarCartoes())
    .catch(() => {
      palco.classList.remove("cena-pronta");
      palco.classList.add("sem-cena");
    });

  function inclinarCartoes() {
    if (reduzido || !window.matchMedia("(pointer: fine)").matches) return;
    document.querySelectorAll("#edicoes .cartao, #planos .cartao").forEach((cartao) => {
      cartao.addEventListener("pointermove", (ev) => {
        if (ev.pointerType === "touch") return;
        const r = cartao.getBoundingClientRect();
        const x = (ev.clientX - r.left) / r.width - 0.5;
        const y = (ev.clientY - r.top) / r.height - 0.5;
        cartao.style.transform = "perspective(900px) rotateY(" + (x * 12).toFixed(2) + "deg) rotateX(" + (-y * 9).toFixed(2) + "deg)";
      });
      cartao.addEventListener("pointerleave", () => {
        cartao.style.transform = "";
      });
    });
  }
})();
