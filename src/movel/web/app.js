"use strict";
/* O aparelho só monta o carrinho: preço, estoque, Pix e fechamento são do caixa central. */
const tela = document.getElementById("tela"), aviso = document.getElementById("aviso"), semRede = document.getElementById("semrede");
const GUARDADO = "vender-carrinho";
let loja = {}, produtos = [], porId = new Map(), grupo = "Mais vendidos", busca = "", carrinho = [], cliente = "", chave = "", area = "", setor = "Adega";
let relogioPix = 0, relogioAviso = 0, versaoPrevia = 0;

const brl = (c) => (c / 100).toLocaleString("pt-BR", {style: "currency", currency: "BRL"});
const semAcento = (t) => t.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const numero = (n) => n.toLocaleString("pt-BR", {maximumFractionDigits: 3});

function el(nome, atributos, ...filhos) {
  const no = document.createElement(nome);
  for (const [k, v] of Object.entries(atributos || {})) {
    if (k.startsWith("on")) no.addEventListener(k.slice(2), v);
    else if (v === true) no.setAttribute(k, "");
    else if (v !== false && v != null) no.setAttribute(k, v);
  }
  no.append(...filhos.flat().filter((f) => f != null && f !== false));
  return no;
}
const logo = () => el("img", {src: "logo.png", alt: "", onerror: (e) => e.target.remove()});

function novaChave() {                       // crypto.randomUUID não existe em página sem https
  const b = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}
function guardar() {
  try { localStorage.setItem(GUARDADO, JSON.stringify({carrinho, cliente, chave, quem: loja.operador})); } catch { /* sem espaço: segue na memória */ }
}
function recuperar() {
  try {
    const g = JSON.parse(localStorage.getItem(GUARDADO) || "null");
    if (g && g.quem === loja.operador && Array.isArray(g.carrinho)) {
      carrinho = g.carrinho.filter((i) => porId.has(i.produto_id)); cliente = g.cliente || ""; chave = g.chave || "";
    }
  } catch { /* guardado ilegível: começa vazio */ }
  if (!chave) chave = novaChave();
}
function esvaziar() { carrinho = []; cliente = ""; chave = novaChave(); guardar(); }

function avisar(texto) {
  aviso.textContent = texto; aviso.hidden = false;
  clearTimeout(relogioAviso); relogioAviso = setTimeout(() => { aviso.hidden = true; }, 4500);
}

async function chamar(caminho, dados) {
  const limite = new AbortController(), t = setTimeout(() => limite.abort(), 25000);
  let r;
  try {
    r = await fetch("api/" + caminho, {signal: limite.signal, cache: "no-store", ...(dados === undefined ? {} : {
      method: "POST", headers: {"Content-Type": "application/json", "X-Totem-Acao": "1"}, body: JSON.stringify(dados)})});
  } catch {
    semRede.hidden = false;
    throw Object.assign(new Error("Sem ligação com o caixa. A venda continua aqui; tente de novo."), {rede: true});
  } finally { clearTimeout(t); }
  semRede.hidden = true;
  const corpo = await r.json().catch(() => ({}));
  if (r.status === 401 && caminho !== "entrar") { telaEntrar(); throw Object.assign(new Error("Entre de novo."), {saiu: true}); }
  if (!r.ok) throw Object.assign(new Error(corpo.erro || "O caixa não respondeu direito. Tente de novo."), {status: r.status});
  return corpo;
}
async function ocupado(botao, fazer) {        // um toque, um envio
  if (botao.disabled) return;
  botao.disabled = true;
  try { await fazer(); } catch (e) { if (!e.saiu) avisar(e.message); } finally { botao.disabled = false; }
}
function mostrar(...nos) {
  clearTimeout(relogioPix);
  document.querySelectorAll(".barra,.fundo").forEach((n) => n.remove());
  tela.replaceChildren(...nos.flat().filter(Boolean));
  scrollTo(0, 0);
}
function folha(titulo, ...nos) {
  const fundo = el("div", {class: "fundo", onclick: (e) => { if (e.target === fundo) fundo.remove(); }},
    el("div", {class: "folha", role: "dialog", "aria-modal": "true", "aria-label": titulo},
      el("div", {class: "titulo"}, el("h1", {}, titulo), el("button", {class: "liso", onclick: () => fundo.remove()}, "Fechar")), nos));
  document.body.append(fundo);
  return fundo;
}
const cabeca = (titulo) => el("div", {class: "cabeca"}, el("button", {class: "liso", onclick: () => { lembrar("vender-inicio", ""); telaProdutos(); }}, "Voltar"), el("h1", {}, titulo));
const botaoLeitor = (achou) => el("button", {type: "button", class: "ler", onclick: () => abrirLeitor(achou)}, "Ler código");
const barra = (...nos) => document.body.append(el("div", {class: "barra"}, el("div", {}, ...nos)));

