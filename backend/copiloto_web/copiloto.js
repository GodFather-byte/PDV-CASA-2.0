/* Copiloto do WillPDV: botão e conversa com a IA da loja, o mesmo nas três páginas (central, retaguarda, painel do dono).
   Cada página chama CopilotoWill.montar({chave, api}) com a sua função de API; este arquivo não conhece senha nem token.
   - Duas IAs (Claude e Gemini), escolhidas no topo da conversa.
   - Anexos: foto, PDF e áudio (gravado aqui mesmo ou de arquivo). Nada disso fica guardado no aparelho.
   - As conversas ficam guardadas na nuvem; "Conversas" lista, abre e apaga.
   - As alterações chegam como cartões com "Confirmar": só o clique do usuário manda para o caixa.
   - O texto da IA nunca vira HTML: a formatação (negrito, lista, tabela) é montada nó a nó. */
(function () {
  "use strict";
  const LIMITE = 24;
  const MAX_SEGUNDOS = 120;               // de áudio por pedido
  const TAXA_WAV = 16000;
  let atual = null;

  function el(tag, texto, classe) {
    const e = document.createElement(tag);
    if (texto !== undefined && texto !== null) e.textContent = texto;
    if (classe) e.className = classe;
    return e;
  }

  function botao(texto, classe, rotulo) {
    const b = el("button", texto, classe);
    b.type = "button";
    if (rotulo) { b.title = rotulo; b.setAttribute("aria-label", rotulo); }
    return b;
  }

  function guardar(chave, valor) {
    try { sessionStorage.setItem("copiloto:" + chave, JSON.stringify(valor)); } catch (_) { /* sem armazenamento */ }
  }

  function ler(chave, padrao) {
    try {
      const v = JSON.parse(sessionStorage.getItem("copiloto:" + chave) || "null");
      return v === null ? padrao : v;
    } catch (_) { return padrao; }
  }

  function preferida(valor) {
    try {
      if (valor === undefined) return localStorage.getItem("copiloto:ia") || "";
      localStorage.setItem("copiloto:ia", valor);
    } catch (_) { /* sem armazenamento */ }
    return valor || "";
  }

  const EXEMPLOS = [
    "Vendas por hora de hoje",
    "Crie a dose de 50 ml da garrafa ",
    "Na dose de , pergunte qual energético vai e dê baixa no escolhido",
    "Monte um combo com ",
    "Aumente 10% o preço das cervejas",
    "Cadastre o cliente ",
    "Quais contas vencem esta semana?",
  ];

  // ------------------------------------------------------------------ formatação segura do texto da IA
  /** **negrito**, *itálico* e `código` dentro de uma linha, sempre como nós de texto. */
  function emLinha(pai, texto) {
    const padrao = /\*\*([^*\n]+)\*\*|`([^`\n]+)`|\*([^\s*][^*\n]*)\*/g;
    let fim = 0;
    let m;
    while ((m = padrao.exec(texto))) {
      if (m[3] !== undefined && /\s$/.test(m[3])) continue;       // "2 * 3 * 4" não é itálico
      if (m.index > fim) pai.append(texto.slice(fim, m.index));
      if (m[1] !== undefined) pai.append(el("strong", m[1]));
      else if (m[2] !== undefined) pai.append(el("code", m[2]));
      else pai.append(el("em", m[3]));
      fim = padrao.lastIndex;
    }
    if (fim < texto.length) pai.append(texto.slice(fim));
  }

  function celulas(linha) {
    const partes = linha.trim().replace(/^\|/, "").replace(/\|$/, "").split("|");
    return partes.map((p) => p.trim());
  }

  const EH_TABELA = /^\s*\|.*\|\s*$/;
  const EH_DIVISORIA = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
  const EH_ITEM = /^\s*(?:[-*•]|\d+[.)])\s+(.*)$/;
  const EH_NUMERADO = /^\s*\d+[.)]\s+/;

  function formatar(texto) {
    const raiz = document.createDocumentFragment();
    const linhas = String(texto || "").replace(/\r/g, "").split("\n");
    let i = 0;
    while (i < linhas.length) {
      const linha = linhas[i];
      if (/^\s*```/.test(linha)) {
        const bloco = [];
        i += 1;
        while (i < linhas.length && !/^\s*```/.test(linhas[i])) { bloco.push(linhas[i]); i += 1; }
        i += 1;
        raiz.append(el("pre", bloco.join("\n"), "copiloto-codigo"));
      } else if (EH_TABELA.test(linha)) {
        const tabela = el("table");
        let cabecalho = i + 1 < linhas.length && EH_DIVISORIA.test(linhas[i + 1]);
        while (i < linhas.length && EH_TABELA.test(linhas[i])) {
          if (!EH_DIVISORIA.test(linhas[i])) {
            const tr = el("tr");
            for (const c of celulas(linhas[i])) {
              const celula = el(cabecalho ? "th" : "td");
              emLinha(celula, c);
              tr.append(celula);
            }
            tabela.append(tr);
            cabecalho = false;
          }
          i += 1;
        }
        const moldura = el("div", null, "copiloto-tabela");
        moldura.append(tabela);
        raiz.append(moldura);
      } else if (EH_ITEM.test(linha)) {
        const lista = el(EH_NUMERADO.test(linha) ? "ol" : "ul");
        while (i < linhas.length && EH_ITEM.test(linhas[i])) {
          const li = el("li");
          emLinha(li, EH_ITEM.exec(linhas[i])[1]);
          lista.append(li);
          i += 1;
        }
        raiz.append(lista);
      } else if (!linha.trim()) {
        i += 1;
      } else {
        const p = el("p");
        let primeira = true;
        while (i < linhas.length && linhas[i].trim() && !EH_TABELA.test(linhas[i]) && !EH_ITEM.test(linhas[i])
               && !/^\s*```/.test(linhas[i])) {
          if (!primeira) p.append(el("br"));
          const titulo = /^\s*#{1,6}\s+(.*)$/.exec(linhas[i]);
          if (titulo) p.append(el("strong", titulo[1].replace(/\*\*/g, "")));
          else emLinha(p, linhas[i]);
          primeira = false;
          i += 1;
        }
        raiz.append(p);
      }
    }
    return raiz;
  }

  // ------------------------------------------------------------------ arquivos
  function emBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    let texto = "";
    for (let i = 0; i < bytes.length; i += 0x8000) {
      texto += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    }
    return btoa(texto);
  }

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

  /** Qualquer áudio que o navegador saiba abrir vira WAV de 16 kHz, mono: o formato que a IA aceita sem dúvida. */
  async function paraWav(blob) {
    const Contexto = window.AudioContext || window.webkitAudioContext;
    if (!Contexto) throw new Error("Este navegador não prepara áudio.");
    const contexto = new Contexto();
    try {
      const bruto = await blob.arrayBuffer();
      const audio = await new Promise((ok, erro) => {
        const promessa = contexto.decodeAudioData(bruto, ok, erro);
        if (promessa && promessa.catch) promessa.catch(erro);
      });
      const total = Math.min(audio.length, Math.floor(MAX_SEGUNDOS * audio.sampleRate));
      const mono = new Float32Array(total);
      for (let c = 0; c < audio.numberOfChannels; c += 1) {
        const canal = audio.getChannelData(c);
        for (let i = 0; i < total; i += 1) mono[i] += canal[i] / audio.numberOfChannels;
      }
      const passo = audio.sampleRate / TAXA_WAV;
      const n = Math.floor(total / passo);
      const saida = new DataView(new ArrayBuffer(44 + n * 2));
      const escrever = (posicao, texto) => { for (let i = 0; i < texto.length; i += 1) saida.setUint8(posicao + i, texto.charCodeAt(i)); };
      escrever(0, "RIFF"); saida.setUint32(4, 36 + n * 2, true); escrever(8, "WAVE"); escrever(12, "fmt ");
      saida.setUint32(16, 16, true); saida.setUint16(20, 1, true); saida.setUint16(22, 1, true);
      saida.setUint32(24, TAXA_WAV, true); saida.setUint32(28, TAXA_WAV * 2, true); saida.setUint16(32, 2, true);
      saida.setUint16(34, 16, true); escrever(36, "data"); saida.setUint32(40, n * 2, true);
      for (let i = 0; i < n; i += 1) {
        const ini = Math.floor(i * passo);
        const fim = Math.max(ini + 1, Math.min(total, Math.floor((i + 1) * passo)));
        let soma = 0;
        for (let j = ini; j < fim; j += 1) soma += mono[j];
        const v = Math.max(-1, Math.min(1, soma / (fim - ini)));
        saida.setInt16(44 + i * 2, v < 0 ? v * 0x8000 : v * 0x7fff, true);
      }
      return { tipo: "audio/wav", dados: emBase64(saida.buffer), segundos: Math.round(n / TAXA_WAV) };
    } finally {
      if (contexto.close) contexto.close();
    }
  }

  function minutos(segundos) {
    return Math.floor(segundos / 60) + ":" + String(Math.floor(segundos % 60)).padStart(2, "0");
  }

  /** Onde o botão cabe sem tapar a tela: a âncora visível do cabeçalho. Sem âncora (central), fica flutuante. */
  function ancoraVisivel() {
    for (const ancora of document.querySelectorAll("[data-copiloto-ancora]")) {
      if (ancora.offsetParent !== null) return ancora;
    }
    return null;
  }

  function encaixar(abre) {
    const ancora = ancoraVisivel();
    if (ancora) {
      ancora.append(abre);
      abre.classList.add("copiloto-na-barra");
    } else {
      document.body.append(abre);
      abre.classList.remove("copiloto-na-barra");
    }
  }

  function montar(opcoes) {
    if (atual) atual.desmontar();
    const chave = opcoes.chave || "geral";
    const temApi = typeof opcoes.api === "function";       // página antiga (em cache) ainda manda info/enviar/confirmar
    const estado = {
      mensagens: temApi ? [] : ler(chave, []), conversa: temApi ? ler(chave + ":conversa", null) : null,
      ocupado: false, aberto: false, nome: "Copiloto", ativo: true, motivo: "", restantes: null,
      ias: [], ia: "", limites: { fotos: 3, pdf_mb: 4, audio_mb: 4 }, anexos: [], gravando: null, carregada: false,
    };

    function chamar(caminho, corpo) { return opcoes.api(caminho, corpo); }

    // ---------------------------------------------------------------- estrutura
    const abre = botao("", "copiloto-botao", "Abrir o copiloto");
    abre.append(el("span", "✦", "copiloto-icone"), el("span", "Copiloto", "copiloto-rotulo"));

    const painel = el("section", null, "copiloto-painel");
    painel.hidden = true;
    painel.setAttribute("aria-label", "Conversa com o copiloto");
    const topo = el("header", null, "copiloto-topo");
    const titulo = el("strong", "Copiloto");
    const seletor = el("div", null, "copiloto-ias");
    seletor.setAttribute("role", "group");
    seletor.setAttribute("aria-label", "Qual IA responde");
    const verConversas = botao("☰", "copiloto-topo-botao", "Conversas guardadas");
    const nova = botao("＋", "copiloto-topo-botao", "Nova conversa");
    const expandir = botao("⤢", "copiloto-topo-botao", "Aumentar ou diminuir a janela");
    const fechar = botao("✕", "copiloto-topo-botao copiloto-fechar", "Fechar");
    topo.append(verConversas, titulo, nova, expandir, fechar);
    verConversas.hidden = !temApi;

    const gaveta = el("div", null, "copiloto-gaveta");
    gaveta.hidden = true;
    const lista = el("div", null, "copiloto-lista");
    lista.setAttribute("role", "log");
    const anexos = el("div", null, "copiloto-anexos");
    anexos.hidden = true;
    const form = el("form", null, "copiloto-form");
    const campo = el("textarea");
    campo.rows = 1;
    campo.maxLength = 3000;
    campo.placeholder = "Pergunte ou peça";
    campo.setAttribute("aria-label", "Mensagem para o copiloto");
    const arquivo = el("input");
    arquivo.type = "file";
    arquivo.accept = "image/*,application/pdf,audio/*";
    arquivo.multiple = true;
    arquivo.hidden = true;
    const anexar = botao("📎", "copiloto-foto", "Anexar foto, PDF ou áudio");
    const microfone = botao("🎤", "copiloto-foto copiloto-mic", "Gravar o pedido falado");
    const enviar = el("button", "Enviar", "copiloto-enviar");
    enviar.type = "submit";
    form.append(arquivo, anexar, microfone, campo, enviar);
    // Embaixo do campo, como nos chats de IA: qual IA responde, o que ela faz e quantas perguntas restam no mês.
    const rodape = el("div", null, "copiloto-rodape");
    const dica = el("span", "", "copiloto-dica");
    const resto = el("span", "", "copiloto-resto");
    rodape.append(seletor, dica, resto);
    painel.append(topo, gaveta, lista, anexos, form, rodape);
    encaixar(abre);
    document.body.append(painel);

    function rolar() { lista.scrollTop = lista.scrollHeight; }

    function iaAtual() { return estado.ias.find((i) => i.id === estado.ia) || null; }

    // ---------------------------------------------------------------- seletor de IA
    function desenharIas() {
      seletor.replaceChildren();
      seletor.hidden = estado.ias.length < 2;
      for (const ia of estado.ias) {
        const b = botao(ia.nome, "copiloto-ia" + (ia.id === estado.ia ? " copiloto-ia-ativa" : ""), ia.descricao || ia.nome);
        b.setAttribute("aria-pressed", ia.id === estado.ia ? "true" : "false");
        b.disabled = estado.ias.length < 2 || estado.ocupado;
        b.addEventListener("click", () => {
          estado.ia = preferida(ia.id);
          desenharIas();
          desenharRodape();
          campo.focus();
        });
        seletor.append(b);
      }
      const ia = iaAtual();
      microfone.hidden = !(ia && ia.audio);
    }

    function desenharRodape() {
      const ia = iaAtual();
      dica.textContent = estado.gravando
        ? "Gravando… " + minutos((Date.now() - estado.gravando.inicio) / 1000) + " (toque em ■ para terminar)"
        : (ia ? (estado.ias.length > 1 ? "" : ia.nome + ". ") + (ia.descricao || "") : "") + (estado.recado ? " " + estado.recado : "");
      dica.title = dica.textContent;
      dica.classList.toggle("copiloto-aviso", !!estado.gravando);
      resto.textContent = typeof estado.restantes === "number" ? estado.restantes + " restantes no mês" : "";
      rodape.hidden = !estado.ativo || (!dica.textContent && !resto.textContent && estado.ias.length < 2);
    }

    // ---------------------------------------------------------------- anexos
    function contar(classe) { return estado.anexos.filter((a) => a.classe === classe).length; }

    function desenharAnexos(aviso) {
      anexos.replaceChildren();
      estado.anexos.forEach((a, posicao) => {
        const ficha = el("span", null, "copiloto-ficha");
        ficha.append(el("span", (a.classe === "foto" ? "📷 " : a.classe === "pdf" ? "📄 " : "🎤 ") + a.nome));
        const tirar = botao("✕", "copiloto-tirar", "Tirar " + a.nome);
        tirar.addEventListener("click", () => { estado.anexos.splice(posicao, 1); desenharAnexos(""); });
        ficha.append(tirar);
        anexos.append(ficha);
      });
      if (aviso) anexos.append(el("span", aviso, "copiloto-aviso"));
      anexos.hidden = !estado.anexos.length && !aviso;
    }

    async function juntar(arq) {
      const tipo = (arq.type || "").toLowerCase();
      if (tipo.startsWith("image/")) {
        if (contar("foto") >= estado.limites.fotos) throw new Error("No máximo " + estado.limites.fotos + " fotos por mensagem.");
        const foto = await reduzir(arq);
        estado.anexos.push({ classe: "foto", nome: "foto " + (contar("foto") + 1), tipo: foto.tipo, dados: foto.dados });
      } else if (tipo === "application/pdf" || /\.pdf$/i.test(arq.name || "")) {
        if (contar("pdf")) throw new Error("Um PDF por mensagem.");
        if (arq.size > estado.limites.pdf_mb * 1000000) throw new Error("O PDF precisa ter até " + estado.limites.pdf_mb + " MB.");
        estado.anexos.push({ classe: "pdf", nome: (arq.name || "arquivo.pdf").slice(0, 40), tipo: "application/pdf",
                             dados: emBase64(await arq.arrayBuffer()) });
      } else if (tipo.startsWith("audio/") || /\.(mp3|wav|ogg|m4a|aac|flac|webm)$/i.test(arq.name || "")) {
        await juntarAudio(arq, (arq.name || "áudio").slice(0, 40));
      } else {
        throw new Error("Aceito foto, PDF ou áudio.");
      }
    }

    async function juntarAudio(blob, nome) {
      const ia = iaAtual();
      if (!ia || !ia.audio) throw new Error("Áudio precisa do Gemini ligado na nuvem.");
      if (contar("audio")) throw new Error("Um áudio por mensagem.");
      const wav = await paraWav(blob).catch(() => { throw new Error("Não consegui abrir esse áudio."); });
      if (wav.segundos < 1) throw new Error("O áudio ficou vazio. Grave de novo.");
      estado.anexos.push({ classe: "audio", nome: nome + " (" + minutos(wav.segundos) + ")", tipo: wav.tipo, dados: wav.dados });
    }

    anexar.addEventListener("click", () => arquivo.click());
    arquivo.addEventListener("change", async () => {
      let aviso = "";
      for (const arq of Array.from(arquivo.files || [])) {
        try { await juntar(arq); } catch (erro) { aviso = erro.message || "Não consegui anexar."; }
      }
      arquivo.value = "";
      desenharAnexos(aviso);
    });

    // ---------------------------------------------------------------- pedido falado
    function pararGravacao() {
      if (estado.gravando && estado.gravando.gravador.state !== "inactive") estado.gravando.gravador.stop();
    }

    async function gravar() {
      if (estado.gravando) { pararGravacao(); return; }
      if (!navigator.mediaDevices || !window.MediaRecorder) {
        desenharAnexos("Este navegador não grava áudio. Anexe um arquivo de áudio pelo clipe.");
        return;
      }
      let fluxo;
      try {
        fluxo = await navigator.mediaDevices.getUserMedia({ audio: true });
      } catch (_) {
        desenharAnexos("Permita o microfone no navegador para gravar o pedido.");
        return;
      }
      const gravador = new MediaRecorder(fluxo);
      const pedacos = [];
      gravador.addEventListener("dataavailable", (ev) => { if (ev.data && ev.data.size) pedacos.push(ev.data); });
      gravador.addEventListener("stop", async () => {
        fluxo.getTracks().forEach((t) => t.stop());
        if (estado.gravando) clearInterval(estado.gravando.relogio);
        estado.gravando = null;
        microfone.textContent = "🎤";
        microfone.classList.remove("copiloto-gravando");
        let aviso = "";
        try {
          await juntarAudio(new Blob(pedacos, { type: gravador.mimeType || "audio/webm" }), "pedido falado");
        } catch (erro) { aviso = erro.message || "Não consegui preparar o áudio."; }
        desenharAnexos(aviso);
        desenharRodape();
        campo.focus();
      });
      estado.gravando = { gravador: gravador, inicio: Date.now(), relogio: setInterval(() => {
        if (!estado.gravando) return;
        if ((Date.now() - estado.gravando.inicio) / 1000 >= MAX_SEGUNDOS) pararGravacao();
        desenharRodape();
      }, 500) };
      microfone.textContent = "■";
      microfone.classList.add("copiloto-gravando");
      gravador.start();
      desenharRodape();
    }

    microfone.addEventListener("click", gravar);

    // ---------------------------------------------------------------- cartões de proposta
    function cartao(proposta) {
      const c = el("div", null, "copiloto-cartao");
      c.append(el("strong", proposta.titulo));
      const ul = el("ul");
      for (const l of proposta.linhas || []) ul.append(el("li", l));
      c.append(ul);
      const acoes = el("div", null, "copiloto-acoes");
      const situacao = el("span", proposta.situacao || "", "copiloto-situacao");
      if (!proposta.situacao) {
        const ok = botao("Confirmar", "copiloto-confirmar");
        const nao = botao("Descartar", "copiloto-link");
        ok.addEventListener("click", async () => {
          ok.disabled = nao.disabled = true;
          situacao.textContent = "Enviando ao caixa…";
          try {
            if (temApi) {
              const r = await chamar("/confirmar", { proposta: proposta, conversa: estado.conversa });
              if (typeof opcoes.aoConfirmar === "function") opcoes.aoConfirmar(r);
            } else {
              await opcoes.confirmar(proposta);
            }
            proposta.situacao = "Confirmado: o caixa aplica em instantes.";
          } catch (erro) {
            ok.disabled = nao.disabled = false;
            situacao.textContent = erro.message || "Não deu para enviar.";
            return;
          }
          lembrar();
          desenhar();
        });
        nao.addEventListener("click", () => {
          proposta.situacao = "Descartado.";
          if (temApi && estado.conversa) {
            chamar("/descartar", { conversa: estado.conversa, assinatura: proposta.assinatura }).catch(() => {});
          }
          lembrar();
          desenhar();
        });
        acoes.append(ok, nao);
      }
      acoes.append(situacao);
      c.append(acoes);
      return c;
    }

    function lembrar() {
      if (temApi) guardar(chave + ":conversa", estado.conversa);
      else guardar(chave, estado.mensagens.slice(-40));
    }

    // ---------------------------------------------------------------- conversa
    function marcaDosAnexos(a) {
      if (!a) return "";
      const partes = [];
      if (a.fotos) partes.push("📷 " + a.fotos + " foto(s)");
      if (a.pdf) partes.push("📄 PDF");
      if (a.audio) partes.push("🎤 áudio");
      return partes.length ? partes.join(" · ") + "\n" : "";
    }

    function balao(m) {
      const meu = m.papel === "usuario";
      const b = el("div", null, "copiloto-msg " + (meu ? "copiloto-meu" : "copiloto-dele") + (m.erro ? " copiloto-erro" : ""));
      if (meu || m.erro) {
        b.textContent = marcaDosAnexos(m.anexos) + m.texto;
      } else {
        b.classList.add("copiloto-rico");
        b.append(formatar(m.texto));
      }
      return b;
    }

    function ferramentasDaResposta(m, ultima) {
      const barra = el("div", null, "copiloto-barra");
      const nomeDaIa = (estado.ias.find((i) => i.id === m.ia) || {}).nome;
      if (nomeDaIa) barra.append(el("span", nomeDaIa, "copiloto-quem"));
      if (m.aviso) barra.append(el("span", m.aviso, "copiloto-reserva"));       // o Gemini recusou e o Claude assumiu
      if (m.erro) {
        if (ultima) {
          const denovo = botao("Tentar de novo", "copiloto-link");
          denovo.addEventListener("click", repetir);
          barra.append(denovo);
        }
      } else if (navigator.clipboard && navigator.clipboard.writeText) {
        const copiar = botao("Copiar", "copiloto-link");
        copiar.addEventListener("click", () => {
          navigator.clipboard.writeText(m.texto).then(() => {
            copiar.textContent = "Copiado";
            setTimeout(() => { copiar.textContent = "Copiar"; }, 1500);
          }).catch(() => {});
        });
        barra.append(copiar);
      }
      return barra.childNodes.length ? barra : null;
    }

    function desenhar() {
      lista.replaceChildren();
      if (!estado.mensagens.length) {
        const boas = el("div", null, "copiloto-msg copiloto-dele");
        boas.textContent = estado.ativo
          ? "Oi! Sou o " + estado.nome + ". Pergunte sobre vendas, caixa e estoque, ou peça uma alteração: preço, produto, dose, combo, pergunta do caixa, cliente, fornecedor, configuração da loja, conta a pagar. Pode mandar foto ou PDF e falar o pedido. Nada muda no caixa antes de você tocar em Confirmar."
          : (estado.motivo || "O copiloto não está disponível agora.");
        lista.append(boas);
        if (estado.ativo) {
          // Pedidos prontos: tocar só escreve no campo (não envia nem gasta a IA); a pessoa completa e manda.
          const exemplos = el("div", null, "copiloto-exemplos");
          EXEMPLOS.forEach((texto) => {
            const b = botao(texto, "copiloto-exemplo");
            b.addEventListener("click", () => {
              campo.value = texto;
              ajustarCampo();
              campo.focus();
              campo.setSelectionRange(texto.length, texto.length);
            });
            exemplos.append(b);
          });
          lista.append(exemplos);
        }
      }
      estado.mensagens.forEach((m, posicao) => {
        lista.append(balao(m));
        for (const p of m.propostas || []) lista.append(cartao(p));
        if (m.papel !== "usuario") {
          const barra = ferramentasDaResposta(m, posicao === estado.mensagens.length - 1);
          if (barra) lista.append(barra);
        }
      });
      if (estado.ocupado) {
        const pensando = el("div", null, "copiloto-msg copiloto-dele copiloto-pensando");
        pensando.append(el("span", "Pensando"), el("span", "…", "copiloto-pontos"));
        lista.append(pensando);
      }
      const parado = estado.ocupado || !estado.ativo;
      enviar.disabled = parado;
      campo.disabled = !estado.ativo;
      anexar.disabled = microfone.disabled = parado;
      rolar();
    }

    function ajustarCampo() {
      campo.rows = Math.max(1, Math.min(6, campo.value.split("\n").length));
    }

    async function carregar() {
      try {
        const info = temApi ? await chamar("") : await opcoes.info();
        estado.nome = info.nome || "Copiloto";
        estado.ativo = !!info.ativo;
        estado.motivo = info.motivo || "";
        estado.restantes = info.restantes;
        estado.ias = Array.isArray(info.ias) ? info.ias : [];
        if (info.anexos) estado.limites = info.anexos;
        estado.recado = typeof info.recado === "string" ? info.recado : "";      // só a central manda: o que falta ligar
        const lembrada = preferida();
        estado.ia = estado.ias.some((i) => i.id === lembrada) ? lembrada : (info.ia_padrao || (estado.ias[0] || {}).id || "");
      } catch (erro) {
        estado.ativo = false;
        estado.motivo = erro.message || "Sem conexão com a nuvem.";
      }
      titulo.textContent = estado.nome;
      abre.querySelector(".copiloto-rotulo").textContent = estado.nome;
      abre.setAttribute("aria-label", "Abrir o " + estado.nome);
      desenharIas();
      desenharRodape();
      desenhar();
    }

    /** A conversa em andamento volta da nuvem quando a página recarrega. */
    async function retomar() {
      if (estado.carregada || !temApi || !estado.conversa) return;
      estado.carregada = true;
      try {
        const c = await chamar("/conversas/" + encodeURIComponent(estado.conversa));
        estado.mensagens = Array.isArray(c.mensagens) ? c.mensagens : [];
      } catch (_) {
        estado.conversa = null;
        lembrar();
      }
      desenhar();
    }

    async function mandar(texto, juntados) {
      const fotos = juntados.filter((a) => a.classe === "foto").map((a) => ({ tipo: a.tipo, dados: a.dados }));
      const arquivos = juntados.filter((a) => a.classe !== "foto").map((a) => ({ tipo: a.tipo, dados: a.dados }));
      const marca = { fotos: fotos.length, pdf: juntados.filter((a) => a.classe === "pdf").length,
                      audio: juntados.filter((a) => a.classe === "audio").length };
      const nova = { papel: "usuario", texto: texto };
      if (juntados.length) nova.anexos = marca;            // guarda só a marca, nunca o arquivo
      estado.mensagens.push(nova);
      estado.ocupado = true;
      desenharIas();
      desenhar();
      const recentes = estado.mensagens.filter((m) => !m.erro).slice(-LIMITE);
      const historico = recentes.map((m, i) => {
        const item = { papel: m.papel, texto: m.texto };
        const ultima = i === recentes.length - 1;
        if (m.anexos && m.anexos.fotos) item.imagens = ultima ? fotos : [{}];
        if (m.anexos && (m.anexos.pdf || m.anexos.audio)) item.arquivos = ultima ? arquivos : [{}];
        return item;
      });
      try {
        const r = temApi
          ? await chamar("/mensagem", { mensagens: historico, formato: "markdown", ia: estado.ia || undefined,
                                        conversa: estado.conversa })
          : await opcoes.enviar(historico);
        if (r.ouvido) nova.texto = (nova.texto ? nova.texto + "\n" : "") + "🎤 " + r.ouvido;
        estado.mensagens.push({ papel: "copiloto", texto: r.texto || "", propostas: r.propostas || [], ia: r.ia || "",
                                aviso: r.aviso || "" });
        if (r.conversa && r.conversa.id) estado.conversa = r.conversa.id;
        if (typeof estado.restantes === "number" && estado.restantes > 0) estado.restantes -= 1;
      } catch (erro) {
        estado.mensagens.push({ papel: "copiloto", erro: true, texto: "⚠ " + (erro.message || "Não consegui responder agora."),
                                repetir: juntados.length ? "" : texto });
      } finally {
        estado.ocupado = false;
        lembrar();
        desenharIas();
        desenharRodape();
        desenhar();
        campo.focus();
      }
    }

    /** "Tentar de novo": tira o aviso de erro e a pergunta que falhou e manda a mesma pergunta outra vez. */
    function repetir() {
      const erro = estado.mensagens[estado.mensagens.length - 1];
      if (!erro || !erro.erro || estado.ocupado) return;
      estado.mensagens.pop();
      const pergunta = estado.mensagens.pop();
      if (!erro.repetir) {                       // tinha anexo: o arquivo não fica guardado, a pessoa anexa de novo
        campo.value = pergunta && pergunta.texto && !/^Veja |^Ouça /.test(pergunta.texto) ? pergunta.texto : "";
        ajustarCampo();
        desenhar();
        desenharAnexos("Anexe o arquivo de novo e toque em Enviar.");
        return;
      }
      mandar(erro.repetir, []);
    }

    // ---------------------------------------------------------------- conversas guardadas
    function quando(texto) {
      const t = String(texto || "");
      return t.length >= 16 ? t.slice(8, 10) + "/" + t.slice(5, 7) + " " + t.slice(11, 16) : "";
    }

    function novaConversa() {
      estado.mensagens = [];
      estado.conversa = null;
      estado.anexos = [];
      estado.carregada = true;
      lembrar();
      desenharAnexos("");
      abrirGaveta(false);
      desenhar();
      campo.focus();
    }

    function abrirGaveta(sim) {
      gaveta.hidden = !sim;
      lista.hidden = anexos.hidden = sim;
      if (!sim) { desenharAnexos(""); form.hidden = false; desenharRodape(); return; }
      form.hidden = rodape.hidden = true;
      gaveta.replaceChildren(el("p", "Carregando as conversas…", "copiloto-situacao"));
      chamar("/conversas").then((r) => {
        gaveta.replaceChildren();
        const cabeca = el("div", null, "copiloto-gaveta-topo");
        cabeca.append(el("strong", "Conversas guardadas"));
        const voltar = botao("Voltar", "copiloto-link");
        voltar.addEventListener("click", () => abrirGaveta(false));
        cabeca.append(voltar);
        gaveta.append(cabeca);
        const itens = r.conversas || [];
        if (!itens.length) gaveta.append(el("p", "Nenhuma conversa guardada ainda. Elas aparecem aqui depois da primeira pergunta.", "copiloto-situacao"));
        for (const c of itens) {
          const linha = el("div", null, "copiloto-conversa" + (c.id === estado.conversa ? " copiloto-conversa-atual" : ""));
          const abrirEsta = botao("", "copiloto-conversa-abrir");
          abrirEsta.append(el("strong", c.titulo || "Conversa"), el("small", quando(c.atualizado_em)));
          abrirEsta.addEventListener("click", async () => {
            try {
              const cheia = await chamar("/conversas/" + encodeURIComponent(c.id));
              estado.mensagens = Array.isArray(cheia.mensagens) ? cheia.mensagens : [];
              estado.conversa = cheia.id;
              estado.carregada = true;
              lembrar();
              abrirGaveta(false);
              desenhar();
            } catch (erro) {
              abrirEsta.querySelector("small").textContent = erro.message || "Não consegui abrir.";
            }
          });
          const apagar = botao("Apagar", "copiloto-link copiloto-apagar", "Apagar a conversa " + (c.titulo || ""));
          apagar.addEventListener("click", async () => {
            if (apagar.textContent !== "Apagar mesmo?") { apagar.textContent = "Apagar mesmo?"; return; }   // dois toques
            apagar.disabled = true;
            try {
              await chamar("/conversas/apagar", { id: c.id });
              if (c.id === estado.conversa) { estado.mensagens = []; estado.conversa = null; lembrar(); }
              linha.remove();
            } catch (erro) {
              apagar.disabled = false;
              apagar.textContent = "Apagar";
            }
          });
          linha.append(abrirEsta, apagar);
          gaveta.append(linha);
        }
      }).catch((erro) => {
        gaveta.replaceChildren(el("p", erro.message || "Não consegui carregar as conversas.", "copiloto-situacao"));
        const voltar = botao("Voltar", "copiloto-link");
        voltar.addEventListener("click", () => abrirGaveta(false));
        gaveta.append(voltar);
      });
    }

    // ---------------------------------------------------------------- abrir, fechar, enviar
    function abrir(sim) {
      estado.aberto = sim;
      painel.hidden = !sim;
      abre.classList.toggle("copiloto-ativo", sim);
      document.body.classList.toggle("copiloto-aberto", sim);
      if (!sim) { pararGravacao(); return; }
      abrirGaveta(false);
      desenhar();
      retomar();
      campo.focus();
    }

    abre.addEventListener("click", () => abrir(!estado.aberto));
    fechar.addEventListener("click", () => abrir(false));
    nova.addEventListener("click", novaConversa);
    verConversas.addEventListener("click", () => abrirGaveta(gaveta.hidden));
    expandir.addEventListener("click", () => {
      const grande = painel.classList.toggle("copiloto-grande");
      guardar(chave + ":grande", grande);
      rolar();
    });
    if (ler(chave + ":grande", false)) painel.classList.add("copiloto-grande");
    painel.addEventListener("keydown", (ev) => { if (ev.key === "Escape") abrir(false); });
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const texto = campo.value.trim();
      if ((!texto && !estado.anexos.length) || estado.ocupado || !estado.ativo || estado.gravando) return;
      campo.value = "";
      ajustarCampo();
      const juntados = estado.anexos;
      estado.anexos = [];
      desenharAnexos("");
      const soAudio = juntados.length && juntados.every((a) => a.classe === "audio");
      mandar(texto || (soAudio ? "" : "Veja o(s) anexo(s)."), juntados);
    });
    campo.addEventListener("input", ajustarCampo);
    campo.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); form.requestSubmit(); }
    });

    atual = {
      desmontar() {
        pararGravacao();
        abre.remove();
        painel.remove();
        document.body.classList.remove("copiloto-aberto");
        atual = null;
      },
      /** A página trocou de tela (loja ↔ resumo da rede): o botão vai para o cabeçalho que está na tela. */
      encaixar() { encaixar(abre); },
      /** Abre o copiloto com o pedido já escrito (a contagem pelo celular manda o código de barras que não achou).
       *  Não envia sozinho: quem pediu completa o preço e confere antes. */
      escrever(texto) {
        if (!estado.ativo) return false;                 // IA desligada na loja: quem chamou mostra outro caminho
        abrir(true);
        campo.value = texto;
        ajustarCampo();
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
    /** Só para teste e para outras telas que queiram o mesmo desenho do texto. */
    formatar: formatar,
  };
})();
