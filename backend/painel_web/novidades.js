/* O que mudou em cada versão (textos de src/core/novidades.py). Um cartão no alto da primeira aba, uma vez por versão, e a lista
 * completa no fim dela, com a versão que cada caixa está usando. */
(function () {
  "use strict";

  const VISTA = "willpdv_novidades_vista";
  let guardado = null;                       // {chave, dados}: a mesma pergunta não volta à nuvem com a página aberta

  function no(tag, atributos, ...filhos) {
    const e = document.createElement(tag);
    for (const [c, v] of Object.entries(atributos || {})) {
      if (c === "texto") e.textContent = v;
      else if (c === "classe") e.className = v;
      else e.setAttribute(c, v);
    }
    for (const f of filhos) if (f) e.append(f);
    return e;
  }
  const ler = () => { try { return window.localStorage.getItem(VISTA) || ""; } catch (_) { return ""; } };
  const gravar = (v) => { try { window.localStorage.setItem(VISTA, v); } catch (_) { /* navegador privado */ } };
  const partes = (v) => String(v || "").split(".").map((n) => parseInt(n, 10) || 0);
  function maisNova(a, b) {
    const x = partes(a), y = partes(b);
    for (let i = 0; i < 4; i += 1) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
    return false;
  }
  const dia = (iso) => String(iso || "").split("-").reverse().join("/");

  function itens(lista) {
    const ul = no("ul", { classe: "novidades-itens" });
    for (const i of lista) ul.append(no("li", null, no("strong", { texto: i.titulo }), no("span", { texto: i.texto })));
    return ul;
  }

  /** O que cada caixa roda agora e o que está para entrar. */
  function situacao(caixas) {
    const ul = no("ul", { classe: "lista novidades-caixas" });
    for (const c of caixas) {
      if (!c.versao) continue;
      const espera = c.proxima && maisNova(c.proxima, c.versao)
        ? "A " + c.proxima + " já está no computador e entra quando o caixa ficar parado, sem venda aberta." : "";
      ul.append(no("li", null, no("div", null, no("strong", { texto: c.rotulo || "Caixa" }), espera ? no("span", { classe: "sec", texto: espera }) : null),
        no("span", { classe: "valor", texto: "versão " + c.versao })));
    }
    return ul.children.length ? ul : null;
  }

  function desenhar(cartao, lista, dados, caixas) {
    const ultima = dados.painel[0];
    cartao.hidden = !ultima || !maisNova(ultima.versao, ler());
    if (!cartao.hidden) {
      // Curto de propósito: quem abre o painel quer ver o dinheiro primeiro. O texto inteiro fica no fim da página.
      const jaVi = () => { gravar(ultima.versao); cartao.hidden = true; };
      const ver = no("button", { type: "button", classe: "botao-secundario", texto: "Ver o que mudou" });
      ver.onclick = () => {
        jaVi();
        const bloco = lista.closest("details");
        if (bloco) { bloco.open = true; bloco.scrollIntoView({ behavior: "smooth", block: "start" }); }
      };
      const depois = no("button", { type: "button", classe: "botao-link", texto: "Dispensar" });
      depois.onclick = jaVi;
      cartao.replaceChildren(no("h2", { texto: "Novidades no painel" }),
        no("p", { texto: ultima.itens.map((i) => i.titulo).join(", ") + "." }), no("div", { classe: "novidades-acoes" }, ver, depois));
    }
    const versoes = new Map();
    for (const [onde, titulo] of [["painel", "No painel"], ["caixa", "No caixa"]]) {
      for (const v of dados[onde]) {
        if (!versoes.has(v.versao)) versoes.set(v.versao, { data: v.data, partes: [] });
        versoes.get(v.versao).partes.push([titulo, v.itens]);
      }
    }
    const blocos = [...versoes].sort((a, b) => (maisNova(a[0], b[0]) ? -1 : 1)).map(([versao, v]) => no("section", { classe: "novidades-versao" },
      no("h3", { texto: "Versão " + versao + ", de " + dia(v.data) }),
      ...v.partes.flatMap(([titulo, lista_]) => [no("p", { classe: "legenda", texto: titulo }), itens(lista_)])));
    lista.replaceChildren(...[situacao(caixas), ...blocos].filter(Boolean));
  }

  async function montar({ cartao, lista, caixas, edicao, chamar }) {
    const naLoja = (caixas || []).filter((c) => c.versao);
    const ate = naLoja.flatMap((c) => [c.versao, c.proxima || ""]).filter(Boolean)
      .reduce((maior, v) => (!maior || maisNova(v, maior) ? v : maior), "");
    const chave = (edicao || "") + "|" + ate;
    if (!guardado || guardado.chave !== chave) {
      const dados = await chamar("/novidades?edicao=" + encodeURIComponent(edicao || "willpdv") + "&ate=" + encodeURIComponent(ate));
      guardado = { chave: chave, dados: dados };
    }
    desenhar(cartao, lista, guardado.dados, naLoja);
  }

  window.NovidadesWill = { montar: montar };
})();
