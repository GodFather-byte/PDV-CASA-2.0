// Cena do hero (Three.js r170). O arquivo servido é cena-webgl.js, gerado assim
// (com three@0.170.0 instalado e node_modules ao lado deste fonte):
//   esbuild cena.mjs --bundle --format=esm --minify --outfile=../cena-webgl.js
import {
  ACESFilmicToneMapping,
  AmbientLight,
  BoxGeometry,
  BufferGeometry,
  CanvasTexture,
  DirectionalLight,
  Float32BufferAttribute,
  Group,
  HemisphereLight,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  PerspectiveCamera,
  PlaneGeometry,
  Points,
  PointsMaterial,
  Scene,
  SRGBColorSpace,
  WebGLRenderer,
} from "three";

function texturaTela() {
  const tela = document.createElement("canvas");
  tela.width = 1024;
  tela.height = 640;
  const ctx = tela.getContext("2d");
  const textura = new CanvasTexture(tela);
  textura.colorSpace = SRGBColorSpace;

  function pintar() {
    const g = ctx.createLinearGradient(0, 0, 0, 640);
    g.addColorStop(0, "#163028");
    g.addColorStop(1, "#0c1b16");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, 1024, 640);

    ctx.fillStyle = "#d7f5c8";
    ctx.font = "400 54px 'Instrument Serif', Georgia, serif";
    ctx.fillText("WillPDV", 56, 92);

    ctx.fillStyle = "#9aab9f";
    ctx.font = "500 22px 'Instrument Sans', sans-serif";
    const estado = "sem rede";
    const largura = ctx.measureText(estado).width;
    ctx.beginPath();
    ctx.fillStyle = "#d7f5c8";
    ctx.arc(900 - largura, 84, 6, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#c5d5ce";
    ctx.fillText(estado, 918 - largura, 92);

    ctx.strokeStyle = "rgba(243,239,230,0.16)";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(56, 128);
    ctx.lineTo(968, 128);
    ctx.stroke();

    const itens = [
      ["Long neck", "2", "24,00"],
      ["Água com gás", "1", "6,00"],
      ["Amendoim", "1", "8,00"],
    ];
    itens.forEach((item, i) => {
      const y = 200 + i * 72;
      ctx.fillStyle = "#f3efe6";
      ctx.font = "500 32px 'Instrument Sans', sans-serif";
      ctx.fillText(item[0], 56, y);
      ctx.fillStyle = "#b7c2ba";
      ctx.font = "500 28px 'Instrument Sans', sans-serif";
      ctx.textAlign = "right";
      ctx.fillText(item[1], 760, y);
      ctx.fillStyle = "#f3efe6";
      ctx.fillText(item[2], 968, y);
      ctx.textAlign = "left";
    });

    ctx.strokeStyle = "rgba(243,239,230,0.16)";
    ctx.beginPath();
    ctx.moveTo(56, 430);
    ctx.lineTo(968, 430);
    ctx.stroke();

    ctx.fillStyle = "#9aab9f";
    ctx.font = "500 22px 'Instrument Sans', sans-serif";
    ctx.fillText("Total", 56, 500);
    ctx.fillStyle = "#f6f3ec";
    ctx.font = "400 72px 'Instrument Serif', Georgia, serif";
    ctx.textAlign = "right";
    ctx.fillText("R$ 38,00", 968, 512);
    ctx.textAlign = "left";

    ctx.fillStyle = "#d7f5c8";
    ctx.font = "500 24px 'Instrument Sans', sans-serif";
    ctx.fillText("Pix  ·  turno aberto", 56, 580);
    textura.needsUpdate = true;
  }

  pintar();
  if (document.fonts && document.fonts.load) {
    Promise.all([
      document.fonts.load("400 54px 'Instrument Serif'"),
      document.fonts.load("500 32px 'Instrument Sans'"),
    ]).then(pintar).catch(() => {});
  }
  return textura;
}