/* ------------------------------------------------------------ entrar */
function telaEntrar() {
  const nome = el("input", {autocomplete: "username", autocapitalize: "characters", required: true, maxlength: 40});
  const senha = el("input", {type: "password", autocomplete: "current-password", required: true, maxlength: 40});
  const erro = el("p", {class: "erro", role: "alert"}), botao = el("button", {class: "forte"}, "Entrar");
  mostrar(el("form", {class: "entrar", onsubmit: async (e) => {
    e.preventDefault(); erro.textContent = ""; botao.disabled = true;
    try { await chamar("entrar", {nome: nome.value.trim(), senha: senha.value}); await comecar(); }
    catch (x) { erro.textContent = x.message; senha.value = ""; }
    botao.disabled = false;
  }}, logo(), el("h1", {}, "Entre com o seu login do caixa"),
  el("label", {}, "Operador", nome), el("label", {}, "Senha", senha), erro, botao));
  nome.focus();
}
async function comecar() {
  loja = await chamar("inicio");
  await carregar();
  recuperar();
  if (lembrar("vender-inicio") === "cozinha") telaCozinha(); else telaProdutos();
}
async function carregar() {
  const r = await chamar("catalogo");
  produtos = r.produtos; setor = r.setor;
  porId = new Map(produtos.map((p) => [p.id, p]));
  for (const p of produtos) p.procura = semAcento(p.nome);
}

/* ------------------------------------------------------------ produtos */
const noCarrinho = (id) => carrinho.filter((i) => i.produto_id === id).reduce((s, i) => s + i.quantidade, 0);
const precisaEscolher = (p) => p.opcoes || p.gelada_cent || p.casco_cent || p.decimal;
function precoDe(i) {
  const p = porId.get(i.produto_id);
  let c = i.gelada && p.gelada_cent ? p.gelada_cent : p.preco_cent;
  for (const g of p.opcoes || []) for (const o of g.escolhas) if (i.opcoes.includes(o.id)) c += o.preco_cent;
  return Math.round(c * i.quantidade) + (i.cascos || 0) * (p.casco_cent || 0);
}
const soma = () => carrinho.reduce((s, i) => s + precoDe(i), 0);

