"use strict";
/* Leitor pela câmera. Em https, câmera aberta lendo um atrás do outro; em http o navegador não deixa, então é uma foto por código. */
const podeCamera = () => window.isSecureContext && !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
const FORMATOS = ["EAN13", "EAN8", "UPCA", "UPCE", "Code128", "Code39", "ITF"];
let motor = null;

function carregarMotor() {
  motor = motor || new Promise((ok, falha) => {
    const s = el("script", {src: "leitor/zxing.js", onload: () => {
      ZXingWASM.prepareZXingModule({overrides: {locateFile: (nome) => "leitor/" + nome}, fireImmediately: true}).then(() => ok(ZXingWASM), falha);
    }, onerror: falha});
    document.head.append(s);
  });
  motor.catch(() => { motor = null; });
  return motor;
}
async function decifrar(imagem, largura, altura, maximo) {
  const z = await carregarMotor(), escala = Math.min(1, maximo / Math.max(largura, altura));
  const quadro = document.createElement("canvas");
  quadro.width = Math.round(largura * escala); quadro.height = Math.round(altura * escala);
  const c = quadro.getContext("2d", {willReadFrequently: true});
  c.drawImage(imagem, 0, 0, quadro.width, quadro.height);
  const r = await z.readBarcodes(c.getImageData(0, 0, quadro.width, quadro.height), {formats: FORMATOS, tryHarder: true, maxNumberOfSymbols: 1});
  const lido = r.find((x) => x.isValid && x.text);
  if (!lido) return "";
  return lido.format === "UPCA" || (lido.text.length === 13 && lido.text.startsWith("0") && !porCodigo(lido.text)) ? lido.text.replace(/^0(?=\d{12}$)/, "") : lido.text;
}
const porCodigo = (codigo) => produtos.find((p) => p.codigos.some((c) => c === codigo || c === codigo.replace(/^0+/, "")));

/* `achou(codigo)` devolve o texto a mostrar e, para parar a câmera, {fim: true}. */
function abrirLeitor(achou) { return podeCamera() ? cameraAberta(achou) : umaFoto(achou); }

function umaFoto(achou) {
  const campo = el("input", {type: "file", accept: "image/*", capture: "environment", onchange: async () => {
    const arquivo = campo.files[0];
    if (!arquivo) return;
    avisar("Lendo o código…");
    try {
      const foto = await createImageBitmap(arquivo);
      const codigo = await decifrar(foto, foto.width, foto.height, 1800) || await decifrar(foto, foto.width, foto.height, 900);
      if (!codigo) { avisar("Não achei o código na foto. Chegue mais perto, sem tremer, com o código inteiro na tela."); return; }
      aviso.hidden = true;
      const r = achou(codigo); if (r && r.texto) avisar(r.texto);
    } catch { avisar("Não deu para ler esta foto. Digite o código."); }
  }});
  campo.click();
}
async function cameraAberta(achou) {
  let fluxo, vivo = true, ultimo = "", quando = 0;
  const video = el("video", {playsinline: true, muted: true, autoplay: true}), dito = el("p", {role: "status"}, "Aponte para o código de barras");
  const fechar = () => { vivo = false; if (fluxo) fluxo.getTracks().forEach((t) => t.stop()); tela_.remove(); };
  const tela_ = el("div", {class: "camera", role: "dialog", "aria-label": "Leitor de código de barras"}, video, el("div", {class: "mira"}),
    el("div", {class: "pe"}, dito, el("button", {class: "forte", onclick: fechar}, "Fechar leitor")));
  document.body.append(tela_);
  try {
    fluxo = await navigator.mediaDevices.getUserMedia({audio: false, video: {facingMode: "environment", width: {ideal: 1280}, height: {ideal: 720}}});
    if (!vivo) { fluxo.getTracks().forEach((t) => t.stop()); return; }
    video.srcObject = fluxo; await video.play(); await carregarMotor();
  } catch { fechar(); avisar("A câmera não abriu. Permita o uso da câmera para este endereço."); return; }
  while (vivo) {
    if (video.videoWidth) {
      const codigo = await decifrar(video, video.videoWidth, video.videoHeight, 1280).catch(() => "");
      const agora = Date.now();
      if (codigo && vivo && (codigo !== ultimo || agora - quando > 1800)) {
        ultimo = codigo; quando = agora;
        if (navigator.vibrate) navigator.vibrate(60);
        const r = achou(codigo) || {};
        if (r.fim) { fechar(); if (r.texto) avisar(r.texto); return; }
        dito.textContent = r.texto || codigo;
      } else if (codigo) quando = agora;       // o mesmo código parado na frente não soma sozinho
    }
    await new Promise((ok) => setTimeout(ok, 90));
  }
}
function enderecoDaCamera() {
  return podeCamera() || !loja.porta_https ? null : `https://${location.hostname}:${loja.porta_https}/vender/`;
}
