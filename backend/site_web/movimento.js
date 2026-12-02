// Scroll suave (Lenis) e revelação (GSAP + ScrollTrigger) só em tela larga, com mouse
// e sem pedido de movimento reduzido. No celular a página usa o scroll nativo.
(function () {
  "use strict";

  const reduzido = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const estreito = window.matchMedia("(max-width: 959px)").matches;
  const rede = navigator.connection;
  const economia = rede && (rede.saveData || rede.effectiveType === "2g" || rede.effectiveType === "slow-2g");
  if (reduzido || estreito || economia) return;

  function script(src) {
    return new Promise((resolve, reject) => {
      const el = document.createElement("script");
      el.src = src;
      el.async = false;
      el.onload = () => resolve();
      el.onerror = () => reject(new Error(src));
      document.head.appendChild(el);
    });
  }

  function partir() {
    script("/site/vendor/gsap.min.js")
      .then(() => script("/site/vendor/ScrollTrigger.min.js"))
      .then(() => script("/site/vendor/lenis.min.js"))
      .then(iniciar)
      .catch(() => {});
  }

  if ("requestIdleCallback" in window) window.requestIdleCallback(partir, { timeout: 1600 });
  else window.addEventListener("load", () => window.setTimeout(partir, 200), { once: true });

  function iniciar() {
    const gsap = window.gsap;
    const ScrollTrigger = window.ScrollTrigger;
    if (!gsap || !ScrollTrigger) return;
    gsap.registerPlugin(ScrollTrigger);
    document.documentElement.classList.add("com-gsap");

    const Lenis = window.Lenis;
    const fino = window.matchMedia("(hover: hover) and (pointer: fine)").matches;
    if (fino && typeof Lenis === "function") {
      const lenis = new Lenis({
        lerp: 0.085,
        smoothWheel: true,
        wheelMultiplier: 0.9,
        syncTouch: false,
        anchors: true,
      });
      lenis.on("scroll", ScrollTrigger.update);
      gsap.ticker.add((tempo) => { lenis.raf(tempo * 1000); });
      gsap.ticker.lagSmoothing(0);
      const dialog = document.getElementById("checkout");
      if (dialog) {
        dialog.addEventListener("toggle", () => {
          if (dialog.open) lenis.stop();
          else lenis.start();
        });
      }
    }

    gsap.to(".hero-texto", {
      y: -36,
      ease: "none",
      scrollTrigger: {
        trigger: ".hero",
        start: "top top",
        end: "bottom top",
        scrub: true,
      },
    });

    [
      "#edicoes .cartao",
      "#planos .cartao",
      "#celular .cartao",
      ".sinais li",
      ".grade li",
      "#faq details",
    ].forEach((seletor) => {
      const itens = gsap.utils.toArray(seletor).filter((el) => el.getBoundingClientRect().top > window.innerHeight * 0.9);
      if (!itens.length) return;
      gsap.set(itens, { y: 22 });
      ScrollTrigger.batch(itens, {
        start: "top 90%",
        once: true,
        onEnter: (lote) => gsap.to(lote, { y: 0, duration: 0.75, stagger: 0.05, ease: "power2.out", overwrite: true }),
      });
    });
  }
})();