function somar(p, quanto) {
  const i = carrinho.find((x) => x.produto_id === p.id && !x.opcoes.length && !x.gelada && !x.observacao && !x.cascos);
  if (i) { i.quantidade += quanto; if (i.quantidade <= 0) carrinho.splice(carrinho.indexOf(i), 1); }
  else if (quanto > 0) carrinho.push({produto_id: p.id, quantidade: quanto, opcoes: [], gelada: false, observacao: "", cascos: 0});
  guardar();
}
function escolhidos() {
  const t = semAcento(busca.trim());
  if (t) {
    const codigo = produtos.filter((p) => p.codigos.some((c) => c.toLowerCase() === t || c === t.replace(/^0+/, "")));
    if (codigo.length) return codigo;
    const partes = t.split(/\s+/);
    return produtos.filter((p) => partes.every((x) => p.procura.includes(x)))
      .sort((a, b) => b.procura.startsWith(t) - a.procura.startsWith(t) || (a.campeao ?? 999) - (b.campeao ?? 999));
  }
  const daqui = area ? produtos.filter((p) => (area === "cozinha") === !!p.cozinha) : produtos;
  if (grupo === "Mais vendidos") return daqui.filter((p) => p.campeao != null).sort((a, b) => a.campeao - b.campeao);
  return grupo === "Todos" ? daqui : daqui.filter((p) => p.grupo === grupo);
}
function telaProdutos() {
  const temCozinha = produtos.some((p) => p.cozinha) && produtos.some((p) => !p.cozinha);
  if (!temCozinha) area = "";
  const daqui = area ? produtos.filter((p) => (area === "cozinha") === !!p.cozinha) : produtos;
  const grupos = [...new Set(daqui.map((p) => p.grupo))].sort((a, b) => a.localeCompare(b, "pt-BR"));
  const temCampeao = daqui.some((p) => p.campeao != null);
  if (grupo === "Mais vendidos" && !temCampeao) grupo = "Todos";
  const lista = el("ul", {class: "produtos"}), chips = el("div", {class: "grupos"});
  const campo = el("input", {type: "search", placeholder: "Nome ou código de barras", "aria-label": "Procurar produto",
    enterkeyhint: "search", autocomplete: "off", value: busca,
    oninput: () => { busca = campo.value; pintar(); },
    onkeydown: (e) => {                       // leitor Bluetooth digita o código e manda Enter
      if (e.key !== "Enter") return;
      e.preventDefault();
      const achados = escolhidos();
      if (busca.trim() && achados.length === 1) { busca = campo.value = ""; tocar(achados[0]); }
      else if (!achados.length) avisar("Nenhum produto com esse nome ou código.");
    }});
  const lido = (codigo) => {
    const p = porCodigo(codigo);
    if (!p) return {texto: `${codigo}: nenhum produto com este código`, fim: !podeCamera()};
    if (precisaEscolher(p)) { folhaProduto(p, null, pintar); return {fim: true}; }
    somar(p, 1); pintar();
    return {texto: `${p.nome}: ${numero(noCarrinho(p.id))} na venda`};
  };
  const tocar = (p) => { if (precisaEscolher(p)) folhaProduto(p, null, pintar); else { somar(p, 1); pintar(); } };
  function pintar() {
    const abertos = escolhidos().slice(0, 150);
    lista.replaceChildren(...abertos.map((p) => {
      const n = noCarrinho(p.id), simples = n && !precisaEscolher(p);
      return el("li", {},
        el("button", {class: "produto", onclick: () => tocar(p)},
          p.foto && el("img", {src: `foto/${p.id}?v=${p.foto}`, alt: "", loading: "lazy"}),
          el("span", {}, el("span", {class: "nome"}, p.nome),
            el("span", {class: "preco valor"}, brl(p.preco_cent)),
            p.gelada_cent ? el("span", {class: "suave valor"}, `  gelada ${brl(p.gelada_cent)}`) : null,
            p.estoque != null && p.estoque <= 5 ? el("span", {class: "falta"}, p.estoque > 0 ? `  restam ${numero(p.estoque)}` : "  sem estoque") : null)),
        n ? el("div", {class: "passo"},
          simples && el("button", {"aria-label": `Tirar um ${p.nome}`, onclick: () => { somar(p, -1); pintar(); }}, "−"),
          el("b", {class: "valor"}, numero(n)),
          el("button", {"aria-label": `Pôr mais um ${p.nome}`, onclick: () => tocar(p)}, "+")) : null);
    }));
    if (!abertos.length) lista.append(el("li", {}, el("p", {class: "vazio"}, busca ? "Nada com esse nome ou código." : "Nenhum produto aqui.")));
    chips.hidden = !!busca.trim();
    for (const b of chips.children) b.setAttribute("aria-pressed", b.textContent === grupo);
    document.querySelectorAll(".barra").forEach((b) => b.remove());
    if (carrinho.length) {
      const n = carrinho.reduce((s, i) => s + (Number.isInteger(i.quantidade) ? i.quantidade : 1), 0);
      barra(el("button", {class: "forte ver", onclick: telaCarrinho},
        el("span", {}, `Ver venda (${n} ${n === 1 ? "item" : "itens"})`), el("span", {class: "valor"}, brl(soma()))));
    }
  }
  chips.append(...[temCampeao && "Mais vendidos", "Todos", ...grupos].filter(Boolean)
    .map((g) => el("button", {onclick: () => { grupo = g; pintar(); scrollTo(0, 0); }}, g)));
  mostrar(el("div", {class: "topo"},
    el("div", {class: "linha"}, logo(), el("span", {class: "quem suave"}, loja.operador),
      el("button", {class: "liso", onclick: menu}, "Mais opções")),
    el("div", {class: "procura"}, campo, botaoLeitor(lido)),
    temCozinha ? el("div", {class: "areas"}, [["", "Tudo"], ["principal", setor], ["cozinha", "Lanches"]].map(([a, nome]) =>
      el("button", {"aria-pressed": String(area === a), onclick: () => { area = a; grupo = "Mais vendidos"; telaProdutos(); }}, nome))) : "",
    chips),
  loja.turno ? null : el("p", {class: "vazio erro"}, "O turno está fechado. Abra o turno no caixa para vender."), lista);
  pintar();
}
function menu() {
  const ir = (nome, fazer) => el("button", {onclick: () => { fundo.remove(); fazer(); }}, nome), camera = enderecoDaCamera();
  const fundo = folha(loja.operador, ir("Minhas vendas", telaMinhas), ir("Cozinha", telaCozinha), ir("Estoque e produtos", telaEstoque),
    camera ? ir("Ligar o leitor contínuo", () => folha("Leitor contínuo",
      el("p", {}, "Com a câmera aberta, você passa um produto atrás do outro. O aparelho vai avisar que a conexão não é particular: é o próprio caixa da loja. Toque em Avançado e em Continuar; é só na primeira vez."),
      el("a", {class: "botao forte", href: camera}, "Abrir com a câmera"))) : null,
    ir("Sair", sair));
}
async function sair() {
  if (carrinho.length) { avisar("Há uma venda no carrinho. Termine ou esvazie antes de sair."); return; }
  try { await chamar("sair", {}); } catch { /* o login também vence sozinho */ }
  telaEntrar();
}

