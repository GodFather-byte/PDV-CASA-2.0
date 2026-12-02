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
    campo.placeholder = "Pergunte ou peça: \"aumente a Skol lata para 5,50\", \"o que vendeu hoje?\"";
    const enviar = el("button", "Enviar", "copiloto-enviar");
    enviar.type = "submit";
    form.append(campo, enviar);
    painel.append(topo, lista, form);
    document.body.append(botao, painel);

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
          ? "Oi! Sou o " + estado.nome + ". Posso consultar vendas, estoque e preços, cadastrar produtos e ajustar preço e estoque. Toda alteração só vai para o caixa depois que você confirmar."
          : (estado.motivo || "O copiloto não está disponível agora.");
        lista.append(boas);
      }
      for (const m of estado.mensagens) {
        const b = el("div", null, "copiloto-msg " + (m.papel === "usuario" ? "copiloto-meu" : "copiloto-dele"));
        b.textContent = m.texto;
        lista.append(b);
        for (const p of m.propostas || []) lista.append(cartao(m, p));
      }
      if (estado.ocupado) lista.append(el("div", "Pensando…", "copiloto-msg copiloto-dele copiloto-pensando"));
      enviar.disabled = estado.ocupado || !estado.ativo;
      campo.disabled = !estado.ativo;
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
      desenhar();
    }

    async function mandar(texto) {
      estado.mensagens.push({ papel: "usuario", texto: texto });
      estado.ocupado = true;
      desenhar();
      const historico = estado.mensagens.slice(-LIMITE).map((m) => ({ papel: m.papel, texto: m.texto }));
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
      if (sim) { desenhar(); campo.focus(); }
    }

    botao.addEventListener("click", () => abrir(!estado.aberto));
    fechar.addEventListener("click", () => abrir(false));
    limpar.addEventListener("click", () => { estado.mensagens = []; guardar(chave, []); desenhar(); });
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const texto = campo.value.trim();
      if (!texto || estado.ocupado || !estado.ativo) return;
      campo.value = "";
      mandar(texto);
    });
    campo.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); form.requestSubmit(); }
    });

    atual = {
      desmontar() { botao.remove(); painel.remove(); atual = null; },
    };
    carregar();
    return atual;
  }

  window.CopilotoWill = {
    montar: montar,
    desmontar() { if (atual) atual.desmontar(); },
  };
})();
