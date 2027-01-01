/* WillPDV Retaguarda: JavaScript puro, sem dependências.
 * Serve ao dono (sessão do painel, /v1/painel/retaguarda) e ao fornecedor (/retaguarda/?loja=CHAVE, sessão da
 * central, /v1/fornecedor/lojas/CHAVE/retaguarda). A página só lê o espelho que o caixa subiu e pede alterações:
 * cada uma vira um comando que o caixa aplica na próxima sincronização. Dinheiro trafega em centavos inteiros. */
(function () {
  "use strict";

  const CHAVE_TOKEN = "willpdv.painel.token";
  const $ = (id) => document.getElementById(id);
  const lojaDaCentral = new URLSearchParams(location.search).get("loja");
  const estado = {
    modo: lojaDaCentral ? "fornecedor" : "dono",
    base: lojaDaCentral ? "/v1/fornecedor/lojas/" + encodeURIComponent(lojaDaCentral) + "/retaguarda" : "/v1/painel/retaguarda",
    token: null, csrf: "", esquema: null, visao: null, secao: null, busca: "", pagina: 1, inativos: true, pedido: 0,
    filtro: "", ordem: "", desc: false,
  };
  const GRUPOS = [["produtos", "Produtos e estoque"], ["pessoas", "Pessoas"], ["financeiro", "Financeiro"], ["outros", "Outros cadastros"]];
  const TIPOS_ESTOQUE = { entrada: "Entrada", saida: "Saída", contagem: "Contagem (o que há na prateleira)", quebra: "Quebra", descarte: "Descarte" };
  const FILTROS_PRODUTO = [["", "Todos os produtos"], ["estoque_baixo", "Estoque no mínimo ou abaixo"],
    ["sem_estoque", "Sem estoque (zero ou negativo)"], ["sem_preco", "Sem preço de venda"],
    ["sem_custo", "Sem custo"], ["abaixo_custo", "Vendendo abaixo do custo"],
    ["margem_baixa", "Margem abaixo de 15%"], ["sem_ncm", "Sem NCM (nota fiscal)"],
    ["sem_codigo_barras", "Sem código de barras"], ["sem_foto", "Sem foto"]];
  const SITUACOES = { pendente: ["Aguardando o caixa", "espera"], aplicado: ["Aplicada", "ok"], recusado: ["Recusada pelo caixa", "erro"] };

  // ---------------------------------------------------------------- utilidades
  function el(tag, texto, classe) {
    const e = document.createElement(tag);
    if (texto !== undefined && texto !== null) e.textContent = String(texto);
    if (classe) e.className = classe;
    return e;
  }
  function limpar(no) { while (no.firstChild) no.removeChild(no.firstChild); return no; }
  function dinheiro(cent) {
    const v = Number(cent) || 0;
    return (v < 0 ? "-" : "") + "R$ " + (Math.abs(v) / 100).toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function reais(cent) {
    return (Number(cent || 0) / 100).toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2, useGrouping: false });
  }
  function numero(v) { return (Number(v) || 0).toLocaleString("pt-BR", { maximumFractionDigits: 4 }); }
  function dataBr(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ""));
    return m ? m[3] + "/" + m[2] + "/" + m[1] : "";
  }
  function quando(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(String(iso || ""));
    return m ? m[3] + "/" + m[2] + " " + m[4] + ":" + m[5] : "";
  }
  function hoje() {
    const d = new Date();
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  }
  /** "1.234,56" ou "12.5" -> centavos inteiros; null se não for número. */
  function paraCentavos(texto) {
    let t = String(texto).trim().replace(/^R\$\s*/, "");
    if (!t) return null;
    if (t.includes(",")) t = t.replace(/\./g, "").replace(",", ".");
    if (!/^-?\d+(\.\d{1,2})?$/.test(t)) return null;
    return Math.round(parseFloat(t) * 100);
  }
  function paraNumero(texto) {
    const t = String(texto).trim().replace(",", ".");
    return /^-?\d+(\.\d+)?$/.test(t) ? parseFloat(t) : null;
  }
  let relogioRecado = 0;
  function recado(texto) {
    const r = $("recado");
    r.textContent = texto;
    r.hidden = false;
    clearTimeout(relogioRecado);
    relogioRecado = setTimeout(() => { r.hidden = true; }, 5000);
  }

  // ---------------------------------------------------------------- API
  class ErroApi extends Error {
    constructor(status, mensagem) { super(mensagem); this.status = status; }
  }
  /** Sessão do dono: o painel guarda a sessão num cookie que o JavaScript não lê (desde o painel único). O cabeçalho
   *  X-PDV-Painel é o que a nuvem exige para aceitar alteração vinda do cookie. Um token antigo no aparelho ainda vale. */
  function cabecalhosDoDono() {
    const h = { "X-PDV-Painel": "1" };
    if (estado.token) h.Authorization = "Bearer " + estado.token;
    return h;
  }

  /** `base` troca o endereço só deste pedido (copiloto, central). Nunca mexa em `estado.base` para isso: enquanto a
   *  resposta não chega, os outros pedidos da tela sairiam para o endereço errado. */
  async function api(caminho, metodo, corpo, base) {
    const opcoes = { method: metodo || "GET", cache: "no-store", headers: {}, credentials: "same-origin" };
    if (estado.modo === "dono") opcoes.headers = cabecalhosDoDono();
    else {
      opcoes.credentials = "same-origin";
      if (opcoes.method !== "GET") opcoes.headers["X-Central-CSRF"] = estado.csrf;
    }
    if (corpo !== undefined) {
      opcoes.headers["Content-Type"] = "application/json";
      opcoes.body = JSON.stringify(corpo);
    }
    let resposta;
    try { resposta = await fetch((base || estado.base) + caminho, opcoes); }
    catch (_) { throw new ErroApi(0, "Sem conexão com a nuvem. Tente de novo."); }
    let dados = null;
    try { dados = await resposta.json(); } catch (_) { /* resposta sem JSON */ }
    if (!resposta.ok) {
      if (resposta.status === 401) mostrarEntrada();
      const detalhe = dados && typeof dados.detail === "string" ? dados.detail : "Não foi possível concluir (HTTP " + resposta.status + ").";
      throw new ErroApi(resposta.status, detalhe);
    }
    return dados;
  }
  async function pedir(tipo, dados, resumo, todas) {
    const r = await api("/comandos", "POST", { tipo: tipo, dados: dados, resumo: resumo, todas: !!todas });
    const outros = (r && r.outros_caixas) || [];
    const ruins = outros.filter((o) => o.situacao === "erro");
    recado(!outros.length ? "Alteração enviada. O caixa aplica na próxima sincronização."
      : ruins.length ? "Enviado aqui, mas não em " + ruins.map((o) => o.loja).join(", ") + ": " + ruins[0].detalhe
        : "Enviado para este e mais " + outros.length + (outros.length === 1 ? " caixa." : " caixas."));
  }

  // ---------------------------------------------------------------- telas de estado
  function mostrarEntrada() {
    $("tela-app").hidden = true;
    $("tela-desligada").hidden = true;
    $("tela-entrada").hidden = false;
    if (estado.modo === "fornecedor") {
      $("entrada-texto").textContent = "Entre na central do fornecedor e abra a retaguarda pela ficha da loja.";
      $("entrada-link").textContent = "Abrir a central";
      $("entrada-link").href = "/central/";
    }
    $("loja-nome").textContent = "";
  }

  $("menu-compacto").addEventListener("change", (evento) => abrir(evento.target.value));

  async function iniciar() {
    if (estado.modo === "fornecedor") {
      $("link-voltar").textContent = "Voltar à central";
      $("link-voltar").href = "/central/";
      try {
        const r = await fetch("/v1/fornecedor/sessao", { credentials: "same-origin", cache: "no-store" });
        if (!r.ok) return mostrarEntrada();
        estado.csrf = (await r.json()).csrf || "";
      } catch (_) { return mostrarEntrada(); }
    } else {
      try { estado.token = localStorage.getItem(CHAVE_TOKEN); } catch (_) { estado.token = null; }
      // Sem token no aparelho, a sessão vem do cookie do painel: carregar() mostra a entrada se ela não existir.
    }
    await carregar();
  }

  async function carregar() {
    let visao;
    try { visao = await api(""); }
    catch (erro) {
      if (erro.status !== 401) {
        $("aviso-geral").textContent = erro.message;
        $("aviso-geral").hidden = false;
      }
      return;
    }
    $("aviso-geral").hidden = true;
    estado.visao = visao;
    estado.esquema = visao.esquema;
    $("tela-entrada").hidden = true;
    if (!visao.ligada) {
      $("tela-desligada").hidden = false;
      $("tela-app").hidden = true;
      $("loja-nome").textContent = estado.modo === "fornecedor" ? lojaDaCentral : "";
      return;
    }
    $("tela-desligada").hidden = true;
    $("tela-app").hidden = false;
    const e = estado.esquema;
    $("loja-nome").textContent = (e.loja || lojaDaCentral || "Loja") + (e.programa ? " · " + e.programa : "");
    $("espelho-quando").textContent = visao.atualizado_em ? "caixa enviou em " + quando(visao.atualizado_em) : "";
    montarMenu();
    montarCopiloto();
    const existe = estado.secao && (estado.secao.indexOf("cadastro:") !== 0 || entidade(estado.secao.slice(9)));
    const direto = location.hash.slice(1);                                            // link direto do painel e da central
    const pedida = !estado.secao && ["caixa", "estoque", "compra"].includes(direto) ? direto : "";
    await abrir(existe ? estado.secao : pedida || "cadastro:produtos", true);
  }

  function entidade(chave) {
    return (estado.esquema.entidades || []).find((e) => e.chave === chave) || null;
  }
  function tituloCurto(ent) {
    return ent.titulo.replace(/^Cadastro de /, "");
  }

  function montarMenu() {
    const menu = limpar($("menu"));
    const compacto = limpar($("menu-compacto"));
    let grupoCompacto;
    const abrirGrupo = (nome) => {
      menu.append(el("h3", nome));
      grupoCompacto = el("optgroup");
      grupoCompacto.label = nome;
      compacto.append(grupoCompacto);
    };
    const botao = (secao, rotulo, contador) => {
      const b = el("button", rotulo);
      b.type = "button";
      b.dataset.secao = secao;
      if (contador) b.append(el("span", contador, "contador"));
      b.addEventListener("click", () => abrir(secao));
      menu.append(b);
      const opcao = el("option", contador ? rotulo + " (" + contador + ")" : rotulo);
      opcao.value = secao;
      grupoCompacto.append(opcao);
    };
    abrirGrupo("Agora");
    botao("caixa", "Caixa ao vivo");
    botao("estoque", "Estoque");
    if (estado.esquema.compra) botao("compra", "Lançar uma compra");
    GRUPOS.forEach(([grupo, titulo]) => {
      const itens = estado.esquema.entidades.filter((e) => e.grupo === grupo);
      const extras = grupo === "financeiro" && (estado.esquema.contas || estado.esquema.caderneta);
      if (!itens.length && !extras) return;
      abrirGrupo(titulo);
      if (grupo === "financeiro" && estado.esquema.contas) botao("contas", "Contas a pagar");
      if (grupo === "financeiro" && estado.esquema.caderneta) botao("caderneta", "Caderneta (quem deve)");
      itens.sort((x, y) => (y.chave === "produtos") - (x.chave === "produtos"));       // Produtos primeiro no seu grupo
      itens.forEach((e) => botao("cadastro:" + e.chave, tituloCurto(e)));
      if (grupo === "produtos" && itens.some((e) => e.chave === "produtos")) {
        botao("combos", "Combos");
        botao("fichas", "Composição e escolhas");
        botao("contagem", "Contagem pelo celular");
        botao("codigos", "Códigos e catálogo");
        botao("ia", "Cadastro com IA");
      }
    });
    if (estado.modo === "fornecedor") {
      abrirGrupo("Suporte");
      botao("planilha", "Importar planilha de produtos");
      botao("servicos", "Serviços cobrados");
    }
    abrirGrupo("Loja");
    botao("caderno", "Vendas do caderno");
    botao("config", "Configurações");
    botao("impressora", "Impressora do cupom");
    botao("alteracoes", "Alterações enviadas", estado.visao.pendentes || null);
    if (estado.secao) compacto.value = estado.secao;
  }

  async function abrir(secao, mesmaBusca) {
    if (estado.secao !== secao || !mesmaBusca) { estado.busca = ""; estado.pagina = 1; estado.filtro = ""; estado.ordem = ""; estado.desc = false; }
    if (estado.aoSair) { try { estado.aoSair(); } catch (_) { /* segue */ } estado.aoSair = null; }   // desliga a câmera
    estado.secao = secao;
    $("menu-compacto").value = secao;
    document.querySelectorAll("#menu button").forEach((b) => {
      if (b.dataset.secao === secao) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    const pedido = ++estado.pedido;
    const alvo = $("conteudo");
    try {
      let no;
      if (secao.indexOf("cadastro:") === 0) no = await telaCadastro(entidade(secao.slice(9)));
      else if (secao === "caixa") no = await telaCaixa();
      else if (secao === "contas") no = await telaContas();
      else if (secao === "caderneta") no = await telaCaderneta();
      else if (secao === "combos") no = await telaCombos();
      else if (secao === "fichas") no = await telaFichas();
      else if (secao === "ia") no = await telaIa();
      else if (secao === "contagem") no = await telaContagem();
      else if (secao === "estoque") no = await doEstoque().telaEstoque();
      else if (secao === "compra") no = await doEstoque().telaCompra();
      else if (secao === "codigos") no = await window.CodigosWill({ api, el, limpar, dinheiro, recado, estado, atualizarContador });
      else if (secao === "impressora") no = await telaImpressora();
      else if (secao === "config") no = telaConfig();
      else if (secao === "planilha") no = telaPlanilha();
      else if (secao === "caderno") no = telaCaderno();
      else if (secao === "servicos") no = await telaServicos();
      else no = await telaAlteracoes();
      if (pedido !== estado.pedido) return;
      limpar(alvo).append(no);
    } catch (erro) {
      if (pedido !== estado.pedido) return;
      limpar(alvo).append(el("p", erro.message, "vazio"));
    }
  }
  function recarregar() { return abrir(estado.secao, true); }
  let telasDoEstoque = null;                 // estoque.js
  function doEstoque() {
    telasDoEstoque = telasDoEstoque || window.EstoqueWill({ api, el, limpar, dinheiro, reais, numero, quando, recado, paraCentavos, paraNumero,
      estado, abrir, sinalDeLeitura });
    return telasDoEstoque;
  }

  // ---------------------------------------------------------------- cadastros
  function valorDaCelula(campo, valor) {
    if (valor === null || valor === undefined || valor === "") return "";
    if (campo.tipo === "dinheiro") return dinheiro(valor);
    if (campo.tipo === "decimal") return numero(valor);
    if (campo.tipo === "sn") return valor ? "Sim" : "Não";
    if (campo.tipo === "data") return dataBr(valor);
    if (campo.tipo === "lookup") {
      const achado = (estado.esquema.lookups[campo.lookup] || []).find((o) => o[0] === valor);
      return achado ? achado[1] : "#" + valor;
    }
    if (campo.tipo === "escolha") {
      const achado = (campo.opcoes || []).find((o) => String(o[0]) === String(valor));
      return achado ? achado[1] : valor;
    }
    return valor;
  }
  function nomeDaLinha(ent, linha) {
    for (const nome of ["nome", "descricao", "tipo", "texto"]) if (linha[nome]) return String(linha[nome]);
    const primeiro = ent.campos.find((c) => c.tipo === "texto" && linha[c.nome]);
    return primeiro ? String(linha[primeiro.nome]) : "#" + linha.id;
  }

  function categoriasDoEsquema() {
    const nomes = [];
    (estado.esquema.lookups.grupos || []).forEach((o) => { if (o[1] && nomes.indexOf(o[1]) < 0) nomes.push(o[1]); });
    (estado.esquema.lookups.subgrupos || []).forEach((o) => { if (o[1] && nomes.indexOf(o[1]) < 0) nomes.push(o[1]); });
    return nomes;
  }

  async function pedirJson(url, metodo, corpo) {
    const opcoes = { method: metodo || "GET", cache: "no-store", headers: cabecalhosDoDono(), credentials: "same-origin" };
    if (corpo !== undefined) {
      opcoes.headers["Content-Type"] = "application/json";
      opcoes.body = JSON.stringify(corpo);
    }
    let resposta;
    try { resposta = await fetch(url, opcoes); }
    catch (_) { throw new Error("Sem conexão com a nuvem. Tente de novo."); }
    let dados = null;
    try { dados = await resposta.json(); } catch (_) { /* resposta sem JSON */ }
    if (!resposta.ok) {
      const detalhe = dados && typeof dados.detail === "string" ? dados.detail : "Não foi possível concluir.";
      throw new Error(detalhe);
    }
    return dados;
  }
  function gestao(caminho, metodo, corpo) {
    return pedirJson("/v1/painel/gestao" + caminho, metodo, corpo);
  }
  function painel(caminho, metodo, corpo) {
    return pedirJson("/v1/painel" + caminho, metodo, corpo);
  }

  async function enviarLote(caminho, corpo) {
    let inicio = 0;
    let faltam = 1;
    let enviados = 0;
    let volta = 0;
    while (faltam > 0 && volta < 8) {
      const r = await gestao(caminho, "POST", Object.assign({ dry_run: false, inicio: inicio }, corpo));
      enviados += r.enviados || 0;
      faltam = r.faltam || 0;
      inicio = r.proximo || 0;
      volta += 1;
      if (!r.enviados) break;
    }
    return { enviados: enviados, faltam: faltam };
  }

  function abrirReajuste() {
    const { corpo, rodape } = abrirDialogo("Reajuste por categoria");
    corpo.append(el("p", "Vale para os produtos ativos da categoria. Nada grava na prévia. O caixa aplica na sincronização.", "suave"));
    const cat = el("select");
    cat.id = "reajuste-categoria";
    cat.dataset.seletor = "reajuste-categoria";
    categoriasDoEsquema().forEach((nome) => cat.append(new Option(nome, nome)));
    const rotuloCat = el("label", null, "campo");
    rotuloCat.append(el("span", "Categoria"), cat);
    const pct = el("input");
    pct.id = "reajuste-percentual";
    pct.dataset.seletor = "reajuste-percentual";
    pct.inputMode = "decimal";
    pct.placeholder = "10 ou -5";
    const rotuloPct = el("label", null, "campo");
    rotuloPct.append(el("span", "Percentual"), pct);
    const previa = el("ul", null, "lista");
    previa.id = "reajuste-previa";
    previa.dataset.seletor = "reajuste-previa";
    corpo.append(rotuloCat, rotuloPct, previa);
    const ver = el("button", "Ver prévia", "botao secundario");
    ver.type = "button";
    ver.dataset.seletor = "reajuste-previa-botao";
    const ok = el("button", "Confirmar reajuste", "botao");
    ok.type = "button";
    ok.dataset.seletor = "reajuste-confirmar";
    ok.disabled = true;
    let pronto = null;
    function invalidar() { ok.disabled = true; pronto = null; }
    pct.addEventListener("input", invalidar);
    cat.addEventListener("change", invalidar);
    ver.addEventListener("click", async () => {
      invalidar();
      $("dialogo-aviso").textContent = "";
      const numero = paraNumero(pct.value);
      if (!cat.value) { $("dialogo-aviso").textContent = "Escolha a categoria."; return; }
      if (numero === null || numero === 0) { $("dialogo-aviso").textContent = "Informe o percentual, por exemplo 10 ou -5."; return; }
      ver.disabled = true;
      try {
        const r = await gestao("/reajuste", "POST", { categoria: cat.value, percentual: numero, dry_run: true });
        limpar(previa);
        (r.alteracoes || []).slice(0, 12).forEach((a) => {
          previa.append(el("li", a.nome + ": " + dinheiro(a.antes.preco_cent) + " → " + dinheiro(a.valores.preco_cent)));
        });
        if ((r.total || 0) > (r.alteracoes || []).length) {
          previa.append(el("li", "e mais " + (r.total - r.alteracoes.length) + " produto(s)"));
        }
        previa.append(el("li", (r.total || 0) + " produto(s) no total"));
        pronto = { categoria: cat.value, percentual: numero };
        ok.disabled = false;
      } catch (erro) {
        $("dialogo-aviso").textContent = erro.message;
      } finally { ver.disabled = false; }
    });
    ok.addEventListener("click", () => enviarDoDialogo(ok, async () => {
      if (!pronto) throw new Error("Veja a prévia antes de confirmar.");
      const r = await enviarLote("/reajuste", pronto);
      recado(r.enviados + " preço(s) enviado(s) ao caixa." + (r.faltam ? " Ainda faltam " + r.faltam + "." : ""));
    }));
    rodape.append(ver, ok);
  }

  function marcadosNaPagina() {
    return Array.from(document.querySelectorAll("[data-seletor=marcar-produto]:checked"))
      .map((c) => Number(c.dataset.produtoId)).filter((id) => id > 0);
  }

  function abrirEmMassa() {
    const ids = marcadosNaPagina();
    if (!ids.length) { recado("Marque pelo menos um produto desta página."); return; }
    const { corpo, rodape } = abrirDialogo("Editar " + ids.length + " produto(s)");
    corpo.append(el("p", "Em branco não muda. A prévia não grava. O caixa aplica na sincronização.", "suave"));
    const preco = el("input");
    preco.id = "massa-preco";
    preco.dataset.seletor = "massa-preco";
    preco.inputMode = "decimal";
    preco.placeholder = "Novo preço, em reais";
    const cat = el("select");
    cat.id = "massa-categoria";
    cat.dataset.seletor = "massa-categoria";
    cat.append(new Option("Não mudar a categoria", ""));
    (estado.esquema.lookups.subgrupos || []).forEach((o) => cat.append(new Option(o[1], String(o[0]))));
    const minimo = el("input");
    minimo.id = "massa-minimo";
    minimo.dataset.seletor = "massa-minimo";
    minimo.inputMode = "decimal";
    minimo.placeholder = "Estoque mínimo";
    const ativo = el("select");
    ativo.id = "massa-ativo";
    ativo.dataset.seletor = "massa-ativo";
    ativo.append(new Option("Não mudar", ""));
    ativo.append(new Option("Ativar", "1"));
    ativo.append(new Option("Inativar", "0"));
    const previa = el("ul", null, "lista");
    previa.id = "massa-previa";
    previa.dataset.seletor = "massa-previa";
    const campo = (rotulo, controle) => {
      const no = el("label", null, "campo");
      no.append(el("span", rotulo), controle);
      return no;
    };
    corpo.append(campo("Novo preço", preco), campo("Categoria", cat), campo("Estoque mínimo", minimo), campo("Ativo", ativo), previa);
    const ver = el("button", "Ver prévia", "botao secundario");
    ver.type = "button";
    ver.dataset.seletor = "massa-previa-botao";
    const ok = el("button", "Confirmar", "botao");
    ok.type = "button";
    ok.dataset.seletor = "massa-confirmar";
    ok.disabled = true;
    let itens = null;
    function lerItens() {
      const base = {};
      if (preco.value.trim()) {
        const cent = paraCentavos(preco.value);
        if (cent === null) throw new Error("Preço inválido. Use 8,50.");
        base.preco_cent = cent;
      }
      if (cat.value) base.subgrupo_id = Number(cat.value);
      if (minimo.value.trim()) {
        const qtd = paraNumero(minimo.value);
        if (qtd === null || qtd < 0) throw new Error("Estoque mínimo inválido.");
        base.estoque_minimo = qtd;
      }
      if (ativo.value === "1") base.ativo = 1;
      if (ativo.value === "0") base.ativo = 0;
      if (!Object.keys(base).length) throw new Error("Preencha o que deve mudar.");
      return ids.map((id) => Object.assign({ id: id }, base));
    }
    ver.addEventListener("click", async () => {
      ok.disabled = true;
      itens = null;
      $("dialogo-aviso").textContent = "";
      ver.disabled = true;
      try {
        const lista = lerItens();
        const r = await gestao("/precos", "POST", { itens: lista, dry_run: true });
        limpar(previa);
        (r.alteracoes || []).slice(0, 12).forEach((a) => previa.append(el("li", a.resumo)));
        if ((r.total || 0) > (r.alteracoes || []).length) previa.append(el("li", "e mais " + (r.total - r.alteracoes.length)));
        itens = lista;
        ok.disabled = false;
      } catch (erro) {
        $("dialogo-aviso").textContent = erro.message;
      } finally { ver.disabled = false; }
    });
    ok.addEventListener("click", () => enviarDoDialogo(ok, async () => {
      if (!itens) throw new Error("Veja a prévia antes de confirmar.");
      const r = await enviarLote("/precos", { itens: itens });
      recado(r.enviados + " alteração(ões) enviada(s) ao caixa.");
    }));
    rodape.append(ver, ok);
  }

  function baixarModeloProdutos() {
    const linhas = [
      "Código;Produto;Preço de venda;Preço de custo;Código de barras;Sub Grupo - Grupo;Unidade;Qt. atual;Estoque mínimo;Ativo",
      "1;CERVEJA LATA;4,50;2,80;0789123456788;CERVEJA - BEBIDAS;UN;48;12;Sim",
      ";AGUA MINERAL;3,50;1,10;7891234567895;AGUA - BEBIDAS;UN;;;Sim",
    ];
    const blob = new Blob(["\ufeff" + linhas.join("\r\n")], { type: "text/csv;charset=utf-8" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "modelo-produtos.csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  function modoQuantidadeMarcado() {
    const marcado = document.querySelector("input[name=modo-quantidade]:checked");
    return marcado ? marcado.value : "substituir";
  }

  function pintarPreviaImportacao(area, dados) {
    limpar(area);
    const criados = dados.criados || 0;
    const atualizados = dados.atualizados || 0;
    const ignorados = dados.ignorados || 0;
    const erros = dados.erros || 0;
    area.append(el("p", criados + " para criar, " + atualizados + " para alterar, " + ignorados +
      " sem mudança e " + erros + " com erro."));
    if (dados.quantidade_texto) area.append(el("p", dados.quantidade_texto, "suave"));
    const rotulo = { criar: "Criar", atualizar: "Alterar", ignorar: "Sem mudança", recusar: "Erro" };
    const ordem = { recusar: 0, atualizar: 1, criar: 2, ignorar: 3 };
    const linhas = (dados.linhas || []).slice().sort((a, b) => (ordem[a.acao] || 9) - (ordem[b.acao] || 9));
    const lista = el("ul", null, "lista");
    lista.dataset.seletor = "previa-importar";
    let mostradas = 0;
    linhas.forEach((l) => {
      if (l.acao === "ignorar" || mostradas >= 40) return;
      mostradas += 1;
      const li = el("li");
      li.dataset.acao = l.acao || "";
      li.append(el("strong", (rotulo[l.acao] || l.acao) + " · linha " + l.linha + " · " + (l.nome || "—")));
      if (l.codigo_barras) li.append(el("div", "Código de barras " + l.codigo_barras, "suave"));
      (l.mudancas || []).forEach((m) => li.append(el("div", m.campo + ": " + m.antes + " → " + m.depois)));
      if (l.motivo) li.append(el("div", l.motivo, "suave"));
      (l.avisos || []).forEach((a) => li.append(el("div", a, "suave")));
      lista.append(li);
    });
    const relevantes = linhas.filter((l) => l.acao !== "ignorar").length;
    if (relevantes > mostradas) lista.append(el("li", "E mais " + (relevantes - mostradas) + " linha(s)."));
    if (ignorados) lista.append(el("li", ignorados + " linha(s) iguais ao cadastro, sem alteração."));
    area.append(lista);
    return criados + atualizados > 0;
  }

  function abrirImportacao() {
    const { corpo, rodape } = abrirDialogo("Importar planilha de produtos");
    corpo.append(el("p", "Use o CSV do botão Exportar planilha ou o modelo. Separador ; e código de barras como texto, " +
      "para não perder o zero à esquerda. Coluna vazia não apaga o que já está no caixa: dá para mudar só o custo. " +
      "Nada grava na prévia. O caixa aplica na próxima sincronização.", "suave"));
    corpo.append(el("p", "Ativo em branco, num produto inativo, volta a ativar. Escreva Não para manter inativo. " +
      "Produto novo com Não só nasce inativo se o programa do caixa estiver atualizado.", "suave"));
    const modelo = el("button", "Baixar modelo", "botao secundario");
    modelo.type = "button";
    modelo.dataset.seletor = "modelo-planilha";
    modelo.addEventListener("click", baixarModeloProdutos);
    const arquivo = el("input");
    arquivo.type = "file";
    arquivo.accept = ".csv,.txt,.xlsx,.xlsm";
    arquivo.dataset.seletor = "arquivo-planilha";
    const substituir = el("input");
    substituir.type = "radio";
    substituir.name = "modo-quantidade";
    substituir.value = "substituir";
    substituir.checked = true;
    substituir.dataset.seletor = "modo-substituir";
    const somar = el("input");
    somar.type = "radio";
    somar.name = "modo-quantidade";
    somar.value = "somar";
    somar.dataset.seletor = "modo-somar";
    const rotuloSub = el("label", null, "campo sn");
    rotuloSub.append(substituir, el("span", "Substituir o estoque (o número da planilha vira o saldo)"));
    const rotuloSoma = el("label", null, "campo sn");
    rotuloSoma.append(somar, el("span", "Somar ao estoque (o número da planilha entra a mais)"));
    const area = el("div");
    area.dataset.seletor = "area-previa-importar";
    corpo.append(modelo, arquivo, rotuloSub, rotuloSoma, area);
    const ok = el("button", "Confirmar importação", "botao");
    ok.type = "button";
    ok.dataset.seletor = "confirmar-importar";
    ok.disabled = true;
    const desfazer = el("button", "Desfazer última importação", "botao secundario");
    desfazer.type = "button";
    desfazer.dataset.seletor = "desfazer-importacao";
    let envio = null;
    async function prever() {
      ok.disabled = true;
      envio = null;
      $("dialogo-aviso").textContent = "";
      const f = arquivo.files && arquivo.files[0];
      if (!f) { limpar(area); return; }
      limpar(area).append(el("p", "Lendo a planilha…", "suave"));
      try {
        const conteudo = await lerArquivo(f);
        const dados = await painel("/importacao/previa", "POST", {
          nome: f.name, conteudo: conteudo, modo_quantidade: modoQuantidadeMarcado(),
        });
        const pode = pintarPreviaImportacao(area, dados);
        envio = { nome: f.name, conteudo: conteudo, modo_quantidade: dados.modo_quantidade || modoQuantidadeMarcado() };
        ok.disabled = !pode;
      } catch (erro) {
        limpar(area);
        $("dialogo-aviso").textContent = erro.message;
      }
    }
    arquivo.addEventListener("change", prever);
    substituir.addEventListener("change", prever);
    somar.addEventListener("change", prever);
    ok.addEventListener("click", () => enviarDoDialogo(ok, async () => {
      if (!envio) throw new Error("Veja a prévia antes de confirmar.");
      const r = await painel("/importacao/aplicar", "POST", envio);
      recado(r.mensagem || "Importação enviada. O caixa aplica na próxima sincronização.");
    }));
    desfazer.addEventListener("click", () => enviarDoDialogo(desfazer, async () => {
      const hist = await painel("/importacao/historico");
      const ultima = (hist.importacoes || [])[0];
      if (!ultima || !ultima.pode_desfazer) throw new Error("Não há importação pronta para desfazer. Espere o caixa aplicar a que está na fila.");
      if (!window.confirm("Desfazer a importação de " + (ultima.resumo || ultima.criado_em) + "? O caixa aplica na próxima sincronização.")) {
        throw new Error("Desfazer cancelado.");
      }
      const r = await painel("/importacao/desfazer", "POST", {});
      recado(r.mensagem || "Desfazer enviado ao caixa.");
    }));
    rodape.append(desfazer, ok);
  }

  function abrirMargem() {
    const { corpo, rodape } = abrirDialogo("Preço pelo custo");
    corpo.append(el("p", "Calcula o preço de venda a partir do custo. Quem não tem custo fica de fora. " +
      "Nada grava na prévia. O caixa aplica na sincronização.", "suave"));
    const alcance = el("select");
    alcance.dataset.seletor = "margem-alcance";
    alcance.append(new Option("Produtos marcados nesta página", "marcados"));
    alcance.append(new Option("Uma categoria", "categoria"));
    const cat = el("select");
    cat.dataset.seletor = "margem-categoria";
    categoriasDoEsquema().forEach((nome) => cat.append(new Option(nome, nome)));
    const modo = el("select");
    modo.dataset.seletor = "margem-modo";
    modo.append(new Option("Markup: preço = custo × (1 + %)", "markup"));
    modo.append(new Option("Margem: preço = custo ÷ (1 − %)", "margem"));
    const pct = el("input");
    pct.dataset.seletor = "margem-percentual";
    pct.inputMode = "decimal";
    pct.placeholder = "30";
    const previa = el("ul", null, "lista");
    previa.dataset.seletor = "margem-previa";
    const campo = (rotulo, controle) => {
      const no = el("label", null, "campo");
      no.append(el("span", rotulo), controle);
      return no;
    };
    corpo.append(campo("Aplicar em", alcance), campo("Categoria", cat), campo("Conta", modo), campo("Percentual", pct), previa);
    const ver = el("button", "Ver prévia", "botao secundario");
    ver.type = "button";
    ver.dataset.seletor = "margem-previa-botao";
    const ok = el("button", "Confirmar", "botao");
    ok.type = "button";
    ok.dataset.seletor = "margem-confirmar";
    ok.disabled = true;
    let pronto = null;
    function invalidar() { ok.disabled = true; pronto = null; }
    alcance.addEventListener("change", invalidar);
    cat.addEventListener("change", invalidar);
    modo.addEventListener("change", invalidar);
    pct.addEventListener("input", invalidar);
    ver.addEventListener("click", async () => {
      invalidar();
      $("dialogo-aviso").textContent = "";
      const numero = paraNumero(pct.value);
      if (numero === null || numero < 0) { $("dialogo-aviso").textContent = "Informe o percentual, por exemplo 30."; return; }
      const corpoPedido = { modo: modo.value, percentual: numero };
      if (alcance.value === "marcados") {
        const ids = marcadosNaPagina();
        if (!ids.length) { $("dialogo-aviso").textContent = "Marque pelo menos um produto desta página."; return; }
        corpoPedido.ids = ids;
      } else if (!cat.value) {
        $("dialogo-aviso").textContent = "Escolha a categoria.";
        return;
      } else corpoPedido.categoria = cat.value;
      ver.disabled = true;
      try {
        const r = await gestao("/margem", "POST", Object.assign({ dry_run: true }, corpoPedido));
        limpar(previa);
        (r.alteracoes || []).slice(0, 12).forEach((a) => previa.append(el("li", a.resumo)));
        if ((r.total || 0) > (r.alteracoes || []).length) previa.append(el("li", "e mais " + (r.total - r.alteracoes.length) + " produto(s)"));
        if (r.sem_custo) previa.append(el("li", r.sem_custo + " sem custo, de fora"));
        pronto = corpoPedido;
        ok.disabled = false;
      } catch (erro) {
        $("dialogo-aviso").textContent = erro.message;
      } finally { ver.disabled = false; }
    });
    ok.addEventListener("click", () => enviarDoDialogo(ok, async () => {
      if (!pronto) throw new Error("Veja a prévia antes de confirmar.");
      const r = await enviarLote("/margem", pronto);
      recado(r.enviados + " preço(s) enviado(s) ao caixa." + (r.faltam ? " Ainda faltam " + r.faltam + "." : ""));
    }));
    rodape.append(ver, ok);
  }

  async function abrirDuplicados() {
    const { corpo } = abrirDialogo("Produtos duplicados");
    corpo.append(el("p", "Mesmo código de barras, mesmo nome ou nome quase igual. Nada é apagado daqui.", "suave"));
    const dados = await api("/duplicados");
    const grupos = dados.grupos || [];
    if (!grupos.length) {
      corpo.append(el("p", "Nenhum duplicado no cadastro que o caixa enviou.", "vazio"));
      return;
    }
    const rotulo = { codigo_barras: "Mesmo código de barras", nome: "Mesmo nome", parecido: "Nome parecido" };
    const lista = el("ul", null, "lista");
    lista.dataset.seletor = "lista-duplicados";
    grupos.forEach((g) => {
      const nomes = (g.produtos || []).map((p) => (p.codigo ? p.codigo + " " : "") + p.nome).join(" · ");
      lista.append(el("li", (rotulo[g.tipo] || g.tipo) + ": " + nomes));
    });
    corpo.append(lista);
  }

  async function abrirHistoricoPrecos() {
    const { corpo } = abrirDialogo("Histórico de preços");
    corpo.append(el("p", "Alterações de preço e custo pedidas por aqui, nos últimos 90 dias. O valor antigo → novo aparece quando a mudança saiu da prévia.", "suave"));
    const dados = await api("/comandos");
    const lista = el("ul", null, "lista");
    lista.dataset.seletor = "lista-historico-precos";
    let n = 0;
    (dados.comandos || []).forEach((c) => {
      if (n >= 40) return;
      const valores = (c.dados && c.dados.valores) || {};
      const preco = c.tipo === "produtos.importar" || c.tipo === "produtos.desfazer" ||
        valores.preco_cent !== undefined || valores.custo_medio_cent !== undefined ||
        String(c.resumo || "").indexOf("→") >= 0;
      if (!preco) return;
      n += 1;
      const situacao = (SITUACOES[c.situacao] || [c.situacao])[0];
      lista.append(el("li", quando(c.criado_em) + " · " + situacao + " · " + (c.resumo || c.tipo)));
    });
    if (!n) lista.append(el("li", "Nenhuma alteração de preço ou custo neste histórico."));
    corpo.append(lista);
  }

  function lerGrade() {
    const precos = {};
    const contagens = [];
    document.querySelectorAll("input.celula-editavel").forEach((input) => {
      const id = Number(input.dataset.produtoId);
      const campo = (input.dataset.seletor || "").replace("grade-", "");
      const original = input.dataset.original;
      if (!input.value.trim()) return;
      if (campo === "qt_atual") {
        const antes = Number(String(original || "0").replace(",", "."));
        const qtd = paraNumero(input.value.trim());
        if (qtd === null || qtd < 0) throw new Error("Estoque inválido. Use 10 ou 2,5.");
        if (Math.abs(qtd - antes) < 0.00005) return;
        contagens.push({ id: id, quantidade: qtd });
        return;
      }
      const cent = paraCentavos(input.value);
      const antes = Number(original) || 0;
      if (cent === null) throw new Error("Valor inválido. Use 8,50.");
      if (cent === antes) return;
      if (!precos[id]) precos[id] = { id: id };
      precos[id][campo] = cent;
    });
    return { precos: Object.keys(precos).map((id) => precos[id]), contagens: contagens };
  }

  async function abrirGrade() {
    let lido;
    try { lido = lerGrade(); }
    catch (erro) { recado(erro.message); return; }
    if (!lido.precos.length && !lido.contagens.length) { recado("Nada mudou na grade."); return; }
    const { corpo, rodape } = abrirDialogo("Salvar alterações da grade");
    corpo.append(el("p", "Preço e custo vão no cadastro. O estoque é uma contagem: o número passa a ser o saldo. " +
      "Nada grava na prévia.", "suave"));
    const previa = el("ul", null, "lista");
    previa.dataset.seletor = "grade-previa";
    corpo.append(previa);
    const ok = el("button", "Confirmar", "botao");
    ok.type = "button";
    ok.dataset.seletor = "grade-confirmar";
    ok.disabled = true;
    try {
      if (lido.precos.length) {
        const r = await gestao("/precos", "POST", { itens: lido.precos, dry_run: true });
        (r.alteracoes || []).slice(0, 12).forEach((a) => previa.append(el("li", a.resumo)));
      }
      if (lido.contagens.length) {
        const r = await gestao("/contagens", "POST", { itens: lido.contagens, dry_run: true });
        (r.alteracoes || []).slice(0, 12).forEach((a) => previa.append(el("li", a.resumo)));
      }
      ok.disabled = false;
    } catch (erro) {
      $("dialogo-aviso").textContent = erro.message;
    }
    ok.addEventListener("click", () => enviarDoDialogo(ok, async () => {
      let enviados = 0;
      if (lido.precos.length) enviados += (await enviarLote("/precos", { itens: lido.precos })).enviados;
      if (lido.contagens.length) enviados += (await enviarLote("/contagens", { itens: lido.contagens })).enviados;
      recado(enviados + " alteração(ões) enviada(s) ao caixa.");
    }));
    rodape.append(ok);
  }

  function chipsAlertas(alertas) {
    if (!alertas) return null;
    const itens = [
      ["sem_custo", "Sem custo", "alerta-sem_custo"],
      ["sem_preco", "Sem preço", "alerta-sem_preco"],
      ["abaixo_custo", "Abaixo do custo", "alerta-abaixo_custo"],
      ["margem_baixa", "Margem abaixo de 15%", "alerta-margem_baixa"],
      ["estoque_baixo", "Estoque no mínimo", "alerta-estoque_baixo"],
    ];
    const barra = el("div", null, "chips");
    itens.forEach(([valor, rotulo, seletor]) => {
      const b = el("button", rotulo + " (" + (alertas[valor] || 0) + ")", "botao pequeno secundario" +
        (estado.filtro === valor ? " ativo" : ""));
      b.type = "button";
      b.dataset.seletor = seletor;
      b.addEventListener("click", () => {
        estado.filtro = estado.filtro === valor ? "" : valor;
        estado.pagina = 1;
        recarregar();
      });
      barra.append(b);
    });
    return barra;
  }

  function parametrosDaLista(extra) {
    return Object.assign({ busca: estado.busca, pagina: String(estado.pagina), inativos: estado.inativos ? "1" : "0",
                           filtro: estado.filtro, ordem: estado.ordem, desc: estado.desc ? "1" : "0" }, extra || {});
  }

  /** Texto da célula na planilha: dinheiro com vírgula, lookup pelo nome, sim/não por extenso. */
  function valorPlanilha(campo, valor) {
    if (valor === null || valor === undefined) return "";
    if (campo.tipo === "dinheiro") return ((Number(valor) || 0) / 100).toFixed(2).replace(".", ",");
    if (campo.tipo === "decimal") return String(valor).replace(".", ",");
    if (campo.tipo === "sn") return valor ? "Sim" : "Não";
    if (campo.tipo === "lookup") return rotuloLookup(campo.lookup, valor) || String(valor);
    if (campo.tipo === "escolha" && campo.opcoes) {
      const achada = campo.opcoes.find((o) => String(o[0]) === String(valor));
      return achada ? achada[1] : String(valor);
    }
    return String(valor);
  }

  /** Baixa a lista (com a busca, o filtro e a ordem da tela) como CSV que o Excel abre direto. */
  async function exportarCsv(ent) {
    const dados = await api("/cadastro/" + ent.chave + "?" + new URLSearchParams(parametrosDaLista({ todas: "1" })).toString());
    const campos = ent.campos.filter((c) => c.tipo !== "senha" && dados.campos.includes(c.nome));
    const celula = (t) => /[";\n\r]/.test(t) ? '"' + t.replace(/"/g, '""') + '"' : t;
    const linhas = [campos.map((c) => celula(c.rotulo)).join(";")];
    dados.linhas.forEach((valores) => {
      const linha = {};
      dados.campos.forEach((nome, i) => { linha[nome] = valores[i]; });
      linhas.push(campos.map((c) => celula(valorPlanilha(c, linha[c.nome]))).join(";"));
    });
    const blob = new Blob(["\ufeff" + linhas.join("\r\n")], { type: "text/csv;charset=utf-8" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = ent.chave + (estado.filtro ? "-" + estado.filtro : "") + "-" + hoje() + ".csv";
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 2000);
    recado(dados.linhas.length + " registro(s) exportado(s)" + (dados.encontradas > dados.linhas.length ? " (limite da planilha)" : "") + ".");
  }

  async function telaCadastro(ent) {
    const parametros = new URLSearchParams(parametrosDaLista());
    const dados = await api("/cadastro/" + ent.chave + "?" + parametros.toString());
    const raiz = el("section");
    raiz.append(el("h1", tituloCurto(ent)));
    raiz.append(el("p", dados.total + " no caixa" + (dados.atualizado_em ? " · enviado em " + quando(dados.atualizado_em) : ""), "suave"));

    const barra = el("div", null, "barra");
    const busca = el("input");
    busca.type = "search";
    busca.placeholder = "Buscar em " + tituloCurto(ent).toLowerCase();
    busca.value = estado.busca;
    busca.setAttribute("aria-label", "Buscar");
    let espera = 0;
    busca.addEventListener("input", () => {
      clearTimeout(espera);
      espera = setTimeout(async () => {
        estado.busca = busca.value.trim();
        estado.pagina = 1;
        await recarregar();
        const novo = document.querySelector(".barra input[type=search]");
        if (novo) { novo.focus(); novo.setSelectionRange(novo.value.length, novo.value.length); }
      }, 350);
    });
    barra.append(busca);
    if (ent.tem_ativo) {
      const rotulo = el("label", null, "marcar");
      const caixa = el("input");
      caixa.type = "checkbox";
      caixa.checked = estado.inativos;
      caixa.addEventListener("change", () => { estado.inativos = caixa.checked; estado.pagina = 1; recarregar(); });
      rotulo.append(caixa, el("span", "Mostrar inativos"));
      barra.append(rotulo);
    }
    if (ent.chave === "produtos") {
      const filtro = el("select");
      filtro.dataset.seletor = "filtro-produtos";
      filtro.setAttribute("aria-label", "Filtrar produtos");
      FILTROS_PRODUTO.forEach(([valor, rotulo]) => {
        const opcao = el("option", rotulo);
        opcao.value = valor;
        filtro.append(opcao);
      });
      filtro.value = estado.filtro;
      filtro.addEventListener("change", () => { estado.filtro = filtro.value; estado.pagina = 1; recarregar(); });
      barra.append(filtro);
    }
    const novo = el("button", "Novo", "botao");
    novo.type = "button";
    novo.dataset.seletor = "cadastro-novo";
    novo.addEventListener("click", () => abrirFormulario(ent, null));
    barra.append(novo);
    const exportar = el("button", "Exportar planilha", "botao secundario");
    exportar.type = "button";
    exportar.dataset.seletor = "exportar-csv";
    exportar.title = "Baixa a lista (com a busca e o filtro) em CSV, que abre no Excel";
    exportar.addEventListener("click", async () => {
      exportar.disabled = true;
      try { await exportarCsv(ent); } catch (erro) { recado(erro.message); } finally { exportar.disabled = false; }
    });
    barra.append(exportar);
    const comMarca = ent.chave === "produtos" && estado.modo === "dono";
    if (comMarca) {
      const reaj = el("button", "Reajuste %", "botao secundario");
      reaj.type = "button";
      reaj.dataset.seletor = "reajuste-abrir";
      reaj.addEventListener("click", abrirReajuste);
      const massa = el("button", "Editar marcados", "botao secundario");
      massa.type = "button";
      massa.dataset.seletor = "massa-abrir";
      massa.addEventListener("click", abrirEmMassa);
      const importar = el("button", "Importar planilha", "botao secundario");
      importar.type = "button";
      importar.dataset.seletor = "importar-planilha";
      importar.addEventListener("click", abrirImportacao);
      const margem = el("button", "Margem %", "botao secundario");
      margem.type = "button";
      margem.dataset.seletor = "margem-abrir";
      margem.title = "Calcula o preço de venda a partir do custo";
      margem.addEventListener("click", abrirMargem);
      const grade = el("button", "Salvar da grade", "botao secundario");
      grade.type = "button";
      grade.dataset.seletor = "grade-salvar";
      grade.title = "Grava preço, custo e estoque editados direto na tabela";
      grade.addEventListener("click", abrirGrade);
      barra.append(reaj, massa, importar, margem, grade);
    }
    if (ent.chave === "produtos") {
      const duplicados = el("button", "Duplicados", "botao secundario");
      duplicados.type = "button";
      duplicados.dataset.seletor = "duplicados-abrir";
      duplicados.addEventListener("click", () => abrirDuplicados().catch((erro) => recado(erro.message)));
      const historico = el("button", "Histórico de preços", "botao secundario");
      historico.type = "button";
      historico.dataset.seletor = "historico-precos";
      historico.addEventListener("click", () => abrirHistoricoPrecos().catch((erro) => recado(erro.message)));
      barra.append(duplicados, historico);
    }
    raiz.append(barra);
    if (ent.chave === "produtos" && dados.alertas) {
      const chips = chipsAlertas(dados.alertas);
      if (chips) raiz.append(chips);
    }

    const esperando = {};
    const novosNaFila = [];
    dados.pendentes.forEach((c) => {
      const d = c.dados || {};
      if (c.tipo === "estoque.movimento") {
        if (ent.chave === "produtos") esperando[d.produto_id] = true;
      } else if (d.entidade === ent.chave) {
        if (d.id === undefined || d.id === null) novosNaFila.push(c); else esperando[d.id] = true;
      }
    });
    if (novosNaFila.length) {
      const lista = el("ul", null, "lista");
      novosNaFila.forEach((c) => {
        const li = el("li");
        const principal = el("div", null, "principal");
        principal.append(el("strong", c.resumo), el("span", "Cadastro novo, aguardando o caixa", "suave"));
        li.append(principal);
        lista.append(li);
      });
      raiz.append(lista);
    }

    // Produtos mostram o que mais se consulta de longe (preço, custo e saldo); os outros cadastros, as colunas da grade do PDV.
    const preferidas = ent.chave === "produtos" ? ["codigo", "nome", "subgrupo_id", "preco_cent", "custo_medio_cent", "qt_atual", "ativo"] : null;
    const colunas = preferidas ? preferidas.map((n) => ent.campos.find((c) => c.nome === n)).filter(Boolean)
      : ent.campos.filter((c) => c.na_grade && c.tipo !== "senha").slice(0, 7);
    if (!dados.linhas.length) {
      raiz.append(el("p", estado.busca ? "Nada encontrado para “" + estado.busca + "”."
        : estado.filtro ? "Nenhum produto neste filtro." : "Nenhum registro neste cadastro.", "vazio cartao"));
      return raiz;
    }
    const tabela = el("table", null, "tabela-cadastro");
    const cabeca = el("tr");
    const rotuloColuna = (campo) => campo.rotulo.replace(/\s*\(.*\)$/, "");
    const campoTitulo = colunas.find((c) => c.nome === "nome" || c.nome === "descricao") || colunas[0];
    const comMarcaTabela = ent.chave === "produtos" && estado.modo === "dono";
    if (comMarcaTabela) {
      const th = el("th", "", "marca");
      const tudo = el("input");
      tudo.type = "checkbox";
      tudo.dataset.seletor = "marcar-pagina";
      tudo.setAttribute("aria-label", "Marcar os produtos desta página");
      tudo.addEventListener("click", (ev) => ev.stopPropagation());
      tudo.addEventListener("change", () => {
        document.querySelectorAll("[data-seletor=marcar-produto]").forEach((c) => { c.checked = tudo.checked; });
      });
      th.append(tudo);
      cabeca.append(th);
    }
    colunas.forEach((c) => {
      const seta = estado.ordem === c.nome ? (estado.desc ? " ▼" : " ▲") : "";
      const th = el("th", null, ["dinheiro", "decimal", "int"].includes(c.tipo) ? "numero" : "");
      const ordenar = el("button", rotuloColuna(c) + seta, "ordenar");
      ordenar.type = "button";
      ordenar.dataset.seletor = "ordenar-" + c.nome;
      ordenar.title = "Ordenar por " + rotuloColuna(c).toLowerCase();
      ordenar.addEventListener("click", () => {
        if (estado.ordem === c.nome) estado.desc = !estado.desc; else { estado.ordem = c.nome; estado.desc = false; }
        estado.pagina = 1;
        recarregar();
      });
      th.setAttribute("aria-sort", estado.ordem === c.nome ? (estado.desc ? "descending" : "ascending") : "none");
      th.append(ordenar);
      cabeca.append(th);
    });
    cabeca.append(el("th", ""));
    const thead = el("thead");
    thead.append(cabeca);
    const corpo = el("tbody");
    dados.linhas.forEach((valores) => {
      const linha = {};
      dados.campos.forEach((nome, i) => { linha[nome] = valores[i]; });
      const tr = el("tr");
      tr.dataset.seletor = ent.chave === "produtos" ? "produto" : "cadastro";
      tr.dataset.produtoId = String(linha.id);
      if (ent.tem_ativo && !linha.ativo) tr.className = "inativo";
      if (comMarcaTabela) {
        const td = el("td", "", "marca");
        td.dataset.rotulo = "Selecionar";
        const caixa = el("input");
        caixa.type = "checkbox";
        caixa.dataset.seletor = "marcar-produto";
        caixa.dataset.produtoId = String(linha.id);
        caixa.setAttribute("aria-label", "Marcar " + nomeDaLinha(ent, linha));
        caixa.addEventListener("click", (ev) => ev.stopPropagation());
        td.addEventListener("click", (ev) => ev.stopPropagation());
        td.append(caixa);
        tr.append(td);
      }
      colunas.forEach((c) => {
        const celula = el("td", "", ["dinheiro", "decimal", "int"].includes(c.tipo) ? "numero" : "");
        celula.dataset.rotulo = rotuloColuna(c);
        const grade = comMarcaTabela && (c.nome === "preco_cent" || c.nome === "custo_medio_cent" ||
          (c.nome === "qt_atual" && linha.controla_estoque));
        if (grade) {
          const input = el("input");
          input.className = "celula-editavel";
          input.dataset.seletor = "grade-" + c.nome;
          input.dataset.produtoId = String(linha.id);
          input.dataset.original = linha[c.nome] === null || linha[c.nome] === undefined ? "" : String(linha[c.nome]);
          input.value = c.nome === "qt_atual"
            ? (linha.qt_atual === null || linha.qt_atual === undefined ? "" : String(linha.qt_atual).replace(".", ","))
            : (linha[c.nome] ? reais(linha[c.nome]) : "");
          input.setAttribute("aria-label", rotuloColuna(c) + " de " + nomeDaLinha(ent, linha));
          input.addEventListener("click", (ev) => ev.stopPropagation());
          input.addEventListener("keydown", (ev) => ev.stopPropagation());
          celula.append(input);
        } else {
          celula.textContent = valorDaCelula(c, linha[c.nome]);
        }
        if (c === campoTitulo) celula.classList.add("titulo-registro");
        tr.append(celula);
      });
      const fim = el("td");
      if (ent.chave === "produtos" && linha.tem_foto) fim.append(el("span", "com foto", "selo ok"));
      if (esperando[linha.id]) fim.append(el("span", "aguardando o caixa", "selo espera"));
      tr.append(fim);
      tr.tabIndex = 0;
      tr.setAttribute("role", "button");
      tr.setAttribute("aria-label", "Editar " + nomeDaLinha(ent, linha));
      tr.addEventListener("click", (ev) => {
        if (ev.target.closest("input, button, a, select, label")) return;
        abrirFormulario(ent, linha);
      });
      tr.addEventListener("keydown", (ev) => {
        if (ev.target.closest("input, button, a, select, textarea")) return;
        if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); abrirFormulario(ent, linha); }
      });
      corpo.append(tr);
    });
    tabela.append(thead, corpo);
    const rolagem = el("div", null, "tabela-rolagem");
    rolagem.append(tabela);
    raiz.append(rolagem);

    const paginas = Math.max(Math.ceil(dados.encontradas / dados.por_pagina), 1);
    if (paginas > 1) {
      const nav = el("div", null, "paginas");
      const antes = el("button", "Anterior", "botao secundario pequeno");
      const depois = el("button", "Próxima", "botao secundario pequeno");
      antes.type = depois.type = "button";
      antes.disabled = estado.pagina <= 1;
      depois.disabled = estado.pagina >= paginas;
      antes.addEventListener("click", () => { estado.pagina -= 1; recarregar(); });
      depois.addEventListener("click", () => { estado.pagina += 1; recarregar(); });
      nav.append(antes, el("span", "Página " + estado.pagina + " de " + paginas + " · " + dados.encontradas + " registros", "suave"), depois);
      raiz.append(nav);
    }
    return raiz;
  }

  // ---------------------------------------------------------------- formulário
  /** Cria o controle de um campo e devolve {no, ler()} onde ler() dá o valor no contrato da API ou lança Error. */
  function controle(campo, valor, opcoesExtras) {
    const rotulo = el("label", null, "campo" + (campo.tipo === "sn" ? " sn" : ""));
    const texto = el("span", campo.rotulo + (campo.obrigatorio ? " *" : ""));
    let entrada;
    let ler;
    const tipo = campo.tipo;
    if (tipo === "sn") {
      entrada = el("input");
      entrada.type = "checkbox";
      entrada.checked = valor === null || valor === undefined ? Boolean(campo.padrao) : Boolean(valor) && valor !== "N";
      ler = () => (entrada.checked ? 1 : 0);
      rotulo.append(entrada, texto);
    } else {
      if (tipo === "lookup" || tipo === "escolha") {
        entrada = el("select");
        const opcoes = tipo === "lookup" ? (opcoesExtras || estado.esquema.lookups[campo.lookup] || []) : (campo.opcoes || []);
        if (!campo.obrigatorio || valor === null || valor === undefined) entrada.append(new Option("", ""));
        opcoes.forEach((o, i) => {
          const op = new Option(o[1], String(i));
          if (String(o[0]) === String(valor)) op.selected = true;
          entrada.append(op);
        });
        ler = () => (entrada.value === "" ? null : opcoes[Number(entrada.value)][0]);
      } else {
        entrada = el("input");
        entrada.type = tipo === "senha" ? "password" : tipo === "data" ? "date" : tipo === "hora" ? "time" : "text";
        if (tipo === "senha") entrada.autocomplete = "new-password";
        if (["dinheiro", "decimal"].includes(tipo)) entrada.inputMode = "decimal";
        if (["int", "cod13"].includes(tipo)) entrada.inputMode = "numeric";
        if (campo.tamanho) entrada.maxLength = campo.tamanho;
        if (valor !== null && valor !== undefined && tipo !== "senha") {
          entrada.value = tipo === "dinheiro" ? reais(valor) : tipo === "decimal" ? String(valor).replace(".", ",") : String(valor);
        }
        ler = () => {
          const bruto = entrada.value.trim();
          if (bruto === "") return tipo === "dinheiro" || tipo === "decimal" || tipo === "int" ? null : "";
          if (tipo === "dinheiro") {
            const c = paraCentavos(bruto);
            if (c === null) throw new Error(campo.rotulo + ": valor inválido. Use o formato 12,50.");
            return c;
          }
          if (tipo === "decimal") {
            const n = paraNumero(bruto);
            if (n === null) throw new Error(campo.rotulo + ": número inválido.");
            return n;
          }
          if (tipo === "int") {
            if (!/^-?\d+$/.test(bruto)) throw new Error(campo.rotulo + ": informe um número inteiro.");
            return parseInt(bruto, 10);
          }
          return bruto;
        };
      }
      rotulo.append(texto, entrada);
    }
    if (campo.somente_leitura) entrada.disabled = true;
    return { no: rotulo, entrada: entrada, ler: ler, campo: campo };
  }

  function abrirDialogo(titulo) {
    $("dialogo-titulo").textContent = titulo;
    limpar($("dialogo-corpo"));
    limpar($("dialogo-rodape"));
    $("dialogo-aviso").textContent = "";
    if (!$("dialogo").open) $("dialogo").showModal();
    return { corpo: $("dialogo-corpo"), rodape: $("dialogo-rodape") };
  }
  function fecharDialogo() { if ($("dialogo").open) $("dialogo").close(); }
  async function enviarDoDialogo(botao, acao) {
    $("dialogo-aviso").textContent = "";
    botao.disabled = true;
    try {
      await acao();
      fecharDialogo();
      await atualizarContador();
      await recarregar();
    } catch (erro) {
      $("dialogo-aviso").textContent = erro.message;
    } finally {
      botao.disabled = false;
    }
  }
  function mesmoValor(a, b) {
    const vazio = (v) => v === null || v === undefined || v === "";
    if (vazio(a) && vazio(b)) return true;
    return String(a) === String(b);
  }

  // ---------------------------------------------------------------- foto e código de barras do produto
  const LIMITE_FOTO_B64 = 56000;            // o comando inteiro cabe em 64 KB

  /** Lê a foto do celular, reduz para até 480 px e JPEG pequeno (cabe num comando). Devolve {dataUrl, b64}. */
  function reduzirFoto(arquivo) {
    return new Promise((resolve, reject) => {
      if (!arquivo || !/^image\//.test(arquivo.type || "")) { reject(new Error("Escolha uma imagem (foto JPG ou PNG).")); return; }
      const leitor = new FileReader();
      leitor.onerror = () => reject(new Error("Não foi possível ler a foto."));
      leitor.onload = () => {
        const img = new Image();
        img.onerror = () => reject(new Error("Esta imagem não abriu. Tente outra foto."));
        img.onload = () => {
          let lado = 480;
          for (let tentativa = 0; tentativa < 8; tentativa += 1) {
            const escala = Math.min(1, lado / Math.max(img.width, img.height));
            const tela = document.createElement("canvas");
            tela.width = Math.max(1, Math.round(img.width * escala));
            tela.height = Math.max(1, Math.round(img.height * escala));
            const ctx = tela.getContext("2d");
            ctx.fillStyle = "#fff";
            ctx.fillRect(0, 0, tela.width, tela.height);
            ctx.drawImage(img, 0, 0, tela.width, tela.height);
            const qualidade = Math.max(0.45, 0.82 - tentativa * 0.08);
            const dataUrl = tela.toDataURL("image/jpeg", qualidade);
            const b64 = dataUrl.slice(dataUrl.indexOf(",") + 1);
            if (b64.length <= LIMITE_FOTO_B64) { resolve({ dataUrl: dataUrl, b64: b64 }); return; }
            if (tentativa >= 3) lado = Math.round(lado * 0.8);
          }
          reject(new Error("A foto ficou grande demais mesmo reduzida. Tente outra."));
        };
        img.src = leitor.result;
      };
      leitor.readAsDataURL(arquivo);
    });
  }

  /** Bloco "Foto e código de barras" da ficha do produto. Guarda em `escolha` o que mandar ao caixa depois de salvar. */
  function blocoFotoProduto(corpo, controles, linha) {
    const escolha = { origem: "", b64: "", cbarra: "" };
    const ctlNome = controles.find((c) => c.campo.nome === "nome");
    const ctlBarras = controles.find((c) => c.campo.nome === "cbarra");
    corpo.append(el("h3", "Foto e código de barras"));
    const caixa = el("div", null, "foto-produto");
    const previa = el("img");
    previa.alt = "Prévia da foto";
    previa.hidden = true;
    previa.dataset.seletor = "foto-previa";
    const situacao = el("p", linha ? (linha.tem_foto ? "Este produto já tem foto no caixa." : "Este produto ainda não tem foto.")
      : "Digite o código de barras e busque: o nome e a foto vêm da base pública de produtos.", "suave");
    situacao.dataset.seletor = "foto-situacao";
    const botoes = el("div", null, "botoes-foto");
    const buscar = el("button", "Buscar nome e foto pelo código de barras", "botao secundario");
    buscar.type = "button";
    buscar.dataset.seletor = "buscar-codigo-barras";
    const arquivo = el("input");
    arquivo.type = "file";
    arquivo.accept = "image/*";
    arquivo.setAttribute("capture", "environment");
    arquivo.hidden = true;
    arquivo.dataset.seletor = "foto-arquivo";
    const tirar = el("button", "Tirar ou escolher foto", "botao secundario");
    tirar.type = "button";
    tirar.dataset.seletor = "foto-escolher";
    tirar.addEventListener("click", () => arquivo.click());
    botoes.append(buscar, tirar, arquivo);
    const marcar = (texto) => { situacao.textContent = texto; };
    buscar.addEventListener("click", async () => {
      const codigo = ctlBarras ? String(ctlBarras.entrada.value || "").replace(/\D/g, "") : "";
      if (codigo.length < 8) { marcar("Preencha o código de barras (8 a 14 números) antes de buscar."); return; }
      buscar.disabled = true;
      marcar("Procurando " + codigo + "…");
      try {
        const achado = await api("/codigo-barras/" + encodeURIComponent(codigo));
        const partes = [];
        if (achado.nome && ctlNome) {
          const atual = String(ctlNome.entrada.value || "").trim();
          if (!atual || !linha) { ctlNome.entrada.value = achado.nome; partes.push("nome preenchido: " + achado.nome); }
          else if (atual.toUpperCase() !== achado.nome) partes.push("nome na base: " + achado.nome + " (o seu foi mantido)");
        }
        if (achado.tem_foto) {
          escolha.origem = "codigo_barras";
          escolha.cbarra = codigo;
          escolha.b64 = "";
          if (achado.miniatura) { previa.src = achado.miniatura; previa.hidden = false; }
          partes.push("a foto vai para o caixa ao salvar");
        } else {
          partes.push("a base não tem foto deste produto; use Tirar ou escolher foto");
        }
        marcar(partes.join(" · ") + ".");
      } catch (erro) {
        marcar(erro.message);
      } finally {
        buscar.disabled = false;
      }
    });
    arquivo.addEventListener("change", async () => {
      try {
        const foto = await reduzirFoto(arquivo.files && arquivo.files[0]);
        escolha.origem = "arquivo";
        escolha.b64 = foto.b64;
        previa.src = foto.dataUrl;
        previa.hidden = false;
        marcar("Foto pronta: vai para o caixa ao salvar.");
      } catch (erro) {
        marcar(erro.message);
      } finally {
        arquivo.value = "";
      }
    });
    if (linha && linha.tem_foto) {
      const remover = el("button", "Remover foto", "botao secundario");
      remover.type = "button";
      remover.dataset.seletor = "foto-remover";
      remover.addEventListener("click", () => {
        escolha.origem = "remover";
        escolha.b64 = "";
        previa.hidden = true;
        marcar("A foto será removida do caixa ao salvar.");
      });
      botoes.append(remover);
    }
    caixa.append(previa, el("div", null, "foto-lado"));
    caixa.lastChild.append(situacao, botoes);
    corpo.append(caixa);
    return escolha;
  }

  /** Manda a foto escolhida ao caixa (pelo id, ou pelo código do produto que acabou de ser cadastrado). */
  async function enviarFoto(escolha, alvo, nome) {
    if (!escolha || !escolha.origem) return false;
    const dados = Object.assign({ origem: escolha.origem }, alvo);
    if (escolha.origem === "arquivo") dados.imagem_b64 = escolha.b64;
    if (escolha.origem === "codigo_barras") dados.cbarra = escolha.cbarra;
    const acao = { arquivo: "foto enviada", codigo_barras: "foto pelo código de barras", remover: "remover foto" }[escolha.origem];
    await pedir("produto.foto", dados, "Produtos: " + nome + " (" + acao + ")");
    return true;
  }

  // O que não se copia ao duplicar um produto: identidade (código, barras), saldo e o que o caixa calcula.
  const NAO_DUPLICA = ["id", "codigo", "cbarra", "atalho", "qt_atual", "qt_inicial", "custo_medio_cent", "ult_preco_cent",
                       "ult_atualizacao"];

  /** Produto novo: o código de barras traz o nome, o grupo e o NCM do que as lojas já cadastraram (backend/base_produtos.py).
   *  Só preenche o que está vazio. */
  function ligarCodigoDeBarras(controles) {
    const achar = (nome) => controles.find((c) => c.campo.nome === nome);
    const barras = achar("cbarra"), nome = achar("nome"), ncm = achar("ncm"), grupo = achar("subgrupo_id");
    if (!barras || !nome) return;
    const aviso = el("small", "Passe o código no leitor: o nome vem sozinho quando já é conhecido.", "suave");
    barras.no.append(aviso);
    barras.entrada.addEventListener("change", async () => {
      const codigo = barras.entrada.value.replace(/\D/g, "");
      if (codigo.length < 8) return;
      aviso.textContent = "Procurando…";
      try {
        const p = await api("/barras/" + codigo);
        if (!nome.entrada.value.trim()) nome.entrada.value = p.nome;
        if (ncm && p.ncm && !ncm.entrada.value.trim()) ncm.entrada.value = p.ncm;
        if (grupo && p.grupo && grupo.entrada.value === "") {
          const igual = [...grupo.entrada.options].find((o) => o.text.toUpperCase().split(" - ")[0].trim() === p.grupo);
          if (igual) grupo.entrada.value = igual.value;
        }
        aviso.textContent = "Achado: " + p.nome + ". Confira e ponha o preço.";
      } catch (erro) { aviso.textContent = erro.status === 404 ? "Código novo por aqui: digite o nome." : erro.message; }
    });
  }

  function abrirFormulario(ent, linha, modelo) {
    const nome = linha ? nomeDaLinha(ent, linha) : "";
    const { corpo, rodape } = abrirDialogo(linha ? tituloCurto(ent) + ": " + nome
      : modelo ? "Novo a partir de " + nomeDaLinha(ent, modelo) : "Novo em " + tituloCurto(ent));
    const controles = [];
    const secoes = [];
    ent.campos.forEach((c) => { if (!secoes.includes(c.secao)) secoes.push(c.secao); });
    secoes.forEach((secao) => {
      const campos = ent.campos.filter((c) => c.secao === secao && !(c.somente_leitura && !linha));
      if (!campos.length) return;
      corpo.append(el("h3", secao));
      const grade = el("div", null, "grade-campos");
      campos.forEach((c) => {
        const inicial = linha ? linha[c.nome]
          : modelo && !NAO_DUPLICA.includes(c.nome) && modelo[c.nome] !== undefined ? modelo[c.nome] : c.padrao;
        const ctl = controle(c, inicial);
        if (c.tipo === "senha" && linha) ctl.no.firstChild.textContent = c.rotulo + " (em branco = não muda)";
        controles.push(ctl);
        grade.append(ctl.no);
      });
      corpo.append(grade);
    });

    if (!linha && ent.chave === "produtos") ligarCodigoDeBarras(controles);
    const fotoEscolhida = ent.chave === "produtos" ? blocoFotoProduto(corpo, controles, linha) : null;

    // Produto novo: a quantidade que já está na loja entra junto (o caixa lança como entrada de estoque).
    let estoqueInicial = null;
    if (!linha && ent.chave === "produtos") {
      corpo.append(el("h3", "Estoque"));
      const grade = el("div", null, "grade-campos");
      estoqueInicial = controle({ rotulo: "Quantidade em estoque agora", tipo: "decimal" },
                                null);
      estoqueInicial.entrada.dataset.seletor = "estoque-inicial";
      grade.append(estoqueInicial.no);
      corpo.append(grade);
    }

    if (linha && ent.chave === "produtos") {
      corpo.append(el("h3", "Movimentar estoque"));
      const grade = el("div", null, "grade-campos");
      const tipo = controle({ rotulo: "Movimento", tipo: "escolha", obrigatorio: true,
                              opcoes: (estado.esquema.estoque_tipos || []).map((t) => [t, TIPOS_ESTOQUE[t] || t]) }, "entrada");
      const quantidade = controle({ rotulo: "Quantidade", tipo: "decimal" }, null);
      const motivo = controle({ rotulo: "Motivo (aparece no caixa)", tipo: "texto", tamanho: 80 }, null);
      tipo.entrada.dataset.seletor = "estoque-tipo";
      quantidade.entrada.dataset.seletor = "estoque-quantidade";
      motivo.entrada.dataset.seletor = "estoque-motivo";
      const mover = el("button", "Enviar movimento", "botao secundario");
      mover.type = "button";
      mover.dataset.seletor = "estoque-enviar";
      mover.addEventListener("click", () => enviarDoDialogo(mover, async () => {
        const qt = quantidade.ler();
        if (qt === null || qt < 0 || (qt === 0 && tipo.ler() !== "contagem")) throw new Error("Informe a quantidade do movimento.");
        await pedir("estoque.movimento", { produto_id: linha.id, tipo: tipo.ler(), quantidade: qt, descricao: motivo.ler() },
                    "Estoque: " + (TIPOS_ESTOQUE[tipo.ler()] || tipo.ler()).split(" (")[0].toLowerCase() + " de " + numero(qt) + " em " + nome);
      }));
      grade.append(tipo.no, quantidade.no, motivo.no, mover);
      corpo.append(grade);
    }

    if (linha && ent.chave === "produtos") {
      const duplicar = el("button", "Duplicar", "botao secundario");
      duplicar.type = "button";
      duplicar.dataset.seletor = "duplicar-produto";
      duplicar.title = "Abre um produto novo com os mesmos dados (sem código, barras e estoque)";
      duplicar.addEventListener("click", () => { fecharDialogo(); abrirFormulario(ent, null, linha); });
      rodape.append(duplicar);
    }
    if (linha) {
      const excluir = el("button", "Excluir", "botao perigo");
      excluir.type = "button";
      let confirmado = false;
      excluir.addEventListener("click", () => {
        if (!confirmado) { confirmado = true; excluir.textContent = "Confirmar exclusão"; return; }
        enviarDoDialogo(excluir, () => pedir("cadastro.excluir", { entidade: ent.chave, id: linha.id }, tituloCurto(ent) + ": excluir " + nome));
      });
      rodape.append(excluir);
    }
    let paraTodos = null;
    if (ent.chave === "produtos" && estado.visao && estado.visao.outros_caixas > 0) {
      // Rede de caixas separados: o mesmo produto e o mesmo preço em todos, sem repetir o trabalho em cada um.
      paraTodos = el("input");
      paraTodos.type = "checkbox";
      paraTodos.dataset.seletor = "valer-em-todos";
      paraTodos.checked = true;
      const rotulo = el("label", null, "valer-em-todos");
      rotulo.append(paraTodos, el("span", "Valer também " + (estado.visao.outros_caixas === 1 ? "no outro caixa" : "nos outros "
        + estado.visao.outros_caixas + " caixas") + " da rede"));
      rodape.append(rotulo);
    }
    const salvar = el("button", linha ? "Salvar alterações" : "Cadastrar", "botao");
    salvar.type = "submit";
    $("formulario").onsubmit = (ev) => {
      ev.preventDefault();
      enviarDoDialogo(salvar, async () => {
        const valores = {};
        const rotulos = [];
        controles.forEach((ctl) => {
          const c = ctl.campo;
          if (c.somente_leitura) return;
          const valor = ctl.ler();
          if (c.tipo === "senha") { if (valor) { valores[c.nome] = valor; rotulos.push("senha"); } return; }
          if (linha) {
            if (mesmoValor(valor, linha[c.nome])) return;
          } else if (valor === null || valor === "" || mesmoValor(valor, c.padrao)) return;
          valores[c.nome] = valor;
          rotulos.push(c.rotulo.replace(/\s*\(.*\)$/, "").toLowerCase()
            + (c.tipo === "dinheiro" && valor !== null ? " " + reais(valor) : ""));
        });
        const soFoto = fotoEscolhida && fotoEscolhida.origem && linha;
        if (!Object.keys(valores).length) {
          if (soFoto) { await enviarFoto(fotoEscolhida, { produto_id: linha.id }, nome); return; }
          throw new Error(linha ? "Nada foi alterado." : "Preencha os campos do cadastro.");
        }
        const faltam = controles.filter((ctl) => {
          const c = ctl.campo;
          if (!c.obrigatorio || c.somente_leitura || c.tipo === "sn" || (c.tipo === "senha" && linha)) return false;
          const v = ctl.ler();
          return v === null || v === "";
        }).map((ctl) => ctl.campo.rotulo.replace(/\s*\(.*\)$/, ""));
        if (faltam.length) throw new Error("Preencha: " + faltam.join(", ") + ".");
        const dados = { entidade: ent.chave, valores: valores };
        if (linha) dados.id = linha.id;
        if (estoqueInicial) {
          const qt = estoqueInicial.ler();
          if (qt !== null && qt !== "" && (isNaN(qt) || qt < 0)) throw new Error("Quantidade em estoque inválida.");
          if (qt) {
            dados.estoque_inicial = qt;
            rotulos.push("estoque " + numero(qt));
          }
        }
        const alvo = linha ? nome : String(valores.nome || valores.descricao || "novo");
        await pedir("cadastro.salvar", dados, tituloCurto(ent) + ": " + (linha ? "" : "novo ") + alvo + " (" + rotulos.slice(0, 4).join(", ") + (rotulos.length > 4 ? "…" : "") + ")",
                    paraTodos && paraTodos.checked);
        if (fotoEscolhida && fotoEscolhida.origem) {
          // Depois do cadastro: o caixa aplica na ordem, então o produto novo já existe quando a foto chegar.
          await enviarFoto(fotoEscolhida, linha ? { produto_id: linha.id } : { codigo: String(valores.codigo || "") }, alvo);
        }
      });
    };
    rodape.append(salvar);
  }

  // ---------------------------------------------------------------- financeiro
  function rotuloLookup(nome, id) {
    const achado = (estado.esquema.lookups[nome] || []).find((o) => o[0] === id);
    return achado ? achado[1] : "";
  }

  async function telaContas() {
    const dados = await api("/financeiro");
    const raiz = el("section");
    raiz.append(el("h1", "Contas a pagar"));
    const abertas = dados.contas.filter((c) => !c.dt_quitacao);
    const total = abertas.reduce((s, c) => s + (c.valor_cent || 0), 0);
    raiz.append(el("p", abertas.length + " em aberto, " + dinheiro(total) + (dados.atualizado_em ? " · enviado em " + quando(dados.atualizado_em) : ""), "suave"));
    const barra = el("div", null, "barra");
    const nova = el("button", "Nova conta", "botao");
    nova.type = "button";
    nova.addEventListener("click", abrirNovaConta);
    barra.append(nova);
    raiz.append(barra);
    const esperando = {};
    dados.pendentes.forEach((c) => { if (c.dados && c.dados.id) esperando[c.dados.id] = true; });
    const novas = dados.pendentes.filter((c) => c.tipo === "conta.incluir");
    const lista = el("ul", null, "lista");
    novas.forEach((c) => {
      const li = el("li");
      const principal = el("div", null, "principal");
      principal.append(el("strong", c.resumo), el("span", "Conta nova, aguardando o caixa", "suave"));
      li.append(principal);
      lista.append(li);
    });
    const ordenadas = dados.contas.slice().sort((a, b) => (Boolean(a.dt_quitacao) - Boolean(b.dt_quitacao))
      || String(a.dt_vencimento).localeCompare(String(b.dt_vencimento)));
    const dia = hoje();
    ordenadas.forEach((c) => {
      const li = el("li");
      const principal = el("div", null, "principal");
      principal.append(el("strong", c.descricao + (c.parcela ? " (" + c.parcela + ")" : "")));
      const detalhe = c.dt_quitacao ? "Quitada em " + dataBr(c.dt_quitacao)
        : (c.dt_vencimento < dia ? "Venceu em " : "Vence em ") + dataBr(c.dt_vencimento);
      principal.append(el("span", detalhe + (rotuloLookup("subplanos", c.subplano_id) ? " · " + rotuloLookup("subplanos", c.subplano_id) : ""), "suave"));
      li.append(principal, el("span", dinheiro(c.valor_cent), "valor"));
      const acoes = el("div", null, "acoes");
      if (esperando[c.id]) acoes.append(el("span", "aguardando o caixa", "selo espera"));
      else {
        const acao = (rotulo, classe, tipo, corpo, resumo) => {
          const b = el("button", rotulo, "botao pequeno " + classe);
          b.type = "button";
          let confirmado = tipo !== "conta.excluir";
          b.addEventListener("click", async () => {
            if (!confirmado) { confirmado = true; b.textContent = "Confirmar"; return; }
            b.disabled = true;
            try { await pedir(tipo, corpo, resumo); await atualizarContador(); await recarregar(); }
            catch (erro) { recado(erro.message); b.disabled = false; }
          });
          acoes.append(b);
        };
        if (c.dt_quitacao) acao("Desfazer quitação", "secundario", "conta.desfazer", { id: c.id }, "Contas: desfazer quitação de " + c.descricao);
        else acao("Quitar hoje", "", "conta.quitar", { id: c.id, data: dia }, "Contas: quitar " + c.descricao + " (" + reais(c.valor_cent) + ")");
        acao("Excluir", "perigo", "conta.excluir", { id: c.id }, "Contas: excluir " + c.descricao);
      }
      li.append(acoes);
      lista.append(li);
    });
    if (!lista.children.length) raiz.append(el("p", "Nenhuma conta em aberto nem quitada nos últimos meses.", "vazio cartao"));
    else raiz.append(lista);
    return raiz;
  }

  function abrirNovaConta() {
    const { corpo, rodape } = abrirDialogo("Nova conta a pagar");
    const lookups = estado.esquema.lookups;
    const campos = {
      descricao: controle({ rotulo: "Descrição", tipo: "texto", obrigatorio: true, tamanho: 60 }, null),
      valor_cent: controle({ rotulo: "Valor", tipo: "dinheiro", obrigatorio: true }, null),
      dt_vencimento: controle({ rotulo: "Vencimento", tipo: "data", obrigatorio: true }, hoje()),
      subplano_id: controle({ rotulo: "Sub plano", tipo: "lookup", lookup: "subplanos", obrigatorio: true }, null),
      tipo_pagamento_id: controle({ rotulo: "Forma de pagamento", tipo: "lookup", lookup: "tipos_pagamento", obrigatorio: true }, null),
      fornecedor_id: controle({ rotulo: "Fornecedor", tipo: "lookup", lookup: "fornecedores" }, null, lookups.fornecedores || []),
      documento: controle({ rotulo: "Documento", tipo: "texto", tamanho: 30 }, null),
      meses: controle({ rotulo: "Repetir por quantos meses", tipo: "int" }, 1),
    };
    const grade = el("div", null, "grade-campos");
    Object.values(campos).forEach((c) => grade.append(c.no));
    corpo.append(el("h3", "Conta"), grade);
    const salvar = el("button", "Lançar conta", "botao");
    salvar.type = "submit";
    $("formulario").onsubmit = (ev) => {
      ev.preventDefault();
      enviarDoDialogo(salvar, async () => {
        const dados = {};
        Object.keys(campos).forEach((nome) => { dados[nome] = campos[nome].ler(); });
        if (!dados.descricao) throw new Error("Informe a descrição da conta.");
        if (!dados.valor_cent || dados.valor_cent <= 0) throw new Error("Informe um valor maior que zero.");
        if (dados.subplano_id === null || dados.tipo_pagamento_id === null) throw new Error("Escolha o sub plano e a forma de pagamento.");
        if (dados.fornecedor_id === null) delete dados.fornecedor_id;
        dados.meses = dados.meses || 1;
        await pedir("conta.incluir", dados, "Contas: nova " + dados.descricao + " (" + reais(dados.valor_cent) + ", vence " + dataBr(dados.dt_vencimento) + ")");
      });
    };
    rodape.append(salvar);
  }

  async function telaCaderneta() {
    const dados = await api("/financeiro");
    const raiz = el("section");
    raiz.append(el("h1", "Caderneta: quem deve"));
    const total = dados.devedores.reduce((s, d) => s + Math.abs(d.saldo_cent || 0), 0);
    raiz.append(el("p", dados.devedores.length + " clientes devendo " + dinheiro(total) + ". O recebimento é feito no caixa.", "suave"));
    if (!dados.devedores.length) { raiz.append(el("p", "Ninguém devendo na caderneta.", "vazio cartao")); return raiz; }
    const lista = el("ul", null, "lista");
    dados.devedores.forEach((d) => {
      const li = el("li");
      const principal = el("div", null, "principal");
      principal.append(el("strong", d.nome));
      li.append(principal, el("span", dinheiro(Math.abs(d.saldo_cent)), "valor"));
      lista.append(li);
    });
    raiz.append(lista);
    return raiz;
  }

  // ---------------------------------------------------------------- combos
  function textoItens(itens) {
    return (itens || []).map((i) => numero(i.quantidade) + " x " + i.nome).join(" + ");
  }

  async function telaCombos() {
    const dados = await api("/combos");
    const raiz = el("section");
    raiz.append(el("h1", "Combos"));
    raiz.append(el("p", "Combo é um produto com preço próprio que baixa cada item do estoque quando é vendido (balde com "
      + "6 cervejas, kit churrasco). Os itens dentro dele não ganham atacado nem promoção.", "suave"));
    const barra = el("div", null, "barra");
    const novo = el("button", "Novo combo", "botao");
    novo.type = "button";
    novo.dataset.seletor = "combo-novo";
    novo.addEventListener("click", () => abrirNovoCombo());
    barra.append(novo);
    raiz.append(barra);
    if (!dados.sincronizado) {
      raiz.append(el("p", "O caixa desta loja ainda não mandou os combos: aparecem depois que ele for atualizado. "
        + "Criar combo novo já funciona.", "aviso"));
    }
    const combos = (dados.linhas || []).filter((c) => !c.fardo);
    if (!combos.length) { raiz.append(el("p", "Nenhum combo cadastrado ainda.", "vazio cartao")); return raiz; }
    const lista = el("ul", null, "lista");
    combos.forEach((c) => {
      const li = el("li");
      const principal = el("div", null, "principal");
      principal.append(el("strong", c.nome + (c.ativo ? "" : " (inativo)")));
      principal.append(el("span", textoItens(c.itens), "suave"));
      if (c.avulso_cent > c.preco_cent) {
        principal.append(el("span", "Separados: " + dinheiro(c.avulso_cent) + " · o cliente economiza "
          + dinheiro(c.avulso_cent - c.preco_cent), "suave"));
      }
      li.append(principal, el("span", dinheiro(c.preco_cent), "valor"));
      lista.append(li);
    });
    raiz.append(lista);
    raiz.append(el("p", "Para mudar o preço, o nome ou desativar um combo, abra-o em Produtos.", "suave"));
    return raiz;
  }

  async function abrirNovoCombo() {
    const { corpo, rodape } = abrirDialogo("Novo combo");
    corpo.append(el("p", "Carregando os produtos…", "suave"));
    let produtos;
    try {
      const lista = await api("/cadastro/produtos?" + new URLSearchParams({ inativos: "0", todas: "1", ordem: "nome" }).toString());
      produtos = lista.linhas.map((valores) => {
        const linha = {};
        lista.campos.forEach((nome, i) => { linha[nome] = valores[i]; });
        return linha;
      });
    } catch (erro) { limpar(corpo).append(el("p", erro.message, "erro")); return; }
    limpar(corpo);
    const campo = (rotulo, entrada) => { const l = el("label", rotulo); l.append(entrada); corpo.append(l); return entrada; };
    const nome = campo("Nome do combo", el("input"));
    nome.maxLength = 80;
    nome.dataset.seletor = "combo-nome";
    const preco = campo("Preço do combo (R$)", el("input"));
    preco.inputMode = "decimal";
    preco.dataset.seletor = "combo-preco";
    const barras = campo("Código de barras (opcional)", el("input"));
    barras.inputMode = "numeric";
    corpo.append(el("h3", "Produtos do combo"));
    const lista = el("datalist");
    lista.id = "combo-produtos";
    produtos.forEach((p) => { const o = el("option"); o.value = p.nome; lista.append(o); });
    const busca = el("input");
    busca.setAttribute("list", "combo-produtos");
    busca.placeholder = "Digite o nome e escolha";
    busca.dataset.seletor = "combo-busca";
    const qtd = el("input");
    qtd.value = "1";
    qtd.inputMode = "decimal";
    qtd.className = "qtd-combo";
    qtd.setAttribute("aria-label", "Quantidade");
    const incluir = el("button", "Incluir", "botao secundario");
    incluir.type = "button";
    incluir.dataset.seletor = "combo-incluir";
    const linhaBusca = el("div", null, "linha-combo");
    linhaBusca.append(busca, qtd, incluir);
    corpo.append(lista, linhaBusca);
    const itensUl = el("ul", null, "lista");
    const conta = el("p", "", "suave");
    const erro = el("p", "", "erro");
    corpo.append(itensUl, conta, erro);
    const itens = [];
    const pintar = () => {
      limpar(itensUl);
      itens.forEach((item, posicao) => {
        const li = el("li");
        li.append(el("span", numero(item.quantidade) + " x " + item.nome));
        const tirar = el("button", "Tirar", "botao secundario");
        tirar.type = "button";
        tirar.addEventListener("click", () => { itens.splice(posicao, 1); pintar(); });
        li.append(tirar);
        itensUl.append(li);
      });
      const avulso = itens.reduce((t, i) => t + Math.round((i.preco_cent || 0) * i.quantidade), 0);
      const valor = paraCentavos(preco.value);
      conta.textContent = itens.length ? "Separados custam " + dinheiro(avulso)
        + (valor ? " · o cliente economiza " + dinheiro(Math.max(0, avulso - valor)) : "") : "";
    };
    preco.addEventListener("input", pintar);
    incluir.addEventListener("click", () => {
      erro.textContent = "";
      const escolhido = produtos.find((p) => p.nome === busca.value.trim());
      const quantidade = paraNumero(qtd.value);
      if (!escolhido) { erro.textContent = "Escolha um produto da lista."; return; }
      if (!quantidade || quantidade <= 0) { erro.textContent = "Quantidade inválida."; return; }
      if (itens.some((i) => i.produto_id === escolhido.id)) { erro.textContent = "Esse produto já está no combo: tire e inclua com a quantidade certa."; return; }
      itens.push({ produto_id: escolhido.id, nome: escolhido.nome, quantidade: quantidade, preco_cent: escolhido.preco_cent });
      busca.value = "";
      qtd.value = "1";
      busca.focus();
      pintar();
    });
    const salvar = el("button", "Enviar ao caixa", "botao");
    salvar.type = "button";
    salvar.dataset.seletor = "combo-salvar";
    salvar.addEventListener("click", () => enviarDoDialogo(salvar, async () => {
      const valor = paraCentavos(preco.value);
      if (!nome.value.trim()) throw new Error("Dê um nome ao combo.");
      if (!valor || valor <= 0) throw new Error("Informe o preço do combo.");
      if (!itens.length) throw new Error("Inclua os produtos do combo.");
      if (itens.length === 1 && itens[0].quantidade < 2) throw new Error("Um combo precisa de pelo menos 2 unidades no total.");
      await pedir("produto.combo", {
        nome: nome.value.trim().toUpperCase(), preco_cent: valor, cbarra: barras.value.replace(/\D/g, ""),
        itens: itens.map((i) => ({ produto_id: i.produto_id, quantidade: i.quantidade })),
      }, "Combo: " + nome.value.trim().toUpperCase() + " (" + textoItens(itens) + ")");
    }));
    rodape.append(salvar);
    nome.focus();
  }

  // ---------------------------------------------------------------- suporte (só pela central)
  const COLUNAS_LOTE = [["nome", "Produto"], ["preco", "Preço (R$)"], ["quantidade", "Estoque"], ["custo", "Custo (R$)"],
    ["grupo", "Grupo"], ["unidade", "Un."], ["codigo_barras", "Código de barras"]];
  function lerArquivo(arquivo) {
    return new Promise((ok, falha) => {
      const leitor = new FileReader();
      leitor.onload = () => ok(String(leitor.result).split(",")[1] || "");
      leitor.onerror = () => falha(new Error("Não consegui ler o arquivo."));
      leitor.readAsDataURL(arquivo);
    });
  }
  function telaPlanilha() {
    const raiz = el("section");
    raiz.append(el("h1", "Importar planilha de produtos"));
    raiz.append(el("p", "Escolha a planilha (Excel .xlsx ou CSV com ; ou ,). A primeira linha traz os títulos, sem se importar " +
      "com acento ou maiúscula: Produto, Preço (ou Venda), Custo, Quantidade (ou Estoque), Código de barras (ou EAN) e Categoria. " +
      "Preço e custo aceitam 3,50 ou 3.50. A quantidade vira o estoque. Se o código de barras ou o nome já existir na loja, " +
      "o produto é atualizado. Confira os preços aqui antes de enviar; o caixa aplica na próxima sincronização.", "suave"));
    const arquivo = el("input");
    arquivo.type = "file";
    arquivo.accept = ".csv,.xlsx,.xlsm,.txt";
    const carregarCatalogo = (tipo) => async () => {
      const r = await apiCentral("/catalogo?tipo=" + tipo);
      linhas = r.linhas;
      filtro = "";
      desenhar();
    };
    const catalogo = botaoPequeno("Carregar catálogo da adega", carregarCatalogo("adega"));
    const variedades = botaoPequeno("Carregar catálogo de variedades e eletrônicos", carregarCatalogo("variedades"));
    const area = el("div");
    raiz.append(arquivo, catalogo, variedades, area);
    let linhas = [], lote = 200, filtro = "";
    const comPreco = (l) => paraCentavos(l.preco) !== null && paraCentavos(l.preco) > 0 && String(l.nome || "").trim();
    function desenhar() {
      limpar(area);
      if (!linhas.length) return;
      const prontos = linhas.filter(comPreco).length;
      area.append(el("p", linhas.length + " produtos na lista; " + prontos + " com preço vão para o caixa. " +
        "Os sem preço ficam de fora.", "suave"));
      const grupos = [...new Set(linhas.map((l) => l.grupo).filter(Boolean))].sort();
      if (grupos.length > 1) {
        const sel = el("select");
        sel.append(new Option("Todos os grupos", ""));
        grupos.forEach((g) => sel.append(new Option(g, g)));
        sel.value = filtro;
        sel.addEventListener("change", () => { filtro = sel.value; desenhar(); });
        area.append(sel);
      }
      const rolagem = el("div", null, "tabela-rolagem");
      const tabela = el("table");
      const cab = el("tr");
      cab.append(el("th", "#"));
      COLUNAS_LOTE.forEach(([, t]) => cab.append(el("th", t)));
      cab.append(el("th", ""));
      const thead = el("thead");
      thead.append(cab);
      tabela.append(thead);
      const corpo = el("tbody");
      linhas.forEach((l, i) => {
        if (filtro && l.grupo !== filtro) return;
        const tr = el("tr");
        tr.append(el("td", i + 1));
        COLUNAS_LOTE.forEach(([c]) => {
          const td = el("td");
          const campo = el("input");
          campo.value = l[c] || "";
          campo.setAttribute("aria-label", c + " da linha " + (i + 1));
          if (c === "preco" && paraCentavos(campo.value) === null) campo.style.outline = "2px solid var(--vermelho)";
          campo.addEventListener("change", () => {
            l[c] = campo.value.trim();
            if (c === "preco") campo.style.outline = paraCentavos(l.preco) === null ? "2px solid var(--vermelho)" : "";
          });
          td.append(campo);
          tr.append(td);
        });
        const tirar = el("button", "Tirar", "botao pequeno secundario");
        tirar.type = "button";
        tirar.addEventListener("click", () => { linhas.splice(i, 1); desenhar(); });
        const tdTirar = el("td");
        tdTirar.append(tirar);
        tr.append(tdTirar);
        corpo.append(tr);
      });
      tabela.append(corpo);
      rolagem.append(tabela);
      const enviar = el("button", "Enviar para o caixa", "botao");
      enviar.type = "button";
      enviar.addEventListener("click", async () => {
        const envio = linhas.filter(comPreco);
        if (!envio.length) { recado("Coloque o preço de pelo menos um produto."); return; }
        enviar.disabled = true;
        try {
          for (let i = 0; i < envio.length; i += lote) {
            const parte = envio.slice(i, i + lote);
            await api("/comandos", "POST", { tipo: "produtos.importar",
              dados: { linhas: parte, casar_barras: true, modo_quantidade: "substituir" },
              resumo: "Planilha: " + parte.length + " produtos (" + (i + 1) + " a " + (i + parte.length) + ")" });
          }
          recado(envio.length + " produtos enviados. Acompanhe em Alterações enviadas.");
          linhas = [];
          arquivo.value = "";
          desenhar();
          atualizarContador();
          await oferecerCobranca(area, envio.length);
        } catch (erro) { recado(erro.message); }
        finally { enviar.disabled = false; }
      });
      area.append(rolagem, enviar);
    }
    arquivo.addEventListener("change", async () => {
      const f = arquivo.files && arquivo.files[0];
      if (!f) return;
      limpar(area).append(el("p", "Lendo…", "suave"));
      try {
        const r = await api("/planilha", "POST", { nome: f.name, conteudo: await lerArquivo(f) });
        linhas = r.linhas;
        lote = r.lote || 200;
        desenhar();
      } catch (erro) { limpar(area).append(el("p", erro.message, "aviso")); }
    });
    return raiz;
  }
  /** Vendas do caderno: a loja anotava tudo antes do sistema. Planilha com uma linha por produto vendido; o caixa
   *  lança cada venda no dia em que aconteceu (sem turno, sem cupom, sem baixar estoque e sem nota fiscal). */
  function telaCaderno() {
    const raiz = el("section");
    raiz.append(el("h1", "Vendas do caderno"));
    raiz.append(el("p", "Para lançar as vendas anotadas no caderno antes de a loja usar o sistema. Monte uma planilha " +
      "(Excel ou CSV) com uma linha por produto vendido e os títulos: Data, Hora (opcional), Venda (o número da " +
      "venda no caderno; linhas com a mesma data e número viram uma venda só), Produto (o nome como está no caixa) " +
      "ou Código, Quantidade, Preço (unitário) ou Total, e Pagamento (dinheiro, pix, débito, crédito). Sem preço, " +
      "vale o do cadastro.", "suave"));
    raiz.append(el("p", "Essas vendas entram nos relatórios e no painel no dia em que aconteceram. Não entram no caixa " +
      "de hoje, não baixam o estoque e não emitem nota fiscal.", "suave"));
    const modelo = botaoPequeno("Baixar planilha modelo", () => {
      const linhas = ["Data;Hora;Venda;Produto;Quantidade;Preço;Pagamento",
        "15/10/2026;20:30;1;CERVEJA LATA;6;5,00;Pix", "15/10/2026;20:30;1;GELO;1;8,00;Pix",
        "15/10/2026;21:10;2;REFRIGERANTE 2L;1;;Dinheiro"];
      const blob = new Blob(["\ufeff" + linhas.join("\r\n")], { type: "text/csv;charset=utf-8" });
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = "vendas-do-caderno-modelo.csv";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    });
    const arquivo = el("input");
    arquivo.type = "file";
    arquivo.accept = ".csv,.xlsx,.xlsm,.txt";
    arquivo.dataset.seletor = "caderno-arquivo";
    const area = el("div");
    raiz.append(modelo, arquivo, area);
    function desenhar(r) {
      limpar(area);
      const vendas = r.vendas || [];
      const itens = vendas.reduce((n, v) => n + v.itens.length, 0);
      const total = vendas.reduce((n, v) => n + (v.total_cent || 0), 0);
      const dias = vendas.length ? dataBr(vendas[0].data) + " a " + dataBr(vendas[vendas.length - 1].data) : "";
      area.append(el("p", vendas.length + " vendas (" + itens + " produtos) de " + dias +
        (r.conferido ? ", " + dinheiro(total) + " no total." : ".")));
      if (r.total_erros) {
        area.append(el("p", r.total_erros + " linha(s) com problema ficaram de fora:", "aviso"));
        const ul = el("ul");
        r.erros.slice(0, 30).forEach((e) => ul.append(el("li", "Linha " + e.linha + ": " + e.problema)));
        area.append(ul);
      }
      if (!r.conferido) area.append(el("p", "O caixa ainda não mandou o cadastro de produtos: os nomes serão conferidos no caixa.", "suave"));
      if (r.nao_achados && r.nao_achados.length) {
        area.append(el("p", "Estes produtos não estão cadastrados no caixa. Cadastre-os ou corrija o nome na planilha e escolha o arquivo de novo:", "aviso"));
        const ul = el("ul");
        r.nao_achados.slice(0, 50).forEach((n) => ul.append(el("li", n)));
        area.append(ul);
      }
      const rolagem = el("div", null, "tabela-rolagem");
      const tabela = el("table");
      const cab = el("tr");
      ["Data", "Hora", "Nº", "Produtos", "Pagamento", "Total"].forEach((t) => cab.append(el("th", t)));
      const thead = el("thead");
      thead.append(cab);
      tabela.append(thead);
      const corpo = el("tbody");
      vendas.slice(0, 300).forEach((v) => {
        const tr = el("tr");
        tr.append(el("td", dataBr(v.data)), el("td", v.hora), el("td", v.numero || ""),
          el("td", v.itens.map((i) => (i.quantidade !== 1 ? i.quantidade + "× " : "") + (i.nome_caixa || i.produto || i.codigo) +
            (i.achado === false ? " (não achado)" : "")).join(", ")),
          el("td", v.pagamento || "Dinheiro"), el("td", r.conferido ? dinheiro(v.total_cent || 0) : ""));
        corpo.append(tr);
      });
      tabela.append(corpo);
      rolagem.append(tabela);
      area.append(rolagem);
      if (vendas.length > 300) area.append(el("p", "Mostrando as 300 primeiras; todas vão para o caixa.", "suave"));
      const bloqueado = !vendas.length || (r.nao_achados && r.nao_achados.length);
      const enviar = el("button", "Lançar " + vendas.length + " vendas no caixa", "botao");
      enviar.type = "button";
      enviar.disabled = !!bloqueado;
      enviar.dataset.seletor = "caderno-enviar";
      enviar.addEventListener("click", async () => {
        if (!window.confirm("Lançar " + vendas.length + " vendas do caderno? Elas entram nos relatórios dos dias em que aconteceram.")) return;
        enviar.disabled = true;
        try {
          // Lotes de até 300 vendas e uns 55 KB (limite de cada alteração na nuvem).
          const limpas = vendas.map((v) => ({ data: v.data, hora: v.hora, numero: v.numero, pagamento: v.pagamento,
            itens: v.itens.map((i) => ({ produto: i.produto, codigo: i.codigo, quantidade: i.quantidade, preco_cent: i.preco_cent })) }));
          let lote = [], enviados = 0;
          const mandar = async () => {
            if (!lote.length) return;
            await api("/comandos", "POST", { tipo: "vendas.caderno", dados: { vendas: lote },
              resumo: "Vendas do caderno: " + lote.length + " (" + dataBr(lote[0].data) + " a " + dataBr(lote[lote.length - 1].data) + ")" });
            enviados += lote.length;
            lote = [];
          };
          for (const v of limpas) {
            if (lote.length >= 300 || JSON.stringify(lote.concat([v])).length > 55000) await mandar();
            lote.push(v);
          }
          await mandar();
          recado(enviados + " vendas enviadas ao caixa. Acompanhe em Alterações enviadas.");
          arquivo.value = "";
          limpar(area);
          atualizarContador();
        } catch (erro) { recado(erro.message); enviar.disabled = false; }
      });
      area.append(enviar);
    }
    arquivo.addEventListener("change", async () => {
      const f = arquivo.files && arquivo.files[0];
      if (!f) return;
      limpar(area).append(el("p", "Lendo…", "suave"));
      try {
        desenhar(await api("/caderno/planilha", "POST", { nome: f.name, conteudo: await lerArquivo(f) }));
      } catch (erro) { limpar(area).append(el("p", erro.message, "aviso")); }
    });
    return raiz;
  }

  /** Tamanho do cupom da impressora do caixa principal: papel (58/80 mm) e letra (normal/pequena). O caixa aplica
   *  na próxima sincronização e, se pedido, imprime a página de teste com a régua. */
  async function telaImpressora() {
    const raiz = el("section");
    raiz.append(el("h1", "Impressora do cupom"));
    const r = await api("/impressora");
    const imp = r.impressora || {};
    if (!r.sincronizado) {
      raiz.append(el("p", "O caixa ainda não mandou os dados da impressora. Atualize o programa do caixa (1.14.29 ou mais novo) e espere a próxima sincronização.", "aviso"));
      return raiz;
    }
    const COLUNAS = { "58-normal": 32, "58-pequena": 42, "80-normal": 48, "80-pequena": 64 };
    const atual = el("p", "", "suave");
    atual.textContent = (imp.impressora ? "Impressora: " + imp.impressora + ". " : "Nenhuma impressora escolhida no caixa. ") +
      (imp.papel_mm ? "Papel de " + imp.papel_mm + " mm, letra " + imp.letra + " (" + imp.colunas + " por linha)."
        : "Papel ainda não escolhido (" + imp.colunas + " por linha).");
    raiz.append(atual);
    if (imp.modo === "windows") {
      raiz.append(el("p", "O caixa está imprimindo como documento comum do Windows: por isso o cupom sai grande. Peça ao caixa para abrir Configurações > Assistente de impressora e tocar em \"Configurar e enviar teste\".", "aviso"));
    }
    raiz.append(el("p", "Se o cupom sai grande, comprido ou com linhas quebradas, escolha a largura da bobina e a letra. Letra pequena deixa o cupom mais curto e cabe mais em cada linha.", "suave"));
    const papel = el("select");
    papel.id = "impressora-papel";
    papel.setAttribute("aria-label", "Largura do papel");
    papel.append(new Option("Papel de 58 mm (bobina pequena)", "58"), new Option("Papel de 80 mm (bobina grande)", "80"));
    papel.value = String(imp.papel_mm || imp.papel_sugerido || (imp.colunas && imp.colunas <= 42 ? 58 : 80));
    const letra = el("select");
    letra.id = "impressora-letra";
    letra.setAttribute("aria-label", "Tamanho da letra");
    letra.append(new Option("Letra normal", "normal"), new Option("Letra pequena (cupom mais curto)", "pequena"));
    letra.value = imp.letra || "normal";
    const cortar = el("label");
    const caixaCortar = el("input");
    caixaCortar.type = "checkbox";
    caixaCortar.id = "impressora-cortar";
    caixaCortar.checked = imp.cortar !== false;
    cortar.append(caixaCortar, document.createTextNode(" Cortar o papel no fim (desmarque se a impressora não tem guilhotina)"));
    const testar = el("label");
    const caixaTestar = el("input");
    caixaTestar.type = "checkbox";
    caixaTestar.id = "impressora-testar";
    caixaTestar.checked = true;
    testar.append(caixaTestar, document.createTextNode(" Imprimir uma página de teste no caixa"));
    const resumo = el("p", "", "suave");
    const mostrar = () => { resumo.textContent = COLUNAS[papel.value + "-" + letra.value] + " caracteres por linha."; };
    papel.addEventListener("change", mostrar);
    letra.addEventListener("change", mostrar);
    mostrar();
    const salvar = el("button", "Enviar para o caixa", "botao");
    salvar.type = "button";
    salvar.id = "impressora-salvar";
    salvar.addEventListener("click", async () => {
      salvar.disabled = true;
      try {
        await pedir("impressora.ajustar", { papel_mm: Number(papel.value), letra: letra.value, cortar: caixaCortar.checked,
          testar: caixaTestar.checked }, "Impressora: papel " + papel.value + " mm, letra " + letra.value);
        recado("Enviado. O caixa aplica na próxima sincronização" + (caixaTestar.checked ? " e imprime a página de teste." : "."));
      } catch (erro) { recado(erro.message); }
      finally { salvar.disabled = false; }
    });
    raiz.append(papel, letra, resumo, cortar, testar, salvar);
    return raiz;
  }

  /** Foto do celular reduzida para até 1600 px em JPEG: cabe no limite de 5 MB e sobe rápido no 4G. */
  function fotoReduzida(arquivo) {
    return new Promise((ok, falha) => {
      const url = URL.createObjectURL(arquivo);
      const img = new Image();
      img.onload = () => {
        const escala = Math.min(1, 1600 / Math.max(img.width, img.height));
        const tela = document.createElement("canvas");
        tela.width = Math.round(img.width * escala);
        tela.height = Math.round(img.height * escala);
        tela.getContext("2d").drawImage(img, 0, 0, tela.width, tela.height);
        URL.revokeObjectURL(url);
        ok(tela.toDataURL("image/jpeg", 0.85).split(",")[1] || "");
      };
      img.onerror = () => { URL.revokeObjectURL(url); falha(new Error("Não consegui abrir a foto.")); };
      img.src = url;
    });
  }

  /** Cadastro com IA: foto da nota, lista de preços ou prateleira -> produtos para conferir e mandar ao caixa;
   *  e "Arrumar nomes" para deixar os nomes completos (tipo, marca, volume). Usa a cota de IA da loja. */
  async function telaIa() {
    const raiz = el("section");
    raiz.append(el("h1", "Cadastro com IA"));
    const sit = await api("/ia");
    const usos = el("p", "", "suave");
    const mostrarUsos = (s) => { usos.textContent = "Usos de IA neste mês: " + s.usos_mes + " de " + s.cota_usos + "."; };
    if (!sit.configurada || !sit.ativa) {
      raiz.append(el("p", !sit.configurada ? "A IA ainda não foi configurada no servidor. Fale com o suporte."
        : "A IA não está ligada nesta loja. Peça ao suporte (WB Sistemas) para ligar.", "aviso"));
      return raiz;
    }
    mostrarUsos(sit);
    raiz.append(el("p", "Tire uma foto da nota de compra, da lista de preços ou da prateleira. A IA lê os produtos; " +
      "você confere, corrige o preço de venda e manda para o caixa. Cada foto ou \"Arrumar nomes\" gasta 1 uso.", "suave"), usos);
    const arquivo = el("input");
    arquivo.type = "file";
    arquivo.accept = "image/*";
    arquivo.id = "ia-foto";
    arquivo.setAttribute("aria-label", "Foto para a IA ler");
    const area = el("div");
    raiz.append(arquivo, area);
    let linhas = [], modo = "substituir";
    const comPreco = (l) => paraCentavos(l.preco) !== null && paraCentavos(l.preco) > 0 && String(l.nome || "").trim();
    async function atualizarUsos() { try { mostrarUsos(await api("/ia")); } catch (e) { /* segue */ } }
    function desenhar() {
      limpar(area);
      if (!linhas.length) return;
      area.append(el("p", linhas.length + " produto(s) lidos; " + linhas.filter(comPreco).length +
        " com preço de venda vão para o caixa. Coloque o preço nos que faltam.", "suave"));
      const rolagem = el("div", null, "tabela-rolagem");
      const tabela = el("table");
      const cab = el("tr");
      COLUNAS_LOTE.forEach(([, t]) => cab.append(el("th", t)));
      cab.append(el("th", ""));
      const thead = el("thead");
      thead.append(cab);
      tabela.append(thead);
      const corpo = el("tbody");
      linhas.forEach((l, i) => {
        const tr = el("tr");
        COLUNAS_LOTE.forEach(([c]) => {
          const campo = el("input");
          campo.value = l[c] || "";
          campo.setAttribute("aria-label", c + " da linha " + (i + 1));
          if (c === "preco" && !comPreco(l)) campo.style.outline = "2px solid var(--vermelho)";
          campo.addEventListener("change", () => {
            l[c] = campo.value.trim();
            if (c === "preco") campo.style.outline = comPreco(l) ? "" : "2px solid var(--vermelho)";
          });
          const td = el("td");
          td.append(campo);
          tr.append(td);
        });
        const tirar = el("button", "Tirar", "botao pequeno secundario");
        tirar.type = "button";
        tirar.addEventListener("click", () => { linhas.splice(i, 1); desenhar(); });
        const tdTirar = el("td");
        tdTirar.append(tirar);
        tr.append(tdTirar);
        corpo.append(tr);
      });
      tabela.append(corpo);
      rolagem.append(tabela);
      const escolha = el("select");
      escolha.id = "ia-modo";
      escolha.setAttribute("aria-label", "O que fazer com a quantidade");
      escolha.append(new Option("Quantidade substitui o estoque", "substituir"),
        new Option("Quantidade soma ao estoque (nota de compra)", "somar"));
      escolha.value = modo;
      escolha.addEventListener("change", () => { modo = escolha.value; });
      const nomes = botaoPequeno("Arrumar nomes com IA", async () => {
        const r = await api("/ia/nomes", "POST", { itens: linhas.map((l) => ({ nome: l.nome })) });
        (r.itens || []).forEach((n, i) => {
          if (n && linhas[i]) { linhas[i].nome = n.nome; if (n.grupo && !linhas[i].grupo) linhas[i].grupo = n.grupo; }
        });
        desenhar();
        atualizarUsos();
      });
      const enviar = el("button", "Enviar para o caixa", "botao");
      enviar.type = "button";
      enviar.id = "ia-enviar";
      enviar.addEventListener("click", async () => {
        const envio = linhas.filter(comPreco);
        if (!envio.length) { recado("Coloque o preço de venda de pelo menos um produto."); return; }
        enviar.disabled = true;
        try {
          for (let i = 0; i < envio.length; i += 200) {
            await api("/ia/enviar", "POST", { linhas: envio.slice(i, i + 200), modo_quantidade: modo });
          }
          recado(envio.length + " produto(s) enviados. O caixa aplica na próxima sincronização; acompanhe em Alterações enviadas.");
          linhas = [];
          arquivo.value = "";
          desenhar();
          atualizarContador();
        } catch (erro) { recado(erro.message); }
        finally { enviar.disabled = false; }
      });
      area.append(rolagem, escolha, nomes, enviar);
    }
    arquivo.addEventListener("change", async () => {
      const f = arquivo.files && arquivo.files[0];
      if (!f) return;
      limpar(area).append(el("p", "A IA está lendo a foto… (leva uns 20 segundos)", "suave"));
      try {
        const r = await api("/ia/foto", "POST", { tipo: "image/jpeg", imagem_b64: await fotoReduzida(f) });
        linhas = r.linhas || [];
        if (r.tipo_imagem === "nota_compra") modo = "somar";
        if (!linhas.length) limpar(area).append(el("p", "A IA não achou produtos nesta foto. Tente uma foto mais de perto e com luz.", "aviso"));
        else desenhar();
        atualizarUsos();
      } catch (erro) { limpar(area).append(el("p", erro.message, "aviso")); }
    });
    return raiz;
  }

  /** Copiloto (IA) da loja: mesmas credenciais da retaguarda, na rota irmã `/copiloto`. */
  // ---------------------------------------------------------------- composição e escolhas
  /** O que o produto leva junto: itens que saem do estoque em toda venda (a dose é uma fração da garrafa) e as
   *  perguntas que o caixa faz na venda ("Qual energético?"), em que cada opção pode dar baixa num produto. A página
   *  só monta o pedido; quem grava é o caixa, na próxima sincronização. */
  function novoId() {
    if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID();
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
      const r = Math.floor(Math.random() * 16);
      return (c === "x" ? r : (r % 4) + 8).toString(16);
    });
  }
  function volumeDoNome(nome) {
    const m = /(\d+(?:[.,]\d+)?)\s*(ML|LITROS?|LTS?|L)\b/.exec(String(nome || "").toUpperCase());
    if (!m) return null;
    const valor = parseFloat(m[1].replace(",", "."));
    const ml = Math.round(m[2] === "ML" ? valor : valor * 1000);
    return ml >= 50 && ml <= 50000 ? ml : null;
  }
  function textoGrupos(grupos) {
    return (grupos || []).map((g) => g.nome + " (" + (g.opcoes || []).map((o) => o.nome).join(", ") + ")").join(" · ");
  }
  function quantidadeTexto(q) { return String(Math.round((Number(q) || 0) * 10000) / 10000).replace(".", ","); }
  function nomeDeOpcao(nome) {
    return String(nome || "").toLowerCase().replace(/(^|\s)\S/g, (letra) => letra.toUpperCase()).slice(0, 60);
  }
  async function produtosAtivos() {
    const lista = await api("/cadastro/produtos?" + new URLSearchParams({ inativos: "0", todas: "1", ordem: "nome" }).toString());
    return lista.linhas.map((valores) => {
      const linha = {};
      lista.campos.forEach((nome, i) => { linha[nome] = valores[i]; });
      return linha;
    });
  }
  function listaDeProdutos(produtos, id) {
    const lista = el("datalist");
    lista.id = id;
    produtos.forEach((p) => { const o = el("option"); o.value = p.nome; lista.append(o); });
    return lista;
  }
  function botaoSimples(texto, acao, classe) {
    const b = el("button", texto, "botao " + (classe || "secundario"));
    b.type = "button";
    b.addEventListener("click", acao);
    return b;
  }
  function campoRotulado(rotulo, entrada) {
    const l = el("label", null, "campo");
    l.append(el("span", rotulo), entrada);
    return l;
  }

  async function telaFichas() {
    const dados = await api("/fichas");
    const raiz = el("section", null, "fichas");
    raiz.append(el("h1", "Composição e escolhas"));
    raiz.append(el("p", "Monte o que cada produto leva junto. A dose baixa a fração da garrafa; a pergunta do caixa "
      + "(qual energético vai?) baixa o produto que o cliente escolher.", "suave"));
    const barra = el("div", null, "barra");
    const montar = botaoSimples("Montar um produto", () => escolherProdutoDaFicha(dados.linhas || []), "principal");
    montar.dataset.seletor = "ficha-montar";
    const dose = botaoSimples("Criar dose", () => abrirNovaDose(dados.linhas || []));
    dose.dataset.seletor = "ficha-dose";
    barra.append(montar, dose);
    raiz.append(barra);
    if (!dados.sincronizado) {
      raiz.append(el("p", "O caixa desta loja ainda não recebe composição e escolhas daqui. Atualize o programa da loja "
        + "e abra o caixa uma vez; depois esta tela libera.", "aviso"));
      montar.disabled = true;
      dose.disabled = true;
    }
    const linhas = (dados.linhas || []).filter((l) => !l.fardo);
    if (!linhas.length) { raiz.append(el("p", "Nenhum produto com composição ou escolhas ainda.", "vazio cartao")); return raiz; }
    const lista = el("ul", null, "lista");
    linhas.forEach((l) => {
      const li = el("li");
      const principal = el("div", null, "principal");
      principal.append(el("strong", l.nome));
      if ((l.itens || []).length) principal.append(el("span", "Baixa sempre: " + textoItens(l.itens), "suave"));
      if ((l.grupos || []).length) principal.append(el("span", " Pergunta: " + textoGrupos(l.grupos), "suave"));
      const acoes = el("div", null, "acoes");
      const editar = botaoSimples("Editar", () => abrirFicha(l));
      const copiar = botaoSimples("Copiar para outros", () => abrirCopiaDaFicha(l));
      editar.disabled = !dados.sincronizado;
      copiar.disabled = !dados.sincronizado;
      acoes.append(editar, copiar);
      li.append(principal, acoes);
      lista.append(li);
    });
    raiz.append(lista);
    return raiz;
  }

  async function escolherProdutoDaFicha(linhas) {
    const { corpo, rodape } = abrirDialogo("Montar um produto");
    corpo.append(el("p", "Carregando os produtos…", "suave"));
    let produtos;
    try { produtos = await produtosAtivos(); } catch (erro) { limpar(corpo).append(el("p", erro.message, "erro")); return; }
    limpar(corpo);
    const busca = el("input");
    busca.setAttribute("list", "ficha-qual");
    busca.placeholder = "Digite o nome e escolha";
    busca.dataset.seletor = "ficha-qual";
    corpo.append(listaDeProdutos(produtos, "ficha-qual"), campoRotulado("Qual produto você quer montar?", busca));
    const erro = el("p", "", "erro");
    corpo.append(erro);
    rodape.append(botaoSimples("Continuar", () => {
      const produto = produtos.find((p) => p.nome === busca.value.trim());
      if (!produto) { erro.textContent = "Escolha um produto da lista."; return; }
      const atual = linhas.find((l) => l.id === produto.id);
      abrirFicha(atual || { id: produto.id, nome: produto.nome, itens: [], grupos: [] }, produtos);
    }, "principal"));
    busca.focus();
  }

  async function abrirFicha(linha, carregados) {
    const { corpo, rodape } = abrirDialogo("Composição: " + linha.nome);
    let produtos = carregados;
    if (!produtos) {
      corpo.append(el("p", "Carregando os produtos…", "suave"));
      try { produtos = await produtosAtivos(); } catch (erro) { limpar(corpo).append(el("p", erro.message, "erro")); return; }
      limpar(corpo);
    }
    produtos = produtos.filter((p) => p.id !== linha.id);
    const porId = new Map(produtos.map((p) => [p.id, p]));
    const porNome = new Map(produtos.map((p) => [p.nome, p]));
    corpo.append(listaDeProdutos(produtos, "ficha-produtos"));
    const itens = (linha.itens || []).map((i) => ({ produto_id: i.produto_id, nome: i.nome, quantidade: i.quantidade }));
    // No modelo da tela, o texto digitado fica guardado (_preco, _estoque, _qtd) e só vira número ao enviar.
    const grupos = (linha.grupos || []).map((g) => ({
      id: g.id, nome: g.nome, minimo: g.minimo, maximo: g.maximo,
      opcoes: (g.opcoes || []).map((o) => {
        const ligado = o.produto_id ? ((porId.get(o.produto_id) || {}).nome || "produto " + o.produto_id) : "";
        return { id: o.id, nome: o.nome, _preco: o.preco_cent ? reais(o.preco_cent) : "", _estoque: ligado,
          _qtd: quantidadeTexto(o.quantidade || 1), _original: o.produto_id ? { nome: ligado, id: o.produto_id } : null };
      }),
    }));
    const erro = el("p", "", "erro");

    // ---- o que sai do estoque em toda venda
    corpo.append(el("h3", "Sai do estoque em toda venda"));
    corpo.append(el("p", "Dose: a fração da garrafa (50 ml de 1 litro = 0,05). Combo: cada item e a quantidade.", "suave"));
    const itensUl = el("ul", null, "lista");
    const busca = el("input");
    busca.setAttribute("list", "ficha-produtos");
    busca.placeholder = "Produto que sai junto";
    busca.dataset.seletor = "ficha-item";
    const qtd = el("input");
    qtd.value = "1";
    qtd.inputMode = "decimal";
    qtd.className = "qtd-combo";
    qtd.setAttribute("aria-label", "Quantidade");
    qtd.dataset.seletor = "ficha-item-qtd";
    const pintarItens = () => {
      limpar(itensUl);
      itens.forEach((item, posicao) => {
        const li = el("li");
        li.append(el("span", item.nome, "principal"));
        const campo = el("input");
        campo.value = quantidadeTexto(item.quantidade);
        campo.inputMode = "decimal";
        campo.className = "qtd-combo";
        campo.setAttribute("aria-label", "Quantidade de " + item.nome);
        campo.addEventListener("change", () => {
          const valor = paraNumero(campo.value);
          if (valor && valor > 0) item.quantidade = valor; else campo.value = quantidadeTexto(item.quantidade);
        });
        li.append(campo, botaoSimples("Tirar", () => { itens.splice(posicao, 1); pintarItens(); }));
        itensUl.append(li);
      });
    };
    const incluir = botaoSimples("Incluir", () => {
      erro.textContent = "";
      const escolhido = porNome.get(busca.value.trim());
      const quantidade = paraNumero(qtd.value);
      if (!escolhido) { erro.textContent = "Escolha na lista o produto que sai do estoque."; return; }
      if (!quantidade || quantidade <= 0) { erro.textContent = "Quantidade inválida."; return; }
      if (itens.some((i) => i.produto_id === escolhido.id)) { erro.textContent = "Esse produto já está na lista: mude a quantidade dele."; return; }
      itens.push({ produto_id: escolhido.id, nome: escolhido.nome, quantidade: quantidade });
      busca.value = "";
      qtd.value = "1";
      pintarItens();
    });
    incluir.dataset.seletor = "ficha-item-incluir";
    const linhaBusca = el("div", null, "linha-combo");
    linhaBusca.append(busca, qtd, incluir);
    corpo.append(itensUl, linhaBusca);

    // ---- o que o caixa pergunta
    corpo.append(el("h3", "O caixa pergunta na venda"));
    corpo.append(el("p", "Ex.: pergunta Energético, com as opções que o cliente pode levar. A opção ligada a um produto dá "
      + "baixa nele quando é escolhida.", "suave"));
    const gruposDiv = el("div", null, "ficha-grupos");
    const pintarGrupos = () => {
      limpar(gruposDiv);
      grupos.forEach((g, gi) => {
        const caixa = el("fieldset", null, "ficha-grupo");
        caixa.append(el("legend", "Pergunta " + (gi + 1)));
        const nome = el("input");
        nome.value = g.nome;
        nome.maxLength = 60;
        nome.placeholder = "Ex.: Energético";
        nome.dataset.seletor = "ficha-pergunta";
        nome.addEventListener("input", () => { g.nome = nome.value; });
        const limite = (rotulo, chave) => {
          const campo = el("input");
          campo.type = "number";
          campo.min = "0";
          campo.max = "20";
          campo.value = String(g[chave]);
          campo.addEventListener("input", () => { g[chave] = parseInt(campo.value, 10); });
          return campoRotulado(rotulo, campo);
        };
        const limites = el("div", null, "linha-combo");
        limites.append(limite("Mínimo (0 = livre)", "minimo"), limite("Máximo de escolhas", "maximo"));
        caixa.append(campoRotulado("Nome (o caixa vê na venda)", nome), limites);
        g.opcoes.forEach((o, oi) => {
          const linhaOpcao = el("div", null, "ficha-opcao");
          const texto = (chave, dica, rotulo) => {
            const campo = el("input");
            campo.value = o[chave] || "";
            campo.placeholder = dica;
            campo.setAttribute("aria-label", rotulo + " da opção " + (oi + 1));
            campo.addEventListener("input", () => { o[chave] = campo.value; });
            return campo;
          };
          const nomeOpcao = texto("nome", "Opção", "Nome");
          nomeOpcao.maxLength = 60;
          nomeOpcao.dataset.seletor = "ficha-opcao-nome";
          const preco = texto("_preco", "0,00", "Preço a mais");
          preco.inputMode = "decimal";
          const estoque = texto("_estoque", "Digite o nome e escolha", "Produto do estoque");
          estoque.setAttribute("list", "ficha-produtos");
          estoque.dataset.seletor = "ficha-opcao-estoque";
          estoque.addEventListener("change", () => {           // escolheu o produto primeiro: a opção já ganha o nome dele
            const produto = porNome.get(estoque.value.trim());
            if (produto && !o.nome.trim()) { o.nome = nomeDeOpcao(produto.nome); nomeOpcao.value = o.nome; }
          });
          const quanto = texto("_qtd", "1", "Quantidade baixada");
          quanto.inputMode = "decimal";
          const numeros = el("div", null, "linha-combo");
          numeros.append(campoRotulado("Qtd. baixada", quanto), campoRotulado("A mais (R$)", preco),
            botaoSimples("Tirar", () => { g.opcoes.splice(oi, 1); pintarGrupos(); }));
          linhaOpcao.append(campoRotulado("Opção " + (oi + 1), nomeOpcao),
            campoRotulado("Dá baixa no estoque de (opcional)", estoque), numeros);
          caixa.append(linhaOpcao);
        });
        const acoes = el("div", null, "linha-combo");
        const mais = botaoSimples("Adicionar opção", () => {
          g.opcoes.push({ id: novoId(), nome: "", _preco: "", _estoque: "", _qtd: "1", _original: null });
          pintarGrupos();
        });
        mais.dataset.seletor = "ficha-opcao-nova";
        acoes.append(mais, botaoSimples("Remover pergunta", () => { grupos.splice(gi, 1); pintarGrupos(); }, "perigo"));
        caixa.append(acoes);
        gruposDiv.append(caixa);
      });
    };
    const novaPergunta = botaoSimples("Adicionar pergunta", () => {
      grupos.push({ id: novoId(), nome: "", minimo: 1, maximo: 1, opcoes: [] });
      pintarGrupos();
    });
    novaPergunta.dataset.seletor = "ficha-pergunta-nova";
    corpo.append(gruposDiv, novaPergunta, erro);

    const montarGrupos = () => grupos.map((g) => {
      const nome = (g.nome || "").trim();
      if (!nome) throw new Error("Dê um nome a cada pergunta.");
      if (!g.opcoes.length) throw new Error(nome + ": inclua pelo menos uma opção.");
      if (!(g.minimo >= 0 && g.minimo <= g.maximo && g.maximo <= 20 && g.minimo <= g.opcoes.length)) {
        throw new Error(nome + ": confira o mínimo e o máximo de escolhas.");
      }
      const opcoes = g.opcoes.map((o) => {
        const rotulo = (o.nome || "").trim();
        if (!rotulo) throw new Error(nome + ": dê um nome a cada opção.");
        const preco = (o._preco || "").trim() ? paraCentavos(o._preco) : 0;
        if (preco === null || preco < 0) throw new Error(nome + " › " + rotulo + ": preço inválido.");
        const opcao = { id: o.id, nome: rotulo, preco_cent: preco };
        const ligado = (o._estoque || "").trim();
        if (ligado) {
          // O produto que já estava ligado continua valendo mesmo fora da lista de ativos; trocar exige um da lista.
          const produto = o._original && o._original.nome === ligado ? { id: o._original.id } : porNome.get(ligado);
          if (!produto) throw new Error(nome + " › " + rotulo + ": escolha o produto do estoque na lista ou deixe em branco.");
          const quantidade = paraNumero(o._qtd || "1");
          if (!quantidade || quantidade <= 0) throw new Error(nome + " › " + rotulo + ": quantidade baixada inválida.");
          opcao.produto_id = produto.id;
          opcao.quantidade = quantidade;
        }
        return opcao;
      });
      return { id: g.id, nome: nome, minimo: g.minimo, maximo: g.maximo, opcoes: opcoes };
    });
    const salvar = botaoSimples("Enviar ao caixa", () => enviarDoDialogo(salvar, async () => {
      const novos = montarGrupos();
      await pedir("produto.ficha", {
        produto_id: linha.id, grupos: novos,
        itens: itens.map((i) => ({ produto_id: i.produto_id, quantidade: i.quantidade })),
      }, "Composição: " + linha.nome + (itens.length ? " (" + textoItens(itens) + ")" : "")
        + (novos.length ? " · pergunta " + novos.map((g) => g.nome).join(", ") : ""));
    }), "principal");
    salvar.dataset.seletor = "ficha-salvar";
    rodape.append(salvar);
    pintarItens();
    pintarGrupos();
  }

  async function abrirNovaDose(linhas) {
    const { corpo, rodape } = abrirDialogo("Criar dose");
    corpo.append(el("p", "Carregando os produtos…", "suave"));
    let produtos;
    try { produtos = await produtosAtivos(); } catch (erro) { limpar(corpo).append(el("p", erro.message, "erro")); return; }
    limpar(corpo);
    corpo.append(el("p", "A dose vira um produto novo. Vender 1 dose tira a fração da garrafa do estoque.", "suave"));
    const garrafa = el("input");
    garrafa.setAttribute("list", "dose-garrafas");
    garrafa.placeholder = "Digite o nome e escolha";
    garrafa.dataset.seletor = "dose-garrafa";
    const inteiro = (valor) => { const c = el("input"); c.type = "number"; c.min = "1"; c.value = String(valor); c.inputMode = "numeric"; return c; };
    const volume = inteiro(1000);
    const dose = inteiro(50);
    const nome = el("input");
    nome.maxLength = 50;
    let nomeMexido = false;
    nome.addEventListener("input", () => { nomeMexido = true; });
    const preco = el("input");
    preco.inputMode = "decimal";
    preco.placeholder = "0,00";
    preco.dataset.seletor = "dose-preco";
    const copiar = el("select");
    const semPerguntas = el("option", "Sem perguntas");
    semPerguntas.value = "";
    copiar.append(semPerguntas);
    linhas.filter((l) => (l.grupos || []).length).forEach((l) => {
      const o = el("option", "As mesmas de " + l.nome);
      o.value = String(l.id);
      copiar.append(o);
    });
    const conta = el("p", "", "suave");
    const fazerConta = () => {
      const v = parseInt(volume.value, 10), d = parseInt(dose.value, 10);
      conta.textContent = v > 0 && d > 0 && d <= v ? Math.floor(v / d) + " doses por garrafa" : "";
    };
    garrafa.addEventListener("change", () => {
      const produto = produtos.find((p) => p.nome === garrafa.value.trim());
      if (!produto) return;
      const ml = volumeDoNome(produto.nome);
      if (ml) volume.value = String(ml);
      if (!nomeMexido) nome.value = ("DOSE " + produto.nome).slice(0, 50);
      fazerConta();
    });
    volume.addEventListener("input", fazerConta);
    dose.addEventListener("input", fazerConta);
    corpo.append(listaDeProdutos(produtos, "dose-garrafas"), campoRotulado("Garrafa", garrafa),
      campoRotulado("Conteúdo da garrafa (ml)", volume), campoRotulado("Tamanho da dose (ml)", dose),
      campoRotulado("Nome da dose", nome), campoRotulado("Preço da dose (R$)", preco),
      campoRotulado("Perguntas na venda (energético etc.)", copiar), conta);
    const salvar = botaoSimples("Enviar ao caixa", () => enviarDoDialogo(salvar, async () => {
      const produto = produtos.find((p) => p.nome === garrafa.value.trim());
      const v = parseInt(volume.value, 10), d = parseInt(dose.value, 10), valor = paraCentavos(preco.value);
      if (!produto) throw new Error("Escolha a garrafa na lista.");
      if (!(v >= 50 && v <= 50000)) throw new Error("Informe quantos ml tem a garrafa (de 50 a 50.000).");
      if (!(d >= 5 && d <= Math.floor(v / 2))) throw new Error("Informe quantos ml tem a dose (no mínimo 5 e no máximo metade da garrafa).");
      if (!valor || valor <= 0) throw new Error("Informe o preço da dose.");
      const pedido = { garrafa_id: produto.id, volume_ml: v, dose_ml: d, preco_cent: valor,
        nome: (nome.value.trim() || "DOSE " + produto.nome).toUpperCase().slice(0, 50) };
      if (copiar.value) pedido.copiar_escolhas_de = parseInt(copiar.value, 10);
      await pedir("produto.dose", pedido, "Dose: " + pedido.nome + " (" + d + " ml de " + produto.nome + ")");
    }), "principal");
    salvar.dataset.seletor = "dose-salvar";
    rodape.append(salvar);
    fazerConta();
    garrafa.focus();
  }

  async function abrirCopiaDaFicha(linha) {
    const { corpo, rodape } = abrirDialogo("Copiar de " + linha.nome);
    corpo.append(el("p", "Carregando os produtos…", "suave"));
    let produtos;
    try { produtos = (await produtosAtivos()).filter((p) => p.id !== linha.id); }
    catch (erro) { limpar(corpo).append(el("p", erro.message, "erro")); return; }
    limpar(corpo);
    corpo.append(el("p", "Marque os produtos que vão ficar iguais a este. O que eles tinham é trocado.", "suave"));
    const marca = (rotulo, marcado) => {
      const caixa = el("input");
      caixa.type = "checkbox";
      caixa.checked = marcado;
      const l = el("label", null, "campo sn");
      l.append(caixa, el("span", rotulo));
      corpo.append(l);
      return caixa;
    };
    const escolhas = marca("Copiar as perguntas do caixa (escolhas)", true);
    const composicao = marca("Copiar também o que sai do estoque em toda venda", false);
    const filtro = el("input");
    filtro.placeholder = "Filtrar pelo nome. Ex.: DOSE";
    filtro.dataset.seletor = "copia-filtro";
    corpo.append(campoRotulado("Produtos que recebem a cópia", filtro));
    const lista = el("div", null, "copia-lista");
    const caixas = produtos.map((p) => {
      const caixa = el("input");
      caixa.type = "checkbox";
      const l = el("label", null, "campo sn");
      l.append(caixa, el("span", p.nome));
      lista.append(l);
      return { produto: p, caixa: caixa, linha: l };
    });
    filtro.addEventListener("input", () => {
      const termo = filtro.value.trim().toLowerCase();
      caixas.forEach((c) => { c.linha.hidden = !!termo && !c.produto.nome.toLowerCase().includes(termo); });
    });
    const todos = botaoSimples("Marcar os que aparecem", () => caixas.forEach((c) => { if (!c.linha.hidden) c.caixa.checked = true; }));
    todos.dataset.seletor = "copia-todos";
    corpo.append(todos, lista);
    const salvar = botaoSimples("Enviar ao caixa", () => enviarDoDialogo(salvar, async () => {
      const destinos = caixas.filter((c) => c.caixa.checked).map((c) => c.produto.id);
      if (!destinos.length) throw new Error("Marque pelo menos um produto.");
      if (destinos.length > 200) throw new Error("Marque até 200 produtos por vez.");
      if (!escolhas.checked && !composicao.checked) throw new Error("Escolha o que copiar.");
      await pedir("produto.copiar_ficha", { origem_id: linha.id, destinos: destinos, escolhas: escolhas.checked,
        composicao: composicao.checked }, "Copiar composição de " + linha.nome + " para " + destinos.length + " produto(s)");
    }), "principal");
    salvar.dataset.seletor = "copia-salvar";
    rodape.append(salvar);
  }

  // ---------------------------------------------------------------- contagem pelo celular
  /** A câmera do celular lê o código de barras; cada leitura soma 1 no produto. Nada muda no estoque até o dono
   *  conferir (contado x sistema) e tocar em Aplicar. A contagem em andamento fica guardada neste aparelho. */
  const FORMATOS_BARRAS = ["ean_13", "ean_8", "upc_a", "upc_e", "code_128", "code_39", "itf"];
  function chaveContagem() { return "willpdv.contagem." + estado.base; }
  function lerContagem() {
    try {
      const salvo = JSON.parse(localStorage.getItem(chaveContagem()) || "{}");
      return { itens: salvo.itens && typeof salvo.itens === "object" ? salvo.itens : {},
        fora: Array.isArray(salvo.fora) ? salvo.fora.filter((c) => typeof c === "string").slice(0, 200) : [] };
    } catch (_) { return { itens: {}, fora: [] }; }
  }
  function guardarContagem(contagem) {
    try { localStorage.setItem(chaveContagem(), JSON.stringify(contagem)); } catch (_) { /* sem espaço: segue na memória */ }
  }
  function limparCodigo(texto) { return String(texto || "").replace(/\s+/g, "").slice(0, 40); }
  function sinalDeLeitura(achou) {
    try { if (navigator.vibrate) navigator.vibrate(achou ? 60 : [60, 80, 60]); } catch (_) { /* sem vibração */ }
    try {
      const Audio = window.AudioContext || window.webkitAudioContext;
      if (!Audio) return;
      sinalDeLeitura.ctx = sinalDeLeitura.ctx || new Audio();
      const ctx = sinalDeLeitura.ctx, som = ctx.createOscillator(), volume = ctx.createGain();
      som.frequency.value = achou ? 1250 : 380;
      volume.gain.value = 0.12;
      som.connect(volume); volume.connect(ctx.destination);
      som.start(); som.stop(ctx.currentTime + (achou ? 0.09 : 0.22));
    } catch (_) { /* sem som */ }
  }

  async function telaContagem() {
    const dados = await api("/contagem/produtos");
    const produtos = dados.produtos || [];
    const limite = dados.limite || 250;
    const porId = new Map(produtos.map((p) => [String(p.id), p]));
    const porCodigo = new Map();
    produtos.forEach((p) => { if (p.codigo) porCodigo.set(p.codigo, p); });
    produtos.forEach((p) => { if (p.barras) porCodigo.set(p.barras, p); });        // o código de barras ganha do código
    const contagem = lerContagem();
    Object.keys(contagem.itens).forEach((id) => { if (!porId.has(id)) delete contagem.itens[id]; });
    contagem.fora = contagem.fora.filter((c) => !porCodigo.has(c));               // já foi cadastrado: sai da lista

    const raiz = el("section", null, "contagem");
    raiz.append(el("h1", "Contagem pelo celular"));
    raiz.append(el("p", "Aponte a câmera para o código de barras: cada leitura soma 1. Ajuste a quantidade na lista. " +
      "O estoque só muda quando você conferir e tocar em Aplicar.", "suave"));
    raiz.append(el("p", produtos.length + " produtos" + (dados.atualizado_em ? " · caixa enviou em " + quando(dados.atualizado_em) : ""), "suave"));

    // ---- leitor
    const leitor = el("div", null, "contagem-leitor");
    const video = el("video");
    video.setAttribute("playsinline", "");
    video.muted = true;
    video.hidden = true;
    const botaoCamera = el("button", "Ligar a câmera", "botao");
    botaoCamera.type = "button";
    const avisoCamera = el("p", "", "suave");
    const linhaCodigo = el("form", null, "barra");
    const campoCodigo = el("input");
    campoCodigo.type = "text";
    campoCodigo.inputMode = "numeric";
    campoCodigo.autocomplete = "off";
    campoCodigo.placeholder = "Ou digite o código";
    campoCodigo.setAttribute("aria-label", "Código de barras ou código do produto");
    const botaoLancar = el("button", "Lançar", "botao secundario");
    botaoLancar.type = "submit";
    linhaCodigo.append(campoCodigo, botaoLancar);
    const ultimo = el("p", "", "contagem-ultimo");
    ultimo.setAttribute("role", "status");
    leitor.append(video, botaoCamera, avisoCamera, linhaCodigo, ultimo);
    raiz.append(leitor);

    const areaContados = el("div");
    const areaFora = el("div");
    const areaConferencia = el("div");
    raiz.append(areaContados, areaFora, areaConferencia);

    function lancar(codigoLido, quantidade) {
      const codigo = limparCodigo(codigoLido);
      if (!codigo) return;
      const produto = porCodigo.get(codigo);
      if (!produto) {
        if (!contagem.fora.includes(codigo)) contagem.fora.unshift(codigo);
        ultimo.textContent = "Código " + codigo + " não está cadastrado. Ficou na lista para a IA cadastrar.";
        ultimo.dataset.tipo = "fora";
        sinalDeLeitura(false);
      } else {
        const id = String(produto.id);
        contagem.itens[id] = Math.round(((Number(contagem.itens[id]) || 0) + (quantidade || 1)) * 10000) / 10000;
        ultimo.textContent = produto.nome + ": " + numero(contagem.itens[id]);
        ultimo.dataset.tipo = "ok";
        sinalDeLeitura(true);
      }
      guardarContagem(contagem);
      desenhar();
    }
    linhaCodigo.addEventListener("submit", (ev) => {
      ev.preventDefault();
      lancar(campoCodigo.value);
      campoCodigo.value = "";
    });

    // ---- câmera (BarcodeDetector do navegador; sem ele, digita ou usa um leitor ligado ao celular)
    let fluxo = null, relogio = 0, ultimoLido = "", ultimoQuando = 0;
    function desligarCamera() {
      clearTimeout(relogio);
      if (fluxo) fluxo.getTracks().forEach((t) => t.stop());
      fluxo = null;
      video.hidden = true;
      botaoCamera.textContent = "Ligar a câmera";
    }
    async function ligarCamera() {
      avisoCamera.textContent = "";
      if (!("BarcodeDetector" in window) || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        avisoCamera.textContent = "Este navegador não lê código de barras pela câmera. Abra no Chrome do celular ou digite o código.";
        return;
      }
      let detector;
      try {
        const aceitos = await window.BarcodeDetector.getSupportedFormats();
        detector = new window.BarcodeDetector({ formats: FORMATOS_BARRAS.filter((f) => aceitos.includes(f)) });
        fluxo = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } }, audio: false });
      } catch (_) {
        avisoCamera.textContent = "Não consegui abrir a câmera. Libere a câmera para este site no navegador e tente de novo.";
        return;
      }
      video.srcObject = fluxo;
      video.hidden = false;
      botaoCamera.textContent = "Desligar a câmera";
      try { await video.play(); } catch (_) { /* o navegador toca sozinho */ }
      const olhar = async () => {
        if (!fluxo) return;
        try {
          const achados = video.readyState >= 2 ? await detector.detect(video) : [];
          const codigo = achados.length ? limparCodigo(achados[0].rawValue) : "";
          const agora = Date.now();
          // O mesmo código parado na frente da câmera só conta de novo depois de 2 s: evita somar sem querer.
          if (codigo && (codigo !== ultimoLido || agora - ultimoQuando > 2000)) {
            ultimoLido = codigo;
            ultimoQuando = agora;
            lancar(codigo);
          } else if (codigo) ultimoQuando = agora;
        } catch (_) { /* quadro ruim: tenta o próximo */ }
        relogio = setTimeout(olhar, 200);
      };
      olhar();
    }
    botaoCamera.addEventListener("click", () => { if (fluxo) desligarCamera(); else ligarCamera(); });
    estado.aoSair = desligarCamera;

    // ---- listas
    function botaoDaLinha(texto, acao, classe) {
      const b = el("button", texto, "botao pequeno " + (classe || "secundario"));
      b.type = "button";
      b.addEventListener("click", acao);
      return b;
    }
    async function pedirCadastro(codigos) {
      let pedido;
      if (codigos.length === 1) {
        let nome = "";
        if (/^\d{8,14}$/.test(codigos[0])) {
          try { nome = ((await api("/codigo-barras/" + codigos[0])) || {}).nome || ""; } catch (_) { /* sem sugestão */ }
        }
        pedido = "Cadastre um produto novo com o código de barras " + codigos[0] + ". Nome: " + nome + (nome ? "." : "") +
          " Preço de venda: R$ ";
      } else {
        pedido = "Cadastre estes produtos novos pelos códigos de barras lidos na contagem (vou dizer nome e preço de cada um): " +
          codigos.join(", ") + ". ";
      }
      if (window.CopilotoWill && window.CopilotoWill.escrever && window.CopilotoWill.escrever(pedido)) return;
      recado("A IA do caixa não está ligada nesta loja. Cadastre pelo menu Produtos, com o código " + codigos[0] + ".");
    }
    function desenhar() {
      limpar(areaContados);
      limpar(areaFora);
      limpar(areaConferencia);
      const ids = Object.keys(contagem.itens);
      areaContados.append(el("h2", "Contados (" + ids.length + ")"));
      if (!ids.length) areaContados.append(el("p", "Nenhum produto contado ainda.", "vazio"));
      else {
        const lista = el("ul", null, "contagem-lista");
        ids.map((id) => porId.get(id)).sort((a, b) => a.nome.localeCompare(b.nome, "pt-BR")).forEach((p) => {
          const id = String(p.id);
          const item = el("li");
          const nome = el("span", p.nome, "contagem-nome");
          const campo = el("input");
          campo.type = "text";
          campo.inputMode = "decimal";
          campo.value = String(contagem.itens[id]).replace(".", ",");
          campo.setAttribute("aria-label", "Quantidade contada de " + p.nome);
          campo.addEventListener("change", () => {
            const valor = paraNumero(campo.value);
            if (valor === null || valor < 0) { campo.value = String(contagem.itens[id]).replace(".", ","); return; }
            contagem.itens[id] = valor;
            guardarContagem(contagem);
            desenhar();
          });
          item.append(nome, campo, botaoDaLinha("Tirar", () => { delete contagem.itens[id]; guardarContagem(contagem); desenhar(); }, "perigo"));
          lista.append(item);
        });
        areaContados.append(lista);
      }
      if (contagem.fora.length) {
        areaFora.append(el("h2", "Não cadastrados (" + contagem.fora.length + ")"));
        areaFora.append(el("p", "A IA abre com o código de barras já escrito. Você completa nome e preço, ela mostra a proposta " +
          "e só cadastra quando você confirmar. Depois que o caixa aplicar, toque em Atualizar e leia o produto de novo.", "suave"));
        const lista = el("ul", null, "contagem-lista");
        contagem.fora.forEach((codigo) => {
          const item = el("li");
          item.append(el("span", codigo, "contagem-nome"),
            botaoDaLinha("Cadastrar com a IA", () => pedirCadastro([codigo])),
            botaoDaLinha("Tirar", () => { contagem.fora = contagem.fora.filter((c) => c !== codigo); guardarContagem(contagem); desenhar(); }, "perigo"));
          lista.append(item);
        });
        areaFora.append(lista);
        if (contagem.fora.length > 1) areaFora.append(botaoDaLinha("Mandar todos para a IA", () => pedirCadastro(contagem.fora.slice(0, 30))));
      }
      if (!ids.length) return;
      const rodape = el("div", null, "contagem-acoes");
      const conferir = el("button", "Conferir a contagem", "botao");
      conferir.type = "button";
      conferir.addEventListener("click", mostrarConferencia);
      rodape.append(conferir, botaoDaLinha("Apagar a contagem", () => {
        if (!window.confirm("Apagar a contagem deste aparelho? O estoque não muda.")) return;
        contagem.itens = {};
        guardarContagem(contagem);
        desenhar();
      }, "perigo"));
      areaConferencia.append(rodape);
    }
    function mostrarConferencia() {
      desligarCamera();
      limpar(areaConferencia);
      const linhas = Object.keys(contagem.itens).map((id) => {
        const p = porId.get(id);
        return { p: p, contado: Number(contagem.itens[id]) || 0, diferenca: Math.round(((Number(contagem.itens[id]) || 0) - p.estoque) * 10000) / 10000 };
      }).sort((a, b) => Math.abs(b.diferenca) - Math.abs(a.diferenca) || a.p.nome.localeCompare(b.p.nome, "pt-BR"));
      const comDiferenca = linhas.filter((l) => l.diferenca !== 0).length;
      areaConferencia.append(el("h2", "Conferência"));
      areaConferencia.append(el("p", linhas.length + " produtos contados, " + comDiferenca + " com diferença. " +
        "O que você não contou fica como está.", "suave"));
      const rolagem = el("div", null, "tabela-rolagem");
      const tabela = el("table");
      const cabeca = el("tr");
      [["Produto", ""], ["Sistema", "numero"], ["Contado", "numero"], ["Diferença", "numero"]].forEach(([t, c]) => cabeca.append(el("th", t, c)));
      const thead = el("thead");
      thead.append(cabeca);
      const corpo = el("tbody");
      linhas.forEach((l) => {
        const tr = el("tr");
        tr.append(el("td", l.p.nome), el("td", numero(l.p.estoque), "numero"), el("td", numero(l.contado), "numero"),
          el("td", (l.diferenca > 0 ? "+" : "") + numero(l.diferenca), "numero " + (l.diferenca < 0 ? "falta" : l.diferenca > 0 ? "sobra" : "")));
        corpo.append(tr);
      });
      tabela.append(thead, corpo);
      rolagem.append(tabela);
      areaConferencia.append(rolagem);
      const aviso = el("p", "", "aviso");
      const acoes = el("div", null, "contagem-acoes");
      const aplicar = el("button", "Aplicar no estoque", "botao");
      aplicar.type = "button";
      aplicar.addEventListener("click", async () => {
        if (!window.confirm("Aplicar a contagem de " + linhas.length + " produtos? O estoque de cada um passa a ser o que você contou.")) return;
        aplicar.disabled = true;
        aviso.textContent = "";
        let enviados = 0;
        try {
          // Em lotes: o que já foi para a fila sai da contagem, então repetir não manda duas vezes.
          while (Object.keys(contagem.itens).length) {
            const lote = Object.keys(contagem.itens).slice(0, limite);
            await api("/contagem", "POST", { descricao: "Contagem pelo celular " + dataBr(hoje()),
              itens: lote.map((id) => ({ produto_id: porId.get(id).id, quantidade: Number(contagem.itens[id]) || 0, nome: porId.get(id).nome })) });
            lote.forEach((id) => { delete contagem.itens[id]; });
            guardarContagem(contagem);
            enviados += lote.length;
          }
          recado("Contagem de " + enviados + " produtos enviada. O caixa aplica na próxima sincronização.");
          await atualizarContador();
          await abrir("alteracoes");
        } catch (erro) {
          aviso.textContent = (enviados ? enviados + " produtos já foram enviados. " : "") + erro.message;
          aplicar.disabled = false;
          if (enviados) desenhar();
        }
      });
      acoes.append(aplicar, botaoDaLinha("Voltar a contar", desenhar));
      areaConferencia.append(aviso, acoes);
      areaConferencia.scrollIntoView({ block: "start" });
    }
    desenhar();
    return raiz;
  }

  function apiCopiloto(caminho, metodo, corpo) {
    return api(caminho, metodo, corpo, estado.base.replace(/\/retaguarda$/, "/copiloto"));
  }
  function montarCopiloto() {
    if (!window.CopilotoWill) return;
    window.CopilotoWill.montar({
      chave: estado.base,
      // Sem corpo é consulta (GET); com corpo é pedido (POST). A conversa, as conversas guardadas e o Confirmar usam a mesma função.
      api: (caminho, corpo) => apiCopiloto(caminho, corpo === undefined ? undefined : "POST", corpo),
      aoConfirmar: () => recado("Alteração do copiloto enviada. O caixa aplica na próxima sincronização."),
    });
  }
  function apiCentral(caminho, metodo, corpo) {
    return api(caminho, metodo, corpo, "/v1/fornecedor/servicos");
  }
  function botaoPequeno(texto, acao, classe) {
    const b = el("button", texto, "botao pequeno " + (classe || "secundario"));
    b.type = "button";
    b.addEventListener("click", async () => {
      b.disabled = true;
      try { await acao(); } catch (erro) { recado(erro.message); } finally { b.disabled = false; }
    });
    return b;
  }
  async function copiar(texto) {
    try { await navigator.clipboard.writeText(texto); recado("Copiado."); }
    catch (_) { recado("Não consegui copiar: selecione o texto e copie."); }
  }
  async function oferecerCobranca(area, quantidade) {
    // Depois de um envio: lança a implantação (preço fixo) ou o cadastro por produto com um clique.
    let tabela;
    try { tabela = await apiCentral("/precos"); } catch (_) { return; }
    const opcoes = tabela.precos.filter((p) => /implanta|cadastr/i.test(p.descricao));
    if (!opcoes.length) {
      area.append(el("p", "Dica: cadastre em Serviços cobrados um preço de \"Implantação\" ou \"Cadastro por produto\" " +
        "para lançar a cobrança com um clique depois de cada envio.", "suave"));
      return;
    }
    const caixa = el("div", null, "cartao");
    caixa.append(el("strong", "Cobrar este serviço?"));
    opcoes.forEach((p) => {
      const q = p.por_unidade ? quantidade : 1;
      const descricao = p.por_unidade ? p.descricao + " (" + q + " × " + dinheiro(p.valor_cent) + ")" : p.descricao;
      caixa.append(botaoPequeno("Lançar " + descricao + " · " + dinheiro(p.valor_cent * q), async () => {
        await api("/servicos", "POST", { descricao: descricao, valor_cent: p.valor_cent * q });
        recado("Serviço lançado. Cobre pelo Pix em Serviços cobrados.");
        caixa.remove();
      }, ""));
    });
    area.append(caixa);
  }
  async function telaServicos() {
    const [dados, tabela] = await Promise.all([api("/servicos"), apiCentral("/precos")]);
    const raiz = el("section");
    raiz.append(el("h1", "Serviços cobrados desta loja"));
    raiz.append(el("p", "Cadastros em massa e ajustes feitos por você, cobrados à parte da mensalidade. A receber: " +
      dinheiro(dados.a_receber_cent) + ".", "suave"));

    // lançar: da tabela de preços (com quantidade) ou avulso
    const form = el("div", null, "cartao");
    form.append(el("h2", "Lançar serviço"));
    const escolha = el("select");
    escolha.append(new Option("Avulso (digitar)", ""));
    tabela.precos.forEach((p) => escolha.append(new Option(p.descricao + " · " + dinheiro(p.valor_cent) +
      (p.por_unidade ? " cada" : ""), String(p.id))));
    const quantidade = el("input");
    quantidade.placeholder = "Quantidade";
    quantidade.inputMode = "numeric";
    const descricao = el("input");
    descricao.placeholder = "Descrição (ex.: cadastro de 120 produtos da tabacaria)";
    descricao.maxLength = 200;
    const valor = el("input");
    valor.placeholder = "Valor total (R$)";
    valor.inputMode = "decimal";
    function preencher() {
      const p = tabela.precos.find((x) => String(x.id) === escolha.value);
      quantidade.hidden = !(p && p.por_unidade);
      if (!p) return;
      const q = p.por_unidade ? Math.max(parseInt(quantidade.value, 10) || 0, 0) : 1;
      descricao.value = p.por_unidade ? p.descricao + " (" + q + " × " + dinheiro(p.valor_cent) + ")" : p.descricao;
      valor.value = reais(p.valor_cent * q);
    }
    escolha.addEventListener("change", preencher);
    quantidade.addEventListener("input", preencher);
    quantidade.hidden = true;
    const lancar = botaoPequeno("Lançar", async () => {
      const cent = paraCentavos(valor.value);
      if (!descricao.value.trim() || !cent || cent <= 0) { recado("Informe a descrição e o valor."); return; }
      await api("/servicos", "POST", { descricao: descricao.value, valor_cent: cent });
      recarregar();
    }, "");
    form.append(escolha, quantidade, descricao, valor, lancar);
    raiz.append(form);

    // lista
    if (!dados.servicos.length) raiz.append(el("p", "Nenhum serviço lançado ainda.", "vazio cartao"));
    else {
      const lista = el("ul", null, "lista");
      dados.servicos.forEach((sv) => {
        const li = el("li");
        const principal = el("div", null, "principal");
        principal.append(el("strong", sv.descricao),
          el("span", dataBr(sv.criado_em) + (sv.pago_em ? " · pago em " + dataBr(sv.pago_em) :
            sv.pix_copia_cola ? " · Pix enviado, aguardando" : " · a receber"), "suave"));
        li.append(principal, el("span", dinheiro(sv.valor_cent), "valor"));
        if (!sv.pago_em) {
          li.append(botaoPequeno(sv.pix_copia_cola ? "Pix de novo" : "Cobrar no Pix", async () => {
            const r = await api("/servicos/" + sv.id + "/pix", "POST", {});
            await copiar(r.texto);
            if (r.whatsapp) window.open(r.whatsapp, "_blank", "noopener");
            else recado("Pix copiado. A loja não tem WhatsApp no plano: cole na conversa com o dono.");
            recarregar();
          }, ""));
          if (sv.pix_copia_cola) li.append(botaoPequeno("Conferir pagamento", async () => {
            const r = await api("/servicos/" + sv.id + "/conferir", "POST", {});
            recado(r.servico.pago_em ? "Pago! Baixa feita." : "Ainda não foi pago.");
            recarregar();
          }));
          li.append(botaoPequeno("Recebi", async () => { await api("/servicos/" + sv.id + "/pago", "POST", {}); recarregar(); }));
        }
        lista.append(li);
      });
      raiz.append(lista);
    }

    // tabela de preços (vale para todas as lojas)
    const precos = el("div", null, "cartao");
    precos.append(el("h2", "Sua tabela de preços"), el("p", "Vale para todas as lojas. \"Por unidade\" multiplica pela " +
      "quantidade no lançamento (ex.: R$ 1,50 por produto cadastrado).", "suave"));
    const lp = el("ul", null, "lista");
    tabela.precos.forEach((p) => {
      const li = el("li");
      li.append(el("strong", p.descricao), el("span", dinheiro(p.valor_cent) + (p.por_unidade ? " por unidade" : ""), "valor"),
        botaoPequeno("Excluir", async () => { await apiCentral("/precos/" + p.id + "/excluir", "POST", {}); recarregar(); }, "perigo"));
      lp.append(li);
    });
    const nd = el("input"); nd.placeholder = "Serviço (ex.: Cadastro por produto)"; nd.maxLength = 120;
    const nv = el("input"); nv.placeholder = "Valor (R$)"; nv.inputMode = "decimal";
    const nu = el("label"); const caixa = el("input"); caixa.type = "checkbox"; nu.append(caixa, " por unidade");
    precos.append(lp, nd, nv, nu, botaoPequeno("Adicionar preço", async () => {
      const cent = paraCentavos(nv.value);
      if (!nd.value.trim() || !cent || cent <= 0) { recado("Informe o serviço e o valor."); return; }
      await apiCentral("/precos", "POST", { descricao: nd.value, valor_cent: cent, por_unidade: caixa.checked });
      recarregar();
    }, ""));
    raiz.append(precos);
    return raiz;
  }

  // ---------------------------------------------------------------- a logo da loja
  const LIMITE_LOGO_B64 = 400000;           // LIMITE_LOGO_BYTES em backend/retaguarda.py, com folga

  /** Reduz a logo sem perder a transparência: recortada vai em PNG; com fundo, em JPEG (foto em PNG não caberia). */
  function reduzirLogo(arquivo) {
    return new Promise((resolve, reject) => {
      if (!arquivo || !/^image\//.test(arquivo.type || "")) { reject(new Error("Escolha uma imagem (PNG ou JPG).")); return; }
      const leitor = new FileReader();
      const img = new Image();
      leitor.onerror = img.onerror = () => reject(new Error("Esta imagem não abriu. Tente outra."));
      leitor.onload = () => { img.src = leitor.result; };
      img.onload = () => {
        for (const lado of [900, 700, 520, 400, 300]) {
          // Desenho vetorial (SVG) pode vir sem tamanho; e imagem pequena não é esticada.
          const largura = img.naturalWidth || 600;
          const altura = img.naturalHeight || 600;
          const escala = Math.min(1, lado / Math.max(largura, altura));
          const tela = document.createElement("canvas");
          tela.width = Math.max(1, Math.round(largura * escala));
          tela.height = Math.max(1, Math.round(altura * escala));
          const ctx = tela.getContext("2d");
          ctx.drawImage(img, 0, 0, tela.width, tela.height);
          const pontos = ctx.getImageData(0, 0, tela.width, tela.height).data;
          let recortada = false;
          for (let i = 3; i < pontos.length; i += 4) if (pontos[i] < 250) { recortada = true; break; }
          const dataUrl = recortada ? tela.toDataURL("image/png") : tela.toDataURL("image/jpeg", 0.92);
          const b64 = dataUrl.slice(dataUrl.indexOf(",") + 1);
          if (b64.length <= LIMITE_LOGO_B64) { resolve({ dataUrl: dataUrl, b64: b64 }); return; }
        }
        reject(new Error("A imagem ficou grande demais mesmo reduzida. Tente outra."));
      };
      leitor.readAsDataURL(arquivo);
    });
  }

  /** A logo que está valendo no caixa e os botões de trocar e tirar. Vai na hora, sem esperar o Enviar alterações. */
  function blocoLogo() {
    const caixa = el("div", null, "logo-loja");
    const quadro = el("div", null, "logo-quadro");
    const previa = el("img");
    previa.alt = "Logo da loja";
    const vazio = el("span", "Sem logo", "suave");
    const mostrar = (src) => { previa.hidden = !src; vazio.hidden = !!src; if (src) previa.src = src; };
    quadro.append(previa, vazio);
    const lado = el("div", null, "logo-lado");
    lado.append(el("strong", "Logo da loja"));
    // Sem a opção da cor, a loja tem marca exclusiva: nas telas vale a logo da marca.
    const exclusiva = !estado.esquema.config.campos.some((c) => c.chave === "cor_da_casa");
    const situacao = el("small", exclusiva ? "Sai no cupom e no cardápio. Nas telas do caixa vale a marca exclusiva da loja."
      : "Aparece na entrada, no menu e no fundo da venda, e dá a cor do caixa. PNG com fundo transparente fica melhor.");
    const arquivo = el("input");
    arquivo.type = "file";
    arquivo.accept = "image/*";
    arquivo.hidden = true;
    arquivo.dataset.seletor = "logo-arquivo";
    const trocar = el("button", "Escolher imagem", "botao secundario pequeno");
    trocar.type = "button";
    trocar.addEventListener("click", () => arquivo.click());
    const tirar = el("button", "Tirar a logo", "botao secundario pequeno");
    tirar.type = "button";
    const enviar = async (dados, resumo, src, texto) => {
      trocar.disabled = tirar.disabled = true;
      try {
        await pedir("loja.logotipo", dados, resumo);
        estado.esquema.logo = { miniatura: src };
        mostrar(src);
        tirar.hidden = !src;
        situacao.textContent = texto;
        await atualizarContador();
      } catch (erro) { recado(erro.message); }
      trocar.disabled = tirar.disabled = false;
    };
    arquivo.addEventListener("change", async () => {
      try {
        const logo = await reduzirLogo(arquivo.files && arquivo.files[0]);
        await enviar({ origem: "arquivo", imagem_b64: logo.b64 }, "Logo da loja (nova imagem)", logo.dataUrl,
          "Enviada. O caixa troca em instantes, sem reiniciar.");
      } catch (erro) { recado(erro.message); }
      arquivo.value = "";
    });
    tirar.addEventListener("click", () => enviar({ origem: "remover" }, "Logo da loja (retirada)", "",
      "Retirada. O caixa volta a mostrar só o nome da loja."));
    const botoes = el("div", null, "logo-botoes");
    botoes.append(trocar, tirar, arquivo);
    lado.append(situacao, botoes);
    caixa.append(quadro, lado);
    const atual = estado.esquema.logo.miniatura || "";
    mostrar(atual);
    tirar.hidden = !atual;
    return caixa;
  }

  // ---------------------------------------------------------------- configurações
  /** Configurações por assunto, na mesma ordem da tela do caixa (backend/retaguarda.py: com_assuntos). */
  function telaConfig() {
    const config = estado.esquema.config;
    const assuntos = config.assuntos && config.assuntos.length ? config.assuntos.slice()
      : [{ chave: "", titulo: "Todas as opções", resumo: "" }];
    if (config.campos.some((c) => !c.assunto) && config.assuntos) assuntos.push({ chave: "", titulo: "Outras", resumo: "" });
    const raiz = el("section", null, "tela-config");
    raiz.append(el("h1", "Configurações da loja"));
    raiz.append(el("p", "O caixa aplica em instantes. Endereço da nuvem, tokens, e-mail e pastas do computador só mudam no próprio caixa.", "suave"));
    const busca = el("input", null, "config-busca");
    busca.type = "search";
    busca.placeholder = "Procurar uma opção, como gaveta ou senha";
    busca.setAttribute("aria-label", "Procurar uma opção");
    raiz.append(busca);
    const corpo = el("div", null, "config-corpo");
    const menu = el("nav", null, "config-menu");
    menu.setAttribute("aria-label", "Assuntos");
    const area = el("div", null, "config-area");
    corpo.append(menu, area);
    raiz.append(corpo);
    const semAcento = (t) => String(t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
    const salvar = el("button", "Enviar alterações", "botao");
    salvar.type = "button";
    const controles = [];
    const paginas = [];

    const mudancas = () => controles.filter((c) => c.ler() !== c.atual);
    const contar = () => {
      const n = mudancas().length;
      salvar.textContent = !n ? "Enviar alterações" : n === 1 ? "Enviar 1 alteração" : "Enviar " + n + " alterações";
    };

    function opcao(c) {
      const atual = config.valores[c.chave];
      const linha = el("label", null, "opcao" + (c.tipo === "sn" ? " opcao-sn" : c.tipo === "int" || c.tipo === "decimal" ? " opcao-num" : ""));
      const textos = el("span", null, "opcao-textos");
      textos.append(el("strong", c.curto || c.rotulo));
      if (c.ajuda) textos.append(el("small", c.ajuda));
      let entrada;
      const ctl = { chave: c.chave, nome: c.curto || c.rotulo };
      if (c.tipo === "sn") {
        entrada = el("input");
        entrada.type = "checkbox";
        entrada.checked = atual === "S";
        ctl.ler = () => (entrada.checked ? "S" : "N");
        linha.append(entrada, textos);
      } else if (c.tipo === "escolha") {
        entrada = el("select");
        (c.opcoes || []).forEach((o) => entrada.append(new Option(o[1], o[0], false, String(o[0]) === String(atual))));
        if (!(c.opcoes || []).some((o) => String(o[0]) === String(atual))) entrada.selectedIndex = -1;
        ctl.ler = () => (entrada.selectedIndex < 0 ? String(atual === null || atual === undefined ? "" : atual) : entrada.value);
        linha.append(textos, entrada);
      } else {
        entrada = el("input");
        entrada.type = "text";
        if (c.tipo === "int" || c.tipo === "decimal") entrada.inputMode = "decimal";
        entrada.value = atual === null || atual === undefined ? "" : String(atual);
        ctl.ler = () => entrada.value;
        linha.append(textos, entrada);
      }
      ctl.atual = ctl.ler();
      entrada.addEventListener(c.tipo === "sn" || c.tipo === "escolha" ? "change" : "input", () => { contar(); apagados(); });
      controles.push(ctl);
      return { no: linha, busca: semAcento([c.curto, c.ajuda, c.rotulo, c.cartao].join(" ")), chave: c.chave, ctl: ctl };
    }

    assuntos.forEach((a) => {
      const campos = config.campos.filter((c) => (c.assunto || "") === a.chave);
      if (!campos.length) return;
      const pagina = { dados: a, cartoes: [], aberta: false, busca: semAcento(a.titulo + " " + (a.palavras || "")), no: el("section", null, "config-assunto") };
      pagina.no.append(el("h2", a.titulo));
      if (a.resumo) pagina.no.append(el("p", a.resumo, "suave"));
      const nomes = [];
      campos.forEach((c) => { const n = c.cartao || c.secao || ""; if (!nomes.includes(n)) nomes.push(n); });
      nomes.forEach((nome) => {
        const doCartao = campos.filter((c) => (c.cartao || c.secao || "") === nome);
        const cartao = { avancado: !!doCartao[0].avancado, linhas: doCartao.map(opcao), no: el("div", null, "cartao config-cartao") };
        if (nome) cartao.no.append(el("h3", nome));
        // Caixa antigo não manda `logo` no esquema: ele não saberia trocar.
        if (a.chave === "aparencia" && estado.esquema.logo && doCartao.some((c) => c.chave === "tema_visual")) cartao.no.append(blocoLogo());
        cartao.linhas.forEach((l) => cartao.no.append(l.no));
        if (cartao.avancado && !pagina.mais) {
          pagina.mais = el("button", null, "botao secundario pequeno");
          pagina.mais.type = "button";
          pagina.mais.addEventListener("click", () => { pagina.aberta = !pagina.aberta; mostrar(); });
          pagina.no.append(pagina.mais);
        }
        pagina.cartoes.push(cartao);
        pagina.no.append(cartao.no);
      });
      pagina.botao = el("button", a.titulo);
      pagina.botao.type = "button";
      pagina.botao.addEventListener("click", () => { busca.value = ""; estado.assuntoConfig = a.chave; mostrar(); });
      menu.append(pagina.botao);
      area.append(pagina.no);
      paginas.push(pagina);
    });
    const nada = el("p", "Nenhuma opção com essa palavra.", "suave");
    area.append(nada);

    function apagados() {
      paginas.forEach((p) => {
        const liga = p.dados.liga && controles.find((c) => c.chave === p.dados.liga);
        p.botao.classList.toggle("desligado", !!liga && liga.ler() !== "S");
      });
    }

    function mostrar() {
      const palavras = semAcento(busca.value).split(/\s+/).filter(Boolean);
      if (!paginas.some((p) => p.dados.chave === estado.assuntoConfig)) estado.assuntoConfig = paginas[0].dados.chave;
      const tem = (texto) => palavras.every((x) => texto.includes(x));
      const peloAssunto = palavras.length && !paginas.some((p) => p.cartoes.some((c) => c.linhas.some((l) => tem(l.busca))));
      let achou = 0;
      paginas.forEach((p) => {
        let daPagina = 0;
        let avancadas = 0;
        p.cartoes.forEach((c) => {
          let visiveis = 0;
          c.linhas.forEach((l) => { const ok = tem(peloAssunto ? p.busca : l.busca); l.no.hidden = !ok; visiveis += ok ? 1 : 0; });
          if (c.avancado) avancadas += c.linhas.length;
          c.no.hidden = palavras.length ? !visiveis : c.avancado && !p.aberta;
          daPagina += visiveis;
        });
        p.no.hidden = palavras.length ? !daPagina : p.dados.chave !== estado.assuntoConfig;
        p.botao.hidden = !!palavras.length && !daPagina;
        if (p.mais) {
          p.mais.hidden = !!palavras.length;
          p.mais.textContent = p.aberta ? "Esconder opções avançadas" : "Mostrar opções avançadas (" + avancadas + ")";
        }
        if (!palavras.length && p.dados.chave === estado.assuntoConfig) p.botao.setAttribute("aria-current", "page");
        else p.botao.removeAttribute("aria-current");
        achou += daPagina;
      });
      nada.hidden = !palavras.length || achou > 0;
    }
    busca.addEventListener("input", mostrar);

    const barra = el("div", null, "barra config-barra");
    salvar.addEventListener("click", async () => {
      const lista = mudancas();
      if (!lista.length) return recado("Nada foi alterado.");
      const valores = {};
      lista.forEach((c) => { valores[c.chave] = c.ler(); });
      const nomes = lista.map((c) => c.nome);
      salvar.disabled = true;
      try {
        await pedir("config.salvar", { valores: valores }, "Configurações: " + nomes.slice(0, 3).join(", ") + (nomes.length > 3 ? " e mais " + (nomes.length - 3) : ""));
        lista.forEach((c) => { c.atual = c.ler(); });
        await atualizarContador();
      } catch (erro) { recado(erro.message); }
      salvar.disabled = false;
      contar();
    });
    barra.append(salvar);
    raiz.append(barra);
    apagados();
    mostrar();
    return raiz;
  }

  // ---------------------------------------------------------------- alterações enviadas
  // ---------------------------------------------------------------- caixa ao vivo e parcial (Leitura X)
  const esperar = (ms) => new Promise((pronto) => setTimeout(pronto, ms));
  function haQuanto(minutos) {
    if (minutos === null || minutos === undefined) return "sem envio";
    if (minutos < 2) return "agora há pouco";
    if (minutos < 60) return "há " + minutos + " min";
    return minutos < 1440 ? "há " + Math.floor(minutos / 60) + " h" : "há " + Math.floor(minutos / 1440) + " dia(s)";
  }

  async function baixarParcial(id, botao) {
    botao.disabled = true;
    try {
      const r = await fetch(estado.base + "/caixa/parcial/" + id + "/pdf",
        { credentials: "same-origin", cache: "no-store", headers: estado.modo === "dono" ? cabecalhosDoDono() : {} });
      if (!r.ok) throw new Error("Não consegui gerar o PDF. Tente de novo.");
      const nome = /filename="([^"]+)"/.exec(r.headers.get("Content-Disposition") || "");
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await r.blob());
      link.download = nome ? nome[1] : "parcial.pdf";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 2000);
    } catch (erro) { recado(erro.message); }
    botao.disabled = false;
  }

  function folhaDaParcial(p) {
    const cartao = el("section", null, "cartao parcial-folha");
    cartao.append(el("h2", "Parcial de " + quando(p.situacao_em)), el("pre", p.texto || "O caixa respondeu sem a folha. Tire outra parcial."));
    if (p.texto) {
      const acoes = el("div", null, "botoes-foto");
      const pdf = el("button", "Baixar PDF", "botao");
      pdf.type = "button";
      pdf.addEventListener("click", () => baixarParcial(p.id, pdf));
      const copiar = el("button", "Copiar texto", "botao secundario");
      copiar.type = "button";
      copiar.addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(p.texto); recado("Parcial copiada."); }
        catch (_) { recado("Não consegui copiar. Use Baixar PDF."); }
      });
      acoes.append(pdf, copiar);
      cartao.append(acoes);
    }
    return cartao;
  }

  function cartaoDoCaixa(c, semContato) {
    const cartao = el("section", null, "cartao caixa-vivo");
    const topo = el("div", null, "caixa-vivo-topo");
    const calado = c.minutos === null || c.minutos >= semContato;
    topo.append(el("h2", c.rotulo), el("span", c.turno ? "Turno aberto" : "Turno fechado", "selo " + (c.turno ? "ok" : "espera")));
    cartao.append(topo, el("p", (calado ? "Sem contato: último envio " : "Números enviados ") + haQuanto(c.minutos)
      + (c.versao ? " · versão " + c.versao : ""), calado ? "caixa-calado" : "suave"));
    if (c.turno) {
      const t = c.turno;
      cartao.append(el("p", "Turno " + t.numero + " de " + (t.operador || "operador não informado") + ", desde " + quando(t.aberto_em)));
      const numeros = el("dl", null, "caixa-numeros");
      const linha = (rotulo, valor, forte) => {
        const d = el("div", null, forte ? "forte" : "");
        d.append(el("dt", rotulo), el("dd", valor));
        numeros.append(d);
      };
      linha("Esperado na gaveta", dinheiro(t.esperado_gaveta_cent), true);
      linha("Recebido no turno", dinheiro(t.recebido_cent), true);
      t.recebimentos.forEach((r) => linha(r.tipo, dinheiro(r.valor_cent)));
      linha("Fundo de caixa", dinheiro(t.valor_inicial_cent));
      if (t.suprimentos_cent) linha("Suprimentos", dinheiro(t.suprimentos_cent));
      if (t.sangrias_cent) linha("Sangrias e saídas", dinheiro(t.sangrias_cent));
      linha("Vendas fechadas", numero(t.tc));
      linha("Ticket médio", dinheiro(t.tm_cent));
      if (t.cancelamentos) linha("Cancelamentos", numero(t.cancelamentos));
      if (c.comandas) linha("Mesas e comandas abertas", numero(c.comandas) + " (" + dinheiro(c.comandas_cent) + " a receber)");
      cartao.append(numeros);
    }
    return cartao;
  }

  async function telaCaixa() {
    const dados = await api("/caixa");
    const raiz = el("section");
    let aberta = true;
    estado.aoSair = () => { aberta = false; };
    raiz.append(el("h1", "Caixa ao vivo"));
    raiz.append(el("p", "A parcial é a Leitura X do caixa, tirada daqui. Não imprime na loja, não fecha o turno e não aparece "
      + "na tela de venda. Cada pedido fica registrado em Alterações enviadas.", "suave"));
    const aceita = dados.caixas.some((c) => c.aceita_parcial);
    const acoes = el("div", null, "botoes-foto caixa-acoes");
    const tirar = el("button", "Tirar parcial agora", "botao");
    tirar.type = "button";
    tirar.id = "tirar-parcial";
    const atualizar = el("button", "Atualizar números", "botao secundario");
    atualizar.type = "button";
    acoes.append(tirar, atualizar);
    const situacao = el("p", "", "caixa-situacao");
    situacao.setAttribute("role", "status");
    const folha = el("div");
    raiz.append(acoes, situacao, folha);
    if (!aceita) {
      tirar.disabled = true;
      situacao.textContent = "Para tirar a parcial, atualize o programa desta loja para a versão " + dados.versao_minima
        + " ou mais nova. Os números abaixo já valem.";
    }

    async function abrirFolha(id) {
      const p = await api("/caixa/parcial/" + id);
      if (!aberta) return p;
      if (p.situacao === "aplicado") {
        limpar(folha).append(folhaDaParcial(p));
        situacao.textContent = "";
      } else if (p.situacao === "recusado") situacao.textContent = p.detalhe || "O caixa não conseguiu tirar a parcial.";
      return p;
    }
    tirar.addEventListener("click", async () => {
      tirar.disabled = true;
      limpar(folha);
      situacao.textContent = "Pedindo ao caixa…";
      try {
        const r = await api("/comandos", "POST", { tipo: "caixa.parcial", dados: {}, resumo: "Parcial do caixa (Leitura X)" });
        let resposta = null;
        for (let volta = 0; volta < 36 && aberta; volta++) {
          await esperar(2500);
          if (!aberta) return;
          resposta = await abrirFolha(r.comando.id);
          if (resposta.situacao !== "pendente") break;
          if (volta === 5) situacao.textContent = "O caixa ainda não respondeu. Ele precisa estar ligado e com internet.";
        }
        if (aberta && resposta && resposta.situacao === "pendente")
          situacao.textContent = "O caixa não respondeu. Se ele ligar nos próximos minutos, a parcial aparece na lista abaixo.";
      } catch (erro) { situacao.textContent = erro.message; }
      tirar.disabled = false;
    });
    atualizar.addEventListener("click", async () => {
      atualizar.disabled = true;
      situacao.textContent = "Pedindo os números ao caixa…";
      const antes = dados.caixas.map((c) => c.momento).join("|");
      try {
        await api("/caixa/atualizar", "POST", {});
        for (let volta = 0; volta < 10 && aberta; volta++) {
          await esperar(3000);
          if (!aberta) return;
          const novo = await api("/caixa");
          if (novo.caixas.map((c) => c.momento).join("|") !== antes) { await recarregar(); return; }
        }
        if (aberta) situacao.textContent = "O caixa não respondeu. Os números são os do último envio.";
      } catch (erro) { situacao.textContent = erro.message; }
      atualizar.disabled = false;
    });

    const grade = el("div", null, "caixa-grade");
    dados.caixas.forEach((c) => grade.append(cartaoDoCaixa(c, dados.sem_contato_min)));
    raiz.append(dados.caixas.length ? grade : el("p", "Nenhum caixa enviou dados ainda.", "vazio cartao"));
    if (dados.parciais.length) {
      raiz.append(el("h2", "Últimas parciais"));
      const lista = el("ul", null, "lista");
      dados.parciais.forEach((p) => {
        const li = el("li");
        const principal = el("div", null, "principal");
        principal.append(el("strong", quando(p.criado_em)),
          el("span", "Pedida por " + (p.autor === "fornecedor" ? "fornecedor" : "dono") + (p.detalhe ? " · " + p.detalhe : ""), "suave"));
        const lado = el("div", null, "acoes");
        if (p.situacao === "aplicado") {
          const ver = el("button", "Ver", "botao pequeno secundario");
          ver.type = "button";
          ver.addEventListener("click", async () => {
            ver.disabled = true;
            try { await abrirFolha(p.id); folha.scrollIntoView({ behavior: "smooth", block: "start" }); }
            catch (erro) { recado(erro.message); }
            ver.disabled = false;
          });
          lado.append(ver);
        } else {
          const [rotulo, classe] = p.situacao === "pendente" ? SITUACOES.pendente : ["Não saiu", "erro"];
          lado.append(el("span", rotulo, "selo " + classe));
        }
        li.append(principal, lado);
        lista.append(li);
      });
      raiz.append(lista);
    }
    return raiz;
  }

  async function telaAlteracoes() {
    const dados = await api("/comandos");
    const raiz = el("section");
    raiz.append(el("h1", "Alterações enviadas"));
    raiz.append(el("p", "O caixa busca as alterações em seguida (em geral em menos de meio minuto com a loja aberta; " +
      "com o programa atualizado, em poucos segundos) e esta lista se atualiza sozinha enquanto alguma espera.", "suave"));
    if (!dados.comandos.length) { raiz.append(el("p", "Nenhuma alteração enviada ainda.", "vazio cartao")); return raiz; }
    const lista = el("ul", null, "lista");
    dados.comandos.forEach((c) => {
      const li = el("li");
      const principal = el("div", null, "principal");
      principal.append(el("strong", c.resumo));
      const quem = c.autor === "fornecedor" ? "fornecedor" : "dono";
      principal.append(el("span", "Pedida por " + quem + " em " + quando(c.criado_em)
        + (c.situacao !== "pendente" ? " · resposta em " + quando(c.situacao_em) : ""), "suave"));
      if (c.detalhe) principal.append(el("span", c.detalhe, "suave"));
      const [rotulo, classe] = SITUACOES[c.situacao] || [c.situacao, "espera"];
      const acoes = el("div", null, "acoes");
      acoes.append(el("span", rotulo, "selo " + classe));
      if (c.situacao === "recusado" && (c.tipo === "produtos.importar" || c.tipo === "produtos.desfazer")) {
        const deNovo = el("button", "Enviar de novo", "botao pequeno");
        deNovo.type = "button";
        deNovo.dataset.reenviar = String(c.id);
        deNovo.addEventListener("click", async () => {
          deNovo.disabled = true;
          try {
            await api("/comandos/" + c.id + "/reenviar", "POST");
            recado("Enviado de novo. O caixa busca em seguida.");
          } catch (erro) { recado(erro.message); }
          await atualizarContador();
          await recarregar();
        });
        acoes.append(deNovo);
      }
      if (c.situacao === "pendente") {
        const cancelar = el("button", "Cancelar", "botao pequeno secundario");
        cancelar.type = "button";
        cancelar.addEventListener("click", async () => {
          cancelar.disabled = true;
          try { await api("/comandos/" + c.id, "DELETE"); recado("Alteração cancelada."); }
          catch (erro) { recado(erro.message); }
          await atualizarContador();
          await recarregar();
        });
        acoes.append(cancelar);
      }
      li.append(principal, acoes);
      lista.append(li);
    });
    raiz.append(lista);
    return raiz;
  }

  async function atualizarContador() {
    try {
      const visao = await api("");
      estado.visao = visao;
      if (visao.esquema) estado.esquema = visao.esquema;
      montarMenu();
      document.querySelectorAll("#menu button").forEach((b) => {
        if (b.dataset.secao === estado.secao) b.setAttribute("aria-current", "page");
      });
      $("espelho-quando").textContent = visao.atualizado_em ? "caixa enviou em " + quando(visao.atualizado_em) : "";
    } catch (_) { /* o próximo carregamento mostra o erro */ }
  }

  // ---------------------------------------------------------------- partida
  $("dialogo-fechar").addEventListener("click", fecharDialogo);
  $("botao-atualizar").addEventListener("click", async () => {
    $("botao-atualizar").disabled = true;
    await carregar();
    $("botao-atualizar").disabled = false;
  });
  // Na lista de alterações, olha a cada 5 s enquanto alguma espera (a tela acompanha o caixa).
  // Fora dela, o contador do menu continua a cada minuto.
  let pulsosFora = 0;
  setInterval(() => {
    if (document.hidden || $("dialogo").open || !estado.visao || !estado.visao.pendentes || $("tela-app").hidden) return;
    if (document.activeElement && document.activeElement.tagName === "INPUT") return;
    // Redesenhar a tela desligaria a câmera e apagaria o que a pessoa está digitando.
    if (["contagem", "compra", "estoque"].includes(estado.secao)) return;
    if (estado.secao === "codigos") return;               // e aqui apagaria o que a pessoa marcou
    if (estado.secao === "alteracoes") {
      atualizarContador().then(recarregar);
      return;
    }
    pulsosFora += 1;
    if (pulsosFora >= 12) {
      pulsosFora = 0;
      atualizarContador().then(recarregar);
    }
  }, 5000);
  iniciar();
})();