/* ------------------------------------------------------------ escolher gelada, adicionais, quantidade */
function folhaProduto(p, item, depois) {
  const i = item ? structuredClone(item) : {produto_id: p.id, quantidade: 1, opcoes: [], gelada: false, observacao: "", cascos: 0};
  const fundo = el("div", {class: "fundo", onclick: (e) => { if (e.target === fundo) fundo.remove(); }});
  const qtd = el("input", {type: "text", inputmode: p.decimal ? "decimal" : "numeric", value: numero(i.quantidade), "aria-label": "Quantidade"});
  const total = el("span", {class: "valor"}), erro = el("p", {class: "erro", role: "alert"});
  const lerQtd = () => { const n = Number(qtd.value.replace(/\./g, "").replace(",", ".")); return n > 0 && (p.decimal || Number.isInteger(n)) ? n : 0; };
  const conta = () => { i.quantidade = lerQtd() || 0; total.textContent = brl(precoDe(i)); };
  qtd.addEventListener("input", conta);
  const mudar = (d) => { const n = Math.max(1, (lerQtd() || 1) + d); qtd.value = numero(n); i.cascos = Math.min(i.cascos, n); conta(); };
  const partes = [el("h1", {}, p.nome)];
  if (p.gelada_cent) {
    const frio = (gelada, texto, c) => el("button", {type: "button", "aria-pressed": String(i.gelada === gelada), onclick: (e) => {
      i.gelada = gelada; for (const b of e.currentTarget.parentNode.children) b.setAttribute("aria-pressed", b === e.currentTarget); conta();
    }}, texto, el("br"), el("span", {class: "valor"}, brl(c)));
    partes.push(el("div", {class: "duas"}, frio(false, "Natural", p.preco_cent), frio(true, "Gelada", p.gelada_cent)));
  }
  for (const g of p.opcoes || []) {
    const regra = g.minimo ? `escolha ${g.minimo === g.maximo ? g.minimo : `de ${g.minimo} a ${g.maximo}`}` : g.maximo ? `até ${g.maximo}` : "opcional";
    partes.push(el("fieldset", {}, el("legend", {}, `${g.nome} (${regra})`), g.escolhas.map((o) =>
      el("label", {class: "escolha"}, el("input", {type: g.maximo === 1 ? "radio" : "checkbox", name: `g${g.id}`, checked: i.opcoes.includes(o.id),
        onchange: (e) => {
          const daqui = g.escolhas.map((x) => x.id);
          if (g.maximo === 1) i.opcoes = i.opcoes.filter((x) => !daqui.includes(x));
          if (e.target.checked) i.opcoes.push(o.id); else i.opcoes = i.opcoes.filter((x) => x !== o.id);
          if (g.maximo && i.opcoes.filter((x) => daqui.includes(x)).length > g.maximo) { e.target.checked = false; i.opcoes = i.opcoes.filter((x) => x !== o.id); erro.textContent = `Em ${g.nome}, no máximo ${g.maximo}.`; }
          else erro.textContent = "";
          conta();
        }}), el("span", {}, o.nome), o.preco_cent ? el("span", {class: "valor"}, `+ ${brl(o.preco_cent)}`) : null))));
  }
  if (p.casco_cent) partes.push(el("label", {class: "escolha"}, el("input", {type: "checkbox", checked: i.cascos > 0,
    onchange: (e) => { i.cascos = e.target.checked ? Math.max(1, Math.trunc(lerQtd())) : 0; conta(); }}),
  el("span", {}, "Cliente sem casco: cobrar o casco"), el("span", {class: "valor"}, `+ ${brl(p.casco_cent)} cada`)));
  const obs = el("input", {value: i.observacao, maxlength: 80, placeholder: "Ex.: sem gelo"});
  partes.push(el("label", {class: "campo"}, "Observação", obs),
    el("div", {class: "passo"}, el("button", {type: "button", "aria-label": "Menos um", onclick: () => mudar(-1)}, "−"), qtd,
      el("button", {type: "button", "aria-label": "Mais um", onclick: () => mudar(1)}, "+")), erro,
    el("button", {class: "forte ver", type: "button", onclick: () => {
      i.quantidade = lerQtd();
      if (!i.quantidade) { erro.textContent = "Confira a quantidade."; return; }
      if (i.cascos) i.cascos = Math.trunc(i.quantidade);
      for (const g of p.opcoes || []) if (g.escolhas.filter((o) => i.opcoes.includes(o.id)).length < g.minimo) {
        erro.textContent = `Falta escolher em ${g.nome}.`; return;
      }
      i.observacao = obs.value.trim();
      if (item) Object.assign(item, i); else carrinho.push(i);
      guardar(); fundo.remove(); depois();
    }}, item ? "Salvar " : "Pôr na venda ", total));
  fundo.append(el("div", {class: "folha", role: "dialog", "aria-modal": "true", "aria-label": p.nome}, partes));
  document.body.append(fundo); conta();
}