function texturaSombra() {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 256;
  const ctx = c.getContext("2d");
  const g = ctx.createRadialGradient(128, 128, 12, 128, 128, 122);
  g.addColorStop(0, "rgba(0,0,0,0.55)");
  g.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 256, 256);
  const textura = new CanvasTexture(c);
  textura.colorSpace = SRGBColorSpace;
  return textura;
}

function materialCorpo() {
  return new MeshStandardMaterial({
    color: 0x1a211e,
    metalness: 0.62,
    roughness: 0.32,
  });
}

export function iniciar(canvas, palco) {
  let renderer;
  try {
    renderer = new WebGLRenderer({
      canvas,
      alpha: true,
      antialias: window.devicePixelRatio < 2,
      powerPreference: "high-performance",
    });
  } catch (erro) {
    palco.classList.add("sem-cena");
    return;
  }
  renderer.setClearColor(0x000000, 0);
  renderer.outputColorSpace = SRGBColorSpace;
  renderer.toneMapping = ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.08;

  const cena = new Scene();
  const camera = new PerspectiveCamera(30, 1, 0.1, 50);

  const corpo = materialCorpo();
  const madeira = new MeshStandardMaterial({ color: 0x4a301f, roughness: 0.62, metalness: 0.08 });
  const azulejo = new MeshStandardMaterial({ color: 0x1a4a3a, roughness: 0.4, metalness: 0.12 });

  const mundo = new Group();
  cena.add(mundo);

  const tampo = new Mesh(new BoxGeometry(5.6, 0.14, 2.35), madeira);
  tampo.position.y = -0.07;
  const frente = new Mesh(new BoxGeometry(5.6, 0.92, 0.14), azulejo);
  frente.position.set(0, -0.58, 1.12);
  const filete = new Mesh(
    new BoxGeometry(5.6, 0.025, 0.16),
    new MeshStandardMaterial({ color: 0xc4a574, roughness: 0.35, metalness: 0.2 }),
  );
  filete.position.set(0, -0.11, 1.12);
  mundo.add(tampo, frente, filete);

  const sombra = new Mesh(
    new PlaneGeometry(2.3, 1.15),
    new MeshBasicMaterial({ map: texturaSombra(), transparent: true, depthWrite: false }),
  );
  sombra.rotation.x = -Math.PI / 2;
  sombra.position.set(0, 0.005, 0.05);
  mundo.add(sombra);

  const terminal = new Group();
  const mapaTela = texturaTela();
  mapaTela.anisotropy = Math.min(8, renderer.capabilities.getMaxAnisotropy());
  const base = new Mesh(new BoxGeometry(1.42, 0.07, 0.86), corpo);
  base.position.y = 0.035;
  const rasgo = new Mesh(
    new BoxGeometry(0.46, 0.012, 0.01),
    new MeshStandardMaterial({ color: 0x070908, roughness: 0.9, metalness: 0 }),
  );
  rasgo.position.set(0.22, 0.055, 0.43);
  const haste = new Mesh(new BoxGeometry(0.46, 0.16, 0.32), corpo);
  haste.position.y = 0.14;

  const visor = new Group();
  const moldura = new Mesh(new BoxGeometry(1.82, 1.16, 0.05), corpo);
  const tela = new Mesh(
    new PlaneGeometry(1.7, 1.04),
    new MeshBasicMaterial({ map: mapaTela, toneMapped: false }),
  );
  tela.position.z = 0.028;
  visor.add(moldura, tela);
  visor.position.y = 0.78;
  visor.rotation.x = -0.2;
  terminal.add(base, rasgo, haste, visor);
  mundo.add(terminal);

  const poeiraGeo = new BufferGeometry();
  const n = 70;
  const pos = new Float32Array(n * 3);
  for (let i = 0; i < n; i += 1) {
    pos[i * 3] = (Math.random() - 0.5) * 4.6;
    pos[i * 3 + 1] = Math.random() * 2.2 + 0.15;
    pos[i * 3 + 2] = (Math.random() - 0.5) * 2.2;
  }
  poeiraGeo.setAttribute("position", new Float32BufferAttribute(pos, 3));
  const poeira = new Points(
    poeiraGeo,
    new PointsMaterial({ color: 0xf3efe6, size: 0.018, transparent: true, opacity: 0.45, depthWrite: false }),
  );
  mundo.add(poeira);

  cena.add(new HemisphereLight(0xf0e2c4, 0x0c241c, 0.55));
  cena.add(new AmbientLight(0xf6f3ec, 0.18));
  const chave = new DirectionalLight(0xffd7a1, 3.1);
  chave.position.set(-3.4, 4.6, 2.4);
  const frio = new DirectionalLight(0x8fd0b0, 0.7);
  frio.position.set(2.6, 1.4, -2.2);
  cena.add(chave, frio);

  function enquadrar() {
    const caixa = palco.getBoundingClientRect();
    const largura = Math.max(1, caixa.width);
    const altura = Math.max(1, caixa.height);
    const movel = largura < 700;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, movel ? 1.25 : 1.6));
    renderer.setSize(largura, altura, false);
    camera.aspect = largura / altura;
    const z = camera.aspect < 0.85 ? 4.15 : camera.aspect < 1.2 ? 3.55 : 3.15;
    camera.position.set(z * 0.2, z * 0.22, z);
    camera.lookAt(0, 0.46, 0.08);
    camera.updateProjectionMatrix();
  }

  let alvoX = 0;
  let alvoY = 0;
  let atualX = 0;
  let atualY = 0;
  let ativo = true;
  let rodando = false;
  let quadro = 0;
  const fino = window.matchMedia("(pointer: fine)").matches;

  function noPonteiro(ev) {
    if (!fino || ev.pointerType === "touch") return;
    const r = palco.getBoundingClientRect();
    alvoX = ((ev.clientX - r.left) / r.width - 0.5) * 2;
    alvoY = ((ev.clientY - r.top) / r.height - 0.5) * 2;
  }

  function progressoScroll() {
    const r = palco.getBoundingClientRect();
    const meio = (r.top + r.height * 0.5) / Math.max(1, window.innerHeight);
    return Math.max(-1, Math.min(1, (0.45 - meio) * 1.4));
  }

  function desenhar() {
    const t = performance.now() * 0.001;
    atualX += (alvoX - atualX) * 0.06;
    atualY += (alvoY - atualY) * 0.06;
    const scroll = progressoScroll();
    terminal.rotation.y = atualX * 0.28 + Math.sin(t * 0.35) * 0.08;
    terminal.rotation.x = -atualY * 0.05 + scroll * 0.08;
    terminal.position.y = Math.sin(t * 0.8) * 0.018 - scroll * 0.12;
    poeira.rotation.y = t * 0.03;
    renderer.render(cena, camera);
  }

  function pedir() {
    if (rodando || !ativo) return;
    rodando = true;
    quadro = window.requestAnimationFrame(() => {
      rodando = false;
      if (!ativo) return;
      desenhar();
      pedir();
    });
  }

  const observado = new IntersectionObserver((entradas) => {
    const visivel = entradas.some((e) => e.isIntersecting);
    if (visivel && !document.hidden) {
      ativo = true;
      pedir();
    } else {
      ativo = false;
    }
  }, { rootMargin: "80px" });

  function soltar() {
    ativo = false;
    window.cancelAnimationFrame(quadro);
    observado.disconnect();
    palco.removeEventListener("pointermove", noPonteiro);
    window.removeEventListener("resize", enquadrar);
    renderer.dispose();
  }

  canvas.addEventListener("webglcontextlost", (ev) => {
    ev.preventDefault();
    palco.classList.remove("cena-pronta");
    palco.classList.add("sem-cena");
    soltar();
  }, { once: true });

  palco.addEventListener("pointermove", noPonteiro);
  window.addEventListener("resize", enquadrar);
  window.addEventListener("pagehide", soltar, { once: true });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) ativo = false;
    else {
      ativo = true;
      pedir();
    }
  });

  enquadrar();
  desenhar();
  palco.classList.add("cena-pronta");
  const foto = palco.querySelector(".foto-balcao");
  if (foto) foto.setAttribute("aria-hidden", "true");
  observado.observe(palco);
  pedir();
}
