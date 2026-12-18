"use strict";

const estado = {
  cardapio: null,
  grupo: "",
  carrinho: [],
  funcionario: null,
  formas: [],
  produto: null,
  quantidade: 1,
  escolha: "depois",
  pix: null,
  timer: null,
  enviando: false,
};

const $ = (id) => document.getElementById(id);
const ATALHOS = ["Sem cebola", "Sem picles", "Ponto da carne", "Ao ponto", "Bem passado"];

function reais(centavos) {
  const valor = Math.round(Number(centavos) || 0);
  const negativo = valor < 0;
  const absoluto = Math.abs(valor);
  const inteiro = Math.floor(absoluto / 100).toLocaleString("pt-BR");
  const cent = String(absoluto % 100).padStart(2, "0");
  return (negativo ? "-R$ " : "R$ ") + inteiro + "," + cent;
}

async function api(caminho, opcoes) {
  const resposta = await fetch(caminho, opcoes);
  const texto = await resposta.text();
  let dados = {};
  if (texto) {
    try { dados = JSON.parse(texto); } catch (erro) { dados = { erro: "Resposta inválida do caixa." }; }
  }
  if (!resposta.ok) {
    throw new Error(dados.erro || "Não foi possível falar com o caixa.");
  }
  return dados;
}

function post(caminho, corpo) {
  return api(caminho, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Totem-Acao": "1" },
    body: JSON.stringify(corpo || {}),
  });
}

function valorDaLinha(linha) {
  const extras = (linha.opcoes || []).reduce((soma, opcao) => soma + (opcao.preco_cent || 0), 0);
  return (linha.preco_cent + extras) * linha.quantidade;
}

function totais() {
  let base = 0;
  let baseServico = 0;
  estado.carrinho.forEach((linha) => {
    const valor = valorDaLinha(linha);
    base += valor;
    if (linha.servico !== false) baseServico += valor;
  });
  base = Math.round(base);
  baseServico = Math.round(baseServico);
  const pct = estado.cardapio && estado.cardapio.servico_pct ? estado.cardapio.servico_pct : 0;
  const taxa = pct ? Math.round(baseServico * pct / 100) : 0;
  return { base, taxa, total: base + taxa, pct };
}

function qtdTexto(valor) {
  const n = Number(valor);
  if (!Number.isFinite(n)) return "";
  if (Math.abs(n - Math.round(n)) < 1e-9) return String(Math.round(n));
  return String(n).replace(".", ",");
}

function textoComponentes(produto) {
  return (produto.componentes || [])
    .map((parte) => qtdTexto(parte.quantidade) + "× " + parte.nome)
    .join(" · ");
}

function atualizarBarra() {
  const barra = $("barra");
  const n = estado.carrinho.reduce((soma, linha) => soma + linha.quantidade, 0);
  if (!n) {
    barra.hidden = true;
    return;
  }
  barra.hidden = false;
  $("barra-qtd").textContent = n === 1 ? "1 item" : n + " itens";
  $("barra-total").textContent = reais(totais().total);
}

function desenharGrupos() {
  const nav = $("grupos");
  nav.replaceChildren();
  const grupos = [""].concat((estado.cardapio && estado.cardapio.grupos) || []);
  grupos.forEach((grupo) => {
    const botao = document.createElement("button");
    botao.type = "button";
    botao.textContent = grupo || "Tudo";
    botao.className = grupo === estado.grupo ? "ativo" : "";
    botao.addEventListener("click", () => {
      estado.grupo = grupo;
      desenharGrupos();
      desenharGrade();
    });
    nav.appendChild(botao);
  });
}