/* ------------------------------------------------------------ carrinho */
function detalhe(i) {
  const p = porId.get(i.produto_id), nomes = [];
  if (i.gelada) nomes.push("gelada");
  for (const g of p.opcoes || []) for (const o of g.escolhas) if (i.opcoes.includes(o.id)) nomes.push(o.nome);
  if (i.cascos) nomes.push(`${i.cascos} casco${i.cascos > 1 ? "s" : ""}`);
  if (i.observacao) nomes.push(i.observacao);
  return nomes.join(", ");
}
function telaCarrinho() {
  if (!carrinho.length) return telaProdutos();
  const total = el("b", {class: "valor"}, brl(soma()));
  const nome = el("input", {value: cliente, maxlength: 40, placeholder: "Para o caixa chamar", oninput: () => { cliente = nome.value; guardar(); }});
  const lista = el("ul", {class: "itens"}, carrinho.map((i) => {
    const p = porId.get(i.produto_id), mudar = (d) => {
      i.quantidade += d; if (i.cascos) i.cascos = Math.max(0, Math.trunc(i.quantidade));
      if (i.quantidade <= 0) carrinho.splice(carrinho.indexOf(i), 1);
      guardar(); telaCarrinho();
    };
    return el("li", {}, el("div", {}, el("div", {}, p.nome), el("div", {class: "suave"}, detalhe(i))),
      el("span", {class: "valor"}, brl(precoDe(i))),
      el("button", {class: "liso mudar", onclick: () => folhaProduto(p, i, telaCarrinho)}, "Mudar"),
      el("div", {class: "passo"}, el("button", {"aria-label": `Tirar um ${p.nome}`, onclick: () => mudar(-1)}, "−"),
        el("b", {class: "valor"}, numero(i.quantidade)), el("button", {"aria-label": `Pôr mais um ${p.nome}`, onclick: () => mudar(1)}, "+")));
  }));
  mostrar(el("div", {class: "cabeca"}, el("button", {class: "liso", onclick: telaProdutos}, "Voltar"), el("h1", {}, "Venda")), lista,
    el("div", {class: "total"}, el("span", {}, "Total"), total),
    el("label", {class: "campo"}, "Nome do cliente (opcional)", nome),
    loja.pix ? null : el("p", {class: "suave"}, "O Pix com QR Code não está ligado nesta loja: a venda vai para o caixa receber."),
    el("button", {class: "liso perigo", onclick: () => { esvaziar(); telaProdutos(); }}, "Esvaziar venda"));
  const mandar = (destino) => (e) => ocupado(e.currentTarget, async () => {
    const v = await chamar("vender", {chave, destino, cliente: cliente.trim(), itens: carrinho});
    esvaziar();
    if (v.situacao === "aguardando_pix") telaPix(v); else telaFeito(v);
  });
  barra(el("button", {class: loja.pix ? "" : "forte", onclick: mandar("caixa")}, "Enviar ao caixa"),
    loja.pix && el("button", {class: "forte", onclick: mandar("pix")}, "Receber no Pix"));
  const vez = ++versaoPrevia;                 // atacado, promoção e preço da noite: quem sabe é o caixa
  chamar("previa", {itens: carrinho}).then((r) => { if (vez === versaoPrevia) total.textContent = brl(r.total_cent); })
    .catch((e) => { if (!e.saiu) avisar(e.message); });
}

