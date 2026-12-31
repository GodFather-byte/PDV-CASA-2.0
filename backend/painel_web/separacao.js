/* Separação do dinheiro: quanto do que vendeu é mercadoria para repor, taxa, despesa e lucro. Usada na aba Hoje, nos
 * Relatórios e na rede. Só desenha; quem usa passa os dados da nuvem e a função que grava. */
(function () {
  "use strict";

  const ORDEM = ["mercadoria", "taxas", "comissoes", "despesas", "conferir", "lucro"];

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
  const porcento = (n) => Number(n || 0).toLocaleString("pt-BR", { maximumFractionDigits: 1 }) + "%";

  function centavos(texto) {
    let t = String(texto || "").trim().replace(/^R\$\s*/, "");
    if (t.includes(",")) t = t.replace(/\./g, "").replace(",", ".");
    if (!/^\d+(\.\d{1,2})?$/.test(t)) throw new Error("Escreva o valor em reais, como 3,50.");
    return Math.round(parseFloat(t) * 100);
  }

  /** Muita coisa vendida sem custo cadastrado: dizer um lucro (ou prejuízo) agora seria chute. */
  const incompleto = (s) => s.conferir_cent > 0 && (s.lucro_cent < 0 || s.cobertura_pct < 70);

  function barra(partes, vendeu) {
    const positivas = partes.filter((p) => p.valor_cent > 0);
    const soma = positivas.reduce((t, p) => t + p.valor_cent, 0) || 1;
    const b = no("div", { classe: "sep-barra", role: "img",
      "aria-label": partes.map((p) => p.nome + " " + porcento(p.pct)).join(", ") });
    for (const chave of ORDEM) {
      const p = positivas.find((x) => x.chave === chave);
      if (!p) continue;
      const fatia = no("span", { classe: "sep-" + chave });
      fatia.style.width = (p.valor_cent * 100 / Math.max(soma, vendeu)) + "%";
      b.append(fatia);
    }
    return b;
  }

  /** O cartão com os totais. `compacto`: sem a lista das partes pequenas (aba Hoje e cada loja da rede). */
  function resumo(s, { titulo = "Separação do dinheiro", compacto = false } = {}) {
    const caixa = no("div", { classe: "separacao" });
    if (titulo) caixa.append(no("h2", { texto: titulo }));
    if (!s || s.vendas_cent <= 0) {
      caixa.append(no("p", { classe: "vazio", texto: "Nenhuma venda neste período." }));
      return caixa;
    }
    const semNada = !s.mercadoria_cent && s.conferir_cent > 0;
    if (semNada) {
      caixa.append(no("p", { classe: "legenda", texto: "Vendeu " + reais(s.vendas_cent)
        + ". Para separar o que é mercadoria do que é lucro, falta informar o custo dos produtos." }));
      if (compacto) return caixa;
    } else {
      const aberto = incompleto(s), prejuizo = !aberto && s.lucro_cent < 0;
      caixa.append(
        no("div", { classe: "sep-destaques" },
          no("div", { classe: "sep-quadro sep-q-mercadoria" }, no("span", { texto: "Separe para repor" }),
            no("strong", { texto: reais(s.mercadoria_cent) }), no("small", { texto: "é a mercadoria que saiu" })),
          no("div", { classe: "sep-quadro " + (prejuizo ? "sep-q-prejuizo" : "sep-q-lucro") },
            no("span", { texto: prejuizo ? "Prejuízo" : "Lucro" }),
            no("strong", { texto: aberto ? "Falta custo" : reais(Math.abs(s.lucro_cent)) }),
            no("small", { texto: aberto ? reais(s.conferir_cent) + " vendidos sem custo" : "de " + reais(s.vendas_cent) + " vendidos" }))),
        barra(s.partes, s.vendas_cent));
    }
    if (!compacto || s.partes.length > 2) {
      const lista = no("ul", { classe: "sep-partes" });
      for (const chave of ORDEM) {
        const p = s.partes.find((x) => x.chave === chave);
        if (!p || (chave === "lucro" && incompleto(s))) continue;
        lista.append(no("li", null, no("i", { classe: "sep-" + chave, "aria-hidden": "true" }), no("span", { texto: p.nome }),
          no("span", { classe: "sep-pct", texto: porcento(p.pct) }), no("strong", { texto: reais(p.valor_cent) })));
      }
      caixa.append(lista);
    }
    return caixa;
  }

  function porDia(dias) {
    if (!dias || dias.length < 2) return null;
    const maior = Math.max(...dias.map((d) => d.vendas_cent), 1);
    const g = no("div", { classe: "sep-dias" });
    for (const d of dias.slice(-31)) {
      const coluna = no("div", { classe: "sep-dia", title: d.dia.split("-").reverse().slice(0, 2).join("/") + ": vendeu "
        + reais(d.vendas_cent) + ", mercadoria " + reais(d.mercadoria_cent) + ", lucro " + reais(d.lucro_cent) });
      const lucro = no("span", { classe: "sep-lucro" }), merc = no("span", { classe: "sep-mercadoria" });
      const resto = no("span", { classe: "sep-resto" });
      resto.style.height = Math.max(d.vendas_cent - Math.max(d.lucro_cent, 0) - d.mercadoria_cent, 0) * 100 / maior + "%";
      lucro.style.height = Math.max(d.lucro_cent, 0) * 100 / maior + "%";
      merc.style.height = Math.max(d.mercadoria_cent, 0) * 100 / maior + "%";
      coluna.append(lucro, resto, merc);
      g.append(no("div", { classe: "sep-col" }, coluna, no("small", { texto: d.dia.slice(8) })));
    }
    const melhor = dias.reduce((a, b) => (b.lucro_cent > a.lucro_cent ? b : a));
    return no("div", null, no("h3", { texto: "Dia a dia" }), g, no("p", { classe: "legenda",
      texto: "Verde é lucro, amarelo é mercadoria, cinza é taxa, despesa e o que falta custo. Melhor dia: " + melhor.dia.split("-").reverse().slice(0, 2).join("/")
        + ", com " + reais(melhor.lucro_cent) + " de lucro." }));
  }

  function semCusto(s, enviar, recado) {
    if (!s.sem_custo || !s.sem_custo.length) return null;
    const bloco = no("div", null, no("h3", { texto: "Falta informar o custo" }), no("p", { classe: "legenda",
      texto: "Estes produtos foram vendidos sem custo cadastrado, então o valor deles ainda não entrou no lucro. Digite "
        + "quanto custa uma unidade para você." }));
    const lista = no("ul", { classe: "sep-custos" });
    const pintar = (quantos) => {
      lista.replaceChildren();
      for (const p of s.sem_custo.slice(0, quantos)) {
        const campo = no("input", { type: "text", inputmode: "decimal", placeholder: "Custo", "aria-label": "Custo de " + p.nome,
          maxlength: "12" });
        const salvar = no("button", { type: "button", classe: "botao-secundario", texto: "Salvar" });
        const servico = no("button", { type: "button", classe: "sep-link", texto: "Não tem custo" });
        const linha = no("li", null,
          no("div", null, no("strong", { texto: p.nome }), no("small", { texto: reais(p.valor_cent) + " vendidos" })),
          no("div", { classe: "sep-acao" }, campo, salvar, servico));
        const mandar = async (corpo) => {
          salvar.disabled = servico.disabled = true;
          try { await enviar("/custo", { nome: p.nome, ...corpo }); linha.classList.add("sep-feito"); recado("Salvo: " + p.nome + "."); }
          catch (e) { recado(e.message, true); salvar.disabled = servico.disabled = false; }
        };
        salvar.onclick = () => {
          let c;
          try { c = centavos(campo.value); } catch (e) { recado(e.message, true); campo.focus(); return; }
          mandar({ custo_cent: c });
        };
        campo.onkeydown = (e) => { if (e.key === "Enter") salvar.onclick(); };
        servico.onclick = () => mandar({ servico: true });
        lista.append(linha);
      }
      if (quantos < s.sem_custo.length) {
        const mais = no("button", { type: "button", classe: "botao-secundario", texto: "Ver os outros " + (s.sem_custo.length - quantos) });
        mais.onclick = () => pintar(s.sem_custo.length);
        lista.append(no("li", null, mais));
      }
    };
    pintar(6);
    bloco.append(lista);
    return bloco;
  }

  function ajustes(s, enviar, recado, temRede) {
    const cfg = s.config || {};
    const d = no("details", { classe: "sep-ajustes" }, no("summary", { texto: "Taxas da maquininha e despesas da loja" }));
    const formas = (s.formas || []).filter((f) => !/dinheiro/i.test(f.tipo));
    const camposTaxa = new Map();
    d.append(no("h3", { texto: "Taxa de cada forma de pagamento" }), no("p", { classe: "legenda",
      texto: "A porcentagem que a maquininha ou o banco desconta. Está no contrato ou no aplicativo da maquininha." }));
    if (!formas.length) d.append(no("p", { classe: "vazio", texto: "As formas aparecem aqui depois da primeira venda do período." }));
    for (const f of formas) {
      const campo = no("input", { type: "text", inputmode: "decimal", maxlength: "5", placeholder: "0,00",
        value: f.taxa_bp ? (f.taxa_bp / 100).toFixed(2).replace(".", ",") : "" });
      camposTaxa.set(f.tipo, campo);
      d.append(no("label", { classe: "sep-linha" }, no("span", { texto: f.tipo }), campo, no("span", { texto: "%" })));
    }
    const lista = no("div", { classe: "sep-lista-despesas" });
    const linhaDespesa = (nome, valor) => {
      const l = no("div", { classe: "sep-linha" },
        no("input", { type: "text", maxlength: "40", placeholder: "Ex.: Aluguel", "aria-label": "Nome da despesa", value: nome || "" }),
        no("input", { type: "text", inputmode: "decimal", maxlength: "14", placeholder: "Por mês", "aria-label": "Valor por mês",
          value: valor ? (valor / 100).toFixed(2).replace(".", ",") : "" }));
      const tirar = no("button", { type: "button", classe: "sep-link", texto: "Tirar" });
      tirar.onclick = () => l.remove();
      l.append(tirar);
      lista.append(l);
      return l;
    };
    (cfg.despesas || []).forEach((x) => linhaDespesa(x.nome, x.valor_cent));
    if (!(cfg.despesas || []).length) linhaDespesa("", 0);
    const mais = no("button", { type: "button", classe: "botao-secundario", texto: "Mais uma despesa" });
    mais.onclick = () => linhaDespesa("", 0).querySelector("input").focus();
    const email = no("input", { type: "checkbox" }); email.checked = !!cfg.email;
    const todas = no("input", { type: "checkbox" });
    const salvar = no("button", { type: "button", classe: "botao-principal", texto: "Salvar" });
    salvar.onclick = async () => {
      const corpo = { taxas: { ...(cfg.taxas || {}) }, despesas: [], email: email.checked, todas: todas.checked };
      try {
        for (const [tipo, campo] of camposTaxa) corpo.taxas[tipo.toLowerCase().normalize("NFKD").replace(/[\u0300-\u036f]/g, "")
          .replace(/\s+/g, " ").trim()] = campo.value.trim() ? centavos(campo.value) : 0;
        for (const l of lista.children) {
          const [nome, valor] = l.querySelectorAll("input");
          if (!nome.value.trim() && !valor.value.trim()) continue;
          if (!nome.value.trim()) throw new Error("Dê um nome para a despesa de " + valor.value + ".");
          corpo.despesas.push({ nome: nome.value.trim(), valor_cent: centavos(valor.value) });
        }
      } catch (e) { recado(e.message, true); return; }
      salvar.disabled = true;
      try { await enviar("/config", corpo); recado("Salvo."); }
      catch (e) { recado(e.message, true); }
      salvar.disabled = false;
    };
    d.append(no("h3", { texto: "Despesas da loja por mês" }), no("p", { classe: "legenda",
      texto: "Aluguel, salários, luz, internet. O sistema divide pelos dias do mês e desconta do lucro." }), lista, mais,
      no("label", { classe: "linha-check" }, email, no("span", { texto: "Mandar a separação no e-mail do fechamento de caixa" })));
    if (temRede) d.append(no("label", { classe: "linha-check" }, todas, no("span", { texto: "Usar o mesmo em todas as lojas da rede" })));
    d.append(salvar);
    return d;
  }

  /** Tela inteira (aba Relatórios). `enviar(caminho, corpo)` grava em /separacao; `recarregar()` busca de novo. */
  function montar(alvo, s, { enviar, recarregar, temRede = false } = {}) {
    const aberto = alvo.querySelector("details.sep-ajustes[open]") !== null;
    const status = no("p", { classe: "legenda sep-status", role: "status" });
    let espera = null;
    const recado = (texto, erro) => { status.textContent = texto; status.classList.toggle("erro", !!erro); };
    const gravar = async (caminho, corpo) => {
      await enviar(caminho, corpo);
      clearTimeout(espera);
      espera = setTimeout(recarregar, 900);              // vários custos seguidos: recarrega uma vez só
    };
    alvo.replaceChildren(resumo(s));
    if (!s || s.vendas_cent <= 0) return;
    if (s.estimado_cent) alvo.append(no("p", { classe: "legenda", texto: reais(s.estimado_cent) + " da mercadoria usa o custo de "
      + "hoje: na hora da venda o produto ainda estava sem custo." }));
    const custos = semCusto(s, gravar, recado);
    const partes = [custos, porDia(s.por_dia), ajustes(s, gravar, recado, temRede), status].filter(Boolean);
    alvo.append(...partes);
    if (aberto) alvo.querySelector("details.sep-ajustes").open = true;
  }

  window.SeparacaoWill = { resumo, montar, incompleto };
})();
