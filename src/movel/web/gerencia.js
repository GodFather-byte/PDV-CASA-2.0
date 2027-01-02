"use strict";
/* Estoque e produtos pelo celular. Cada ação vale no caixa principal na hora, com o nível de quem digitou a senha. */
let supervisor = "", categorias = [];

async function gerir(acao, dados, depois) {
  try { return await chamar("gerencia/" + acao, dados); }
  catch (e) { if (e.status === 403 && depois) pedirSenha(e.message, depois); else if (!e.saiu) avisar(e.message); return null; }
}
function pedirSenha(motivo, depois) {
  const senha = el("input", {type: "password", autocomplete: "off", maxlength: 40, required: true}), erro = el("p", {class: "erro", role: "alert"});
  const fundo = folha("Senha de supervisor", el("p", {class: "suave"}, motivo),
    el("form", {class: "campo", onsubmit: async (e) => {
      e.preventDefault(); erro.textContent = "";
      try { supervisor = (await chamar("gerencia/entrar", {senha: senha.value})).nome; fundo.remove(); depois(); }
      catch (x) { erro.textContent = x.message; senha.value = ""; senha.focus(); }
    }}, el("label", {class: "campo"}, "Senha", senha), erro, el("button", {class: "forte"}, "Liberar por 10 minutos")));
  senha.focus();
}
async function telaEstoque() {
  const r = await gerir("inicio", {}, telaEstoque);
  if (!r) return;
  categorias = r.categorias;
  const campo = el("input", {type: "search", placeholder: "Nome ou código de barras", "aria-label": "Procurar produto", autocomplete: "off"});
  const achados = el("ul", {class: "itens"});
  let vez = 0, espera = 0;
  const linha = (p) => el("li", {}, el("div", {}, el("div", {}, p.nome), p.motivo ? el("div", {class: "suave"}, p.motivo) : null),
    el("button", {onclick: () => abrirFicha({produto_id: p.id})}, p.motivo ? "Contar" : "Abrir"));
  campo.addEventListener("input", () => {
    clearTimeout(espera); const minha = ++vez, texto = campo.value.trim();
    if (!texto) { achados.replaceChildren(); return; }
    espera = setTimeout(async () => {
      const p = await gerir("pesquisar", {texto}, telaEstoque);
      if (p && minha === vez) achados.replaceChildren(...(p.produtos.length ? p.produtos.map(linha) : [el("li", {}, el("p", {class: "suave"}, "Nada com esse nome."))]));
    }, 250);
  });
  campo.addEventListener("keydown", (e) => { if (e.key === "Enter" && campo.value.trim()) { e.preventDefault(); abrirFicha({codigo: campo.value.trim()}); } });
  mostrar(cabeca("Estoque e produtos"),
    supervisor && el("p", {class: "suave"}, `Liberado por ${supervisor}. `, el("button", {class: "liso", onclick: async () => { await gerir("sair", {}); supervisor = ""; telaProdutos(); }}, "Bloquear")),
    r.prateleira_com && el("p", {class: "nota"}, `Esta prateleira também é vendida pelo ${r.prateleira_com}. A contagem aqui acerta só o saldo deste caixa; para contar a loja toda, use o painel do dono.`),
    el("div", {class: "procura"}, campo, botaoLeitor((codigo) => { abrirFicha({codigo}); return {fim: true}; })), achados,
    el("button", {class: "solto", onclick: () => cadastrar("")}, "Cadastrar produto novo"),
    r.contar_hoje.length ? [el("h2", {class: "titulo"}, "Para contar hoje"), el("ul", {class: "itens"}, r.contar_hoje.map(linha))] : null);
}
async function abrirFicha(qual) {
  let p;
  try { p = await chamar("gerencia/achar", qual); }
  catch (e) {
    if (e.status === 403) pedirSenha(e.message, () => abrirFicha(qual));
    else if (qual.codigo && /não encontrado/.test(e.message)) codigoNovo(qual.codigo);
    else if (!e.saiu) avisar(e.message);
    return;
  }
  ficha(p);
}
const lerNumero = (texto) => { const t = texto.trim().replace(/\./g, "").replace(",", "."); return t === "" ? NaN : Number(t); };
const lerDinheiro = (texto) => Math.round(lerNumero(texto) * 100);
const emReais = (c) => (c / 100).toFixed(2).replace(".", ",");