function desenharGrade() {
  const grade = $("grade");
  grade.replaceChildren();
  const lista = ((estado.cardapio && estado.cardapio.produtos) || []).filter(
    (produto) => !estado.grupo || produto.grupo === estado.grupo);
  $("vazio").hidden = lista.length > 0 || !estado.cardapio;
  lista.forEach((produto) => {
    const botao = document.createElement("button");
    botao.type = "button";
    botao.className = "card";
    const foto = produto.foto
      ? '<img class="foto" alt="" src="foto/' + produto.id + '">'
      : '<span class="sem-foto">' + produto.nome.trim().charAt(0) + "</span>";
    const desc = produto.descricao ? '<span class="suave">' + escapar(produto.descricao) + "</span>" : "";
    const dentro = textoComponentes(produto);
    const comps = dentro ? '<span class="suave componentes">' + escapar(dentro) + "</span>" : "";
    const selo = produto.combo ? '<span class="etiqueta">Combo</span>' : "";
    const esgotado = produto.disponivel === false ? '<span class="etiqueta falha">Esgotado</span>' : "";
    if (produto.disponivel === false) botao.classList.add("esgotado");
    botao.innerHTML = foto + '<span class="miolo"><strong>' + escapar(produto.nome) + "</strong>" + selo
      + esgotado + desc + comps + '<span class="preco">' + reais(produto.preco_cent) + "</span></span>";
    botao.addEventListener("click", () => abrirProduto(produto));
    grade.appendChild(botao);
  });
}

