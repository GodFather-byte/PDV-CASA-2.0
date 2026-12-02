// Decide se a cena 3D entra. Sem WebGL, em aparelho fraco ou com movimento reduzido,
// a foto do balcão fica no lugar. O Three.js só é baixado quando a cena vai mesmo rodar.
(function () {
  "use strict";

  const palco = document.querySelector(".palco");
  const canvas = document.getElementById("hero-canvas");
  if (!palco || !canvas) return;

  function fraco() {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return true;
    const rede = navigator.connection;
    if (rede && (rede.saveData || rede.effectiveType === "slow-2g" || rede.effectiveType === "2g")) return true;
    if (navigator.deviceMemory && navigator.deviceMemory <= 2) return true;
    if (navigator.hardwareConcurrency && navigator.hardwareConcurrency <= 2) return true;
    try {
      const teste = document.createElement("canvas");
      return !(teste.getContext("webgl2") || teste.getContext("webgl"));
    } catch (erro) {
      return true;
    }
  }

  if (fraco()) {
    palco.classList.add("sem-cena");
    return;
  }

  function subir() {
    import("/site/cena-webgl.js")
      .then((mod) => mod.iniciar(canvas, palco))
      .catch(() => palco.classList.add("sem-cena"));
  }

  if ("requestIdleCallback" in window) window.requestIdleCallback(subir, { timeout: 1200 });
  else window.addEventListener("load", () => window.setTimeout(subir, 280), { once: true });
})();