function ficha(p) {
  const acao = (nome, rotulo, feito, montar) => {
    const qtd = el("input", {inputmode: "decimal", autocomplete: "off", placeholder: "0"}), id = novaChave();
    return el("details", {name: "acao", open: nome === "contar"}, el("summary", {}, rotulo), el("form", {class: "emlinha", onsubmit: async (e) => {
      e.preventDefault();
      const q = lerNumero(qtd.value);
      if (!(q >= 0)) { avisar("Digite a quantidade."); return; }
      await ocupado(e.submitter, async () => {
        const fazer = async () => { const r = await gerir(montar, {chave: id, produto_id: p.id, quantidade: q, tipo: nome}, fazer); if (r) { fundo.remove(); avisar(feito(r, q)); } };
        await fazer();
      });
    }}, qtd, el("button", {class: "forte"}, "Gravar")));
  };
  const preco = el("input", {inputmode: "decimal", value: emReais(p.preco_cent), "aria-label": "Preço"});
  const gelada = p.gelada_cent ? el("input", {inputmode: "decimal", value: emReais(p.gelada_cent), "aria-label": "Preço gelada"}) : null;
  const codigo = el("input", {inputmode: "numeric", value: p.barras, placeholder: "Sem código", "aria-label": "Código de barras"});
  const gravar = (acao_, dados, texto) => async (e) => {
    e.preventDefault();
    const pedido = {chave: novaChave(), produto_id: p.id, ...dados()};
    const fazer = async () => { const r = await gerir(acao_, pedido, fazer); if (r) { fundo.remove(); avisar(texto(r)); carregar().catch(() => {}); } };
    await ocupado(e.submitter, fazer);
  };
  const fundo = folha(p.nome,
    p.fardo ? el("p", {class: "nota"}, `Fardo de ${numero(p.fardo.quantidade)}. O estoque é da unidade: `, el("button", {class: "liso", onclick: () => { fundo.remove(); abrirFicha({produto_id: p.fardo.id}); }}, p.fardo.nome))
      : el("p", {class: "suave"}, p.controla ? `O sistema diz que há ${numero(p.saldo)}` : "Ainda não controla estoque. A primeira contagem liga o controle."),
    p.fardo ? null : acao("contar", "Contei na prateleira", (r) => `${r.nome}: ficou ${numero(r.ficou)}` + (r.diferenca ? ` (${r.diferenca > 0 ? "sobrou" : "faltou"} ${numero(Math.abs(r.diferenca))})` : ", bateu certinho"), "contar"),
    acao("entrada", "Chegou mercadoria", (r) => `${r.nome}: agora tem ${numero(r.ficou)}`, "mover"),
    acao("quebra", "Quebrou ou perdeu", (r) => `${r.nome}: agora tem ${numero(r.ficou)}`, "mover"),
    el("details", {name: "acao"}, el("summary", {}, "Mudar preço"), el("form", {class: "emlinha", onsubmit: gravar("preco",
      () => ({preco_cent: lerDinheiro(preco.value), gelada_cent: gelada ? lerDinheiro(gelada.value) : null}), (r) => `${r.nome}: ${brl(r.preco_cent)}`)},
    preco, gelada, el("button", {class: "forte"}, "Gravar"))),
    el("details", {name: "acao"}, el("summary", {}, "Código de barras"), el("form", {class: "emlinha", onsubmit: gravar("barras",
      () => ({codigo: codigo.value.trim()}), (r) => `${r.nome}: código gravado`)},
    codigo, botaoLeitor((c) => { codigo.value = c; return {fim: true, texto: "Código lido. Toque em Gravar."}; }), el("button", {class: "forte"}, "Gravar"))));
}
function codigoNovo(codigo) {
  const fundo = folha("Código sem produto", el("p", {}, `${codigo} ainda não é de nenhum produto.`),
    el("button", {class: "forte", onclick: () => { fundo.remove(); cadastrar(codigo); }}, "Cadastrar produto com este código"),
    el("button", {onclick: () => { fundo.remove(); avisar("Procure o produto pelo nome, abra e leia o código em Código de barras."); }}, "É de um produto que já existe"));
}
function cadastrar(codigo) {
  const nome = el("input", {maxlength: 60, required: true}), preco = el("input", {inputmode: "decimal", required: true, placeholder: "0,00"});
  const qtd = el("input", {inputmode: "decimal", placeholder: "Deixe vazio para não controlar"}), barras = el("input", {inputmode: "numeric", value: codigo});
  const categoria = el("select", {}, categorias.map((c) => el("option", {value: c.id}, c.nome)));
  const id = novaChave(), fundo = folha("Produto novo", el("form", {class: "ficha", onsubmit: async (e) => {
    e.preventDefault();
    const q = qtd.value.trim() ? lerNumero(qtd.value) : null, fazer = async () => {
      const r = await gerir("cadastrar", {chave: id, nome: nome.value, codigo: barras.value.trim(), preco_cent: lerDinheiro(preco.value),
        categoria_id: Number(categoria.value), quantidade: q}, fazer);
      if (r) { fundo.remove(); avisar(`${r.nome} cadastrado.`); carregar().catch(() => {}); }
    };
    await ocupado(e.submitter, fazer);
  }}, el("label", {class: "campo"}, "Nome", nome), el("label", {class: "campo"}, "Preço", preco), el("label", {class: "campo"}, "Categoria", categoria),
  el("label", {class: "campo"}, "Código de barras", barras), el("label", {class: "campo"}, "Quantidade na prateleira", qtd), el("button", {class: "forte"}, "Cadastrar")));
  nome.focus();
}