function escapar(texto) {
  return String(texto).replace(/[&<>"']/g, (letra) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[letra]));
}

function abrirProduto(produto) {
  estado.produto = produto;
  estado.quantidade = 1;
  $("prod-nome").textContent = produto.nome;
  $("prod-desc").textContent = produto.descricao || "";
  $("prod-preco").textContent = reais(produto.preco_cent);
  $("prod-obs").value = "";
  $("prod-qtd").textContent = "1";
  const inclui = $("prod-inclui");
  const lista = $("prod-componentes");
  lista.replaceChildren();
  (produto.componentes || []).forEach((parte) => {
    const item = document.createElement("li");
    item.textContent = qtdTexto(parte.quantidade) + "× " + parte.nome;
    lista.appendChild(item);
  });
  const temCombo = (produto.componentes || []).length > 0;
  inclui.hidden = !temCombo;
  lista.hidden = !temCombo;
  $("prod-por").disabled = produto.disponivel === false;
  $("prod-por").textContent = produto.disponivel === false ? "Esgotado" : "Adicionar";
  const foto = $("prod-foto");
  if (produto.foto) {
    foto.hidden = false;
    foto.src = "foto/" + produto.id;
    foto.alt = produto.nome;
  } else {
    foto.hidden = true;
    foto.removeAttribute("src");
  }
  const caixa = $("prod-opcoes");
  caixa.replaceChildren();
  (produto.opcoes || []).forEach((grupo) => {
    const bloco = document.createElement("fieldset");
    bloco.className = "grupo-opcao";
    bloco.dataset.min = String(grupo.minimo);
    bloco.dataset.max = String(grupo.maximo);
    const legenda = document.createElement("p");
    const limite = grupo.minimo === grupo.maximo
      ? "escolha " + grupo.minimo
      : "de " + grupo.minimo + " a " + grupo.maximo;
    legenda.innerHTML = "<strong>" + escapar(grupo.nome) + "</strong> <span class='suave'>(" + limite + ")</span>";
    bloco.appendChild(legenda);
    grupo.escolhas.forEach((escolha) => {
      const rotulo = document.createElement("label");
      rotulo.className = "escolha";
      const campo = document.createElement("input");
      campo.type = grupo.maximo === 1 ? "radio" : "checkbox";
      campo.name = "g-" + grupo.id;
      campo.value = escolha.id;
      campo.addEventListener("change", () => limitar(bloco, grupo.maximo, campo));
      const nome = document.createElement("span");
      nome.textContent = escolha.nome + (escolha.preco_cent ? "  " + reais(escolha.preco_cent) : "");
      rotulo.append(campo, nome);
      bloco.appendChild(rotulo);
    });
    caixa.appendChild(bloco);
  });
  const atalhos = $("prod-atalhos");
  atalhos.replaceChildren();
  const prontas = ATALHOS.concat((estado.cardapio && estado.cardapio.observacoes) || []);
  prontas.filter((texto, indice) => texto && prontas.indexOf(texto) === indice).slice(0, 8).forEach((texto) => {
    const botao = document.createElement("button");
    botao.type = "button";
    botao.textContent = texto;
    botao.addEventListener("click", () => {
      const atual = $("prod-obs").value.trim();
      $("prod-obs").value = (atual ? atual + ", " : "") + texto;
    });
    atalhos.appendChild(botao);
  });
  $("dlg-produto").showModal();
}

function limitar(bloco, maximo, campo) {
  const marcados = bloco.querySelectorAll("input:checked");
  if (marcados.length > maximo) campo.checked = false;
}

function opcoesEscolhidas() {
  const saida = [];
  let erro = "";
  $("prod-opcoes").querySelectorAll("fieldset").forEach((bloco) => {
    const ids = [...bloco.querySelectorAll("input:checked")].map((campo) => campo.value);
    const min = Number(bloco.dataset.min);
    const max = Number(bloco.dataset.max);
    if (ids.length < min || ids.length > max) {
      erro = "Confira as escolhas obrigatórias deste item.";
    }
    saida.push(...ids);
  });
  return { ids: saida, erro };
}

function adicionar() {
  if (estado.produto && estado.produto.disponivel === false) return;
  const escolha = opcoesEscolhidas();
  if (escolha.erro) {
    $("prod-desc").textContent = escolha.erro;
    return;
  }
  const produto = estado.produto;
  const detalhes = [];
  (produto.opcoes || []).forEach((grupo) => {
    grupo.escolhas.forEach((opcao) => {
      if (escolha.ids.includes(opcao.id)) detalhes.push(opcao);
    });
  });
  estado.carrinho.push({
    produto_id: produto.id,
    nome: produto.nome,
    preco_cent: produto.preco_cent,
    quantidade: estado.quantidade,
    observacao: $("prod-obs").value.trim(),
    opcoes: detalhes,
    opcoes_ids: escolha.ids,
    servico: produto.servico !== false,
    componentes: produto.componentes || [],
  });
  $("dlg-produto").close();
  atualizarBarra();
}

function desenharCarrinho() {
  const caixa = $("linhas");
  caixa.replaceChildren();
  estado.carrinho.forEach((linha, indice) => {
    const bloco = document.createElement("div");
    bloco.className = "linha";
    const texto = document.createElement("div");
    const extras = linha.opcoes.map((opcao) => opcao.nome).join(", ");
    const dentro = textoComponentes(linha);
    texto.innerHTML = "<strong>" + linha.quantidade + "× " + escapar(linha.nome) + "</strong>"
      + (dentro ? "<div class='suave'>" + escapar(dentro) + "</div>" : "")
      + (extras ? "<div class='suave'>" + escapar(extras) + "</div>" : "")
      + (linha.observacao ? "<div class='suave'>&gt;&gt; " + escapar(linha.observacao) + "</div>" : "");
    const tirar = document.createElement("button");
    tirar.type = "button";
    tirar.textContent = "Tirar";
    tirar.addEventListener("click", () => {
      estado.carrinho.splice(indice, 1);
      desenharCarrinho();
      atualizarBarra();
      if (!estado.carrinho.length) $("dlg-carrinho").close();
    });
    bloco.append(texto, tirar);
    caixa.appendChild(bloco);
  });
  const conta = totais();
  $("cart-total").textContent = reais(conta.total);
  const taxa = $("taxa");
  if (conta.pct) {
    taxa.hidden = false;
    taxa.textContent = "Inclui " + conta.pct + "% de serviço (" + reais(conta.taxa) + ").";
  } else {
    taxa.hidden = true;
  }
}

function abrirCheckout() {
  $("erro-pedido").textContent = "";
  const caixa = $("formas");
  caixa.replaceChildren();
  const opcoes = [];
  if (!estado.funcionario && estado.cardapio.pix) {
    opcoes.push({ id: "pix", titulo: "Pagar agora no Pix", detalhe: "QR Code nesta tela" });
  }
  if (estado.funcionario) {
    estado.formas.forEach((forma) => {
      opcoes.push({
        id: forma.pix && estado.cardapio.pix ? "pix" : "pago:" + forma.id,
        titulo: "Pago agora · " + forma.tipo,
        detalhe: forma.pix && estado.cardapio.pix ? "Gera o QR Code" : "Registra o pagamento no caixa",
        tipo: forma.id,
      });
    });
  }
  opcoes.push({ id: "depois", titulo: "Pagar depois no caixa", detalhe: "A comanda fica em aberto" });
  estado.escolha = opcoes[0].id;
  opcoes.forEach((opcao) => {
    const botao = document.createElement("button");
    botao.type = "button";
    botao.dataset.id = opcao.id;
    botao.innerHTML = "<strong>" + escapar(opcao.titulo) + "</strong><div class='suave'>" + escapar(opcao.detalhe) + "</div>";
    botao.addEventListener("click", () => {
      estado.escolha = opcao.id;
      marcarFormas();
    });
    caixa.appendChild(botao);
  });
  marcarFormas();
  $("dlg-carrinho").close();
  $("dlg-checkout").showModal();
  $("nome").focus();
}

function marcarFormas() {
  $("formas").querySelectorAll("button").forEach((botao) => {
    botao.classList.toggle("ativo", botao.dataset.id === estado.escolha);
  });
}

async function enviarPedido(evento) {
  evento.preventDefault();
  if (estado.enviando) return;
  estado.enviando = true;
  $("btn-enviar").disabled = true;
  $("erro-pedido").textContent = "";
  const corpo = {
    nome: $("nome").value,
    mesa: $("mesa").value,
    itens: estado.carrinho.map((linha) => ({
      produto_id: linha.produto_id,
      quantidade: linha.quantidade,
      observacao: linha.observacao,
      opcoes: linha.opcoes_ids,
    })),
  };
  if (estado.escolha === "pix") {
    corpo.modo = "pix";
  } else if (estado.escolha === "depois") {
    corpo.modo = "depois";
  } else {
    corpo.modo = "pago";
    corpo.tipo_pagamento_id = Number(estado.escolha.slice(5));
  }
  try {
    const resposta = await post("api/pedido", corpo);
    $("dlg-checkout").close();
    if (resposta.situacao === "aguardando_pix") {
      mostrarPix(resposta);
    } else {
      mostrarSenha(resposta);
    }
  } catch (erro) {
    $("erro-pedido").textContent = erro.message;
  } finally {
    estado.enviando = false;
    $("btn-enviar").disabled = false;
  }
}

function mostrarPix(resposta) {
  estado.pix = resposta;
  sessionStorage.setItem("totem-pix", JSON.stringify(resposta));
  $("pix-valor").textContent = reais(resposta.valor_cent);
  $("pix-cola").value = resposta.copia_cola || "";
  const qr = $("pix-qr");
  if (resposta.imagem_base64) {
    qr.hidden = false;
    qr.src = "data:image/png;base64," + resposta.imagem_base64;
  } else {
    qr.hidden = true;
  }
  $("pix-estado").textContent = "Aguardando o pagamento…";
  $("dlg-pix").showModal();
  consultarPix();
}

async function consultarPix() {
  if (!estado.pix) return;
  clearTimeout(estado.timer);
  try {
    const resposta = await api("api/pedido/" + estado.pix.pedido_id + "?t=" + encodeURIComponent(estado.pix.segredo));
    if (resposta.copia_cola && !$("pix-cola").value) $("pix-cola").value = resposta.copia_cola;
    if (resposta.situacao === "pago") {
      estado.pix = null;
      sessionStorage.removeItem("totem-pix");
      $("dlg-pix").close();
      mostrarSenha(resposta);
      return;
    }
    if (resposta.situacao === "cancelado") {
      encerrarPix("O Pix foi cancelado.");
      return;
    }
    $("pix-estado").textContent = "Aguardando o pagamento…";
  } catch (erro) {
    $("pix-estado").textContent = erro.message;
  }
  estado.timer = setTimeout(consultarPix, 2000);
}

async function cancelarPix() {
  if (!estado.pix) {
    $("dlg-pix").close();
    return;
  }
  const guardado = estado.pix;
  clearTimeout(estado.timer);
  try {
    const resposta = await post("api/pedido/" + guardado.pedido_id + "/cancelar", { segredo: guardado.segredo });
    estado.pix = null;
    sessionStorage.removeItem("totem-pix");
    $("dlg-pix").close();
    if (resposta.situacao === "pago") mostrarSenha(resposta);
  } catch (erro) {
    $("pix-estado").textContent = erro.message;
    estado.pix = guardado;
    consultarPix();
  }
}

function encerrarPix(mensagem) {
  clearTimeout(estado.timer);
  estado.pix = null;
  sessionStorage.removeItem("totem-pix");
  $("dlg-pix").close();
  $("erro-pedido").textContent = mensagem;
}

function mostrarSenha(resposta) {
  estado.carrinho = [];
  atualizarBarra();
  const pago = resposta.situacao === "pago";
  const selo = $("senha-selo");
  selo.textContent = pago ? "PAGO" : "PAGAR DEPOIS";
  selo.className = "selo " + (pago ? "pago" : "aberto");
  $("senha-origem").textContent = estado.funcionario ? "Pedido do funcionário" : "Autoatendimento";
  $("senha-numero").textContent = resposta.senha;
  const mesa = resposta.mesa ? " · Mesa " + resposta.mesa : "";
  $("senha-detalhe").textContent = (resposta.nome || "") + mesa
    + (resposta.comanda ? " · Comanda " + resposta.comanda : "")
    + (resposta.total_cent ? " · " + reais(resposta.total_cent) : "");
  const cozinha = $("senha-cozinha");
  if (resposta.impresso === true) {
    cozinha.hidden = false;
    cozinha.className = "cozinha ok";
    cozinha.textContent = "Enviado para a cozinha";
    $("senha-aviso").textContent = "";
  } else if (resposta.impresso === false) {
    cozinha.hidden = false;
    cozinha.className = "cozinha falha";
    cozinha.textContent = "A comanda não foi para a cozinha";
    $("senha-aviso").textContent = resposta.aviso
      || "Peça para um funcionário reimprimir agora.";
  } else {
    cozinha.hidden = true;
    cozinha.textContent = "";
    $("senha-aviso").textContent = resposta.aviso || "";
  }
  clearTimeout(estado.timer);
  if (resposta.impresso === false && estado.funcionario) {
    $("senha-conta").textContent = "Reimprima em Pedidos antes do próximo cliente.";
    $("dlg-senha").showModal();
    return;
  }
  let segundos = 12;
  const contar = () => {
    $("senha-conta").textContent = "Próximo cliente em " + segundos + "s";
    if (segundos <= 0) {
      $("dlg-senha").close();
      return;
    }
    segundos -= 1;
    estado.timer = setTimeout(contar, 1000);
  };
  $("dlg-senha").showModal();
  contar();
}

async function entrar(evento) {
  evento.preventDefault();
  $("erro-login").textContent = "";
  try {
    await post("api/entrar", { nome: $("login-nome").value, senha: $("login-senha").value });
    $("login-senha").value = "";
    $("dlg-login").close();
    await lerSessao();
  } catch (erro) {
    $("erro-login").textContent = erro.message;
  }
}

async function lerSessao() {
  const sessao = await api("api/sessao");
  estado.funcionario = sessao.funcionario ? sessao.nome : null;
  estado.formas = sessao.formas || [];
  $("btn-func").textContent = estado.funcionario ? "Sair" : "Funcionário";
  $("btn-pedidos").hidden = !estado.funcionario;
  const faixa = $("faixa-func");
  faixa.hidden = !estado.funcionario;
  faixa.textContent = estado.funcionario ? "Modo funcionário · " + estado.funcionario : "";
}

async function sairOuEntrar() {
  if (!estado.funcionario) {
    $("erro-login").textContent = "";
    $("dlg-login").showModal();
    return;
  }
  await post("api/sair", {});
  await lerSessao();
}

async function listarPedidos() {
  const dados = await api("api/pedidos");
  const caixa = $("lista-pedidos");
  caixa.replaceChildren();
  if (!dados.pedidos.length) {
    caixa.textContent = "Nenhum pedido ainda.";
  }
  dados.pedidos.forEach((pedido) => {
    const bloco = document.createElement("div");
    bloco.className = "pedido";
    const texto = document.createElement("div");
    const selo = pedido.situacao === "pago" ? "PAGO" : (pedido.situacao === "aberto" ? "PAGAR DEPOIS" : pedido.situacao);
    const cozinha = document.createElement("div");
    function pintarCozinha(impresso) {
      if (pedido.situacao === "cancelado" || pedido.situacao === "aguardando_pix") {
        cozinha.textContent = "";
        cozinha.className = "suave";
        return;
      }
      if (impresso === true) {
        cozinha.textContent = "Enviado para a cozinha";
        cozinha.className = "ok";
      } else if (impresso === false) {
        cozinha.textContent = "A comanda não foi para a cozinha";
        cozinha.className = "falha";
      } else {
        cozinha.textContent = "";
        cozinha.className = "suave";
      }
    }
    pintarCozinha(pedido.impresso);
    texto.innerHTML = "<strong>#" + pedido.senha + " · " + escapar(pedido.nome || "") + "</strong>"
      + "<div class='suave'>" + selo + (pedido.mesa ? " · Mesa " + escapar(pedido.mesa) : "")
      + (pedido.comanda ? " · Comanda " + pedido.comanda : "") + " · " + reais(pedido.total_cent) + "</div>";
    texto.appendChild(cozinha);
    const botao = document.createElement("button");
    botao.type = "button";
    botao.textContent = pedido.impresso === false ? "Reimprimir agora" : "Reimprimir";
    if (pedido.impresso === false) botao.className = "alerta";
    botao.disabled = pedido.situacao === "cancelado";
    botao.addEventListener("click", async () => {
      botao.disabled = true;
      try {
        const resposta = await post("api/reimprimir", { pedido_id: pedido.pedido_id });
        pintarCozinha(resposta.impresso);
        if (resposta.impresso === true) {
          botao.textContent = "Reimprimir";
          botao.className = "";
        } else {
          botao.textContent = "Falhou — tentar de novo";
          botao.className = "alerta";
        }
      } catch (erro) {
        botao.textContent = "Falhou — tentar de novo";
        botao.className = "alerta";
      }
      botao.disabled = false;
    });
    bloco.append(texto, botao);
    caixa.appendChild(bloco);
  });
  $("dlg-pedidos").showModal();
}

function instalar() {
  const solto = window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone;
  if (solto) return;
  const faixa = $("instalar");
  const ios = /iphone|ipad|ipod/i.test(navigator.userAgent);
  faixa.hidden = false;
  faixa.textContent = ios
    ? "Para instalar no iPhone ou iPad: Compartilhar → Adicionar à Tela de Início."
    : "Para instalar: no menu do navegador, Adicionar à tela inicial ou Instalar aplicativo.";
}

function ligar() {
  $("prod-menos").addEventListener("click", () => {
    estado.quantidade = Math.max(1, estado.quantidade - 1);
    $("prod-qtd").textContent = String(estado.quantidade);
  });
  $("prod-mais").addEventListener("click", () => {
    estado.quantidade = Math.min(20, estado.quantidade + 1);
    $("prod-qtd").textContent = String(estado.quantidade);
  });
  $("form-produto").addEventListener("submit", (evento) => {
    evento.preventDefault();
    adicionar();
  });
  document.querySelectorAll("[data-fecha]").forEach((botao) => {
    botao.addEventListener("click", () => $(botao.dataset.fecha).close());
  });
  $("barra").addEventListener("click", () => {
    desenharCarrinho();
    $("dlg-carrinho").showModal();
  });
  $("btn-pagar").addEventListener("click", abrirCheckout);
  $("form-checkout").addEventListener("submit", enviarPedido);
  $("pix-cancelar").addEventListener("click", cancelarPix);
  $("pix-desistir").addEventListener("click", cancelarPix);
  $("pix-copiar").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText($("pix-cola").value);
      $("pix-copiar").textContent = "Copiado";
    } catch (erro) {
      $("pix-cola").focus();
      $("pix-cola").select();
    }
  });
  $("senha-proximo").addEventListener("click", () => {
    clearTimeout(estado.timer);
    $("dlg-senha").close();
  });
  $("form-login").addEventListener("submit", entrar);
  $("btn-func").addEventListener("click", () => { sairOuEntrar().catch((erro) => { $("erro-login").textContent = erro.message; }); });
  $("btn-pedidos").addEventListener("click", () => { listarPedidos().catch(() => {}); });
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("sw.js", { scope: "/totem/" }).catch(() => {});
  }
  instalar();
}

async function iniciar() {
  ligar();
  try {
    estado.cardapio = await api("api/cardapio");
    $("loja").textContent = estado.cardapio.loja || "Cardápio";
    desenharGrupos();
    desenharGrade();
    await lerSessao();
    const guardado = sessionStorage.getItem("totem-pix");
    if (guardado) mostrarPix(JSON.parse(guardado));
  } catch (erro) {
    $("vazio").hidden = false;
    $("vazio").textContent = erro.message;
  }
}

iniciar();
