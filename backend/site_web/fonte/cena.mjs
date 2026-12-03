// Cena do hero (Three.js r170). O arquivo servido é cena-webgl.js.
// Reempacotar, com three@0.170.0 instalado ao lado deste fonte:
//   esbuild cena.mjs --bundle --format=esm --minify --outfile=../cena-webgl.js
import {
  ACESFilmicToneMapping,
  AdditiveBlending,
  AmbientLight,
  BufferAttribute,
  BufferGeometry,
  CanvasTexture,
  CircleGeometry,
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

function texturaTela() {
  const tela = document.createElement("canvas");
  tela.width = 1024;
  tela.height = 640;
  const ctx = tela.getContext("2d");
  const textura = new CanvasTexture(tela);
  textura.colorSpace = SRGBColorSpace;

  const itens = [
    ["Long neck", "2", "24,00", 2400],
    ["Água com gás", "1", "6,00", 600],
    ["Amendoim", "1", "8,00", 800],
    ["Sorvete 0,434 kg", "", "17,36", 1736],
  ];

  function reais(cent) {
    return "R$ " + (cent / 100).toFixed(2).replace(".", ",");
  }

  // `fase`: quantos itens já entraram (0 a 4) e, depois, 5 = venda fechada. `aceso` pisca o aviso de "sem rede".
  function pintar(aceso, fase) {
    const mostrados = Math.max(0, Math.min(itens.length, fase === undefined ? 3 : fase));
    const fechada = fase !== undefined && fase > itens.length;
    const g = ctx.createLinearGradient(0, 0, 1024, 640);
    g.addColorStop(0, fechada ? "#1f4a37" : "#1a3a2e");
    g.addColorStop(1, "#0b1914");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, 1024, 640);
    ctx.textAlign = "left";
    ctx.fillStyle = "#d7f5c8";
    ctx.font = "400 58px Georgia, serif";
    ctx.fillText("WillPDV", 56, 96);
    ctx.beginPath();
    ctx.fillStyle = aceso ? "#d7f5c8" : "#3d5c4e";
    ctx.arc(780, 84, 8, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#c5d5ce";
    ctx.font = "600 24px sans-serif";
    ctx.fillText("sem rede", 800, 92);
    ctx.strokeStyle = "rgba(243,239,230,0.2)";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(56, 132);
    ctx.lineTo(968, 132);
    ctx.stroke();
    let total = 0;
    itens.slice(0, mostrados).forEach((item, i) => {
      const y = 196 + i * 64;
      const novo = !fechada && i === mostrados - 1;
      if (novo) {
        ctx.fillStyle = "rgba(215,245,200,0.12)";
        ctx.fillRect(40, y - 42, 944, 58);
      }
      ctx.fillStyle = "#f6f3ec";
      ctx.font = "600 32px sans-serif";
      ctx.textAlign = "left";
      ctx.fillText(item[0], 56, y);
      ctx.fillStyle = "#b7c2ba";
      ctx.textAlign = "right";
      ctx.fillText(item[1], 760, y);
      ctx.fillStyle = "#f6f3ec";
      ctx.fillText(item[2], 968, y);
      total += item[3];
    });
    ctx.strokeStyle = "rgba(243,239,230,0.2)";
    ctx.beginPath();
    ctx.moveTo(56, 462);
    ctx.lineTo(968, 462);
    ctx.stroke();
    ctx.fillStyle = "#9aab9f";
    ctx.font = "600 22px sans-serif";
    ctx.textAlign = "left";
    ctx.fillText(fechada ? "Pago" : "Total", 56, 528);
    ctx.fillStyle = fechada ? "#d7f5c8" : "#f6f3ec";
    ctx.font = "400 78px Georgia, serif";
    ctx.textAlign = "right";
    ctx.fillText(reais(total), 968, 540);
    ctx.textAlign = "left";
    ctx.fillStyle = "#d7f5c8";
    ctx.font = "600 26px sans-serif";
    ctx.fillText(fechada ? "✓ Venda fechada no Pix   ·   cupom impresso" : "Pix   ·   turno aberto", 56, 598);
    textura.needsUpdate = true;
  }

  pintar(true);
  return { textura, pintar, passos: itens.length + 2 };
}

function etiqueta(titulo, cor) {
  const c = document.createElement("canvas");
  c.width = 512;
  c.height = 288;
  const ctx = c.getContext("2d");
  ctx.fillStyle = "#10211a";
  ctx.fillRect(0, 0, 512, 288);
  ctx.strokeStyle = cor;
  ctx.lineWidth = 10;
  ctx.strokeRect(12, 12, 488, 264);
  ctx.fillStyle = cor;
  ctx.font = "700 54px sans-serif";
  ctx.fillText(titulo, 40, 130);
  ctx.fillStyle = "#f4f1ea";
  ctx.font = "500 28px sans-serif";
  ctx.fillText("plano WillPDV", 40, 190);
  const textura = new CanvasTexture(c);
  textura.colorSpace = SRGBColorSpace;
  return textura;
}

function brilho() {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 256;
  const ctx = c.getContext("2d");
  const g = ctx.createRadialGradient(128, 128, 10, 128, 128, 120);
  g.addColorStop(0, "rgba(215,245,200,0.9)");
  g.addColorStop(1, "rgba(215,245,200,0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 256, 256);
  const textura = new CanvasTexture(c);
  textura.colorSpace = SRGBColorSpace;
  return textura;
}

function texturaCupom() {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 704;
  const ctx = c.getContext("2d");
  ctx.fillStyle = "#f6f3ec";
  ctx.fillRect(0, 0, 256, 704);
  ctx.fillStyle = "#10211a";
  ctx.textAlign = "center";
  ctx.font = "700 26px sans-serif";
  ctx.fillText("WillPDV", 128, 660);
  ctx.font = "500 15px sans-serif";
  ctx.fillText("obrigado e volte sempre", 128, 632);
  ctx.textAlign = "left";
  const linhas = ["Long neck  2     24,00", "Agua c/ gas 1     6,00", "Amendoim   1      8,00", "Sorvete kg       17,36"];
  ctx.font = "500 16px monospace";
  linhas.forEach((linha, i) => ctx.fillText(linha, 18, 580 - i * 34));
  ctx.fillRect(18, 440, 220, 2);
  ctx.font = "700 24px sans-serif";
  ctx.fillText("TOTAL  R$ 55,36", 18, 410);
  ctx.font = "500 15px sans-serif";
  ctx.fillText("Pix", 18, 380);
  for (let i = 0; i < 26; i += 1) ctx.fillRect(22 + i * 8, 250, i % 3 === 0 ? 5 : 3, 90);
  const textura = new CanvasTexture(c);
  textura.colorSpace = SRGBColorSpace;
  textura.flipY = false;                          // desenhado de baixo para cima: a ponta que sai primeiro é o rodapé
  return textura;
}

function borrao() {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 256;
  const ctx = c.getContext("2d");
  const g = ctx.createRadialGradient(128, 128, 20, 128, 128, 126);
  g.addColorStop(0, "rgba(0,0,0,0.62)");
  g.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 256, 256);
  return new CanvasTexture(c);
}

export function iniciar(canvas, palco, opcoes) {
  const reduzido = !!(opcoes && opcoes.reduzido);
  const movel = Math.min(window.innerWidth, window.innerHeight) < 760;
  let renderer;
  try {
    renderer = new WebGLRenderer({
      canvas,
      alpha: false,
      antialias: !movel,
      powerPreference: "high-performance",
    });
  } catch (erro) {
    palco.classList.add("sem-cena");
    return;
  }
  renderer.setClearColor(new Color("#07110e"), 1);
  renderer.outputColorSpace = SRGBColorSpace;
  renderer.toneMapping = ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.15;

  const pmrem = new PMREMGenerator(renderer);
  const ambiente = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
  pmrem.dispose();

  const cena = new Scene();
  cena.environment = ambiente;
  const camera = new PerspectiveCamera(30, 1, 0.1, 40);

  const metal = new MeshPhysicalMaterial({
    color: 0x232c28,
    metalness: 0.88,
    roughness: 0.18,
    clearcoat: 0.55,
    clearcoatRoughness: 0.25,
    envMapIntensity: 1.15,
  });
  const madeira = new MeshPhysicalMaterial({
    color: 0x6b4328,
    metalness: 0.08,
    roughness: 0.48,
    clearcoat: 0.2,
  });
  const azulejo = new MeshPhysicalMaterial({
    color: 0x1c5a46,
    metalness: 0.22,
    roughness: 0.22,
    clearcoat: 0.7,
    clearcoatRoughness: 0.18,
  });

  const mundo = new Group();
  mundo.rotation.y = 0.62;
  cena.add(mundo);

  const chao = new Mesh(
    new CircleGeometry(7.5, 72),
    new MeshPhysicalMaterial({
      color: 0x0c1914,
      metalness: 0.72,
      roughness: 0.3,
      envMapIntensity: 0.55,
      clearcoat: 1,
      clearcoatRoughness: 0.08,
    }),
  );
  chao.rotation.x = -Math.PI / 2;
  cena.add(chao);

  const balcao = new Group();
  const tampo = new Mesh(new RoundedBoxGeometry(2.6, 0.14, 1.45, 3, 0.04), madeira);
  tampo.position.y = 0.1;
  const frente = new Mesh(new RoundedBoxGeometry(2.6, 0.42, 0.1, 2, 0.03), azulejo);
  frente.position.set(0, -0.14, 0.68);
  balcao.add(tampo, frente);
  mundo.add(balcao);

  const terminal = new Group();
  const base = new Mesh(new RoundedBoxGeometry(1.42, 0.1, 0.82, 3, 0.04), metal);
  base.position.y = 0.22;
  const haste = new Mesh(new RoundedBoxGeometry(0.42, 0.2, 0.32, 3, 0.04), metal);
  haste.position.y = 0.36;
  const visor = new Group();
  const moldura = new Mesh(new RoundedBoxGeometry(1.92, 1.22, 0.1, 4, 0.07), metal);
  const telaInfo = texturaTela();
  telaInfo.textura.anisotropy = Math.min(8, renderer.capabilities.getMaxAnisotropy());
  const tela = new Mesh(
    new PlaneGeometry(1.72, 1.04),
    new MeshBasicMaterial({ map: telaInfo.textura, toneMapped: false }),
  );
  tela.position.z = 0.056;
  const aura = new Mesh(
    new PlaneGeometry(2.5, 1.7),
    new MeshBasicMaterial({
      map: brilho(),
      transparent: true,
      blending: AdditiveBlending,
      depthWrite: false,
      toneMapped: false,
    }),
  );
  aura.position.z = -0.02;
  visor.add(moldura, tela, aura);
  visor.position.y = 1.05;
  visor.rotation.x = -0.22;
  terminal.add(base, haste, visor);
  mundo.add(terminal);

  // Impressora térmica ao lado do terminal: o cupom sai quando a venda fecha.
  const impressora = new Group();
  const corpo = new Mesh(new RoundedBoxGeometry(0.52, 0.34, 0.6, 3, 0.05), metal);
  corpo.position.y = 0.34;
  const fenda = new Mesh(new RoundedBoxGeometry(0.4, 0.02, 0.05, 1, 0.008), new MeshBasicMaterial({ color: 0x050908 }));
  fenda.position.set(0, 0.515, 0.12);
  const papel = new Mesh(
    new PlaneGeometry(0.36, 1),
    new MeshBasicMaterial({ map: texturaCupom(), side: DoubleSide, toneMapped: false }),
  );
  papel.geometry.translate(0, 0.5, 0);           // cresce para cima a partir da fenda
  papel.position.set(0, 0.52, 0.12);
  papel.rotation.x = -0.16;
  papel.scale.y = 0.02;
  impressora.add(corpo, fenda, papel);
  impressora.position.set(0.98, 0, 0.34);
  impressora.rotation.y = -0.35;
  mundo.add(impressora);

  // Sombra de contato: um borrão escuro sob o conjunto, muito mais barato que sombra de verdade.
  const sombra = new Mesh(
    new PlaneGeometry(4.6, 3.2),
    new MeshBasicMaterial({ map: borrao(), transparent: true, depthWrite: false, toneMapped: false }),
  );
  sombra.rotation.x = -Math.PI / 2;
  sombra.position.y = 0.012;
  mundo.add(sombra);

  // Poeira de luz: pontos que sobem devagar, para o ar da cena não ficar parado.
  const totalPoeira = movel ? 60 : 160;
  const posicoes = new Float32Array(totalPoeira * 3);
  for (let i = 0; i < totalPoeira; i += 1) {
    posicoes[i * 3] = (Math.random() - 0.5) * 7;
    posicoes[i * 3 + 1] = Math.random() * 3.4;
    posicoes[i * 3 + 2] = (Math.random() - 0.5) * 5;
  }
  const geoPoeira = new BufferGeometry();
  geoPoeira.setAttribute("position", new BufferAttribute(posicoes, 3));
  const poeira = new Points(geoPoeira, new PointsMaterial({
    color: 0xd7f5c8, size: 0.022, transparent: true, opacity: 0.55, depthWrite: false, blending: AdditiveBlending,
  }));
  cena.add(poeira);

  const anel = new Mesh(
    new TorusGeometry(1.15, 0.012, 12, 80),
    new MeshBasicMaterial({ color: 0xd7f5c8, toneMapped: false }),
  );
  anel.position.y = 0.19;
  anel.rotation.x = Math.PI / 2;
  mundo.add(anel);

  const nomes = [
    ["Adega", "#f0b7c6"],
    ["Restaurante", "#f0b089"],
    ["Hotel", "#e2c09a"],
    ["Boate", "#9eb6e8"],
    ["Variedades", "#9ad9c4"],
    ["Caixa", "#d7f5c8"],
  ];
  const quantidade = movel ? 3 : nomes.length;
  const orbitas = [];
  const geoCartao = new PlaneGeometry(0.56, 0.315);
  for (let i = 0; i < quantidade; i += 1) {
    const [nome, cor] = nomes[i];
    const cartao = new Mesh(
      geoCartao,
      new MeshBasicMaterial({ map: etiqueta(nome, cor), side: DoubleSide, toneMapped: false }),
    );
    cartao.userData.angulo = (i / quantidade) * Math.PI * 2;
    mundo.add(cartao);
    orbitas.push(cartao);
  }

  cena.add(new HemisphereLight(0xf3efe6, 0x0c241c, 0.45));
  cena.add(new AmbientLight(0xf6f3ec, 0.2));
  const chave = new DirectionalLight(0xffd2a1, 3.4);
  chave.position.set(-4.2, 6.2, 3.2);
  const frio = new DirectionalLight(0x9ddec0, 1.35);
  frio.position.set(3.4, 2.2, -2.6);
  const ponto = new PointLight(0xd7f5c8, 8, 7, 2);
  ponto.position.set(0.2, 1.2, 1.4);
  cena.add(chave, frio, ponto);

  const hero = palco.closest(".hero") || palco;
  let alvoX = 0;
  let alvoY = 0;
  let atualX = 0;
  let atualY = 0;
  let ativo = true;
  let agendado = false;
  let quadroId = 0;
  const t0 = performance.now();
  let faseAtual = -1;
  let piscaAtual = -1;

  function enquadrar() {
    const caixa = palco.getBoundingClientRect();
    const largura = Math.max(1, caixa.width);
    const altura = Math.max(1, caixa.height);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, largura < 760 ? 1.35 : 1.7));
    renderer.setSize(largura, altura, false);
    camera.aspect = largura / altura;
    if (camera.aspect < 0.9) {
      // Celular: a cena inteira cabe na largura e fica na parte de cima, onde o texto não cobre.
      mundo.scale.setScalar(1);
      frente.visible = false;
      const meiaAltura = 1.95 / camera.aspect;
      const distancia = meiaAltura / Math.tan((camera.fov * Math.PI) / 360);
      const centro = 2.02 - meiaAltura;
      camera.position.set(0, centro + 0.9, distancia);
      camera.lookAt(0, centro, 0);
    } else {
      frente.visible = true;
      mundo.scale.setScalar(0.9);
      camera.position.set(-0.35, 1.12, 5.25);
      camera.lookAt(-1.15, 0.55, 0);
    }
    camera.updateProjectionMatrix();
  }

  function progresso() {
    const r = hero.getBoundingClientRect();
    return Math.max(0, Math.min(1, -r.top / Math.max(1, r.height)));
  }

  function desenhar(agora) {
    const t = reduzido ? 0 : (agora - t0) * 0.001;
    atualX += (alvoX - atualX) * 0.08;
    atualY += (alvoY - atualY) * 0.08;
    const p = progresso();
    mundo.rotation.y = 0.62 + Math.sin(t * 0.55) * 0.48 + atualX * 0.42;
    mundo.rotation.x = atualY * 0.12;
    visor.position.y = 1.05 + p * 0.42 + Math.sin(t * 1.3) * 0.025;
    visor.rotation.x = -0.22 - p * 0.2;
    visor.rotation.z = p * 0.18;
    base.position.y = 0.22 - p * 0.08;
    // A venda em laço: um item a cada 1,1 s, fecha, o cupom sai, e recomeça.
    const ciclo = (t / 1.1) % (telaInfo.passos + 2.4);
    const fase = Math.floor(ciclo);
    if (fase !== faseAtual || Math.floor(t / 0.7) % 2 !== piscaAtual) {
      faseAtual = fase;
      piscaAtual = Math.floor(t / 0.7) % 2;
      telaInfo.pintar(piscaAtual === 0, reduzido ? 3 : Math.min(fase + 1, telaInfo.passos - 1));
    }
    const saindo = Math.max(0, Math.min(1, (ciclo - (telaInfo.passos - 1)) / 1.5));
    const alvoPapel = reduzido ? 0.62 : 0.02 + saindo * 0.6;
    papel.scale.y += (alvoPapel - papel.scale.y) * 0.14;
    papel.rotation.x = -0.16 - papel.scale.y * 0.28 + Math.sin(t * 2.2) * 0.012;
    const pos = geoPoeira.attributes.position;
    for (let i = 0; i < totalPoeira; i += 1) {
      const y = pos.getY(i) + 0.0016 + (i % 5) * 0.0004;
      pos.setY(i, y > 3.4 ? 0 : y);
    }
    pos.needsUpdate = !reduzido;
    anel.rotation.z = t * 0.8;
    anel.position.y = 0.19 + Math.sin(t * 1.4) * 0.02;
    orbitas.forEach((cartao) => {
      const a = cartao.userData.angulo + t * 0.34;
      cartao.position.set(
        Math.cos(a) * 1.18,
        0.3 + Math.sin(a * 2 + t) * 0.05 + p * 0.2,
        Math.sin(a) * 1.18,
      );
      cartao.lookAt(camera.position);
    });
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

  function noPonteiro(ev) {
    if (ev.pointerType === "touch") return;
    const r = hero.getBoundingClientRect();
    alvoX = ((ev.clientX - r.left) / r.width - 0.5) * 2;
    alvoY = ((ev.clientY - r.top) / r.height - 0.5) * 2;
    if (reduzido) desenhar(performance.now());
  }

  const observado = new IntersectionObserver((entradas) => {
    const visivel = entradas.some((e) => e.isIntersecting);
    ativo = visivel && !document.hidden;
    if (ativo) pedir();
  }, { rootMargin: "120px" });

  function soltar() {
    ativo = false;
    window.cancelAnimationFrame(quadroId);
    observado.disconnect();
    hero.removeEventListener("pointermove", noPonteiro);
    window.removeEventListener("resize", enquadrar);
    renderer.dispose();
  }

  canvas.addEventListener("webglcontextlost", (ev) => {
    ev.preventDefault();
    palco.classList.remove("cena-pronta");
    palco.classList.add("sem-cena");
    soltar();
  }, { once: true });

  hero.addEventListener("pointermove", noPonteiro);
  window.addEventListener("resize", enquadrar);
  window.addEventListener("pagehide", soltar, { once: true });
  document.addEventListener("visibilitychange", () => {
    ativo = !document.hidden;
    if (ativo) pedir();
  });

  enquadrar();
  desenhar(performance.now());
  palco.classList.add("cena-pronta");
  const foto = palco.querySelector(".foto-balcao");
  if (foto) foto.setAttribute("aria-hidden", "true");
  observado.observe(palco);
  pedir();
}
