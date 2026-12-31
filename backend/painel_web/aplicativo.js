/* Aplicativo Android do painel (apps/android): oferece o download para quem abriu no navegador do celular e some para quem já
 * está dentro dele, instalou pela tela inicial ou tocou em "Agora não". */
(function () {
  "use strict";

  const DENTRO = "willpdv_no_app";
  const DISPENSOU = "willpdv_app_dispensado";

  function ler(armazem, chave) { try { return window[armazem].getItem(chave); } catch (_) { return null; } }
  function gravar(armazem, chave, valor) { try { window[armazem].setItem(chave, valor); } catch (_) { /* navegador privado */ } }

  const pedido = new URLSearchParams(location.search).get("app");
  if (pedido === "android" || /^android-app:\/\/br\.com\.willpdv\./.test(document.referrer)) gravar("sessionStorage", DENTRO, "1");

  const dentro = () => ler("sessionStorage", DENTRO) === "1"
    || !!(window.matchMedia && window.matchMedia("(display-mode: standalone)").matches);
  const android = () => /Android/i.test(navigator.userAgent);

  function endereco() {
    const marca = window.MarcaWill && window.MarcaWill.atual();
    return "/baixar/android/" + ((marca && marca.aplicativo) || "painel");
  }

  function montar() {
    document.querySelectorAll("[data-baixar-android]").forEach((link) => { link.href = endereco(); });
    const oferta = document.getElementById("oferta-app");
    if (!oferta) return;
    oferta.hidden = !android() || dentro() || ler("localStorage", DISPENSOU) === "1";
    const depois = document.getElementById("oferta-app-depois");
    if (depois) depois.onclick = () => { gravar("localStorage", DISPENSOU, "1"); oferta.hidden = true; };
  }

  window.AplicativoWill = { montar: montar, dentro: dentro };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", montar); else montar();
})();
