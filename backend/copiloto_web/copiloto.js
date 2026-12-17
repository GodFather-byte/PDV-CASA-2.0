/* Copiloto do WillPDV: botão no canto e conversa com a IA da loja. Cada página (central, retaguarda, painel do dono)
   chama CopilotoWill.montar({...}) com as suas próprias funções de API; este arquivo não conhece senha nem token.
   As alterações chegam como cartões com "Confirmar": só o clique do usuário manda para o caixa. */
(function () {
  "use strict";
  const LIMITE = 24;
  let atual = null;

  function el(tag, texto, classe) {
    const e = document.createElement(tag);
    if (texto !== undefined && texto !== null) e.textContent = texto;
    if (classe) e.className = classe;
    return e;
  }

  function guardar(chave, mensagens) {
    try { sessionStorage.setItem("copiloto:" + chave, JSON.stringify(mensagens.slice(-40))); } catch (_) { /* sem armazenamento */ }
  }

  function ler(chave) {
    try {
      const v = JSON.parse(sessionStorage.getItem("copiloto:" + chave) || "[]");
      return Array.isArray(v) ? v : [];
    } catch (_) { return []; }
  }

  const EXEMPLOS = [
    "Crie a dose de 50 ml da garrafa ",
    "Na dose de , pergunte qual energético vai e dê baixa no escolhido",
    "Deixe todas as doses com as mesmas perguntas da dose de ",
    "Monte um combo com ",
    "Aumente 10% o preço das cervejas",
    "Vendas por hora de hoje",
  ];

  /** Onde o botão cabe sem tapar a tela: a âncora visível do cabeçalho. Sem âncora (central), fica flutuante. */
  function ancoraVisivel() {
    for (const ancora of document.querySelectorAll("[data-copiloto-ancora]")) {
      if (ancora.offsetParent !== null) return ancora;
    }
    return null;
  }

  function encaixar(botao) {
    const ancora = ancoraVisivel();
    if (ancora) {
      ancora.append(botao);
      botao.classList.add("copiloto-na-barra");
    } else {
      document.body.append(botao);
      botao.classList.remove("copiloto-na-barra");
    }
  }

  function montar(opcoes) {
    if (atual) atual.desmontar();
    const chave = opcoes.chave || "geral";
    const estado = { mensagens: ler(chave), ocupado: false, aberto: false, nome: "Copiloto", ativo: true, motivo: "" };

    const botao = el("button", "", "copiloto-botao");
    botao.type = "button";
    botao.setAttribute("aria-label", "Abrir o copiloto");
    botao.append(el("span", "✦", "copiloto-icone"), el("span", "Copiloto", "copiloto-rotulo"));

    const painel = el("section", null, "copiloto-painel");
    painel.hidden = true;
    painel.setAttribute("aria-label", "Conversa com o copiloto");
    const topo = el("header", null, "copiloto-topo");
    const titulo = el("strong", "Copiloto");
    const limpar = el("button", "Nova conversa", "copiloto-link");
    limpar.type = "button";
    const fechar = el("button", "✕", "copiloto-fechar");
    fechar.type = "button";
    fechar.setAttribute("aria-label", "Fechar");
    topo.append(titulo, limpar, fechar);
    const lista = el("div", null, "copiloto-lista");
    lista.setAttribute("role", "log");
    const form = el("form", null, "copiloto-form");
    const campo = el("textarea");
    campo.rows = 2;
    campo.maxLength = 3000;
    campo.placeholder = "Pergunte ou peça: \"vendas por hora de hoje\", \"aumente a Skol lata para 5,50\"";
    const enviar = el("button", "Enviar", "copiloto-enviar");
    enviar.type = "submit";
    const MAX_FOTOS = 3;
    let fotos = [];                     // {tipo, dados}: vão só na próxima mensagem e não ficam guardadas no aparelho
    const arquivo = el("input");
    arquivo.type = "file";
    arquivo.accept = "image/*";
    arquivo.multiple = true;
    arquivo.hidden = true;
    const foto = el("button", "📷", "copiloto-foto");
    foto.type = "button";
    foto.title = "Anexar foto (produto, prateleira, nota de compra)";
    foto.setAttribute("aria-label", "Anexar foto");
    const anexos = el("div", "", "copiloto-anexos");
    anexos.hidden = true;

    function reduzir(arq) {
      // Foto do celular vem enorme: vira JPEG de até 1280 px antes de subir.
      return new Promise((resolver, recusar) => {
        const url = URL.createObjectURL(arq);
        const img = new Image();
        img.onload = () => {
          const escala = Math.min(1, 1280 / Math.max(img.width, img.height));
          const tela = document.createElement("canvas");
          tela.width = Math.max(1, Math.round(img.width * escala));
          tela.height = Math.max(1, Math.round(img.height * escala));
          tela.getContext("2d").drawImage(img, 0, 0, tela.width, tela.height);
          URL.revokeObjectURL(url);
          resolver({ tipo: "image/jpeg", dados: tela.toDataURL("image/jpeg", 0.8).split(",")[1] });
        };
        img.onerror = () => { URL.revokeObjectURL(url); recusar(new Error("Não consegui abrir essa foto.")); };
        img.src = url;
      });
    }

    function mostrarAnexos(aviso) {
      anexos.hidden = !fotos.length && !aviso;
      anexos.textContent = aviso || (fotos.length ? fotos.length + " foto(s) anexada(s). Toque em Enviar." : "");
    }

    foto.addEventListener("click", () => arquivo.click());
    arquivo.addEventListener("change", async () => {
      let aviso = "";
      for (const arq of Array.from(arquivo.files || [])) {
        if (fotos.length >= MAX_FOTOS) { aviso = "No máximo " + MAX_FOTOS + " fotos por mensagem."; break; }
        try { fotos.push(await reduzir(arq)); } catch (erro) { aviso = erro.message; }
      }
      arquivo.value = "";
      mostrarAnexos(aviso);
    });
    form.append(arquivo, foto, campo, enviar);
    painel.append(topo, lista, anexos, form);
    encaixar(botao);
    document.body.append(painel);

    function rolar() { lista.scrollTop = lista.scrollHeight; }

    function cartao(m, proposta) {
      const c = el("div", null, "copiloto-cartao");
      c.append(el("strong", proposta.titulo));
      const ul = el("ul");
      for (const l of proposta.linhas || []) ul.append(el("li", l));
      c.append(ul);
      const acoes = el("div", null, "copiloto-acoes");
      const situacao = el("span", proposta.situacao || "", "copiloto-situacao");
      if (!proposta.situacao) {
        const ok = el("button", "Confirmar", "copiloto-confirmar");
        ok.type = "button";
        const nao = el("button", "Descartar", "copiloto-link");
        nao.type = "button";
        ok.addEventListener("click", async () => {
          ok.disabled = nao.disabled = true;
          situacao.textContent = "Enviando ao caixa…";
          try {
            await opcoes.confirmar(proposta);
            proposta.situacao = "Confirmado: o caixa aplica em instantes.";
          } catch (erro) {
            proposta.situacao = "";
            ok.disabled = nao.disabled = false;
            situacao.textContent = erro.message || "Não deu para enviar.";
            return;
          }
          guardar(chave, estado.mensagens);
          desenhar();
        });
        nao.addEventListener("click", () => {
          proposta.situacao = "Descartado.";
          guardar(chave, estado.mensagens);
          desenhar();
        });
        acoes.append(ok, nao);
      }
      acoes.append(situacao);
      c.append(acoes);
      return c;
    }

    function desenhar() {
      lista.replaceChildren();
      if (!estado.mensagens.length) {
        const boas = el("div", null, "copiloto-msg copiloto-dele");
        boas.textContent = estado.ativo
          ? "Oi! Sou o " + estado.nome + ". Posso mostrar as vendas hora a hora com o que vendeu, cada cupom, o caixa aberto, fechamentos e sangrias; consultar estoque e preços; cadastrar produtos, criar doses e combos, montar a composição e as perguntas do caixa (qual energético vai na dose), ajustar preço e estoque e preencher o NCM pela tabela oficial. Também leio foto de produto ou de nota de compra. Toda alteração só vai para o caixa depois que você confirmar."
          : (estado.motivo || "O copiloto não está disponível agora.");
        lista.append(boas);
        if (estado.ativo) {
          // Pedidos prontos: tocar só escreve no campo (não envia nem gasta a IA); a pessoa completa e manda.
          const exemplos = el("div", null, "copiloto-exemplos");
          EXEMPLOS.forEach((texto) => {
            const b = el("button", texto, "copiloto-exemplo");
            b.type = "button";
            b.addEventListener("click", () => {
              campo.value = texto;
              campo.focus();
              campo.setSelectionRange(texto.length, texto.length);
            });
            exemplos.append(b);
          });
          lista.append(exemplos);
        }
      }
      for (const m of estado.mensagens) {
        const b = el("div", null, "copiloto-msg " + (m.papel === "usuario" ? "copiloto-meu" : "copiloto-dele"));
        b.textContent = (m.fotos ? "📷 " + m.fotos + " foto(s)\n" : "") + m.texto;
        lista.append(b);
        for (const p of m.propostas || []) lista.append(cartao(m, p));
      }
      if (estado.ocupado) lista.append(el("div", "Pensando…", "copiloto-msg copiloto-dele copiloto-pensando"));
      enviar.disabled = estado.ocupado || !estado.ativo;
      campo.disabled = !estado.ativo;
      foto.disabled = estado.ocupado || !estado.ativo;
      rolar();
    }

    async function carregar() {
      try {
        const info = await opcoes.info();
        estado.nome = info.nome || "Copiloto";
        estado.ativo = !!info.ativo;
        estado.motivo = info.motivo || "";
      } catch (erro) {
        estado.ativo = false;
        estado.motivo = erro.message || "Sem conexão com a nuvem.";
      }
      titulo.textContent = estado.nome;
      botao.querySelector(".copiloto-rotulo").textContent = estado.nome;
      botao.setAttribute("aria-label", "Abrir o " + estado.nome);
      desenhar();
    }

    async function mandar(texto, imagens) {
      const nova = { papel: "usuario", texto: texto };
      if (imagens.length) nova.fotos = imagens.length;          // guarda só a quantidade, nunca a imagem
      estado.mensagens.push(nova);
      estado.ocupado = true;
      desenhar();
      const recentes = estado.mensagens.slice(-LIMITE);
      const historico = recentes.map((m, i) => {
        const item = { papel: m.papel, texto: m.texto };
        if (m.fotos) item.imagens = i === recentes.length - 1 ? imagens : [{}];
        return item;
      });
      try {
        const r = await opcoes.enviar(historico);
        estado.mensagens.push({ papel: "copiloto", texto: r.texto || "", propostas: r.propostas || [] });
      } catch (erro) {
        estado.mensagens.push({ papel: "copiloto", texto: "⚠ " + (erro.message || "Não consegui responder agora.") });
      } finally {
        estado.ocupado = false;
        guardar(chave, estado.mensagens);
        desenhar();
        campo.focus();
      }
    }

    function abrir(sim) {
      estado.aberto = sim;
      painel.hidden = !sim;
      botao.classList.toggle("copiloto-ativo", sim);
      document.body.classList.toggle("copiloto-aberto", sim);
      if (sim) { desenhar(); campo.focus(); }
    }

    botao.addEventListener("click", () => abrir(!estado.aberto));
    fechar.addEventListener("click", () => abrir(false));
    limpar.addEventListener("click", () => { estado.mensagens = []; guardar(chave, []); desenhar(); });
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const texto = campo.value.trim();
      if ((!texto && !fotos.length) || estado.ocupado || !estado.ativo) return;
      campo.value = "";
      const imagens = fotos;
      fotos = [];
      mostrarAnexos("");
      mandar(texto || "Veja a(s) foto(s).", imagens);
    });
    campo.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); form.requestSubmit(); }
    });

    atual = {
      desmontar() {
        botao.remove();
        painel.remove();
        document.body.classList.remove("copiloto-aberto");
        atual = null;
      },
      /** A página trocou de tela (loja ↔ resumo da rede): o botão vai para o cabeçalho que está na tela. */
      encaixar() { encaixar(botao); },
      /** Abre o copiloto com o pedido já escrito (a contagem pelo celular manda o código de barras que não achou).
       *  Não envia sozinho: quem pediu completa o preço e confere antes. */
      escrever(texto) {
        if (!estado.ativo) return false;                 // IA desligada na loja: quem chamou mostra outro caminho
        abrir(true);
        campo.value = texto;
        campo.focus();
        campo.setSelectionRange(texto.length, texto.length);
        return true;
      },
    };
    carregar();
    return atual;
  }

  window.CopilotoWill = {
    montar: montar,
    desmontar() { if (atual) atual.desmontar(); },
    escrever(texto) { return atual ? atual.escrever(texto) : false; },
    encaixar() { if (atual) atual.encaixar(); },
  };
})();
