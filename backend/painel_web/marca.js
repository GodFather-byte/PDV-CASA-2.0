/* Marca exclusiva do cliente (backend/marcas.py): nome, logo, ícone e cores no lugar da cara padrão do painel.
 * Carrega antes do resto da página para não piscar: pinta com o que ficou guardado no aparelho e depois confere na nuvem.
 * As cores entram pelo CSSOM (a política da página não aceita <style> solto). */
(function () {
  "use strict";

  const GUARDADO = "willpdv_marca";
  const raiz = document.documentElement;
  const escuro = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  const padrao = {};                 // o que a página tinha antes da marca, para voltar
  let atual = null;
  let postas = [];

  function ler() {
    try { return JSON.parse(localStorage.getItem(GUARDADO) || "null"); } catch (_) { return null; }
  }
  function gravar(marca) {
    try {
      if (marca) localStorage.setItem(GUARDADO, JSON.stringify(marca)); else localStorage.removeItem(GUARDADO);
    } catch (_) { /* navegador privado: só não fica guardada */ }
  }

  function cores() {
    postas.forEach((nome) => raiz.style.removeProperty(nome));
    postas = [];
    if (!atual) return;
    const lista = (atual.cores || {})[escuro && escuro.matches ? "escuro" : "claro"] || {};
    for (const [nome, valor] of Object.entries(lista)) {
      if (!/^[a-z0-9-]{1,30}$/.test(nome) || !/^#[0-9a-f]{6}$/i.test(valor)) continue;
      raiz.style.setProperty("--" + nome, valor);
      postas.push("--" + nome);
    }
  }

  function trocar(seletor, atributo, valor) {
    const e = document.querySelector(seletor);
    if (!e) return;
    if (!(seletor in padrao)) padrao[seletor] = e.getAttribute(atributo);
    const alvo = valor || padrao[seletor];
    if (alvo) e.setAttribute(atributo, alvo);
  }

  /** O que fica no corpo da página: só existe depois que ela carregou. */
  function vestir() {
    const m = atual;
    raiz.classList.toggle("com-marca", !!m);
    if (m) raiz.style.setProperty("--capa-logo", 'url("' + m.logo + '")'); else raiz.style.removeProperty("--capa-logo");
    trocar('meta[name="theme-color"]', "content", m && (m.cores.escuro || {}).topo);
    trocar('meta[name="apple-mobile-web-app-title"]', "content", m && m.nome);
    trocar('link[rel="manifest"]', "href", m && m.manifesto);
    trocar('link[rel="icon"]', "href", m && m.icone);
    trocar('link[rel="apple-touch-icon"]', "href", m && m.icone);
    document.querySelectorAll("[data-marca-icone]").forEach((img) => {
      if (!img.dataset.padrao) img.dataset.padrao = img.getAttribute("src");
      img.src = m ? m.icone : img.dataset.padrao;
    });
    document.querySelectorAll("[data-marca-nome]").forEach((e) => {
      if (!e.dataset.padrao) e.dataset.padrao = e.textContent;
      e.textContent = m ? m.nome : e.dataset.padrao;
    });
    if (m) document.title = m.nome; else if (padrao.titulo) document.title = padrao.titulo;
  }

  function pintar(marca) {
    atual = marca && marca.nome && marca.cores ? marca : null;
    cores();
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", vestir, { once: true });
    else vestir();
  }

  /** `chave`: a marca da loja ou da rede aberta ("" = cara padrão; undefined = a sessão não disse, fica como está). */
  async function usar(chave) {
    if (chave === undefined || chave === null) return;
    if (!chave) {
      if (atual) { gravar(null); pintar(null); }
      return;
    }
    if (!/^[a-z0-9-]{1,40}$/.test(chave)) return;
    if (atual && atual.chave === chave && atual.conferida) return;
    try {
      const r = await fetch("/v1/marca/" + encodeURIComponent(chave));
      if (!r.ok) return;
      const marca = await r.json();
      marca.conferida = true;
      if (!atual || atual.digital !== marca.digital || atual.chave !== marca.chave) pintar(marca);
      atual = marca;
      gravar(Object.assign({}, marca, { conferida: false }));
    } catch (_) { /* sem rede: vale a que está guardada */ }
  }

  padrao.titulo = document.title;
  if (escuro && escuro.addEventListener) escuro.addEventListener("change", cores);
  const pedida = new URLSearchParams(location.search).get("marca");
  const guardada = ler();
  if (guardada && (!pedida || pedida === guardada.chave)) pintar(guardada);
  if (pedida || guardada) usar(pedida || guardada.chave);

  window.MarcaWill = { usar: usar, atual: () => atual };
})();