/* ------------------------------------------------------------ Pix e fim */
function telaPix(v) {
  const estado = el("p", {class: "suave", role: "status"}, "Esperando o banco confirmar…");
  const acao = (caminho) => (e) => ocupado(e.currentTarget, async () => seguir(await chamar(`venda/${v.id}/${caminho}`, {})));
  function seguir(r) { if (r.situacao !== "aguardando_pix") { telaFeito(r); return true; } return false; }
  async function olhar() {
    try { if (seguir(await chamar(`venda/${v.id}`))) return; } catch (e) { if (e.saiu) return; }
    if (estado.isConnected) relogioPix = setTimeout(olhar, 3000);
  }
  mostrar(el("div", {class: "pix"}, el("h1", {}, "Mostre ao cliente"), el("div", {class: "quanto valor"}, brl(v.total_cent)),
    el("img", {src: `qr/${v.id}`, alt: "QR Code do Pix"}), estado,
    el("button", {onclick: () => copiar(v.copia_cola)}, "Copiar código do Pix"),
    el("button", {onclick: acao("caixa")}, "Cliente vai pagar no caixa"),
    el("button", {class: "liso perigo", onclick: acao("cancelar")}, "Cancelar venda")));
  relogioPix = setTimeout(olhar, 3000);
}
function copiar(texto) {                      // navigator.clipboard só existe com https
  const t = el("textarea", {readonly: true}); t.value = texto; document.body.append(t); t.select();
  const ok = document.execCommand("copy"); t.remove(); avisar(ok ? "Código copiado." : "Não deu para copiar neste aparelho.");
}
function telaFeito(v) {
  const pago = v.fechada, morta = v.cancelada || v.situacao === "cancelado";
  mostrar(el("div", {class: "feito" + (pago ? "" : " caixa")}, el("h1", {}, pago ? "Pago" : morta ? "Venda cancelada" : "Está no caixa"),
    el("p", {class: "pix"}, el("span", {class: "quanto valor"}, brl(v.total_cent))),
    el("p", {class: "suave"}, pago ? (v.cupom ? `Cupom ${v.cupom}. Pode entregar.` : "Pode entregar.")
      : morta ? "Nada foi cobrado." : `O caixa vai receber${v.cliente ? ` de ${v.cliente}` : ""}. Só entregue depois de pago.`),
    el("button", {class: "forte", onclick: proxima}, "Próxima venda")));
}
async function proxima() {
  grupo = "Mais vendidos"; busca = ""; telaProdutos();
  try { const novo = await chamar("inicio"), turno = loja.turno; loja = novo; await carregar(); if (tela.querySelector(".produtos") && (!busca || turno !== novo.turno)) telaProdutos(); } catch { /* segue com a lista que já tem */ }
}
async function telaMinhas() {
  let r;
  try { r = await chamar("minhas"); } catch (e) { if (!e.saiu) avisar(e.message); return; }
  const estado = (v) => v.fechada ? ["pago", "pago"] : v.cancelada ? ["morta", "cancelada"]
    : v.situacao === "aguardando_pix" ? ["espera", "esperando o Pix"] : ["espera", "no caixa"];
  mostrar(el("div", {class: "cabeca"}, el("button", {class: "liso", onclick: telaProdutos}, "Voltar"), el("h1", {}, "Minhas vendas de hoje")),
    el("div", {class: "total"}, el("span", {}, `${r.quantas} ${r.quantas === 1 ? "venda paga" : "vendas pagas"}`), el("b", {class: "valor"}, brl(r.total_cent))),
    r.vendas.length ? el("ul", {class: "itens vendas"}, r.vendas.map((v) => {
      const [classe, texto] = estado(v);
      return el("li", {}, el("div", {}, el("div", {}, `${v.em.slice(11, 16)}${v.cliente ? " " + v.cliente : ""}`), el("div", {class: classe}, texto), v.cozinha ? el("div", {class: v.cozinha === "pronto" ? "pago" : "suave"}, `cozinha: ${v.cozinha}`) : null),
        v.situacao === "aguardando_pix" && !v.fechada ? el("button", {onclick: () => telaPix(v)}, "Abrir QR Code") : el("span", {class: "valor"}, brl(v.total_cent)));
    })) : el("p", {class: "vazio"}, "Nenhuma venda sua hoje pelo celular."));
}

document.addEventListener("visibilitychange", () => {   // voltou da tela apagada: preço e turno podem ter mudado
  if (document.visibilityState === "visible" && loja.operador && tela.querySelector(".produtos") && !document.querySelector(".fundo")) {
    Promise.all([chamar("inicio"), carregar()]).then(([i]) => { loja = i; if (tela.querySelector(".produtos") && !document.querySelector(".fundo") && document.activeElement?.type !== "search") telaProdutos(); }).catch(() => {});
  }
});
comecar().catch((e) => { if (!e.saiu) mostrar(el("p", {class: "vazio"}, e.message), el("div", {class: "pix"}, el("button", {class: "forte", onclick: () => location.reload()}, "Tentar de novo"))); });
