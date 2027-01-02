/* Estoque no celular do dono: o que contar, o que vai faltar, o que comprar, e a compra que entra pelo QR do cupom.
 * As contas vêm prontas do caixa e da nuvem; aqui é só mostrar, conferir e mandar. `app.js` chama
 * EstoqueWill(ajudas).telaEstoque() e .telaCompra(), passando as funções comuns da retaguarda. */
window.EstoqueWill = function (w) {
  "use strict";
  const { api, el, limpar, dinheiro, reais, numero, quando, recado, paraCentavos, paraNumero, estado, abrir, sinalDeLeitura } = w;

  function botao(texto, acao, classe) {
    const b = el("button", texto, "botao" + (classe ? " " + classe : ""));
    b.type = "button";
    b.addEventListener("click", acao);
    return b;
  }
  function campo(tipo, rotulo, valor) {
    const c = el("input");
    c.type = "text";
    c.inputMode = tipo;
    c.autocomplete = "off";
    c.setAttribute("aria-label", rotulo);
    if (valor !== undefined) c.value = valor;
    return c;
  }
  function escolha(rotulo, pares, valor, aoMudar) {
    const l = el("label", null, "estoque-opcao");
    const s = el("select");
    pares.forEach(([texto, v]) => { const o = el("option", texto); o.value = v; s.append(o); });
    s.value = String(valor);
    s.addEventListener("change", aoMudar);
    l.append(el("span", rotulo), s);
    l.campo = s;
    return l;
  }
  function secao(titulo, ajuda) {
    const s = el("section", null, "cartao estoque-bloco");
    s.append(el("h2", titulo));
    if (ajuda) s.append(el("p", ajuda, "suave"));
    return s;
  }
  /** Mostra os primeiros e guarda o resto atrás de um botão: no celular, uma lista de cem linhas esconde a página. */
  function emPartes(lista, desenhar, quantos) {
    const caixa = el("div");
    const ul = el("ul", null, "estoque-lista");
    lista.slice(0, quantos).forEach((i) => ul.append(desenhar(i)));
    caixa.append(ul);
    if (lista.length > quantos) {
      const mais = botao("Ver os " + lista.length, () => { lista.slice(quantos).forEach((i) => ul.append(desenhar(i))); mais.remove(); }, "secundario pequeno");
      caixa.append(mais);
    }
    return caixa;
  }
  const plural = (n, um, varios) => n + " " + (n === 1 ? um : varios);

  // ---------------------------------------------------------------- página Estoque
  async function telaEstoque() {
    const q = await api("/estoque");
    const raiz = el("section", null, "estoque");
    raiz.append(el("h1", "Estoque"));
    const acoes = el("div", null, "estoque-acoes");
    if (estado.esquema && estado.esquema.compra) acoes.append(botao("Lançar uma compra", () => abrir("compra")));
    acoes.append(botao("Contar com a câmera", () => abrir("contagem"), "secundario"));
    if (!q.pronto) {
      raiz.append(acoes, el("p", "As contas do estoque aparecem aqui depois que o programa do caixa atualizar e ficar aberto uma vez. " +
        "Só entram produtos com \"Controla estoque\" marcado.", "vazio"));
      return raiz;
    }
    const nota = el("section", null, "cartao estoque-nota");
    const barra = el("div", null, "estoque-barra");
    const cheio = el("span");
    cheio.style.width = Math.min(Math.max(q.conferido, 0), 100) + "%";
    barra.append(cheio);
    nota.append(el("strong", q.conferido + "%"), el("p", "do que a loja vende está com o saldo conferido"), barra);
    raiz.append(nota, acoes);
    if (q.caixas.length > 1) raiz.append(el("p", "Somando " + q.caixas.join(" e ") + ", que dividem a mesma prateleira.", "suave"));
    q.fora.forEach((f) => raiz.append(el("p", f.nome + " não manda notícia desde " + (quando(f.desde) || "nunca") + " e ficou fora da soma.", "suave")));
    raiz.append(blocoContar(q), blocoFaltar(q), blocoComprar(), blocoDinheiro(q.dinheiro));
    if (q.raio_x.length) raiz.append(blocoRaioX(q.raio_x));
    raiz.append(el("p", "O caixa enviou estes números em " + quando(q.atualizado_em) + ".", "suave"));
    return raiz;
  }

  function blocoContar(q) {
    const pendentes = q.contar.filter((c) => c.situacao === "pendente");
    const feitos = q.contar.filter((c) => c.situacao === "contado").length;
    const s = secao("Contar hoje", pendentes.length ? "Conte sem olhar o saldo. Pode ser com a loja vendendo: o que sair depois é descontado." : "");
    if (!pendentes.length) {
      s.append(el("p", !q.contar_de_hoje ? "A lista de hoje sai quando o caixa ligar."
        : feitos ? "Contagem de hoje pronta: " + plural(feitos, "produto.", "produtos.") : "Nada para contar hoje. Os que mais vendem estão em dia."));
      return s;
    }
    const contados = new Map();
    const ul = el("ul", null, "estoque-lista");
    const enviar = botao("Enviar a contagem", mandar);
    enviar.disabled = true;
    const aviso = el("p", "", "aviso");
    pendentes.forEach((c) => {
      const li = el("li");
      const textos = el("div");
      textos.append(el("strong", c.nome), el("span", c.motivo, "suave"));
      const quantia = campo(c.fracao ? "decimal" : "numeric", "Quantos tem de " + c.nome);
      quantia.placeholder = "?";
      quantia.addEventListener("input", () => {
        const v = paraNumero(quantia.value);
        quantia.classList.toggle("errado", quantia.value.trim() !== "" && (v === null || v < 0));
        if (v === null || v < 0) contados.delete(c.produto_id);
        else contados.set(c.produto_id, { quantidade: v, quando: Date.now() });
        enviar.disabled = !contados.size;
        enviar.textContent = contados.size ? "Enviar " + plural(contados.size, "contagem", "contagens") : "Enviar a contagem";
      });
      li.append(textos, quantia);
      ul.append(li);
    });
    async function mandar() {
      enviar.disabled = true;
      aviso.textContent = "";
      try {
        const agora = Date.now();
        await api("/estoque/contar", "POST", { descricao: "Contagem do dia", itens: [...contados].map(([id, c]) => (
          { produto_id: id, quantidade: c.quantidade, ha_segundos: Math.min(Math.round((agora - c.quando) / 1000), 86400) })) });
        const n = contados.size;
        limpar(s).append(el("h2", "Contar hoje"), el("p", plural(n, "contagem enviada.", "contagens enviadas.") + " O saldo muda assim que o caixa receber."));
      } catch (erro) {
        aviso.textContent = erro.message;
        enviar.disabled = false;
      }
    }
    s.append(ul, aviso, enviar);
    return s;
  }

  function blocoFaltar(q) {
    const certos = q.faltar.filter((f) => !f.duvidoso), errados = q.faltar.length - certos.length;
    const s = secao("Vai faltar em 7 dias");
    if (certos.length) {
      s.append(emPartes(certos, (f) => {
        const li = el("li");
        const textos = el("div");
        textos.append(el("strong", f.nome), el("span", "tem " + numero(f.saldo) + ", sai " + numero(Math.round(f.media * 10) / 10) + " por dia", "suave"));
        const data = el("div", null, "estoque-quando" + (f.acaba !== null && f.acaba <= 1 ? " urgente" : ""));
        data.append(el("strong", f.quando), el("span", f.talvez, "suave"));
        li.append(textos, data);
        return li;
      }, 6));
    } else s.append(el("p", "Nenhum produto com saldo confiável acaba nesse prazo."));
    if (errados) s.append(el("p", plural(errados, "produto está", "produtos estão") + " com o saldo errado e não entram na previsão. Conte ou lance a compra deles.", "suave"));
    return s;
  }

  function blocoComprar() {
    const s = secao("O que comprar", "Pelo que cada produto vende em cada dia da semana, com uma folga para não faltar.");
    const opcoes = el("div", null, "estoque-opcoes");
    const alvo = el("div");
    let pedido = 0, espera = 0;
    const calcular = () => { clearTimeout(espera); espera = setTimeout(buscar, 250); };
    const dias = escolha("Estoque para", [["3 dias", 3], ["5 dias", 5], ["7 dias", 7], ["10 dias", 10], ["15 dias", 15], ["30 dias", 30]], 7, calcular);
    const movimento = escolha("Movimento", [["Normal", 1], ["25% mais forte", 1.25], ["50% mais forte", 1.5], ["O dobro", 2], ["Mais fraco", 0.7]], 1, calcular);
    const limite = el("label", null, "estoque-opcao");
    const gasto = campo("decimal", "Quanto tenho para gastar");
    gasto.placeholder = "sem limite";
    gasto.addEventListener("input", calcular);
    limite.append(el("span", "Tenho para gastar R$"), gasto);
    opcoes.append(dias, movimento, limite);
    s.append(opcoes, alvo);
    async function buscar() {
      const meu = ++pedido;
      const cent = gasto.value.trim() ? paraCentavos(gasto.value) : 0;
      if (cent === null) return;
      let r;
      try { r = await api("/estoque/compra?dias=" + dias.campo.value + "&movimento=" + movimento.campo.value + "&orcamento_cent=" + cent); }
      catch (erro) { if (meu === pedido) limpar(alvo).append(el("p", erro.message, "aviso")); return; }
      if (meu === pedido) mostrar(r, cent);
    }
    function mostrar(r, cent) {
      limpar(alvo);
      if (!r.itens.length) {
        alvo.append(el("p", cent ? "Esse dinheiro não compra nem um dia do produto mais barato da lista." : "Nada para comprar nesse prazo."));
        return;
      }
      const marcados = new Set(r.itens.filter((i) => !i.duvidoso).map((i) => i.produto_id));
      const total = el("strong", "", "estoque-total");
      const avisos = [];
      if (r.dias < r.pedidos) avisos.push("Esse dinheiro cobre " + plural(r.dias, "dia", "dias") + " de tudo, não " + r.pedidos + ".");
      if (r.duvidosos) avisos.push(plural(r.duvidosos, "produto ficou desmarcado", "produtos ficaram desmarcados") + " porque o saldo está errado: conte antes.");
      if (r.sem_custo) avisos.push(plural(r.sem_custo, "produto sem custo não entra", "produtos sem custo não entram") + " no total.");
      const copiar = botao("Copiar o pedido", async () => {
        try { await navigator.clipboard.writeText(mensagem()); recado("Pedido copiado. Cole na conversa do fornecedor."); }
        catch (_) { recado("Não consegui copiar neste navegador. Use o botão do WhatsApp."); }
      }, "secundario");
      const zap = botao("Mandar no WhatsApp", () => window.open("https://wa.me/?text=" + encodeURIComponent(mensagem()), "_blank", "noopener"));
      function escolhidos() { return r.itens.filter((i) => marcados.has(i.produto_id)); }
      function mensagem() {
        const linhas = escolhidos().map((i) => i.fardos ? "- " + i.fardos + " x " + i.fardo + " (" + numero(i.comprar) + " un)" : "- " + numero(i.comprar) + " un de " + i.nome);
        return ["Pedido de " + r.loja + ":", ...linhas, "Pode confirmar o preço e a entrega?"].join("\n");
      }
      function somar() {
        const lista = escolhidos();
        total.textContent = plural(lista.length, "produto", "produtos") + ", " + dinheiro(lista.reduce((t, i) => t + i.total_cent, 0));
        copiar.disabled = zap.disabled = !lista.length;
      }
      const lista = emPartes(r.itens, (i) => {
        const li = el("li");
        const marca = el("label", null, "estoque-marca");
        const caixa = el("input");
        caixa.type = "checkbox";
        caixa.checked = marcados.has(i.produto_id);
        caixa.addEventListener("change", () => { if (caixa.checked) marcados.add(i.produto_id); else marcados.delete(i.produto_id); somar(); });
        const textos = el("div");
        textos.append(el("strong", i.nome), el("span", "tem " + numero(i.saldo) + ", deve vender " + numero(i.previsto >= 10 ? Math.round(i.previsto) : i.previsto) +
          (i.duvidoso ? ". Conte antes" : ""), "suave"));
        marca.append(caixa, textos);
        const quanto = el("div", null, "estoque-quanto");
        quanto.append(el("strong", numero(i.comprar) + " un"), el("span", i.fardos ? i.fardos + " x " + i.por_fardo : dinheiro(i.total_cent), "suave"));
        li.append(marca, quanto);
        return li;
      }, 8);
      const acoes = el("div", null, "estoque-acoes");
      acoes.append(zap, copiar);
      alvo.append(total, lista, ...avisos.map((a) => el("p", a, "suave")), acoes);
      somar();
    }
    buscar();
    return s;
  }

  function blocoDinheiro(d) {
    const s = secao("Dinheiro em " + (d.dias || 30) + " dias");
    const ul = el("ul", null, "estoque-lista");
    [["faltas", "Deixou de vender por falta"], ["sumiu", "Sumiu entre as contagens"], ["perdas", "Perda lançada"], ["parados", "Parado na prateleira"]].forEach(([chave, titulo]) => {
      const bloco = d[chave];
      if (!bloco) return;
      const li = el("li");
      const textos = el("div");
      textos.append(el("strong", titulo));
      if (bloco.maiores.length) textos.append(el("span", bloco.maiores.slice(0, 3).map((m) => m.nome).join(", "), "suave"));
      li.append(textos, el("span", dinheiro(bloco.total_cent), "valor"));
      ul.append(li);
    });
    s.append(ul);
    return s;
  }

  function blocoRaioX(achados) {
    const s = secao("O que atrapalha o saldo", "Conserte no caixa, em Produtos e estoque > Estoque inteligente > Raio-x.");
    const ul = el("ul", null, "estoque-lista");
    achados.forEach((a) => {
      const li = el("li");
      const textos = el("div");
      textos.append(el("strong", a.titulo), el("span", a.texto, "suave"));
      if (a.nomes && a.nomes.length) textos.append(el("span", a.nomes.join(", "), "suave"));
      li.append(textos);
      ul.append(li);
    });
    s.append(ul);
    return s;
  }

  // ---------------------------------------------------------------- câmera que lê QR (e código de barras)
  function carregarJsQr() {
    if (window.jsQR) return Promise.resolve();
    return new Promise((pronto, falhou) => {
      const s = document.createElement("script");
      s.src = "/retaguarda/jsqr.js";
      s.onload = () => pronto();
      s.onerror = () => falhou(new Error("Não consegui carregar o leitor."));
      document.head.append(s);
    });
  }
  /** Devolve {no, parar}. Usa o leitor do próprio navegador; no iPhone, que não tem, lê o QR pelo jsQR. */
  function camera(formatos, aoLer, aoFalhar) {
    const visor = el("div", null, "compra-visor"), video = el("video");
    video.setAttribute("playsinline", "");
    video.muted = true;
    const lanterna = botao("Ligar a lanterna", acender, "secundario");          // bar é escuro; só aparece no celular que deixa
    lanterna.hidden = true;
    visor.append(video, el("p", "Enquadre o quadradinho inteiro, a um palmo de distância.", "suave"), lanterna);
    let fluxo = null, relogio = 0, fim = false, acesa = false;
    async function acender() {
      try {
        await fluxo.getVideoTracks()[0].applyConstraints({ advanced: [{ torch: !acesa }] });
        acesa = !acesa;
        lanterna.textContent = acesa ? "Apagar a lanterna" : "Ligar a lanterna";
      } catch (_) { lanterna.hidden = true; }
    }
    const parar = () => { fim = true; clearTimeout(relogio); if (fluxo) fluxo.getTracks().forEach((t) => t.stop()); fluxo = null; };
    (async () => {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return aoFalhar("Este navegador não abre a câmera. Digite o código ou cole o link.");
      let detector = null;
      try {
        if ("BarcodeDetector" in window) {
          const aceitos = await window.BarcodeDetector.getSupportedFormats();
          const uso = formatos.filter((f) => aceitos.includes(f));
          if (uso.length) detector = new window.BarcodeDetector({ formats: uso });
        }
        if (!detector && !formatos.includes("qr_code")) return aoFalhar("Este navegador não lê código de barras. Procure pelo nome.");
        if (!detector) await carregarJsQr();
        fluxo = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 } }, audio: false });
      } catch (_) { return aoFalhar("Não consegui abrir a câmera. Libere a câmera para este site ou cole o link do cupom."); }
      if (fim) return parar();
      const faixa = fluxo.getVideoTracks()[0];
      lanterna.hidden = !(faixa && faixa.getCapabilities && faixa.getCapabilities().torch);
      video.srcObject = fluxo;
      try { await video.play(); } catch (_) { /* toca sozinho */ }
      const quadro = document.createElement("canvas");
      const olhar = async () => {
        if (fim) return;
        try {
          let lido = "";
          if (video.readyState >= 2) {
            if (detector) lido = ((await detector.detect(video))[0] || {}).rawValue || "";
            else {
              const escala = Math.min(1, 900 / (video.videoWidth || 900));
              quadro.width = Math.round(video.videoWidth * escala);
              quadro.height = Math.round(video.videoHeight * escala);
              const ctx = quadro.getContext("2d", { willReadFrequently: true });
              ctx.drawImage(video, 0, 0, quadro.width, quadro.height);
              const img = ctx.getImageData(0, 0, quadro.width, quadro.height);
              lido = (window.jsQR(img.data, img.width, img.height) || {}).data || "";
            }
          }
          if (lido) { sinalDeLeitura(true); parar(); aoLer(lido); return; }
        } catch (_) { /* quadro ruim: tenta o próximo */ }
        relogio = setTimeout(olhar, 180);
      };
      olhar();
    })();
    return { no: visor, parar: parar };
  }

  // ---------------------------------------------------------------- página Compra
  const chaveRascunho = "willpdv.compra." + estado.base;
  function lerRascunho() {
    try { const c = JSON.parse(localStorage.getItem(chaveRascunho) || "null"); return c && Array.isArray(c.itens) && (c.itens.length || c.manual) ? c : null; } catch (_) { return null; }
  }
  function guardarRascunho(c) {
    try { if (c) localStorage.setItem(chaveRascunho, JSON.stringify(c)); else localStorage.removeItem(chaveRascunho); } catch (_) { /* segue na memória */ }
  }

  async function telaCompra() {
    const raiz = el("section", null, "estoque compra");
    let cam = null, produtos = null;
    const pararCamera = () => { if (cam) cam.parar(); cam = null; };
    estado.aoSair = pararCamera;

    function inicio(erro) {
      pararCamera();
      limpar(raiz).append(el("h1", "Lançar uma compra"));
      const rascunho = lerRascunho();
      if (rascunho) {
        const s = secao("Você tem uma compra começada");
        const acoes = el("div", null, "estoque-acoes");
        s.append(el("p", (rascunho.emitente || "Sem nota") + ", " + plural(rascunho.itens.length, "item", "itens")));
        acoes.append(botao("Continuar", () => conferir(rascunho)), botao("Apagar", () => { guardarRascunho(null); inicio(); }, "secundario"));
        s.append(acoes);
        raiz.append(s);
      }
      const qr = secao("Pelo QR do cupom", "Aponte para o quadradinho impresso no cupom da compra. Os itens entram sozinhos, com o custo. Vale para cupom de São Paulo.");
      const aviso = el("p", erro || "", "aviso");
      const lugar = el("div", null, "compra-camera");
      const ligar = botao("Ler o QR do cupom", () => {
        aviso.textContent = "";
        ligar.hidden = true;
        const fechar = () => { pararCamera(); ligar.hidden = false; limpar(lugar); };
        cam = camera(["qr_code"], (lido) => buscar(lido), (motivo) => { fechar(); aviso.textContent = motivo; });
        limpar(lugar).append(cam.no, botao("Fechar a câmera", fechar, "discreto"));
      });
      const colar = el("form", null, "compra-colar");
      const codigo = campo("text", "Link ou chave do cupom");
      codigo.placeholder = "Link ou os 44 números";
      const ir = el("button", "Buscar", "botao secundario");
      ir.type = "submit";
      colar.append(codigo, ir);
      colar.addEventListener("submit", (ev) => { ev.preventDefault(); if (codigo.value.trim()) buscar(codigo.value); });
      async function buscar(lido) {
        pararCamera();
        limpar(raiz).append(el("h1", "Lançar uma compra"), el("p", "Buscando o cupom na Fazenda. Leva alguns segundos.", "vazio"));
        try {
          const r = await api("/compra/cupom", "POST", { codigo: lido });
          conferir(r.pelo_caixa ? await pelaInternetDaLoja(r.pelo_caixa) : r);
        } catch (e) { inicio(e.message); }
      }
      qr.append(aviso, lugar, ligar, colar);
      const foto = secao("Pela foto da nota", "Para nota sem QR, de outro estado ou escrita à mão. A IA lê e você confere. Gasta uma leitura da cota de IA da loja.");
      const arquivo = el("input");
      arquivo.type = "file";
      arquivo.accept = "image/*,application/pdf";
      arquivo.hidden = true;
      arquivo.addEventListener("change", async () => {
        const f = arquivo.files && arquivo.files[0];
        if (!f) return;
        pararCamera();
        limpar(raiz).append(el("h1", "Lançar uma compra"), el("p", "Lendo a nota. Leva alguns segundos.", "vazio"));
        try { conferir(await api("/compra/foto", "POST", await prepararFoto(f))); } catch (e) { inicio(e.message); }
      });
      foto.append(arquivo, botao("Tirar ou escolher a foto", () => arquivo.click(), "secundario"));
      const mao = secao("Sem nota", "Escolha os produtos e digite a quantidade e quanto pagou.");
      mao.append(botao("Lançar na mão", () => conferir({ manual: true, emitente: "", cnpj: "", numero: "", chave: "", data: "", itens: [] }), "secundario"));
      raiz.append(qr, foto, mao);
    }

    /** A Fazenda às vezes não atende a nuvem: aí quem pergunta é o caixa da loja, que responde em segundos. */
    async function pelaInternetDaLoja(pedido) {
      limpar(raiz).append(el("h1", "Lançar uma compra"), el("p", "A Fazenda não atendeu a nuvem. O caixa da loja está buscando o cupom.", "vazio"));
      for (let volta = 0; volta < 20; volta++) {
        await new Promise((ok) => setTimeout(ok, 2500));
        if (!raiz.isConnected) return new Promise(() => {});              // saiu da página: para de perguntar
        const r = await api("/compra/cupom/" + pedido);
        if (!r.esperando) return r;
      }
      throw new Error("O caixa da loja está desligado ou sem internet. Ligue o caixa e leia de novo, ou mande a foto da nota.");
    }

    async function prepararFoto(f) {
      const paraB64 = (blob) => new Promise((ok, ruim) => {
        const r = new FileReader();
        r.onload = () => ok(String(r.result).split(",")[1] || "");
        r.onerror = () => ruim(new Error("Não consegui abrir o arquivo."));
        r.readAsDataURL(blob);
      });
      if (f.type === "application/pdf") return { tipo: f.type, imagem_b64: await paraB64(f) };
      const img = await createImageBitmap(f).catch(() => { throw new Error("Não consegui abrir esta foto. Tente em JPG."); });
      const escala = Math.min(1, 2200 / Math.max(img.width, img.height));
      const c = document.createElement("canvas");
      c.width = Math.round(img.width * escala);
      c.height = Math.round(img.height * escala);
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      const blob = await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.86));
      return { tipo: "image/jpeg", imagem_b64: await paraB64(blob) };
    }

    async function todosProdutos() {
      if (!produtos) produtos = (await api("/compra/produtos")).produtos;
      return produtos;
    }

    // ---- conferência
    async function conferir(compra) {
      guardarRascunho(compra);
      let loja;
      try { loja = new Map((await todosProdutos()).map((p) => [p.id, p])); } catch (e) { return inicio(e.message); }
      compra.itens.forEach((i) => { if (i.produto_id && !loja.has(i.produto_id)) i.produto_id = null; });
      // Compra de hoje em cima de saldo negativo some no buraco; a de semanas atrás pode ser justamente a que faltava.
      if (compra.do_zero === undefined) compra.do_zero = !compra.data || Date.now() - new Date(compra.data + "T12:00:00").getTime() < 2.5 * 86400000;
      limpar(raiz).append(el("h1", compra.manual ? "Compra sem nota" : "Conferir a compra"));
      const cabeca = el("section", null, "cartao estoque-bloco");
      if (compra.manual) {
        const quem = campo("text", "De quem comprou", compra.emitente);
        quem.placeholder = "De quem comprou (opcional)";
        quem.addEventListener("input", () => { compra.emitente = quem.value; guardarRascunho(compra); });
        cabeca.append(quem);
      } else {
        const d = compra.data ? compra.data.split("-").reverse().join("/") : "";
        cabeca.append(el("h2", compra.emitente), el("p", [d, compra.numero ? "cupom " + compra.numero : "", dinheiro(compra.total_cent)].filter(Boolean).join(", ")));
        if (compra.desconto_cent) cabeca.append(el("p", "O desconto de " + dinheiro(compra.desconto_cent) + " já saiu do custo de cada item.", "suave"));
      }
      if (compra.ja_lancada) cabeca.append(el("p", "Este cupom já foi lançado nesta loja.", "aviso"));
      else if (compra.lancada_em && compra.lancada_em.length) cabeca.append(el("p", "Este cupom já entrou em " + compra.lancada_em.join(" e ") +
        ". Lance aqui só o que veio para esta loja e marque o resto como \"Não é mercadoria\".", "aviso"));
      const lista = el("div", null, "compra-itens");
      const zerar = el("label", null, "cartao compra-zerar"), marca = el("input"), porque = el("span");
      marca.type = "checkbox";
      marca.checked = compra.do_zero;
      marca.addEventListener("change", () => { compra.do_zero = marca.checked; guardarRascunho(compra); });
      zerar.append(marca, porque);
      const rodape = el("div", null, "compra-rodape");
      const conta = el("p");
      const aviso = el("p", "", "aviso");
      const enviar = botao("Dar entrada no estoque", mandar);
      const linhaAcoes = el("div", null, "estoque-acoes");
      linhaAcoes.append(enviar, botao("Cancelar", () => { if (!compra.itens.length || window.confirm("Apagar esta conferência?")) { guardarRascunho(null); inicio(); } }, "secundario"));
      rodape.append(conta, aviso, linhaAcoes);
      raiz.append(cabeca, lista);
      if (compra.manual) raiz.append(botao("Adicionar um produto", () => adicionar(), "secundario"));
      raiz.append(zerar, rodape);

      const pronto = (i) => i.nao_lancar || ((i.produto_id || (i.novo && i.novo.nome && i.novo.preco_cent > 0)) && i.quantidade > 0 && i.fator > 0);
      function mudou() {
        guardarRascunho(compra);
        const entram = compra.itens.filter((i) => !i.nao_lancar), faltam = compra.itens.filter((i) => !pronto(i)).length;
        conta.textContent = plural(entram.length, "item entra", "itens entram") + ", " + dinheiro(entram.reduce((t, i) => t + i.total_cent, 0)) +
          (faltam ? ". " + plural(faltam, "ainda sem produto", "ainda sem produto") + "." : ".");
        enviar.disabled = !entram.length || !!faltam || !!compra.ja_lancada;
        const negativos = new Set(entram.map((i) => loja.get(i.produto_id)).filter((p) => p && p.saldo !== null && p.saldo < 0));
        zerar.hidden = !negativos.size;
        porque.textContent = (negativos.size === 1 ? "1 destes produtos está negativo no sistema. Começar do zero e somar só esta compra."
          : negativos.size + " destes produtos estão negativos no sistema. Começar do zero e somar só esta compra.") + " Desmarque se for uma compra antiga.";
      }
      /** "era R$ 3,10, subiu 6%": quem está comprando decide o preço de venda na hora. */
      function compararCusto(i, unitario) {
        const p = i.produto_id ? loja.get(i.produto_id) : null;
        if (!p || !unitario) return null;
        const partes = [], mudou = p.custo_cent ? Math.round(100 * (unitario - p.custo_cent) / p.custo_cent) : 0;
        if (Math.abs(mudou) >= 3) partes.push("era " + dinheiro(p.custo_cent) + ", " + (mudou > 0 ? "subiu " : "baixou ") + Math.abs(mudou) + "%");
        if (p.preco_cent && p.preco_cent <= unitario) partes.push("você vende a " + dinheiro(p.preco_cent) + ", abaixo do custo");
        else if (p.preco_cent && mudou >= 3) partes.push("vendendo a " + dinheiro(p.preco_cent) + " sobram " + dinheiro(p.preco_cent - unitario));
        return partes.length ? el("p", partes.join("; ").replace(/^./, (l) => l.toUpperCase()) + ".", mudou >= 3 || p.preco_cent <= unitario ? "compra-custo" : "suave") : null;
      }

      function cartaoDoItem(i) {
        const c = el("article", null, "cartao compra-item");
        function desenhar() {
          limpar(c);
          c.dataset.estado = i.nao_lancar ? "fora" : pronto(i) ? "ok" : "falta";
          const topo = el("div", null, "compra-topo");
          topo.append(el("strong", i.nome), el("span", dinheiro(i.total_cent), "valor"));
          c.append(topo);
          if (i.nao_lancar) {
            const volta = el("div", null, "compra-linha");
            volta.append(el("span", "Não entra no estoque.", "suave"), botao("Lançar", () => { i.nao_lancar = false; desenhar(); mudou(); }, "secundario pequeno"));
            c.append(volta);
            return;
          }
          if (compra.manual) c.append(numerosNaMao(i, desenhar, mudou));
          else c.append(el("p", numero(i.quantidade) + " " + i.unidade + (i.codigo ? ", código " + i.codigo : ""), "suave"));
          const qual = el("div", null, "compra-linha");
          const nome = i.novo ? "Produto novo: " + (i.novo.nome || "") : i.produto_id ? loja.get(i.produto_id).nome : "Qual é este produto?";
          const motivo = { lembrado: "como na última compra", nome: "achado pelo nome, confira", barras: "pelo código de barras" }[i.certeza];
          const textos = el("div");
          textos.append(el("strong", nome));
          if (i.produto_id && motivo) textos.append(el("span", motivo, "suave"));
          qual.append(textos, botao(i.produto_id || i.novo ? "Trocar" : "Escolher", () => procurar(), (i.produto_id || i.novo ? "secundario " : "") + "pequeno"));
          c.append(qual);
          if (i.fator !== 1 || i.perguntar_fator) {
            const f = el("label", null, "compra-linha");
            const q = campo("numeric", "Unidades em cada " + i.unidade, i.perguntar_fator && i.fator === 1 ? "" : numero(i.fator));
            q.placeholder = "12";
            q.addEventListener("change", () => { const v = paraNumero(q.value); if (v && v > 0) { i.fator = v; i.perguntar_fator = false; } desenhar(); mudou(); });
            f.append(el("span", "Quantas vêm em cada " + i.unidade + "?"), q);
            c.append(f);
          }
          const unidades = i.quantidade * i.fator, unitario = unidades > 0 ? Math.round(i.total_cent / unidades) : 0;
          if (i.produto_id || i.novo) c.append(el("p", "Entram " + numero(unidades) + " un" + (unitario ? ", a " + dinheiro(unitario) + " cada" : "")));
          const custo = compararCusto(i, unitario);
          if (custo) c.append(custo);
          const pe = el("div", null, "compra-linha");
          if (i.fator === 1 && !i.perguntar_fator && !compra.manual) pe.append(botao("Vem em fardo ou caixa", () => { i.perguntar_fator = true; desenhar(); }, "discreto"));
          pe.append(compra.manual ? botao("Tirar", () => { compra.itens.splice(compra.itens.indexOf(i), 1); c.remove(); mudou(); }, "discreto")
            : botao("Não é mercadoria", () => { i.nao_lancar = true; desenhar(); mudou(); }, "discreto"));
          c.append(pe);
        }
        function procurar() {
          const caixa = el("div", null, "compra-busca");
          const busca = campo("search", "Procurar produto");
          busca.placeholder = "Nome ou código de barras";
          const achados = el("div", null, "compra-achados");
          const sugeridos = (i.sugestoes || []).filter((s) => loja.has(s.id));
          function listar() {
            const t = semAcento(busca.value.trim());
            const lista = t ? produtos.filter((p) => t.split(/\s+/).every((pedaco) => semAcento(p.nome).includes(pedaco)) || p.barras === t || p.codigo === t).slice(0, 12) : sugeridos;
            limpar(achados);
            lista.forEach((p) => achados.append(botao(p.nome, () => { i.produto_id = p.id; i.certeza = "escolhido"; i.novo = null; desenhar(); mudou(); }, "secundario")));
            if (!lista.length) achados.append(el("p", t ? "Nada com esse nome." : "Digite uma parte do nome.", "suave"));
            achados.append(botao("Cadastrar como produto novo", novo, "discreto"));
          }
          function novo() {
            i.produto_id = null;
            i.novo = { nome: (i.novo && i.novo.nome) || i.nome.slice(0, 50), preco_cent: (i.novo && i.novo.preco_cent) || 0 };
            limpar(caixa);
            const n = campo("text", "Nome do produto", i.novo.nome), p = campo("decimal", "Preço de venda", i.novo.preco_cent ? reais(i.novo.preco_cent) : "");
            n.maxLength = 50;
            p.placeholder = "Preço de venda";
            caixa.append(n, p, botao("Usar", () => {
              const preco = paraCentavos(p.value);
              if (!n.value.trim() || !preco || preco <= 0) { recado("Preencha o nome e o preço de venda."); return; }
              i.novo = { nome: n.value.trim(), preco_cent: preco };
              i.certeza = "";
              desenhar();
              mudou();
            }));
          }
          busca.addEventListener("input", listar);
          caixa.append(busca, achados);
          c.append(caixa);
          listar();
          busca.focus({ preventScroll: true });
          caixa.scrollIntoView({ block: "nearest" });
        }
        desenhar();
        c.procurar = procurar;
        return c;
      }

      function adicionar() {
        const i = { codigo: "", nome: "Novo item", unidade: "UN", quantidade: 1, total_cent: 0, fator: 1, produto_id: null, sugestoes: [] };
        compra.itens.push(i);
        const c = cartaoDoItem(i);
        lista.append(c);
        c.procurar();
        mudou();
      }

      async function mandar() {
        enviar.disabled = true;
        aviso.textContent = "";
        const limpo = (i) => ({ codigo: i.codigo, nome: i.novo ? i.novo.nome : i.nome, unidade: i.unidade, quantidade: i.quantidade, fator: i.fator,
          total_cent: i.total_cent, produto_id: i.produto_id, preco_cent: i.novo ? i.novo.preco_cent : 0 });
        try {
          const r = await api("/compra", "POST", { fornecedor: compra.emitente, cnpj: compra.cnpj, numero: compra.numero, chave: compra.chave, data: compra.data,
            do_zero: !!compra.do_zero && !zerar.hidden,
            itens: compra.itens.filter((i) => !i.nao_lancar).map(limpo),
            nao_lancar: compra.itens.filter((i) => i.nao_lancar).map((i) => ({ codigo: i.codigo, nome: i.nome })) });
          guardarRascunho(null);
          enviada(r);
        } catch (e) { aviso.textContent = e.message; enviar.disabled = false; }
      }
      compra.itens.forEach((i) => lista.append(cartaoDoItem(i)));
      mudou();
    }

    function numerosNaMao(i, desenhar, mudou) {
      const l = el("div", null, "estoque-opcoes");
      const um = el("label", null, "estoque-opcao"), dois = el("label", null, "estoque-opcao");
      const q = campo("decimal", "Quantidade", numero(i.quantidade)), v = campo("decimal", "Total pago", i.total_cent ? reais(i.total_cent) : "");
      q.addEventListener("change", () => { const n = paraNumero(q.value); i.quantidade = n && n > 0 ? n : 0; desenhar(); mudou(); });
      v.placeholder = "0,00";
      v.addEventListener("change", () => { const n = paraCentavos(v.value); i.total_cent = n && n > 0 ? n : 0; desenhar(); mudou(); });
      um.append(el("span", "Quantas unidades"), q);
      dois.append(el("span", "Total pago R$"), v);
      l.append(um, dois);
      return l;
    }

    /** Acompanha por um minuto: quem está com a mercadoria na mão quer saber se entrou, não que "foi enviado". */
    function enviada(r) {
      limpar(raiz).append(el("h1", "Compra enviada"));
      const s = el("section", null, "cartao estoque-bloco");
      const situacao = el("p", "Esperando o caixa dar entrada em " + plural(r.itens, "item", "itens") + ", " + dinheiro(r.total_cent) + ".");
      const acoes = el("div", null, "estoque-acoes");
      acoes.append(botao("Lançar outra", () => inicio()), botao("Ver o estoque", () => abrir("estoque"), "secundario"));
      s.append(situacao, acoes);
      raiz.append(s);
      let voltas = 0;
      const olhar = async () => {
        if (!raiz.isConnected || !situacao.isConnected || voltas++ > 15) return;
        try {
          const c = (await api("/comandos")).comandos.find((x) => x.id === r.comando.id);
          if (c && c.situacao === "aplicado") { situacao.textContent = (c.detalhe || "A compra entrou") + ". O estoque e o custo já mudaram no caixa."; return; }
          if (c && c.situacao === "recusado") { situacao.textContent = "O caixa não aceitou: " + c.detalhe; situacao.className = "aviso"; return; }
        } catch (_) { /* tenta na próxima volta */ }
        if (voltas === 15) situacao.textContent = "O caixa está desligado ou sem internet. A compra entra assim que ele voltar.";
        setTimeout(olhar, 4000);
      };
      setTimeout(olhar, 3000);
    }

    inicio();
    return raiz;
  }

  function semAcento(t) { return String(t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toUpperCase(); }

  return { telaEstoque: telaEstoque, telaCompra: telaCompra };
};
