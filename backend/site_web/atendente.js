// Atendente com IA do site: balão de conversa que tira dúvidas e leva ao teste grátis ou ao WhatsApp.
// A conversa fica só nesta página (não é gravada). Se a IA estiver desligada, o botão nem aparece.
(function () {
  "use strict";
  const raiz = document.getElementById("atendente");
  if (!raiz) return;
  const abrir = document.getElementById("atendente-abrir");
  const painel = document.getElementById("atendente-painel");
  const fechar = document.getElementById("atendente-fechar");
  const lista = document.getElementById("atendente-lista");
  const form = document.getElementById("atendente-form");
  const campo = form.querySelector("textarea");
  const enviar = form.querySelector("button");
  const conversa = [];
  let ocupado = false;

  // A IA marca destaque com **; vira negrito, sempre como texto (nunca HTML da resposta).
  function escrever(no, texto) {
    no.textContent = "";
    texto.split(/\*\*(\S(?:[^*]*\S)?)\*\*/).forEach((parte, i) => {
      if (i % 2 === 0) { no.append(parte); return; }
      const forte = document.createElement("strong");
      forte.textContent = parte;
      no.append(forte);
    });
  }

  function balao(texto, meu) {
    const no = document.createElement("div");
    no.className = "atendente-msg " + (meu ? "meu" : "dele");
    no.textContent = texto;
    lista.append(no);
    lista.scrollTop = lista.scrollHeight;
    return no;
  }

  function mostrar(sim) {
    painel.hidden = !sim;
    abrir.setAttribute("aria-expanded", sim ? "true" : "false");
    if (sim) {
      if (!lista.childElementCount) balao("Oi! Sou o atendente do WillPDV. Me conta: qual é o seu negócio?", false);
      campo.focus();
    }
  }

  async function perguntar(texto) {
    conversa.push({ papel: "visitante", texto: texto });
    balao(texto, true);
    ocupado = true;
    enviar.disabled = true;
    const espera = balao("Digitando…", false);
    let resposta = "";
    try {
      const r = await fetch("/v1/site/atendente", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mensagens: conversa.slice(-12) }),
      });
      const dados = await r.json().catch(() => ({}));
      resposta = r.ok ? (dados.texto || "") : (typeof dados.detail === "string" ? dados.detail : "");
    } catch (erro) {
      resposta = "";
    }
    resposta = resposta || "Não consegui responder agora. Chame no WhatsApp que a gente resolve.";
    escrever(espera, resposta);
    conversa.push({ papel: "atendente", texto: resposta });
    ocupado = false;
    enviar.disabled = false;
    lista.scrollTop = lista.scrollHeight;
    campo.focus();
  }

  abrir.addEventListener("click", () => mostrar(painel.hidden));
  fechar.addEventListener("click", () => mostrar(false));
  form.addEventListener("submit", (evento) => {
    evento.preventDefault();
    const texto = campo.value.trim();
    if (!texto || ocupado) return;
    campo.value = "";
    perguntar(texto.slice(0, 600));
  });
  campo.addEventListener("keydown", (evento) => {
    if (evento.key === "Enter" && !evento.shiftKey) { evento.preventDefault(); form.requestSubmit(); }
  });

  fetch("/v1/site/atendente").then((r) => r.json()).then((d) => { if (d && d.ativo) raiz.hidden = false; }).catch(() => {});
})();
