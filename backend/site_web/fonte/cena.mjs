// Cena do topo do site (Three.js r170): o terminal do caixa vendendo sem rede e o cupom saindo.
// O arquivo servido é cena-webgl.js. Reempacotar, com three@0.170.0 instalado ao lado deste fonte:
//   esbuild cena.mjs --bundle --format=esm --minify --outfile=../cena-webgl.js
// (e manter a primeira linha de licença do three.js no arquivo gerado)
import {
  ACESFilmicToneMapping,
  AdditiveBlending,
  AmbientLight,
  BufferAttribute,
  BufferGeometry,
  CanvasTexture,
  Color,
  DirectionalLight,
  DoubleSide,
  Group,
  HemisphereLight,
  Mesh,
  MeshBasicMaterial,
  MeshPhysicalMaterial,
  PerspectiveCamera,
  PlaneGeometry,
  PMREMGenerator,
  PointLight,
  Points,
  PointsMaterial,
  Scene,
  SRGBColorSpace,
  TorusGeometry,
  WebGLRenderer,
} from "three";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";

// As cores do tema escuro do programa (src/ui_qt/tema.py), para a tela do terminal parecer o caixa de verdade.
const COR = {
  fundo: "#101c20",
  painel: "#192a2e",
  borda: "#34494c",
  texto: "#edf5f1",
  suave: "#b0c4c0",
  menta: "#55dfb0",
  selecao: "#235a4c",
  alerta: "#ffcc86",
  noite: "#0f1b1e",
};
const LETRA = '"Instrument Sans", "Segoe UI", system-ui, sans-serif';
const ITENS = [
  ["Long neck", "2", 2400],
  ["Água com gás", "1", 600],
  ["Amendoim", "1", 800],
  ["Sorvete 0,434 kg", "", 1736],
];

function reais(cent) {
  return (cent / 100).toFixed(2).replace(".", ",");
}

