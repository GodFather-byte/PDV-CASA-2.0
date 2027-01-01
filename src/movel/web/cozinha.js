"use strict";
/* Cozinha: o que preparar, com som, e a comanda saindo sozinha na impressora do computador de cima. */
let relogioCozinha = 0, conhecidos = null, audio = null, imprimindo = false;
const lembrar = (nome, valor) => { try { if (valor === undefined) return localStorage.getItem(nome); localStorage.setItem(nome, valor); } catch { /* sem memória no aparelho */ } return null; };

const pedidoUnico = (p) => `${p.caixa}:${p.venda_id}`;      // dois caixas podem ter a venda 8

function campainha() {
  try {
    audio = audio || new AudioContext(); audio.resume();
    [0, .25, .5].forEach((t) => { const o = audio.createOscillator(), g = audio.createGain(); o.frequency.value = 880; g.gain.value = .35; o.connect(g).connect(audio.destination); o.start(audio.currentTime + t); o.stop(audio.currentTime + t + .15); });
  } catch { /* sem som: o pedido continua na tela */ }
}
function imprimir(texto) {
  return new Promise((ok) => {
    const papel = el("pre", {id: "papel"}, texto); document.body.append(papel);
    const fim = () => { removeEventListener("afterprint", fim); papel.remove(); setTimeout(ok, 300); };
    addEventListener("afterprint", fim); print();
  });
}
async function telaCozinha() {
  conhecidos = null; lembrar("vender-inicio", "cozinha");
  const lista = el("div", {class: "cozinha"}), total = el("p", {class: "suave"});
  const caixa = el("input", {type: "checkbox", checked: lembrar("vender-imprime") === "S", onchange: () => ocupadoLeve(async () => {
    if (caixa.checked) { await chamar("cozinha/ligar", {}); avisar("Ligado. Os próximos pedidos saem nesta impressora."); }
    lembrar("vender-imprime", caixa.checked ? "S" : "N");
  }, () => { caixa.checked = !caixa.checked; })});
  const ocupadoLeve = async (fazer, desfazer) => { try { await fazer(); } catch (e) { desfazer(); if (!e.saiu) avisar(e.message); } };
  mostrar(cabeca("Cozinha"), el("label", {class: "escolha"}, caixa, el("span", {}, "Imprimir as comandas neste aparelho")),
    el("details", {}, el("summary", {}, "Como imprimir sem o navegador perguntar"),
      el("p", {class: "suave"}, "No computador com a impressora, deixe a térmica como impressora padrão do Windows. Crie um atalho do Chrome e, no campo Destino, ponha no fim:"),
      el("pre", {class: "comando"}, `--kiosk-printing --user-data-dir=C:\\WillCozinha --app=${location.origin}/vender/`),
      el("p", {class: "suave"}, "Abra por esse atalho, entre e volte para esta tela.")), total, lista);
  const marcar = (p, situacao) => (e) => ocupado(e.currentTarget, async () => pintar(await chamar("cozinha/marcar", {venda_id: p.venda_id, caixa: p.caixa, situacao})));
  const papel = async (p, de_novo) => { const r = await chamar("cozinha/comanda", {venda_id: p.venda_id, caixa: p.caixa, de_novo}); if (r.texto) await imprimir(r.texto); };
  function pintar(r) {
    const ids = new Set(r.pedidos.map(pedidoUnico));
    if (conhecidos && r.pedidos.some((p) => !conhecidos.has(pedidoUnico(p)))) campainha();
    conhecidos = ids;
    total.textContent = !r.tem_cozinha ? "Nenhuma categoria está marcada para a cozinha. No caixa: Cadastros > Subgrupos > Imprimir em outra impressora."
      : r.pedidos.length ? `${r.pedidos.length} ${r.pedidos.length === 1 ? "pedido" : "pedidos"}` : "Nada para preparar. Os pedidos aparecem aqui sozinhos.";
    lista.replaceChildren(...r.pedidos.map((p) => el("article", {class: p.situacao === "em_preparo" ? "andando" : ""},
      el("header", {}, el("h2", {}, p.cliente || (p.cupom ? `Cupom ${p.cupom}` : p.onde)), el("span", {class: p.minutos >= 20 ? "erro" : "suave"}, `${p.minutos} min`)),
      el("p", {class: "suave"}, [p.cliente && p.cupom ? `Cupom ${p.cupom}` : "", p.cliente || p.cupom ? p.onde : "", p.caixa_nome, p.pago ? "pago" : "ainda não pago"].filter(Boolean).join(", ")),
      el("ul", {}, p.itens.map((i) => el("li", {}, el("b", {}, `${numero(i.quantidade)} x ${i.nome}`), i.observacao ? el("div", {}, i.observacao) : null))),
      el("footer", {}, p.situacao === "pendente" ? el("button", {class: "forte", onclick: marcar(p, "em_preparo")}, "Começar") : el("button", {class: "forte", onclick: marcar(p, "entregue")}, "Pronto"),
        el("button", {onclick: (e) => ocupado(e.currentTarget, () => papel(p, true))}, p.impressa ? "Reimprimir" : "Imprimir")))));
  }
  async function olhar() {
    try {
      const r = await chamar("cozinha");
      if (!lista.isConnected) return;
      pintar(r);
      if (caixa.checked && !imprimindo) {
        imprimindo = true;
        try { for (const p of r.pedidos.filter((x) => !x.impressa)) await papel(p, false); } finally { imprimindo = false; }
      }
    } catch (e) { if (e.saiu) return; }
    if (lista.isConnected) { clearTimeout(relogioCozinha); relogioCozinha = setTimeout(olhar, 3000); }
  }
  olhar();
}
