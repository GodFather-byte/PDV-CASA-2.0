/* Códigos e catálogo: dá código de barras ao que não tem embalagem (dose, combo, cigarro solto) e imprime a folha que o
 * caixa bipa. Os códigos vêm da nuvem (backend/codigos_proprios.py); aqui é escolher, mandar e desenhar as barras.
 * `app.js` chama CodigosWill(ajudas) e recebe a tela pronta. */
window.CodigosWill = async function (w) {
  "use strict";
  const { api, el, limpar, dinheiro, recado, atualizarContador } = w;

  // ---------------------------------------------------------------- barras do EAN-13 e do EAN-8
  const L = ["0001101", "0011001", "0010011", "0111101", "0100011", "0110001", "0101111", "0111011", "0110111", "0001011"];
  const G = ["0100111", "0110011", "0011011", "0100001", "0011101", "0111001", "0000101", "0010001", "0001001", "0010111"];
  const R = ["1110010", "1100110", "1101100", "1000010", "1011100", "1001110", "1010000", "1000100", "1001000", "1110100"];
  const PARIDADE = ["LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG", "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL"];
  const MARGEM = 11;                                   // módulos em branco de cada lado: sem eles o leitor não lê

  const desenho = (codigo) => codigo.length === 12 ? "0" + codigo : codigo;     // o de 12 (americano) é o de 13 com zero na frente
  function eanValido(codigo) {
    if (!/^(\d{8}|\d{12,13})$/.test(codigo)) return false;
    const n = desenho(codigo).split("").map(Number), digito = n.pop();
    const soma = n.reverse().reduce((t, v, i) => t + v * (i % 2 ? 1 : 3), 0);
    return (10 - soma % 10) % 10 === digito;
  }
  function modulos(codigo) {
    const n = codigo.split("").map(Number);
    const esquerda = n.length === 8 ? n.slice(0, 4).map((d) => L[d])
      : n.slice(1, 7).map((d, i) => (PARIDADE[n[0]][i] === "L" ? L : G)[d]);
    return "101" + esquerda.join("") + "01010" + n.slice(n.length === 8 ? 4 : 7).map((d) => R[d]).join("") + "101";
  }
  function barras(codigo) {
    const NS = "http://www.w3.org/2000/svg", m = modulos(desenho(codigo)), svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 " + (m.length + 2 * MARGEM) + " 40");
    svg.setAttribute("width", ((m.length + 2 * MARGEM) * 0.43).toFixed(2) + "mm");       // barra fina de 0,43 mm, com o de 8 ou o de 13
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("shape-rendering", "crispEdges");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Código de barras " + codigo);
    for (const faixa of m.matchAll(/1+/g)) {
      const r = document.createElementNS(NS, "rect");
      r.setAttribute("x", faixa.index + MARGEM);
      r.setAttribute("width", faixa[0].length);
      r.setAttribute("height", 40);
      svg.append(r);
    }
    return svg;
  }

  // ---------------------------------------------------------------- listas para marcar
  let dados = await api("/codigos-proprios");
  const tela = el("div", null, "codigos");
  const marcados = new Set(), noCatalogo = new Set();
  const semCodigo = () => dados.produtos.filter((p) => !p.codigo);
  const comBarras = () => dados.produtos.filter((p) => eanValido(p.codigo));
  semCodigo().forEach((p) => { if (p.sem_embalagem) marcados.add(p.id); });
  comBarras().forEach((p) => { if (p.da_loja) noCatalogo.add(p.id); });

  function botao(texto, acao, classe) {
    const b = el("button", texto, "botao" + (classe ? " " + classe : ""));
    b.type = "button";
    b.addEventListener("click", acao);
    return b;
  }
  function linha(p, conjunto, detalhe, aoMudar) {
    const l = el("label", null, "codigos-linha"), c = el("input"), texto = el("span", null, "codigos-nome");
    c.type = "checkbox";
    c.checked = conjunto.has(p.id);
    c.addEventListener("change", () => { if (c.checked) conjunto.add(p.id); else conjunto.delete(p.id); aoMudar(); });
    texto.append(el("strong", p.nome), el("span", detalhe, "suave"));
    l.append(c, texto, el("span", dinheiro(p.preco_cent), "codigos-preco"));
    return l;
  }
  /** Um grupo que abre e fecha, com a contagem no título e os botões de marcar todos e nenhum. */
  function grupo(titulo, ajuda, itens, conjunto, detalhe, aberto, aoMudar) {
    const d = el("details", null, "codigos-grupo"), s = el("summary"), acoes = el("div", null, "codigos-acoes"), lista = el("div");
    const contar = () => { s.textContent = titulo + " (" + itens.filter((p) => conjunto.has(p.id)).length + " de " + itens.length + ")"; };
    const desenhar = () => { limpar(lista); itens.forEach((p) => lista.append(linha(p, conjunto, detalhe(p), () => { contar(); aoMudar(); }))); contar(); };
    const todos = (sim) => { itens.forEach((p) => { if (sim) conjunto.add(p.id); else conjunto.delete(p.id); }); desenhar(); aoMudar(); };
    d.open = aberto;
    acoes.append(botao("Marcar todos", () => todos(true), "secundario"), botao("Desmarcar todos", () => todos(false), "secundario"));
    d.append(s);
    if (ajuda) d.append(el("p", ajuda, "suave"));
    d.append(acoes, lista);
    desenhar();
    return d;
  }

  // ---------------------------------------------------------------- 1. dar código
  function blocoGerar() {
    const s = el("section", null, "cartao"), faltam = semCodigo();
    s.append(el("h2", "1. Dar código de barras"));
    if (!faltam.length) {
      s.append(el("p", "Todos os produtos à venda já têm código.", "suave"));
      return s;
    }
    s.append(el("p", "Cada produto marcado ganha um código só da loja. Nome, preço e estoque não mudam.", "suave"));
    const rede = el("input"), rotulo = el("label", null, "codigos-linha");
    rede.type = "checkbox";
    rede.checked = true;
    rotulo.append(rede, el("span", "Usar o mesmo código nos outros caixas da rede (" + dados.outros_caixas + "), quando o nome for igual"));
    const enviar = botao("", gerar);
    enviar.dataset.seletor = "gerar-codigos";
    const atualizar = () => {
      enviar.textContent = marcados.size ? "Gerar código para " + marcados.size + (marcados.size > 1 ? " produtos" : " produto") : "Marque os produtos";
      enviar.disabled = !marcados.size;
    };
    const detalhe = (p) => p.outro_caixa ? "já tem código em outro caixa: " + p.outro_caixa : p.grupo;
    const solto = faltam.filter((p) => p.sem_embalagem);
    const pacotes = faltam.filter((p) => !p.sem_embalagem && p.pacote);
    const fabrica = faltam.filter((p) => !p.sem_embalagem && !p.pacote);
    if (solto.length) s.append(grupo("Sem embalagem", "Dose, combo, avulso, bala: são os que vão para o catálogo.", solto, marcados, detalhe, true, atualizar));
    if (pacotes.length) s.append(grupo("Caixas e fardos", "Ganham um código curto, que não ocupa o lugar do código do plástico: se um dia bipar o fardo e gravar, valem os dois.",
      pacotes, marcados, detalhe, false, atualizar));
    if (fabrica.length) s.append(grupo("Têm código na embalagem", "Ganham um código curto para o livro. O código da embalagem " +
      "continua livre: quando alguém bipar a garrafa e gravar no cadastro, o caixa aceita os dois.", fabrica, marcados, detalhe, false, atualizar));
    if (dados.outros_caixas) s.append(rotulo);
    s.append(enviar);
    atualizar();
    return s;

    async function gerar() {
      const ids = faltam.filter((p) => marcados.has(p.id)).map((p) => p.id);
      enviar.disabled = true;
      let feitos = 0, repetidos = [];
      try {
        for (let i = 0; i < ids.length; i += dados.limite) {
          const r = await api("/codigos-proprios", "POST", { ids: ids.slice(i, i + dados.limite), todas: rede.checked && dados.outros_caixas > 0 });
          feitos += r.enviados;
          repetidos = repetidos.concat(r.repetidos || []);
          Object.keys(r.codigos).forEach((id) => { marcados.delete(Number(id)); noCatalogo.add(Number(id)); });
        }
        recado(feitos + (feitos === 1 ? " código enviado" : " códigos enviados") + ". O caixa grava quando estiver aberto e com internet." +
          (repetidos.length ? " Ficaram sem código, por nome repetido: " + repetidos.join(", ") : ""));
      } catch (erro) {
        recado((feitos ? feitos + " enviados antes do erro. " : "") + erro.message);
      }
      try {
        dados = await api("/codigos-proprios");
        desenhar();
        atualizarContador();
      } catch (erro) { enviar.disabled = false; recado(erro.message); }
    }
  }

  // ---------------------------------------------------------------- 2. imprimir
  function blocoImprimir() {
    const s = el("section", null, "cartao"), prontos = comBarras();
    s.append(el("h2", "2. Imprimir o catálogo"));
    const daLoja = prontos.filter((p) => p.da_loja), deFabrica = prontos.filter((p) => !p.da_loja);
    if (!prontos.length) {
      s.append(el("p", "Gere os códigos primeiro: eles aparecem aqui na mesma hora.", "suave"));
      return s;
    }
    s.append(el("p", "Folha A4 com nome, barras e número. Na impressão, escolha Salvar como PDF para mandar à loja pelo WhatsApp.", "suave"));
    const esperando = daLoja.filter((p) => p.esperando).length;
    if (esperando) s.append(el("p", esperando + (esperando === 1 ? " código ainda não chegou" : " códigos ainda não chegaram") +
      " ao caixa. Já dá para imprimir; só não bipe antes de o caixa receber.", "codigos-alerta"));
    const imprimir = botao("", () => {
      const escolhidos = prontos.filter((p) => noCatalogo.has(p.id));
      montarFolha(escolhidos, Number(colunas.value), preco.checked);
      window.print();
    });
    const livro = botao("Imprimir o livro com todos (" + prontos.length + ")", () => { montarLivro(prontos, preco.checked); window.print(); }, "secundario");
    livro.dataset.seletor = "imprimir-livro";
    imprimir.dataset.seletor = "imprimir-catalogo";
    const atualizar = () => {
      const n = prontos.filter((p) => noCatalogo.has(p.id)).length;
      imprimir.textContent = n ? "Imprimir catálogo com " + n + (n > 1 ? " produtos" : " produto") : "Marque os produtos";
      imprimir.disabled = !n;
    };
    const detalhe = (p) => p.codigo + (p.esperando ? " · esperando o caixa" : "");
    if (daLoja.length) s.append(grupo("Com código da loja", "", daLoja, noCatalogo, detalhe, daLoja.length < 15, atualizar));
    if (deFabrica.length) s.append(grupo("Com código de fábrica", "Serve para o que fica longe do caixa ou tem a etiqueta ruim de ler.", deFabrica,
      noCatalogo, detalhe, false, atualizar));
    const opcoes = el("div", null, "codigos-opcoes"), colunas = el("select"), preco = el("input");
    [["3 por linha (mais fácil de bipar)", 3], ["4 por linha (menos folhas)", 4]].forEach(([t, v]) => { const o = el("option", t); o.value = v; colunas.append(o); });
    colunas.setAttribute("aria-label", "Tamanho");
    preco.type = "checkbox";
    const rotulo = el("label", null, "codigos-linha");
    rotulo.append(preco, el("span", "Mostrar o preço (se mudar, a folha fica velha)"));
    opcoes.append(colunas, rotulo);
    s.append(opcoes, imprimir, livro, el("p", "O livro leva tudo o que já tem código: índice, uma seção por folha, aba na lateral e margem para furar.", "suave"));
    atualizar();
    return s;
  }

  const emOrdem = (a, b) => a.localeCompare(b, "pt-BR");
  function porSecao(produtos) {
    const secoes = new Map();
    produtos.forEach((p) => { if (!secoes.has(p.secao)) secoes.set(p.secao, []); secoes.get(p.secao).push(p); });
    return [...secoes.keys()].sort((a, b) => (a === "Outros") - (b === "Outros") || emOrdem(a, b))
      .map((nome) => [nome, secoes.get(nome).sort((a, b) => emOrdem(a.nome, b.nome))]);
  }
  function quadro(p, comPreco) {
    const c = el("div", null, "folha-item");
    c.append(el("strong", p.nome), barras(p.codigo), el("span", p.codigo + (comPreco ? "  ·  " + dinheiro(p.preco_cent) : "")));
    return c;
  }
  /** A folha fica fora da tela e só aparece na impressão (estilo.css, @media print). */
  function novaFolha(classe) {
    const velha = document.getElementById("folha-catalogo");
    if (velha) velha.remove();
    const folha = el("div", null, classe);
    folha.id = "folha-catalogo";
    document.body.append(folha);
    return folha;
  }
  function montarFolha(produtos, colunas, comPreco) {
    const folha = novaFolha("colunas-" + colunas);
    folha.append(el("h1", (w.estado.esquema.loja || "Catálogo") + ": códigos para o caixa"));
    porSecao(produtos).forEach(([nome, itens]) => {
      const grade = el("div", null, "folha-grade");
      itens.forEach((p) => grade.append(quadro(p, comPreco)));
      folha.append(el("h2", nome), grade);
    });
  }

  /** O livro: cada seção começa em folha nova, com a aba numa altura só dela, para achar virando as folhas. */
  function montarLivro(produtos, comPreco) {
    const POR_FOLHA = 21, folha = novaFolha("livro"), indice = el("section", null, "livro-folha"), lista = el("ol", null, "livro-indice");
    const secoes = porSecao(produtos);
    indice.append(el("h1", (w.estado.esquema.loja || "Catálogo") + ": livro de códigos"), lista);
    folha.append(indice);
    let numero = 1;
    secoes.forEach(([nome, itens], i) => {
      const linha = el("li");
      linha.append(el("strong", nome), el("span", itens.length + (itens.length > 1 ? " produtos" : " produto")), el("b", "folha " + numero));
      lista.append(linha);
      for (let de = 0; de < itens.length; de += POR_FOLHA) {
        const f = el("section", null, "livro-folha"), topo = el("header"), grade = el("div", null, "folha-grade");
        const aba = el("i", nome.split(",")[0], "livro-aba aba-" + (i % 7));
        const parte = itens.slice(de, de + POR_FOLHA);
        topo.append(el("h2", nome), el("span", parte[0].nome.slice(0, 18) + " a " + parte[parte.length - 1].nome.slice(0, 18)), el("b", "folha " + numero));
        parte.forEach((p) => grade.append(quadro(p, comPreco)));
        f.append(topo, grade, aba);
        folha.append(f);
        numero += 1;
      }
    });
  }

  function desenhar() {
    limpar(tela).append(el("h1", "Códigos e catálogo"),
      el("p", "Para vender tudo no leitor: dê código ao que falta, imprima a folha ou o livro e deixe ao lado do caixa.", "suave"),
      blocoGerar(), blocoImprimir());
  }
  desenhar();
  return tela;
};