function caixaRedonda(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

// A tela do caixa. `fase`: quantos itens já entraram; depois do último, a venda fecha. `denso` é o desenho para
// computador (lista e painel do total lado a lado); no celular o terminal fica pequeno e tudo precisa ser maior.
function texturaTela(denso) {
  const tela = document.createElement("canvas");
  tela.width = 1024;
  tela.height = 640;
  const ctx = tela.getContext("2d");
  const textura = new CanvasTexture(tela);
  textura.colorSpace = SRGBColorSpace;

  function topo(aceso) {
    ctx.fillStyle = COR.fundo;
    ctx.fillRect(0, 0, 1024, 640);
    ctx.textAlign = "left";
    ctx.fillStyle = COR.texto;
    ctx.font = (denso ? "700 40px " : "700 52px ") + LETRA;
    ctx.fillText("Frente de caixa", 36, denso ? 66 : 76);
    ctx.textAlign = "right";
    ctx.fillStyle = COR.suave;
    ctx.font = (denso ? "600 26px " : "600 36px ") + LETRA;
    ctx.fillText("sem rede", 988, denso ? 64 : 74);
    const largura = ctx.measureText("sem rede").width;
    ctx.beginPath();
    ctx.fillStyle = aceso ? COR.alerta : "#5a4a35";
    ctx.arc(988 - largura - (denso ? 20 : 26), denso ? 55 : 62, denso ? 9 : 12, 0, Math.PI * 2);
    ctx.fill();
  }

  function painel(x, y, w, h) {
    caixaRedonda(ctx, x, y, w, h, 18);
    ctx.fillStyle = COR.painel;
    ctx.fill();
    ctx.strokeStyle = COR.borda;
    ctx.lineWidth = 2;
    ctx.stroke();
  }

  function pintar(aceso, fase) {
    const mostrados = Math.max(0, Math.min(ITENS.length, fase));
    const fechada = fase > ITENS.length;
    const total = ITENS.slice(0, mostrados).reduce((soma, item) => soma + item[2], 0);
    topo(aceso);

    if (denso) {
      painel(32, 104, 606, 504);
      ctx.textAlign = "left";
      ctx.fillStyle = COR.texto;
      ctx.font = "700 28px " + LETRA;
      ctx.fillText("Venda em andamento", 58, 154);
      ctx.fillStyle = COR.suave;
      ctx.font = "600 20px " + LETRA;
      ctx.fillText("Produto", 58, 200);
      ctx.textAlign = "right";
      ctx.fillText("Qtd.", 470, 200);
      ctx.fillText("Total", 612, 200);
      ITENS.slice(0, mostrados).forEach((item, i) => {
        const y = 256 + i * 68;
        const novo = !fechada && i === mostrados - 1;
        if (novo) {
          caixaRedonda(ctx, 42, y - 42, 586, 60, 10);
          ctx.fillStyle = COR.selecao;
          ctx.fill();
        }
        ctx.fillStyle = novo ? COR.menta : COR.texto;
        ctx.font = "600 30px " + LETRA;
        ctx.textAlign = "left";
        ctx.fillText(item[0], 58, y);
        ctx.textAlign = "right";
        ctx.fillText(item[1], 470, y);
        ctx.fillText(reais(item[2]), 612, y);
      });

      painel(660, 104, 332, 504);
      ctx.textAlign = "left";
      ctx.fillStyle = COR.suave;
      ctx.font = "600 24px " + LETRA;
      ctx.fillText(fechada ? "Pago (R$)" : "Total (R$)", 686, 152);
      ctx.fillStyle = fechada ? COR.menta : COR.texto;
      ctx.font = "700 96px " + LETRA;
      ctx.textAlign = "right";
      ctx.fillText(reais(total), 968, 252);
      ctx.textAlign = "left";
      ctx.fillStyle = COR.suave;
      ctx.font = "600 24px " + LETRA;
      ctx.fillText("Forma de pagamento", 686, 330);
      ctx.fillStyle = COR.texto;
      ctx.font = "700 36px " + LETRA;
      ctx.fillText("Pix", 686, 380);
      if (fechada) {
        ctx.fillStyle = COR.menta;
        ctx.font = "700 30px " + LETRA;
        ctx.fillText("✓ Venda fechada", 686, 528);
        ctx.fillStyle = COR.suave;
        ctx.font = "600 24px " + LETRA;
        ctx.fillText("Cupom impresso", 686, 568);
      } else {
        caixaRedonda(ctx, 684, 506, 284, 72, 14);
        ctx.fillStyle = COR.menta;
        ctx.fill();
        ctx.fillStyle = "#0a3026";
        ctx.font = "700 30px " + LETRA;
        ctx.textAlign = "center";
        ctx.fillText("Fechar venda", 826, 553);
      }
    } else {
      // Celular: três linhas grandes e o total embaixo. O item mais novo fica sempre visível.
      painel(28, 112, 968, 318);
      const inicio = Math.max(0, mostrados - 3);
      ITENS.slice(inicio, mostrados).forEach((item, i) => {
        const y = 196 + i * 96;
        const novo = !fechada && inicio + i === mostrados - 1;
        if (novo) {
          caixaRedonda(ctx, 42, y - 62, 940, 88, 14);
          ctx.fillStyle = COR.selecao;
          ctx.fill();
        }
        ctx.fillStyle = novo ? COR.menta : COR.texto;
        ctx.font = "600 52px " + LETRA;
        ctx.textAlign = "left";
        ctx.fillText(item[0], 64, y);
        ctx.textAlign = "right";
        ctx.fillText(reais(item[2]), 960, y);
      });
      painel(28, 452, 968, 160);
      ctx.textAlign = "left";
      ctx.fillStyle = fechada ? COR.menta : COR.suave;
      ctx.font = "600 40px " + LETRA;
      ctx.fillText(fechada ? "✓ Pago no Pix" : "Total", 64, 548);
      ctx.fillStyle = fechada ? COR.menta : COR.texto;
      ctx.font = "700 112px " + LETRA;
      ctx.textAlign = "right";
      ctx.fillText("R$ " + reais(total), 960, 572);
    }
    textura.needsUpdate = true;
  }

  pintar(true, 3);
  return { textura, pintar, passos: ITENS.length + 2 };
}

function texturaCupom() {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 448;
  const ctx = c.getContext("2d");
  ctx.fillStyle = "#fffef8";
  ctx.fillRect(0, 0, 256, 448);
  ctx.fillStyle = "#16201c";
  ctx.textAlign = "center";
  ctx.font = "700 30px monospace";
  ctx.fillText("WILLPDV", 128, 46);
  ctx.font = "500 15px monospace";
  ctx.fillText("CUPOM NAO FISCAL", 128, 70);
  ctx.fillRect(18, 86, 220, 2);
  ctx.textAlign = "left";
  ctx.font = "500 16px monospace";
  ["LONG NECK   2   24,00", "AGUA C/GAS  1    6,00", "AMENDOIM    1    8,00", "SORVETE KG      17,36"]
    .forEach((linha, i) => ctx.fillText(linha, 18, 116 + i * 26));
  ctx.fillRect(18, 208, 220, 2);
  ctx.font = "700 24px monospace";
  ctx.fillText("TOTAL    55,36", 18, 244);
  ctx.font = "500 16px monospace";
  ctx.fillText("PIX", 18, 270);
  for (let i = 0; i < 27; i += 1) ctx.fillRect(20 + i * 8, 300, i % 3 === 0 ? 5 : 3, 78);
  ctx.textAlign = "center";
  ctx.font = "500 15px monospace";
  ctx.fillText("OBRIGADO E VOLTE SEMPRE", 128, 414);
  const textura = new CanvasTexture(c);
  textura.colorSpace = SRGBColorSpace;
  return textura;
}

function mancha(miolo, borda) {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 256;
  const ctx = c.getContext("2d");
  const g = ctx.createRadialGradient(128, 128, 8, 128, 128, 126);
  g.addColorStop(0, miolo);
  g.addColorStop(1, borda);
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 256, 256);
  const textura = new CanvasTexture(c);
  textura.colorSpace = SRGBColorSpace;
  return textura;
}

