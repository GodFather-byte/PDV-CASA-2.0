/* Cardápio digital. O preço chega em centavos. Na boate é só consulta; no Will Adega com o pedido online ligado
   (dados.pedido), cada produto ganha o botão de adicionar e o carrinho envia o pedido para o caixa da loja. */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);

  function reais(cent) {
    const n = Math.round(Number(cent) || 0);
    const abs = Math.abs(n);
    const texto = String(Math.floor(abs / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, ".") +
      "," + String(abs % 100).padStart(2, "0");
    return (n < 0 ? "-R$ " : "R$ ") + texto;
  }

  function normalizar(texto) {
    return (texto || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  }

  function selo(promocao) {
    if (promocao === "horário") return "Happy hour";
    if (promocao) return "Promoção";
    return "";
  }

  function el(tag, props, ...filhos) {
    const no = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v === null || v === undefined || v === false) continue;
        if (k === "class") no.className = v;
        else if (k === "text") no.textContent = v;
        else no.setAttribute(k, v === true ? "" : v);
      }
    }
    for (const filho of filhos) {
      if (filho) no.append(filho);
    }
    return no;
  }

  const carrinho = new Map();     // codigo|temperatura -> {codigo, nome, preco_cent, qtd, temperatura, fracionado, retornavel, cascos}
  let pedidoCfg = null;
  let mesaPedido = null;
  let lojaChave = "";
  let cardapioDados = null;

  function precoDe(p) {
    const base = p._temp === "gelada" && p.preco_gelada_cent ? p.preco_gelada_cent : p.preco_cent;
    return base + (p._escolhas || []).reduce((total, o) => total + o.preco_cent, 0);
  }

  function tempDe(p) {
    return p._temp === "gelada" && p.preco_gelada_cent ? "gelada" : "natural";
  }

  function chaveDe(p) {
    return p.codigo + "|" + tempDe(p) + "|" + (p._escolhas || []).map(o => o.id).sort().join(",");
  }

  function totalDaLinha(i) {
    const quantidade = Math.round(i.qtd * 10000);
    return Math.floor((i.preco_cent * quantidade + 5000) / 10000);
  }

  function totalCarrinho() {
    let itens = 0, cent = 0;
    for (const i of carrinho.values()) { itens += i.qtd; cent += totalDaLinha(i); }
    return { itens, cent };
  }

  function mudar(produto, passo) {
    const chave = chaveDe(produto);
    const atual = carrinho.get(chave) || { codigo: produto.codigo, nome: produto.nome,
      preco_cent: precoDe(produto), qtd: 0, temperatura: tempDe(produto),
      fracionado: !!produto.fracionado, retornavel: !!produto.retornavel, cascos: 0,
      opcoes: produto._escolhas || [], chave };
    const delta = produto.fracionado ? passo * 0.1 : passo;
    atual.qtd = Math.max(0, Math.min(99, Math.round((atual.qtd + delta) * 10000) / 10000));
    if (atual.qtd) carrinho.set(chave, atual); else carrinho.delete(chave);
    atualizarBarra();
  }

  function atualizarBarra() {
    const { itens, cent } = totalCarrinho();
    const barra = $("barra-carrinho");
    barra.hidden = !itens;
    $("barra-texto").textContent = itens + (itens === 1 ? " item" : " itens") + " · " + reais(cent);
  }

  function escolherOpcoes(p, confirmar) {
    if (!(p.grupos_opcoes || []).length) { confirmar(); return; }
    const dialogo = el("dialog", { class: "opcoes", "aria-label": "Opções de " + p.nome });
    dialogo.append(el("h2", { text: p.nome }));
    const campos = [];
    for (const g of p.grupos_opcoes) {
      const quadro = el("fieldset");
      quadro.append(el("legend", { text: g.nome + " — de " + g.minimo + " a " + g.maximo }));
      for (const o of g.opcoes) {
        const campo = el("input", { type: "checkbox" });
        campo.checked = (p._escolhas || []).some(e => e.id === o.id);
        campos.push({ g, o, campo });
        quadro.append(el("label", null, campo, document.createTextNode(o.nome + " · + " + reais(o.preco_cent))));
      }
      dialogo.append(quadro);
    }
    const erro = el("p", { class: "erro", role: "alert" });
    const cancelar = el("button", { type: "button", text: "Cancelar" });
    const aceitar = el("button", { type: "button", text: "Adicionar ao pedido" });
    const fechar = () => { dialogo.close(); dialogo.remove(); };
    cancelar.addEventListener("click", fechar);
    dialogo.addEventListener("cancel", evento => { evento.preventDefault(); fechar(); });
    aceitar.addEventListener("click", () => {
      for (const g of p.grupos_opcoes) {
        const n = campos.filter(c => c.g.id === g.id && c.campo.checked).length;
        if (n < g.minimo || n > g.maximo) { erro.textContent = g.nome + ": confira a quantidade de escolhas."; return; }
      }
      p._escolhas = campos.filter(c => c.campo.checked).map(c => c.o);
      fechar();
      confirmar();
    });
    dialogo.append(erro, el("div", { class: "acoes-opcoes" }, cancelar, aceitar));
    document.body.append(dialogo);
    dialogo.showModal();
  }

  function botoesPedido(p, valor) {
    if (p.esgotado) return el("span", { class: "selo esgotado", text: "Esgotado" });
    if (!pedidoCfg || !p.codigo) return null;
    const marcador = el("span", { "aria-live": "polite" });
    const menos = el("button", { class: "mais", type: "button", "aria-label": "Tirar " + p.nome, text: "−" });
    const mais = el("button", { class: "mais", type: "button", "aria-label": "Adicionar " + p.nome, text: "+" });
    function atualizar() {
      const quantidade = carrinho.get(chaveDe(p))?.qtd || 0;
      marcador.textContent = quantidade ? String(quantidade).replace(".", ",") : "";
      menos.disabled = !quantidade;
      valor.textContent = reais(precoDe(p));
    }
    menos.addEventListener("click", () => { mudar(p, -1); atualizar(); });
    mais.addEventListener("click", () => escolherOpcoes(p, () => { mudar(p, 1); atualizar(); }));
    atualizar();
    const pedacos = [menos, marcador, mais];
    if (p.preco_gelada_cent) {
      const gel = el("button", { class: "temperatura", type: "button",
        text: tempDe(p) === "gelada" ? "Gelada" : "Natural",
        "aria-label": "Temperatura de " + p.nome });
      gel.addEventListener("click", () => {
        p._temp = tempDe(p) === "gelada" ? "natural" : "gelada";
        gel.textContent = tempDe(p) === "gelada" ? "Gelada" : "Natural";
        atualizar();
      });
      pedacos.push(gel);
    }
    return el("div", { class: "qtd" }, ...pedacos);
  }

  let areaAtual = "";          // "", "cozinha" ou "principal": a aba escolhida no cardápio que tem comida e bebida

  function daArea(p) {
    return !areaAtual || (areaAtual === "cozinha") === !!p.cozinha;
  }

  /** Abas "Tudo / Lanches e porções / Adega": só aparecem quando a nuvem diz que a loja tem os dois. */
  function desenharAreas(dados) {
    const barra = $("areas");
    const lista = Array.isArray(dados.areas) ? dados.areas : [];
    barra.hidden = lista.length < 2;
    if (barra.hidden) return;
    const botoes = [{ chave: "", nome: "Tudo" }, ...lista].map((a) => {
      const b = el("button", { type: "button", text: a.nome });
      b.setAttribute("aria-pressed", String(a.chave === areaAtual));
      b.addEventListener("click", () => {
        areaAtual = a.chave;
        desenharAreas(dados);
        desenhar(dados, $("campo-busca").value);
        window.scrollTo({ top: 0 });
      });
      return b;
    });
    barra.replaceChildren(...botoes);
  }

  function desenhar(dados, filtro) {
    const alvo = $("conteudo");
    alvo.replaceChildren();
    const busca = normalizar(filtro);
    const categorias = $("categorias");
    const atalhos = [];
    for (const [indice, grupo] of (dados.grupos || []).entries()) {
      const subs = [];
      for (const sub of grupo.subgrupos || []) {
        const itens = (sub.produtos || []).filter((p) => daArea(p) && (!busca || normalizar(p.nome).includes(busca) ||
          normalizar(p.descricao).includes(busca)));
        if (!itens.length) continue;
        const lista = el("div", { class: "subgrupo" });
        if (sub.nome) lista.append(el("h3", { class: "sub", text: sub.nome }));
        for (const p of itens) {
          const marca = selo(p.promocao);
          const valor = el("strong", { text: reais(precoDe(p)) });
          lista.append(el("article", { class: "item" },
            p.foto ? el("img", { src: p.foto, alt: "", loading: "lazy" }) : null,
            el("div", null,
              el("div", { class: "nome", text: p.nome }),
              p.descricao ? el("p", { class: "desc", text: p.descricao }) : null
            ),
            el("div", { class: "preco" },
              p.preco_de_cent ? el("span", { class: "de", text: reais(p.preco_de_cent) }) : null,
              valor,
              marca ? el("span", { class: "selo", text: marca }) : null,
              botoesPedido(p, valor)
            )
          ));
        }
        subs.push(lista);
      }
      if (!subs.length) continue;
      const id = "categoria-" + indice;
      atalhos.push(el("a", { href: "#" + id, text: grupo.nome }));
      alvo.append(el("section", { class: "categoria", id },
        el("h2", { class: "grupo", text: grupo.nome }), ...subs));
    }
    categorias.replaceChildren(...atalhos);
    categorias.hidden = atalhos.length < 2;
    if (!atalhos.length) {
      alvo.append(el("p", { class: "estado", text: busca ? "Nada com esse nome." : "Nada no cardápio agora." }));
    }
  }

  function params() {
    const q = new URLSearchParams(location.search);
    return { loja: (q.get("loja") || "").trim(), mesa: (q.get("mesa") || "").trim() };
  }

  async function carregar() {
    const { loja, mesa } = params();
    const estado = $("estado");
    if (!loja) {
      estado.textContent = "Este cardápio precisa do QR da mesa.";
      return;
    }
    const consulta = "/v1/cardapio?loja=" + encodeURIComponent(loja) +
      (mesa ? "&mesa=" + encodeURIComponent(mesa) : "");
    let dados;
    try {
      const r = await fetch(consulta, { cache: "no-store", headers: { "X-PDV-Leitura": "1" } });
      const corpo = await r.json().catch(() => ({}));
      if (!r.ok) {
        estado.textContent = corpo.detail || "Não foi possível abrir o cardápio.";
        return;
      }
      dados = corpo;
    } catch (_) {
      estado.textContent = "Sem conexão. Tente de novo em instantes.";
      return;
    }
    const nome = (dados.loja && dados.loja.nome) || "Cardápio";
    $("loja").textContent = nome;
    $("tipo-pagina").hidden = nome === "Cardápio";
    document.title = nome;
    if (dados.mesa) {
      $("mesa").hidden = false;
      $("mesa").textContent = "Mesa " + dados.mesa;
    }
    if (dados.logo) {
      $("logo").hidden = false;
      $("logo").src = dados.logo;
      $("logo").alt = nome;
    }
    lojaChave = loja;
    cardapioDados = dados;
    if (dados.pedido) prepararPedido(dados.pedido);
    acompanhar();
    desenharAreas(dados);
    desenhar(dados, "");
    $("campo-busca").disabled = false;
    $("campo-busca").addEventListener("input", (e) => desenhar(dados, e.target.value));
  }

  // ------------------------------------------------------------------ pedido online (Will Adega)
  function guardado(chave, valor) {
    try {
      if (valor === undefined) return JSON.parse(localStorage.getItem(chave) || "null");
      localStorage.setItem(chave, JSON.stringify(valor));
    } catch (_) { /* navegador sem armazenamento: só não lembra */ }
    return null;
  }

  function prepararPedido(cfg) {
    pedidoCfg = cfg;
    const mesa = Number(params().mesa);
    if (mesa && cfg.mesas) {
      if (!Number.isInteger(mesa) || mesa < 1 || mesa > cfg.mesas) {
        pedidoCfg = null;
        $("aviso-topo").textContent = "Mesa fora da configuração da loja. Peça ajuda ao atendente.";
        return;
      }
      mesaPedido = mesa;
      $("f-retirada").checked = true;
      $("f-endereco").required = false;
    }
    $("aviso-topo").textContent = "Peça por aqui: o pedido vai direto para a loja.";
    const bairro = $("f-bairro");
    for (const b of cfg.bairros || []) {
      bairro.append(el("option", { value: b.nome, text: b.nome + " · entrega " + reais(b.taxa_cent) }));
    }
    bairro.append(el("option", { value: "", text: "Outro bairro · entrega " + reais(cfg.taxa_padrao_cent) }));
    for (const pg of cfg.pagamentos || []) {
      $("f-pagamento").append(el("option", { value: pg.chave, text: pg.nome }));
    }
    $("linha-retirada").hidden = !!mesaPedido || !cfg.retirada;
    if (mesaPedido) {
      $("aviso-topo").textContent = "Pedido para a mesa " + mesaPedido + ". A equipe confirma antes de lançar na conta.";
      $("rotulo-pagamento").textContent = "Pagamento";
      $("f-pagamento").replaceChildren(el("option", { value: "na_mesa", text: "Acertar a conta no caixa" }));
      // A loja recebe Pix pelo cardápio: o cliente paga daqui e o pedido chega pago. Cartão e dinheiro, no caixa.
      if (cfg.pix_online) $("f-pagamento").prepend(el("option", { value: "pix_online", text: "Pagar agora no Pix" }));
      $("f-pagamento").selectedIndex = 0;
    }
    $("pix-copiar").addEventListener("click", copiarPix);
    $("situacao-pedido").addEventListener("click", () => {
      if (!$("pix-caixa").hidden && !$("carrinho").open) {       // voltou do banco: o código continua a um toque
        $("form-pedido").hidden = true;
        $("resultado").hidden = false;
        $("carrinho").showModal();
      }
    });
    const salvo = guardado("cliente") || {};
    for (const campo of ["nome", "telefone", "endereco"]) if (salvo[campo]) $("f-" + campo).value = salvo[campo];
    $("barra-carrinho").addEventListener("click", abrirCarrinho);
    $("fechar-carrinho").addEventListener("click", () => $("carrinho").close());
    $("carrinho").addEventListener("close", () => desenhar(cardapioDados, $("campo-busca").value));
    $("f-retirada").addEventListener("change", resumoCarrinho);
    $("f-bairro").addEventListener("change", resumoCarrinho);
    $("f-pagamento").addEventListener("change", resumoCarrinho);
    $("form-pedido").addEventListener("submit", enviar);
  }

  function taxaEscolhida() {
    if ($("f-retirada").checked) return 0;
    const nome = $("f-bairro").value;
    const b = (pedidoCfg.bairros || []).find((x) => x.nome === nome);
    return b ? b.taxa_cent : pedidoCfg.taxa_padrao_cent;
  }

  function resumoCarrinho() {
    const lista = $("itens-carrinho");
    lista.replaceChildren();
    for (const i of carrinho.values()) {
      const nome = i.qtd + "x " + i.nome + (i.temperatura === "gelada" ? " (gelada)" : "");
      const linha = el("li", null, el("span", { text: nome }), el("strong", { text: reais(totalDaLinha(i)) }));
      if ((i.opcoes || []).length) linha.append(el("span", { text: i.opcoes.map(o => o.nome).join(", ") }));
      const remover = el("button", { type: "button", text: "Remover", "aria-label": "Remover " + i.nome });
      remover.addEventListener("click", () => { carrinho.delete(i.chave); atualizarBarra(); resumoCarrinho(); });
      linha.append(remover);
      if (i.fracionado) {
        const campo = el("input", { type: "text", inputmode: "decimal", value: String(i.qtd), maxlength: "8",
          "aria-label": "Quantidade de " + i.nome });
        campo.addEventListener("change", () => {
          const n = parseFloat(String(campo.value).replace(",", "."));
          i.qtd = !n || n <= 0 ? 0 : Math.min(99, Math.round(n * 10000) / 10000);
          if (!i.qtd) carrinho.delete(i.chave);
          atualizarBarra();
          resumoCarrinho();
        });
        linha.append(campo);
      }
      if (i.retornavel) {
        const casco = el("input", { type: "text", inputmode: "numeric", value: String(i.cascos || ""),
          maxlength: "3", placeholder: "cascos", "aria-label": "Cascos devolvidos de " + i.nome });
        casco.addEventListener("change", () => { i.cascos = Math.max(0, parseInt(casco.value, 10) || 0); });
        linha.append(casco);
      }
      lista.append(linha);
    }
    const retirada = $("f-retirada").checked;
    $("bloco-entrega").hidden = retirada;
    $("linha-troco").hidden = $("f-pagamento").value !== "dinheiro";
    const { cent } = totalCarrinho();
    const taxa = taxaEscolhida();
    $("total-carrinho").textContent = (retirada ? "" : "Entrega " + reais(taxa) + " · ") + "Total " + reais(cent + taxa);
    const minimo = pedidoCfg.minimo_cent || 0;
    const bairroOutro = !retirada && !$("f-bairro").value;
    $("aviso-minimo").hidden = cent >= minimo && !bairroOutro;
    $("aviso-minimo").textContent = cent < minimo
      ? "Pedido mínimo de " + reais(minimo) + "."
      : "Bairro não cadastrado: a entrega usa a taxa padrão.";
  }

  function abrirCarrinho() {
    $("resultado").hidden = true;
    $("form-pedido").hidden = false;
    $("erro-pedido").textContent = "";
    resumoCarrinho();
    $("carrinho").showModal();
  }

  function centavos(texto) {
    const limpo = String(texto || "").replace(/[^\d,]/g, "").replace(",", ".");
    return limpo ? Math.round(parseFloat(limpo) * 100) || 0 : 0;
  }

  async function enviar(evento) {
    evento.preventDefault();
    const botao = $("enviar-pedido");
    const retirada = $("f-retirada").checked;
    const corpo = {
      ...(mesaPedido ? { mesa: mesaPedido } : {}),
      loja: lojaChave, nome: $("f-nome").value, telefone: $("f-telefone").value, retirada,
      endereco: retirada ? "" : $("f-endereco").value, bairro: retirada ? "" : $("f-bairro").value,
      pagamento: $("f-pagamento").value, troco_para_cent: centavos($("f-troco").value),
      observacao: $("f-obs").value,
      itens: [...carrinho.values()].map((i) => ({ codigo: i.codigo, qtd: i.qtd,
        temperatura: i.temperatura || "natural", cascos: i.cascos || 0, opcoes_ids: (i.opcoes || []).map(o => o.id) })),
    };
    botao.disabled = true;
    $("erro-pedido").textContent = "";
    try {
      const r = await fetch("/v1/cardapio/pedido", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(corpo) });
      const resposta = await r.json().catch(() => ({}));
      if (!r.ok) {
        $("erro-pedido").textContent = resposta.detail || "Não foi possível enviar o pedido.";
        return;
      }
      guardado("cliente", { nome: corpo.nome, telefone: corpo.telefone, endereco: corpo.endereco });
      guardado("ultimo-pedido", { loja: lojaChave, numero: resposta.numero, telefone: corpo.telefone });
      carrinho.clear();
      atualizarBarra();
      $("form-pedido").hidden = true;
      $("resultado").hidden = false;
      $("resultado-texto").textContent = "Pedido #" + resposta.numero + " enviado! Total " + reais(resposta.total_cent) +
        (resposta.pix ? ". Falta pagar o Pix." : ". A loja vai confirmar.");
      $("abrir-whatsapp").href = resposta.whatsapp_url;
      mostrarPix(resposta.pix, "novo");
      acompanhar();
    } catch (_) {
      $("erro-pedido").textContent = "Sem conexão. Tente de novo.";
    } finally {
      botao.disabled = false;
    }
  }

  // Pix pelo cardápio: a loja gera o código (leva alguns segundos), o cliente copia, paga no banco e volta.
  function mostrarPix(pix, situacao) {
    const caixa = $("pix-caixa");
    const esperando = !!pix && situacao === "novo" && (pix.estado === "gerando" || pix.estado === "aguardando");
    caixa.hidden = !pix || (situacao !== "novo" && pix.estado !== "pago");
    $("abrir-whatsapp").hidden = esperando;                       // o recado para a loja só depois de pago
    if (!pix) return false;
    const temCodigo = pix.estado === "aguardando" && !!pix.copia_cola;
    $("pix-codigo").hidden = $("pix-copiar").hidden = !temCodigo;
    if (temCodigo && $("pix-codigo").value !== pix.copia_cola) $("pix-codigo").value = pix.copia_cola;
    $("pix-texto").textContent =
      pix.estado === "gerando" ? "Gerando o seu Pix de " + reais(pix.valor_cent) + "… leva alguns segundos." :
      temCodigo ? "Pix de " + reais(pix.valor_cent) + ": copie o código, pague no aplicativo do banco e volte aqui. " +
        "O pedido vai para a loja assim que o pagamento cair." :
      pix.estado === "pago" ? "Pix recebido! O pedido já está com a loja." : "";
    return esperando;
  }

  async function copiarPix() {
    const campo = $("pix-codigo");
    let copiou = false;
    try {
      await navigator.clipboard.writeText(campo.value);
      copiou = true;
    } catch (_) {
      campo.focus();
      campo.select();
      campo.setSelectionRange(0, campo.value.length);
      try { copiou = document.execCommand("copy"); } catch (_e) { copiou = false; }
    }
    $("pix-copiar").textContent = copiou ? "Código copiado ✓" : "Toque no código e copie";
    setTimeout(() => { $("pix-copiar").textContent = "Copiar código Pix"; }, 4000);
  }

  let timerSituacao = null;
  async function acompanhar() {
    const ultimo = guardado("ultimo-pedido");
    if (!ultimo || ultimo.loja !== lojaChave) return;
    const faixa = $("situacao-pedido");
    try {
      const r = await fetch("/v1/cardapio/pedido?loja=" + encodeURIComponent(ultimo.loja) + "&numero=" + ultimo.numero +
        "&telefone=" + encodeURIComponent(ultimo.telefone), { cache: "no-store" });
      if (!r.ok) return;
      const s = await r.json();
      const textos = {
        novo: "aguardando a loja confirmar", aceito: "confirmado pela loja",
        saiu: "saiu para entrega", entregue: "entregue", recusado: "recusado", cancelado: "cancelado pela loja",
      };
      const esperandoPix = mostrarPix(s.pix, s.situacao);
      faixa.hidden = false;
      faixa.textContent = "Seu pedido #" + s.numero + ": " +
        (esperandoPix ? "falta pagar o Pix. Toque aqui para ver o código"
          : (s.pix && s.pix.estado === "pago" && s.situacao === "novo") ? "pago no Pix, aguardando a loja confirmar"
          : (textos[s.situacao] || s.situacao)) + (s.motivo ? " (" + s.motivo + ")" : "");
      if (s.pix && s.situacao === "recusado") $("resultado-texto").textContent = "Pedido #" + s.numero + " não seguiu: " + (s.motivo || "recusado");
      clearTimeout(timerSituacao);
      if (s.situacao === "novo" || s.situacao === "aceito" || s.situacao === "saiu") {
        timerSituacao = setTimeout(acompanhar, esperandoPix ? 3000 : 20000);
      }
    } catch (_) { /* sem rede: tenta na próxima abertura */ }
  }

  function registrar() {
    if (!("serviceWorker" in navigator)) return;
    const escopo = location.pathname.startsWith("/cardapio/") ? "/cardapio/" : new URL("./", location.href).pathname;
    navigator.serviceWorker.register("sw.js", { scope: escopo }).catch(() => {});
  }

  registrar();
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", carregar);
  else carregar();
})();
