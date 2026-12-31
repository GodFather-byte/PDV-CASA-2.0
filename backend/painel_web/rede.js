/* Rede de lojas: cadastro igual em todos os caixas e estoque somado dos caixas da mesma loja.
 * Cada caixa vende sozinho; o que está aqui só pede à nuvem que mande as alterações para eles. */
(function () {
  "use strict";

  function no(tag, atributos, ...filhos) {
    const e = document.createElement(tag);
    for (const [c, v] of Object.entries(atributos || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (c === "texto") e.textContent = v;
      else if (c === "classe") e.className = v;
      else e.setAttribute(c, v === true ? "" : v);
    }
    for (const f of filhos) if (f) e.append(f);
    return e;
  }
  const reais = (cent) => (Number(cent || 0) / 100).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
  const numero = (n) => Number(n || 0).toLocaleString("pt-BR", { maximumFractionDigits: 3 });
  const quantos = (n, um, varios) => n + " " + (n === 1 ? um : varios);

  function seletor(caixas, rotulo) {
    const s = no("select", { "aria-label": rotulo });
    for (const c of caixas) s.append(no("option", { value: c.chave, texto: c.nome || c.chave }));
    return s;
  }

  function lista(titulo, itens, total, texto) {
    if (!total) return null;
    const d = no("details", { classe: "rede-dif" }, no("summary", { texto: titulo }));
    const ul = no("ul", { classe: "lista" });
    for (const i of itens) ul.append(no("li", null, no("span", { classe: "nome", texto: i.nome }), no("span", { classe: "valor", texto: texto(i) })));
    if (itens.length < total) ul.append(no("li", { classe: "vazio", texto: "E mais " + (total - itens.length) + "." }));
    d.append(ul);
    return d;
  }

  function montarIguais(alvo, caixas, chamar) {
    alvo.replaceChildren(no("h2", { texto: "Produtos iguais em todos os caixas" }), no("p", { classe: "legenda",
      texto: "Cada caixa vende sozinho e tem o próprio cadastro. Compare dois caixas e copie o que estiver diferente. O "
        + "estoque, os combos e a composição de cada um não mudam." }));
    const de = seletor(caixas, "Caixa com o cadastro certo"), para = seletor(caixas, "Caixa que vai receber");
    if (caixas.length > 1) para.selectedIndex = 1;
    const saida = no("div", { "aria-live": "polite" });
    const comparar = no("button", { type: "button", classe: "botao-secundario", texto: "Comparar" });
    alvo.append(no("div", { classe: "rede-par" }, no("label", null, no("span", { texto: "O certo está em" }), de),
      no("label", null, no("span", { texto: "Copiar para" }), para)), comparar, saida);
    const aviso = (texto) => saida.replaceChildren(no("p", { classe: "legenda", texto }));
    de.onchange = para.onchange = () => saida.replaceChildren();
    comparar.onclick = async () => {
      if (de.value === para.value) { aviso("Escolha dois caixas diferentes."); return; }
      comparar.disabled = true;
      aviso("Comparando…");
      try {
        const d = await chamar("/rede/diferencas?base=" + encodeURIComponent(de.value) + "&outra=" + encodeURIComponent(para.value));
        const nomePara = para.selectedOptions[0].textContent;
        if (!d.sincronizado) { aviso("Um dos caixas ainda não mandou o cadastro. Abra o programa nele, com internet, e tente de novo."); return; }
        const mudar = d.total_faltam + d.total_mudam;
        saida.replaceChildren(...[
          no("p", null, no("strong", { texto: mudar ? quantos(mudar, "produto diferente", "produtos diferentes")
            : "Tudo igual: nada para copiar." })),
          lista(quantos(d.total_mudam, "com preço ou custo diferente", "com preço ou custo diferente"), d.mudam, d.total_mudam,
            (i) => i.campos.map((c) => c.campo + " " + reais(c.la_cent) + " → " + reais(c.aqui_cent)).join(" · ")),
          lista(quantos(d.total_faltam, "não existe lá", "não existem lá"), d.faltam, d.total_faltam, (i) => reais(i.preco_cent)),
          lista(quantos(d.total_so_la, "só existe lá (não muda)", "só existem lá (não mudam)"), d.so_la, d.total_so_la, (i) => reais(i.preco_cent)),
        ].filter(Boolean));
        if (!mudar) return;
        const copiar = no("button", { type: "button", classe: "botao-principal", texto: "Copiar para " + nomePara });
        const resposta = no("p", { classe: "legenda" });
        copiar.onclick = async () => {
          copiar.disabled = true;
          try {
            const r = await chamar("/rede/igualar", { base: de.value, outra: para.value });
            resposta.textContent = quantos(r.enviados, "produto enviado", "produtos enviados") + " para " + nomePara
              + ". O caixa aplica em instantes se estiver ligado; senão, quando ligar.";
          } catch (e) { resposta.textContent = e.message; copiar.disabled = false; }
        };
        saida.append(copiar, resposta);
      } catch (e) { aviso(e.message); }
      finally { comparar.disabled = false; }
    };
  }

  function montarEstoque(alvo, caixas, chamar) {
    const lojas = [...new Set(caixas.map((c) => c.loja).filter(Boolean))];
    alvo.replaceChildren(no("h2", { texto: "Estoque somado dos caixas" }), no("p", { classe: "legenda",
      texto: "Caixas da mesma loja dividem a mesma prateleira. Aqui o saldo é a soma deles, com o que está acabando primeiro." }));
    const onde = no("select", { "aria-label": "Loja" }, no("option", { value: "", texto: lojas.length ? "Todas as lojas" : "Todos os caixas" }),
      ...lojas.map((l) => no("option", { value: l, texto: l })));
    const busca = no("input", { type: "search", placeholder: "Buscar produto", "aria-label": "Buscar produto" });
    const acabando = no("input", { type: "checkbox" });
    acabando.checked = true;
    const saida = no("ul", { classe: "lista" });
    const nota = no("p", { classe: "legenda", role: "status" });
    alvo.append(no("div", { classe: "rede-par" }, onde, busca), no("label", { classe: "linha-check" }, acabando,
      no("span", { texto: "Só o que está acabando" })), nota, saida);
    let espera = null, vez = 0;
    const carregar = async () => {
      const minha = ++vez;
      try {
        const r = await chamar("/rede/estoque?loja=" + encodeURIComponent(onde.value) + "&busca=" + encodeURIComponent(busca.value)
          + "&acabando=" + (acabando.checked && !busca.value.trim() ? 1 : 0));
        if (minha !== vez) return;
        nota.textContent = quantos(r.acabando, "produto acabando", "produtos acabando") + " de " + r.total + " com estoque controlado.";
        saida.replaceChildren(...r.produtos.slice(0, 60).map((p) => {
          const nomes = Object.entries(p.caixas);
          return no("li", null, no("span", { classe: "nome" }, no("span", { texto: p.nome }), nomes.length > 1 ? no("small", { classe: "sec",
            texto: nomes.map(([n, q]) => n + ": " + numero(q)).join(" · ") }) : null),
            no("span", { classe: "valor" + (p.acabando ? " rede-alerta" : ""), texto: numero(p.saldo) }));
        }));
        if (!r.produtos.length) saida.append(no("li", { classe: "vazio", texto: r.total ? "Nada acabando." : "Nenhum produto com estoque controlado." }));
      } catch (e) { if (minha === vez) nota.textContent = e.message; }
    };
    onde.onchange = acabando.onchange = carregar;
    busca.oninput = () => { clearTimeout(espera); espera = setTimeout(carregar, 350); };
    carregar();
  }

  /** `chamar(caminho, corpo)`: sem corpo é leitura. Só aparece na rede com dois caixas ou mais. */
  async function montar({ iguais, estoque, chamar }) {
    let caixas = [];
    try { caixas = (await chamar("/rede/caixas")).caixas || []; } catch (_) { caixas = []; }
    iguais.hidden = estoque.hidden = caixas.length < 2;
    if (caixas.length < 2) return;
    montarIguais(iguais, caixas, chamar);
    montarEstoque(estoque, caixas, chamar);
  }

  window.RedeWill = { montar };
})();