function reflexo() {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 160;
  const ctx = c.getContext("2d");
  const g = ctx.createLinearGradient(0, 0, 256, 160);
  g.addColorStop(0, "rgba(255,255,255,0.16)");
  g.addColorStop(0.32, "rgba(255,255,255,0.03)");
  g.addColorStop(0.5, "rgba(255,255,255,0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 256, 160);
  return new CanvasTexture(c);
}

export function iniciar(canvas, palco, opcoes) {
  const reduzido = !!(opcoes && opcoes.reduzido);
  const movel = Math.min(window.innerWidth, window.innerHeight) < 760;
  let renderer;
  try {
    renderer = new WebGLRenderer({ canvas, alpha: false, antialias: true, powerPreference: "high-performance" });
  } catch (erro) {
    palco.classList.add("sem-cena");
    return;
  }
  renderer.setClearColor(new Color(COR.noite), 1);
  renderer.outputColorSpace = SRGBColorSpace;
  renderer.toneMapping = ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.12;

  const pmrem = new PMREMGenerator(renderer);
  const ambiente = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
  pmrem.dispose();

  const cena = new Scene();
  cena.environment = ambiente;
  const camera = new PerspectiveCamera(30, 1, 0.1, 60);

  const metal = new MeshPhysicalMaterial({
    color: 0x1f2b2e, metalness: 0.85, roughness: 0.22, clearcoat: 0.6, clearcoatRoughness: 0.22, envMapIntensity: 1.1,
  });
  const madeira = new MeshPhysicalMaterial({ color: 0x74492c, metalness: 0.05, roughness: 0.5, clearcoat: 0.25 });
  const azulejo = new MeshPhysicalMaterial({
    color: 0x0a4a37, metalness: 0.2, roughness: 0.3, clearcoat: 0.6, clearcoatRoughness: 0.25, envMapIntensity: 0.55,
  });

  const mundo = new Group();
  cena.add(mundo);

  // Estúdio: nada de chão com horizonte. Só uma poça de luz e a sombra de contato debaixo do conjunto.
  const luzNoChao = new Mesh(
    new PlaneGeometry(11, 11),
    new MeshBasicMaterial({
      map: mancha("rgba(64,112,104,0.55)", "rgba(15,27,30,0)"), transparent: true, depthWrite: false, toneMapped: false,
    }),
  );
  luzNoChao.rotation.x = -Math.PI / 2;
  luzNoChao.position.y = -0.36;
  cena.add(luzNoChao);
  const sombra = new Mesh(
    new PlaneGeometry(4.8, 3.4),
    new MeshBasicMaterial({ map: mancha("rgba(0,0,0,0.7)", "rgba(0,0,0,0)"), transparent: true, depthWrite: false, toneMapped: false }),
  );
  sombra.rotation.x = -Math.PI / 2;
  sombra.position.y = -0.35;
  mundo.add(sombra);

  const balcao = new Group();
  const tampo = new Mesh(new RoundedBoxGeometry(2.6, 0.14, 1.45, 3, 0.04), madeira);
  tampo.position.y = 0.1;
  const frente = new Mesh(new RoundedBoxGeometry(2.6, 0.42, 0.1, 2, 0.03), azulejo);
  frente.position.set(0, -0.14, 0.68);
  balcao.add(tampo, frente);
  mundo.add(balcao);

  const terminal = new Group();
  const base = new Mesh(new RoundedBoxGeometry(1.36, 0.1, 0.8, 3, 0.04), metal);
  base.position.y = 0.22;
  const haste = new Mesh(new RoundedBoxGeometry(0.4, 0.22, 0.3, 3, 0.04), metal);
  haste.position.y = 0.36;
  const visor = new Group();
  const moldura = new Mesh(new RoundedBoxGeometry(1.9, 1.22, 0.09, 4, 0.06), metal);
  const telaInfo = texturaTela(!movel);
  telaInfo.textura.anisotropy = Math.min(8, renderer.capabilities.getMaxAnisotropy());
  const tela = new Mesh(new PlaneGeometry(1.79, 1.12), new MeshBasicMaterial({ map: telaInfo.textura, toneMapped: false }));
  tela.position.z = 0.0465;
  const vidro = new Mesh(
    new PlaneGeometry(1.79, 1.12),
    new MeshBasicMaterial({ map: reflexo(), transparent: true, blending: AdditiveBlending, depthWrite: false, toneMapped: false }),
  );
  vidro.position.z = 0.048;
  const aura = new Mesh(
    new PlaneGeometry(3.1, 2.1),
    new MeshBasicMaterial({
      map: mancha("rgba(85,223,176,0.5)", "rgba(85,223,176,0)"), transparent: true, blending: AdditiveBlending,
      depthWrite: false, toneMapped: false,
    }),
  );
  aura.position.z = -0.06;
  visor.add(aura, moldura, tela, vidro);
  visor.position.y = 1.07;
  visor.rotation.x = -0.2;
  terminal.add(base, haste, visor);
  mundo.add(terminal);

  // Impressora térmica: o cupom sobe de dentro dela quando a venda fecha.
  const impressora = new Group();
  const corpo = new Mesh(new RoundedBoxGeometry(0.52, 0.34, 0.6, 3, 0.05), metal);
  corpo.position.y = 0.34;
  const fenda = new Mesh(new RoundedBoxGeometry(0.4, 0.02, 0.05, 1, 0.008), new MeshBasicMaterial({ color: 0x050908 }));
  fenda.position.set(0, 0.515, 0.12);
  const saida = new Group();                      // gira o papel a partir da fenda
  saida.position.set(0, 0.515, 0.12);
  saida.rotation.x = -0.2;
  const ALTURA_PAPEL = 0.64;
  const geoPapel = new PlaneGeometry(0.36, ALTURA_PAPEL);
  geoPapel.translate(0, ALTURA_PAPEL / 2, 0);
  const papel = new Mesh(geoPapel, new MeshBasicMaterial({
    map: texturaCupom(), side: DoubleSide, toneMapped: false, transparent: true,
  }));
  papel.position.y = -ALTURA_PAPEL;
  saida.add(papel);
  impressora.add(corpo, fenda, saida);
  impressora.position.set(0.96, 0, 0.3);
  impressora.rotation.y = -0.3;
  mundo.add(impressora);

  const anel = new Mesh(
    new TorusGeometry(1.12, 0.008, 10, 96),
    new MeshBasicMaterial({ color: 0x55dfb0, toneMapped: false, transparent: true, opacity: 0.85 }),
  );
  anel.position.y = 0.185;
  anel.rotation.x = Math.PI / 2;
  mundo.add(anel);

  const totalPoeira = movel ? 50 : 130;
  const posicoes = new Float32Array(totalPoeira * 3);
  for (let i = 0; i < totalPoeira; i += 1) {
    posicoes[i * 3] = (Math.random() - 0.5) * 8;
    posicoes[i * 3 + 1] = Math.random() * 3.6 - 0.3;
    posicoes[i * 3 + 2] = (Math.random() - 0.5) * 5 - 0.5;
  }
  const geoPoeira = new BufferGeometry();
  geoPoeira.setAttribute("position", new BufferAttribute(posicoes, 3));
  const poeira = new Points(geoPoeira, new PointsMaterial({
    color: 0x9ff0d2, size: 0.02, transparent: true, opacity: 0.5, depthWrite: false, blending: AdditiveBlending,
  }));
  cena.add(poeira);

  cena.add(new HemisphereLight(0xf3efe6, 0x0c241c, 0.5));
  cena.add(new AmbientLight(0xf6f3ec, 0.22));
  const chave = new DirectionalLight(0xffd9b0, 3.2);
  chave.position.set(-4.2, 6.2, 3.2);
  const frio = new DirectionalLight(0x9ddec0, 1.4);
  frio.position.set(3.4, 2.2, -2.6);
  const ponto = new PointLight(0x55dfb0, 7, 7, 2);
  ponto.position.set(0.2, 1.2, 1.4);
  cena.add(chave, frio, ponto);

  // Enquadramento: o conjunto sempre cabe no palco, seja ele largo (computador) ou quase quadrado (celular).
  const quadro = { dist: 6, centroY: 0.8, desvioX: 0, giro: 0.4 };
  let alvoX = 0;
  let alvoY = 0;
  let atualX = 0;
  let atualY = 0;
  let arrasto = 0;
  let ativo = true;
  let agendado = false;
  let quadroId = 0;
  let faseAtual = -1;
  let piscaAtual = -1;
  const t0 = performance.now();

  function enquadrar() {
    const caixa = palco.getBoundingClientRect();
    const largura = Math.max(1, caixa.width);
    const altura = Math.max(1, caixa.height);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(largura, altura, false);
    camera.aspect = largura / altura;
    const estreito = camera.aspect < 1.3;
    const meiaLargura = estreito ? 1.5 : 2.05;       // no celular chega mais perto: a tela do terminal manda
    const meiaAltura = estreito ? 1.2 : 1.3;
    const tangente = Math.tan((camera.fov * Math.PI) / 360);
    quadro.dist = Math.max(meiaAltura / tangente, meiaLargura / (tangente * camera.aspect));
    quadro.centroY = estreito ? 0.78 : 0.7;
    quadro.desvioX = estreito ? 0.12 : 0.1;
    quadro.giro = estreito ? 0.3 : 0.42;
    camera.updateProjectionMatrix();
  }

  function progresso() {
    const r = palco.getBoundingClientRect();
    const janela = window.innerHeight || 1;
    return Math.max(0, Math.min(1, (janela - r.top) / (janela + r.height)));
  }

  function desenhar(agora) {
    const t = reduzido ? 0 : (agora - t0) * 0.001;
    atualX += (alvoX + arrasto - atualX) * 0.08;
    atualY += (alvoY - atualY) * 0.08;
    if (!reduzido) arrasto *= 0.985;
    const p = progresso();

    camera.position.set(quadro.desvioX + atualX * 0.5, quadro.centroY + quadro.dist * 0.13 - atualY * 0.35, quadro.dist);
    camera.lookAt(quadro.desvioX, quadro.centroY, 0);
    mundo.rotation.y = quadro.giro + Math.sin(t * 0.45) * 0.22 + atualX * 0.5 + (p - 0.5) * 0.3;
    visor.position.y = 1.07 + Math.sin(t * 1.2) * 0.012;
    anel.rotation.z = t * 0.6;
    anel.material.opacity = 0.55 + Math.sin(t * 1.6) * 0.3;

    // A venda em laço: um item a cada 1,1 s, fecha, o cupom sai, e recomeça.
    const ciclo = (t / 1.1) % (telaInfo.passos + 2.6);   // 4 itens, fecha, cupom parado um tempo, recomeça
    const fase = reduzido ? ITENS.length + 1 : Math.min(Math.floor(ciclo) + 1, ITENS.length + 1);
    const pisca = Math.floor(t / 0.7) % 2;
    if (fase !== faseAtual || pisca !== piscaAtual) {
      faseAtual = fase;
      piscaAtual = pisca;
      telaInfo.pintar(pisca === 0, fase);
    }
    // O cupom sobe quando a venda fecha, some no fim do laço (foi destacado) e volta para dentro já invisível.
    const duracao = telaInfo.passos + 2.6;
    const saindo = reduzido ? 1 : Math.max(0, Math.min(1, (ciclo - ITENS.length) / 1.6));
    const alvoPapel = -ALTURA_PAPEL * (1 - saindo * 0.92);
    if (reduzido || ciclo < ITENS.length) papel.position.y = alvoPapel;
    else papel.position.y += (alvoPapel - papel.position.y) * 0.12;
    papel.material.opacity = reduzido ? 1 : 1 - Math.max(0, Math.min(1, (ciclo - (duracao - 0.8)) / 0.6));
    saida.rotation.x = -0.2 - saindo * 0.16 + Math.sin(t * 2.1) * 0.01;

    if (!reduzido) {
      const pos = geoPoeira.attributes.position;
      for (let i = 0; i < totalPoeira; i += 1) {
        const y = pos.getY(i) + 0.0014 + (i % 5) * 0.0004;
        pos.setY(i, y > 3.3 ? -0.3 : y);
      }
      pos.needsUpdate = true;
    }
    renderer.render(cena, camera);
  }

  function pedir() {
    if (!ativo || reduzido || agendado) return;
    agendado = true;
    quadroId = window.requestAnimationFrame((agora) => {
      agendado = false;
      if (!ativo) return;
      desenhar(agora);
      pedir();
    });
  }

  function redesenhar() {
    faseAtual = -1;                                // força a tela a repintar (fonte nova, tamanho novo)
    if (reduzido) desenhar(performance.now());
  }

  // Mouse: a cena acompanha de leve. Dedo: arrastar de lado gira o terminal (rolar a página continua livre).
  let toque = null;
  function noPonteiro(ev) {
    if (ev.pointerType === "touch") {
      if (toque === null) return;
      arrasto += ((ev.clientX - toque) / Math.max(1, palco.clientWidth)) * 2.4;
      arrasto = Math.max(-1.6, Math.min(1.6, arrasto));
      toque = ev.clientX;
      if (reduzido) desenhar(performance.now());
      return;
    }
    const r = palco.getBoundingClientRect();
    alvoX = Math.max(-1, Math.min(1, ((ev.clientX - r.left) / r.width - 0.5) * 2));
    alvoY = Math.max(-1, Math.min(1, ((ev.clientY - r.top) / r.height - 0.5) * 2));
    if (reduzido) desenhar(performance.now());
  }
  function noToque(ev) {
    toque = ev.pointerType === "touch" ? ev.clientX : null;
  }
  function soltarToque() {
    toque = null;
  }

  const observado = new IntersectionObserver((entradas) => {
    const visivel = entradas.some((e) => e.isIntersecting);
    ativo = visivel && !document.hidden;
    if (ativo) pedir();
  }, { rootMargin: "120px" });

  function aoRedimensionar() {
    enquadrar();
    redesenhar();
  }

  function soltar() {
    ativo = false;
    window.cancelAnimationFrame(quadroId);
    observado.disconnect();
    palco.removeEventListener("pointermove", noPonteiro);
    palco.removeEventListener("pointerdown", noToque);
    window.removeEventListener("pointerup", soltarToque);
    window.removeEventListener("pointercancel", soltarToque);
    window.removeEventListener("resize", aoRedimensionar);
    renderer.dispose();
  }

  canvas.addEventListener("webglcontextlost", (ev) => {
    ev.preventDefault();
    palco.classList.remove("cena-pronta");
    palco.classList.add("sem-cena");
    soltar();
  }, { once: true });

  palco.addEventListener("pointermove", noPonteiro);
  palco.addEventListener("pointerdown", noToque);
  window.addEventListener("pointerup", soltarToque);
  window.addEventListener("pointercancel", soltarToque);
  window.addEventListener("resize", aoRedimensionar);
  window.addEventListener("pagehide", soltar, { once: true });
  document.addEventListener("visibilitychange", () => {
    ativo = !document.hidden;
    if (ativo) pedir();
  });

  // A tela usa a letra do site: quando ela termina de carregar, repinta (antes disso sai na letra do sistema).
  if (document.fonts && document.fonts.load) {
    Promise.all([document.fonts.load("600 30px " + LETRA), document.fonts.load("700 96px " + LETRA)])
      .then(redesenhar)
      .catch(() => {});
  }

  enquadrar();
  desenhar(performance.now());
  palco.classList.add("cena-pronta");
  observado.observe(palco);
  pedir();
}
