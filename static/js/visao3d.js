// ============================================================
// Printer Monitor — Visão 3D das impressoras
// Sala 3D com todas as impressoras, agrupadas em ilhas por setor.
// Piso azul-marinho com a marca do painel, etiqueta com o
// nome de cada setor, alerta crítico com feixe de luz e Modo TV que visita
// as impressoras em alerta.
// Modelos montados em código (sem arquivos 3D externos): bordas
// arredondadas, plástico com reflexo do ambiente, telinha com o toner
// escrito e folhas saindo quando a impressora imprime (o contador é lido
// por SNMP a cada minuto). Arrastar gira, rolar dá zoom, clique abre os
// detalhes: a porta abre e mostra o cartucho com o nível de toner.
// ============================================================

import * as THREE from "three";
import { OrbitControls } from "three/addons/OrbitControls.js";
import { CSS2DRenderer, CSS2DObject } from "three/addons/CSS2DRenderer.js";
import { RoundedBoxGeometry } from "three/addons/RoundedBoxGeometry.js";
import { RoomEnvironment } from "three/addons/RoomEnvironment.js";
import { mergeGeometries } from "three/addons/BufferGeometryUtils.js";

const palco = document.getElementById("palco");
const painel = document.getElementById("painel");
const carregando = document.getElementById("carregando");
const btnGirar = document.getElementById("btnGirar");
const btnGeral = document.getElementById("btnGeral");
const btnTV = document.getElementById("btnTV");
const tvInfo = document.getElementById("tvInfo");
const wrap = document.querySelector(".v3d-wrap");

const COR = {
    ok: "#2ecc71",
    atencao: "#f1c40f",
    baixo: "#e67e22",
    critico: "#e74c3c",
    neutro: "#7f8c8d",
};

const INTERVALO_DADOS = 30000;      // a cada 30s busca dados novos
const PASSO = 2.9;                  // distância entre impressoras na ilha
const POR_FILEIRA = 3;              // impressoras por fileira na ilha
const ALTURA_ILHA = 0.1;
const TV_PAUSA = 30000;             // modo TV: mexeu no mouse, espera isso pra voltar

let limites = { baixo: 20, critico: 10, atencao: 30 };
let dados = [];

// ------------------------------------------------------------
// utilidades
// ------------------------------------------------------------

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));

const fmt = (n) => (n ?? 0).toLocaleString("pt-BR");

const temaEscuro = () => document.documentElement.getAttribute("data-theme") === "dark";

// "Recepcao" e "RECEPÇÃO" caem na mesma ilha
const chaveSetor = (s) => (s || "Sem setor").normalize("NFD")
    .replace(/[̀-ͯ]/g, "").toUpperCase().trim();

function corToner(d) {
    if (d.status !== "Online" || d.toner == null) return COR.neutro;
    return corPct(d.toner);
}

function corPct(p) {
    if (p == null) return COR.neutro;
    if (p <= limites.critico) return COR.critico;
    if (p <= limites.baixo) return COR.baixo;
    if (p <= limites.atencao) return COR.atencao;
    return COR.ok;
}

// sem papel, atolada, porta aberta... (só conta com a impressora online)
const corAviso = (d) => d.gravidade_aviso === "critico" ? COR.critico : COR.baixo;
const temAviso = (d) => d.status === "Online" && (d.avisos || []).length > 0;
// erro crítico no visor (papel preso, sem toner...) ou toner no
// nível crítico -> feixe de luz vermelho e corpo piscando; o Modo TV vai até ela.
const alertaCritico = (d) => d.status === "Online"
    && ((temAviso(d) && d.gravidade_aviso === "critico") || d.nivel === "critico");

// degradê do feixe: forte embaixo, some em cima
const texFeixe = (() => {
    const c = document.createElement("canvas");
    c.width = 4; c.height = 256;
    const ctx = c.getContext("2d");
    const grad = ctx.createLinearGradient(0, 0, 0, 256);
    grad.addColorStop(0, "rgba(255,255,255,0)");
    grad.addColorStop(0.7, "rgba(255,255,255,.55)");
    grad.addColorStop(1, "rgba(255,255,255,1)");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, 4, 256);
    return new THREE.CanvasTexture(c);
})();

function textoPct(d) {
    if (d.toner == null) return "—";
    return (d.toner_estimado ? "~" : "") + d.toner + "%";
}

function fmtData(v) {
    if (!v) return "—";
    const [data, hora] = v.split(" ");
    const [, m, dia] = data.split("-");
    return `${dia}/${m} ${(hora || "").slice(0, 5)}`;
}

const suavizar = (t) => t * t * (3 - 2 * t);
const suavizarSaida = (t) => 1 - Math.pow(1 - t, 3);

// ------------------------------------------------------------
// renderização, câmera, luz
// ------------------------------------------------------------

const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5));
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.0;
palco.appendChild(renderer.domElement);

const rotulos = new CSS2DRenderer();
Object.assign(rotulos.domElement.style, {
    position: "absolute", top: "0", left: "0", pointerEvents: "none",
});
palco.appendChild(rotulos.domElement);

const cena = new THREE.Scene();

// ambiente de estúdio: dá os reflexos suaves no plástico
const pmrem = new THREE.PMREMGenerator(renderer);
cena.environment = pmrem.fromScene(new RoomEnvironment(renderer), 0.04).texture;

const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 400);

const controles = new OrbitControls(camera, renderer.domElement);
controles.enableDamping = true;
controles.dampingFactor = 0.08;
controles.maxPolarAngle = Math.PI * 0.47;
controles.minDistance = 2.5;
controles.maxDistance = 90;
controles.zoomSpeed = 0.6;          // cada dente da roda ~3% (o padrão era rápido demais)
controles.autoRotateSpeed = 0.7;

cena.add(new THREE.HemisphereLight(0xffffff, 0x3a4a58, 0.35));

const sol = new THREE.DirectionalLight(0xffffff, 1.5);
sol.position.set(12, 22, 10);
sol.castShadow = true;
sol.shadow.mapSize.set(2048, 2048);
sol.shadow.bias = -0.0004;
sol.shadow.normalBias = 0.02;
cena.add(sol);
cena.add(sol.target);

const contraLuz = new THREE.DirectionalLight(0x9ec5ff, 0.35);
contraLuz.position.set(-12, 8, -12);
cena.add(contraLuz);

const matPiso = new THREE.MeshStandardMaterial({ roughness: 0.92, metalness: 0 });
const piso = new THREE.Mesh(new THREE.CircleGeometry(1, 128), matPiso);
piso.rotation.x = -Math.PI / 2;
piso.receiveShadow = true;
cena.add(piso);

const matIlha = new THREE.MeshStandardMaterial({ roughness: 0.6 });
let grade = null;
const rotulosSetor = [];            // canvases dos nomes no chão (redesenha no tema)

function aplicarTema() {
    const escuro = temaEscuro();
    // azul-marinho no escuro, cinza-claro no tema claro
    matPiso.color.set(escuro ? "#0b1235" : "#e4e9ed");
    matIlha.color.set(escuro ? "#18225a" : "#d3dce3");
    if (grade) grade.material.color.set(escuro ? "#1f2c70" : "#c9d3db");
    rotulosSetor.forEach((r) => r.desenhar());
}

// ------------------------------------------------------------
// Marca do painel no chão, na frente da sala, e um anel de
// luz na borda do piso
// ------------------------------------------------------------

const grupoMarca = new THREE.Group();
cena.add(grupoMarca);

function montarMarca(raioPiso) {
    grupoMarca.clear();

    const c = document.createElement("canvas");
    c.width = 1600;
    c.height = 420;
    const ctx = c.getContext("2d");
    const tex = new THREE.CanvasTexture(c);
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.anisotropy = 8;
    const desenhar = () => {
        ctx.clearRect(0, 0, c.width, c.height);
        // brilho atrás do ícone
        const halo = ctx.createRadialGradient(190, 210, 20, 190, 210, 230);
        halo.addColorStop(0, "rgba(255,255,255,.18)");
        halo.addColorStop(0.55, "rgba(125,143,255,.12)");
        halo.addColorStop(1, "rgba(125,143,255,0)");
        ctx.fillStyle = halo;
        ctx.fillRect(0, 0, 420, 420);
        // ícone de impressora desenhado em vetor (sem imagem externa)
        const arred = (x, y, w, h, r) => { ctx.beginPath(); ctx.roundRect(x, y, w, h, r); };
        ctx.fillStyle = "rgba(240,244,255,.92)";
        arred(130, 70, 120, 90, 10); ctx.fill();                    // folha de cima
        ctx.fillStyle = "#7d8fff";
        arred(70, 150, 240, 140, 26); ctx.fill();                   // corpo
        ctx.fillStyle = "rgba(240,244,255,.92)";
        arred(120, 250, 140, 110, 10); ctx.fill();                  // folha saindo
        ctx.fillStyle = "#2ecc71";
        ctx.beginPath(); ctx.arc(270, 190, 12, 0, Math.PI * 2); ctx.fill();   // led
        ctx.fillStyle = "rgba(125,143,255,.55)";
        [280, 305, 330].forEach((y) => ctx.fillRect(140, y, 100, 8));        // linhas da folha
        ctx.textBaseline = "alphabetic";
        ctx.font = "800 150px Segoe UI, Arial, sans-serif";
        ctx.fillStyle = "rgba(240,244,255,.92)";
        ctx.fillText("Printer", 400, 230);
        const largPrinter = ctx.measureText("Printer ").width;
        ctx.fillStyle = "#7d8fff";
        ctx.fillText("Monitor", 400 + largPrinter, 230);
        ctx.font = "600 62px Segoe UI, Arial, sans-serif";
        ctx.fillStyle = "rgba(160,175,230,.85)";
        ctx.fillText("Impressoras · Visão 3D", 406, 320);
        tex.needsUpdate = true;
    };
    desenhar();

    const largura = 7.6, altura = largura * c.height / c.width;
    const marca = new THREE.Mesh(
        new THREE.PlaneGeometry(largura, altura),
        new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false, toneMapped: false }),
    );
    marca.rotation.x = -Math.PI / 2;
    marca.position.set(0, 0.006, meiaProfundidade + 0.9 + altura / 2);
    grupoMarca.add(marca);

    // anel de luz na borda do piso, azul da marca
    const anelPiso = new THREE.Mesh(
        new THREE.RingGeometry(raioPiso * 0.985, raioPiso, 160),
        new THREE.MeshBasicMaterial({ color: "#7d8fff", transparent: true, opacity: 0.55, toneMapped: false, depthWrite: false }),
    );
    anelPiso.rotation.x = -Math.PI / 2;
    anelPiso.position.y = 0.004;
    grupoMarca.add(anelPiso);
}

new MutationObserver(aplicarTema).observe(document.documentElement, {
    attributes: true, attributeFilter: ["data-theme"],
});

// ------------------------------------------------------------
// peças
// ------------------------------------------------------------

const geoCaixa = new THREE.BoxGeometry(1, 1, 1);
const cacheArred = new Map();

// caixa simples (detalhes finos)
function caixa(w, h, d, mat, x = 0, y = 0, z = 0) {
    const m = new THREE.Mesh(geoCaixa, mat);
    m.scale.set(w, h, d);
    m.position.set(x, y, z);
    // detalhes finos não projetam sombra (economiza bastante GPU)
    m.castShadow = Math.min(w, h, d) > 0.05 && Math.max(w, h, d) > 0.4;
    m.userData.sombra = m.castShadow;
    m.receiveShadow = true;
    return m;
}

// caixa de cantos arredondados (peças principais)
function bloco(w, h, d, mat, x = 0, y = 0, z = 0, raio = 0.045) {
    const r = Math.min(raio, Math.min(w, h, d) / 2 - 0.002);
    const chave = [w, h, d, r].map((v) => v.toFixed(3)).join("|");
    if (!cacheArred.has(chave)) cacheArred.set(chave, new RoundedBoxGeometry(w, h, d, 3, r));
    const m = new THREE.Mesh(cacheArred.get(chave), mat);
    m.position.set(x, y, z);
    m.castShadow = Math.max(w, h, d) > 0.4;
    m.userData.sombra = m.castShadow;
    m.receiveShadow = true;
    return m;
}

// plástico: material padrão + reflexo do ambiente de estúdio (leve pra GPU)
const plastico = (cor, extra = {}) => new THREE.MeshStandardMaterial({
    color: cor, roughness: 0.38, metalness: 0, envMapIntensity: 1.1, ...extra,
});

const fosco = (cor, extra = {}) => new THREE.MeshStandardMaterial({
    color: cor, roughness: 0.7, metalness: 0.05, ...extra,
});

// sombra de contato: mancha suave embaixo de cada impressora
const texSombra = (() => {
    const c = document.createElement("canvas");
    c.width = c.height = 128;
    const ctx = c.getContext("2d");
    const g = ctx.createRadialGradient(64, 64, 8, 64, 64, 64);
    g.addColorStop(0, "rgba(0,0,0,0.55)");
    g.addColorStop(0.55, "rgba(0,0,0,0.22)");
    g.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, 128, 128);
    return new THREE.CanvasTexture(c);
})();

// telinha do painel com nome e toner escritos
function desenharTela(ctx, d) {
    const W = 512, H = 256;
    const online = d.status === "Online";
    const cor = corToner(d);
    const g = ctx.createLinearGradient(0, 0, 0, H);
    g.addColorStop(0, "#0f1b24");
    g.addColorStop(1, "#071017");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, W, H);

    ctx.fillStyle = "rgba(255,255,255,.55)";
    ctx.font = "600 34px Segoe UI, Arial, sans-serif";
    ctx.textBaseline = "top";
    ctx.fillText(d.nome.slice(0, 20), 26, 20);

    if (!online) {
        ctx.fillStyle = "#8a97a6";
        ctx.font = "800 64px Segoe UI, Arial, sans-serif";
        ctx.fillText("OFFLINE", 26, 96);
        return;
    }

    if (temAviso(d)) {
        ctx.fillStyle = corAviso(d);
        ctx.font = "800 30px Segoe UI, Arial, sans-serif";
        ctx.fillText("⚠ ATENÇÃO", 26, 78);
        ctx.fillStyle = "#ffffff";
        ctx.font = "700 44px Segoe UI, Arial, sans-serif";
        d.avisos.slice(0, 2).forEach((a, i) => ctx.fillText(a.texto.slice(0, 21), 26, 122 + i * 56));
        return;
    }

    ctx.fillStyle = "rgba(255,255,255,.6)";
    ctx.font = "600 30px Segoe UI, Arial, sans-serif";
    ctx.fillText("TONER", 26, 82);
    ctx.fillStyle = cor;
    ctx.font = "800 92px Segoe UI, Arial, sans-serif";
    ctx.fillText(textoPct(d), 24, 112);

    // barra
    const p = Math.max(0, Math.min(100, d.toner ?? 0)) / 100;
    ctx.fillStyle = "rgba(255,255,255,.12)";
    ctx.fillRect(26, 218, W - 52, 14);
    ctx.fillStyle = cor;
    ctx.fillRect(26, 218, (W - 52) * p, 14);

    if (d.imprimindo) {
        ctx.fillStyle = "#4fd1ff";
        ctx.font = "700 30px Segoe UI, Arial, sans-serif";
        ctx.textAlign = "right";
        ctx.fillText("● IMPRIMINDO", W - 26, 24);
        ctx.textAlign = "left";
    }
}

// nome do setor escrito no chão da ilha
function rotuloSetor(nome, qtd, largura) {
    const c = document.createElement("canvas");
    c.width = 1024;
    c.height = 190;
    const ctx = c.getContext("2d");
    const tex = new THREE.CanvasTexture(c);
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.anisotropy = 4;
    const desenhar = () => {
        const escuro = temaEscuro();
        ctx.clearRect(0, 0, c.width, c.height);
        ctx.fillStyle = escuro ? "rgba(230,237,242,.9)" : "rgba(28,43,51,.85)";
        let tamanho = 112;
        ctx.font = `800 ${tamanho}px Segoe UI, Arial, sans-serif`;
        const largTexto = ctx.measureText(nome).width;
        if (largTexto > c.width - 40) {
            tamanho = Math.floor(tamanho * (c.width - 40) / largTexto);
            ctx.font = `800 ${tamanho}px Segoe UI, Arial, sans-serif`;
        }
        ctx.textBaseline = "middle";
        ctx.fillText(nome, 20, 70);
        ctx.fillStyle = escuro ? "rgba(143,162,173,.95)" : "rgba(107,124,133,.95)";
        ctx.font = "600 46px Segoe UI, Arial, sans-serif";
        ctx.fillText(`${qtd} impressora${qtd > 1 ? "s" : ""}`, 22, 150);
        tex.needsUpdate = true;
    };
    desenhar();
    rotulosSetor.push({ desenhar });
    const altura = largura * (c.height / c.width);
    const m = new THREE.Mesh(
        new THREE.PlaneGeometry(largura, altura),
        new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false }),
    );
    m.rotation.x = -Math.PI / 2;
    return m;
}

// ------------------------------------------------------------
// uma impressora
// ------------------------------------------------------------

function montarImpressora(d) {

    const g = new THREE.Group();
    const modelo = (d.modelo || "").toUpperCase().replace("LEXMARK", "").trim();
    const multifuncional = /^(X|MX)\d/.test(modelo);
    const compacta = /^E\d/.test(modelo);
    const s = compacta ? 0.82 : 1;

    const W = 1.5 * s, D = 1.35 * s, H = 0.95 * s, gaveta = 0.26 * s;

    const matCorpo = plastico("#eceef1");
    const matCorpo2 = plastico("#dde2e7");
    const matEscuro = fosco("#2d333a");
    const matPreto = fosco("#15191d", { roughness: 0.5 });
    const matBorracha = fosco("#20252b", { roughness: 0.9 });

    // pezinhos
    [[-1, -1], [1, -1], [-1, 1], [1, 1]].forEach(([sx, sz]) => {
        g.add(bloco(0.12, 0.04, 0.12, matBorracha, sx * (W / 2 - 0.12), 0.02, sz * (D / 2 - 0.12), 0.015));
    });

    // gavetas de papel (as maiores têm duas)
    const nGavetas = compacta ? 1 : 2;
    let y0 = 0.04;
    const matIndicador = fosco("#7d8a96");
    for (let i = 0; i < nGavetas; i++) {
        const y = y0 + gaveta / 2 + i * (gaveta + 0.012);
        g.add(bloco(W * 0.98, gaveta, D * 0.98, matCorpo2, 0, y, 0, 0.035));
        g.add(bloco(W * 0.34, 0.045, 0.04, matEscuro, 0, y + 0.02, D * 0.49 + 0.01, 0.015));
        // indicador de papel
        g.add(caixa(0.06, 0.03, 0.01, matIndicador, W * 0.38, y, D * 0.49 + 0.006));
    }
    const baseCorpo = y0 + nGavetas * (gaveta + 0.012);

    // corpo: parte de trás sólida + moldura na frente, com o vão do cartucho
    const P = 0.24 * s;
    const yCentro = baseCorpo + H / 2;
    g.add(bloco(W, H, D - P, matCorpo, 0, yCentro, -P / 2, 0.06));
    const zMoldura = D / 2 - P / 2;
    const larguraLado = 0.07 * s;
    const alturaPorta = H * 0.8;
    const yPorta0 = baseCorpo + 0.05;
    const hTopoMoldura = H - alturaPorta - 0.05;
    g.add(bloco(larguraLado, H, P, matCorpo, -W / 2 + larguraLado / 2, yCentro, zMoldura, 0.03));
    g.add(bloco(larguraLado, H, P, matCorpo, W / 2 - larguraLado / 2, yCentro, zMoldura, 0.03));
    g.add(bloco(W, hTopoMoldura, P, matCorpo, 0, baseCorpo + H - hTopoMoldura / 2, zMoldura, 0.03));
    g.add(caixa(W - 0.02, 0.05, P, matCorpo, 0, baseCorpo + 0.025, zMoldura));
    g.add(caixa(W - 2 * larguraLado, alturaPorta, 0.01, matPreto, 0, yPorta0 + alturaPorta / 2, D / 2 - P + 0.006));
    const topoCorpo = baseCorpo + H;

    // ventilação na lateral
    for (let i = 0; i < 6; i++) {
        g.add(caixa(0.012, 0.022, D * 0.32, matEscuro, -W / 2 - 0.003, baseCorpo + H * 0.35 + i * 0.05, -D * 0.12));
    }

    // cartucho de toner dentro do vão, com o nível preenchido
    const compCartucho = (W - 2 * larguraLado) * 0.82;
    const alturaCartucho = 0.2 * s;
    const yCartucho = yPorta0 + alturaPorta * 0.55;
    const zCartucho = D / 2 - P / 2 - 0.01;
    const casca = bloco(compCartucho, alturaCartucho, P * 0.6, new THREE.MeshStandardMaterial({
        color: "#c9d2da", transparent: true, opacity: 0.35, roughness: 0.15,
    }), 0, yCartucho, zCartucho, 0.03);
    casca.castShadow = false;
    casca.userData.sombra = false;
    casca.userData.dinamico = true;
    g.add(casca);
    const matNivel = plastico(corToner(d), { emissive: corToner(d), emissiveIntensity: 0.5 });
    const nivel = caixa(compCartucho * 0.96, alturaCartucho * 0.78, P * 0.5, matNivel, 0, yCartucho, zCartucho);
    nivel.castShadow = false;
    nivel.userData.sombra = false;
    nivel.userData.dinamico = true;
    g.add(nivel);
    g.add(bloco(compCartucho * 0.3, 0.05 * s, 0.035, matEscuro, 0, yCartucho + alturaCartucho * 0.62, zCartucho + P * 0.2, 0.015));
    const cilindro = new THREE.Mesh(
        new THREE.CylinderGeometry(0.05 * s, 0.05 * s, compCartucho * 0.9, 32),
        new THREE.MeshStandardMaterial({ color: "#2f8a55", roughness: 0.25, metalness: 0.3 }),
    );
    cilindro.rotation.z = Math.PI / 2;
    cilindro.position.set(0, yPorta0 + alturaPorta * 0.22, zCartucho);
    g.add(cilindro);

    // porta da frente (abre pra baixo)
    const pivoPorta = new THREE.Group();
    pivoPorta.position.set(0, yPorta0, D / 2 - 0.018);
    pivoPorta.add(bloco(W - 2 * larguraLado - 0.01, alturaPorta, 0.04, matCorpo2, 0, alturaPorta / 2, 0, 0.02));
    pivoPorta.add(bloco(W * 0.3, 0.035, 0.03, matEscuro, 0, alturaPorta * 0.88, 0.025, 0.012));
    // plaquinha com o "logo"
    pivoPorta.add(caixa(0.22 * s, 0.035, 0.005, fosco("#1f4e79"), -W * 0.28, alturaPorta * 0.2, 0.022));
    g.add(pivoPorta);

    // bandeja de saída no topo + pilha de folhas
    const xBandeja = -W * 0.08;
    g.add(bloco(W * 0.64, 0.03, D * 0.58, matEscuro, xBandeja, topoCorpo + 0.005, -D * 0.04, 0.012));
    const matFolha = new THREE.MeshStandardMaterial({ color: "#ffffff", roughness: 0.95 });
    const pilha = caixa(0.42 * s, 0.006, 0.58 * s, matFolha, xBandeja, topoCorpo + 0.025, -D * 0.02);
    pilha.userData.dinamico = true;
    g.add(pilha);

    let topo = topoCorpo;
    let alturaPainel = topoCorpo;

    if (multifuncional) {
        const vao = 0.24 * s;
        g.add(bloco(W, vao, D * 0.3, matCorpo2, 0, topoCorpo + vao / 2, -D * 0.35, 0.03));
        g.add(bloco(0.2 * s, vao, D, matCorpo2, W / 2 - 0.1 * s, topoCorpo + vao / 2, 0, 0.03));
        const hScanner = 0.24 * s;
        const yScanner = topoCorpo + vao + hScanner / 2;
        g.add(bloco(W * 1.02, hScanner, D * 1.02, matCorpo, 0, yScanner, 0, 0.05));
        g.add(bloco(W * 1.0, 0.045, D * 0.98, matEscuro, 0, yScanner + hScanner / 2 + 0.02, 0, 0.02));
        const yAdf = yScanner + hScanner / 2 + 0.045 + 0.09 * s;
        g.add(bloco(W * 0.75, 0.18 * s, D * 0.42, matCorpo2, -W * 0.08, yAdf, -D * 0.22, 0.04));
        const bandejaAdf = bloco(W * 0.5, 0.025, D * 0.45, matCorpo2, -W * 0.08, yAdf + 0.02, D * 0.12, 0.01);
        bandejaAdf.rotation.x = 0.18;
        g.add(bandejaAdf);
        topo = yAdf + 0.1 * s;
        alturaPainel = yScanner;
    }

    // painel de controle com telinha
    const pivoPainel = new THREE.Group();
    pivoPainel.position.set(multifuncional ? 0 : W * 0.22, alturaPainel + (multifuncional ? 0 : 0.02), D / 2 - 0.05);
    pivoPainel.rotation.x = -0.55;
    const largPainel = multifuncional ? W * 0.66 : W * 0.44;
    const profPainel = 0.3 * s;
    pivoPainel.add(bloco(largPainel, 0.06, profPainel, matEscuro, 0, 0.03, 0.1, 0.02));
    const canvasTela = document.createElement("canvas");
    canvasTela.width = 512;
    canvasTela.height = 256;
    const ctxTela = canvasTela.getContext("2d");
    const texTela = new THREE.CanvasTexture(canvasTela);
    texTela.colorSpace = THREE.SRGBColorSpace;
    texTela.anisotropy = 4;
    const largTela = largPainel * 0.62;
    const tela = new THREE.Mesh(
        new THREE.PlaneGeometry(largTela, largTela / 2),
        new THREE.MeshBasicMaterial({ map: texTela, toneMapped: false }),
    );
    tela.rotation.x = -Math.PI / 2;
    tela.position.set(-largPainel * 0.12, 0.0615, 0.1);
    tela.userData.sombra = false;
    tela.userData.dinamico = true;
    pivoPainel.add(tela);
    // botões ao lado da tela
    const matBotao = fosco("#5b6670");
    for (let i = 0; i < 3; i++) {
        const botao = new THREE.Mesh(new THREE.CylinderGeometry(0.018, 0.018, 0.012, 16), matBotao);
        botao.position.set(largPainel * 0.3, 0.066, 0.02 + i * 0.07);
        pivoPainel.add(botao);
    }
    g.add(pivoPainel);

    // LED de status
    const matLed = new THREE.MeshStandardMaterial({ toneMapped: false });
    const led = new THREE.Mesh(new THREE.SphereGeometry(0.028, 16, 16), matLed);
    led.position.set(W * 0.4, baseCorpo + H * 0.93, D / 2 + 0.005);
    led.userData.dinamico = true;
    g.add(led);

    // sombra de contato + anel com a cor do toner
    const sombra = new THREE.Mesh(
        new THREE.PlaneGeometry(W * 1.7, D * 1.7),
        new THREE.MeshBasicMaterial({ map: texSombra, transparent: true, depthWrite: false }),
    );
    sombra.rotation.x = -Math.PI / 2;
    sombra.position.y = 0.004;
    sombra.userData.sombra = false;
    sombra.userData.dinamico = true;
    g.add(sombra);

    const matAnel = new THREE.MeshBasicMaterial({
        color: corToner(d), transparent: true, opacity: 0.9, side: THREE.DoubleSide, toneMapped: false,
    });
    const anel = new THREE.Mesh(new THREE.RingGeometry(1.18, 1.3, 96), matAnel);
    anel.rotation.x = -Math.PI / 2;
    anel.position.y = 0.008;
    anel.userData.sombra = false;
    anel.userData.dinamico = true;
    g.add(anel);

    const matAviso = new THREE.MeshBasicMaterial({
        color: COR.critico, transparent: true, opacity: 0, side: THREE.DoubleSide,
        toneMapped: false, depthWrite: false,
    });
    const anelAviso = new THREE.Mesh(new THREE.RingGeometry(1.36, 1.52, 96), matAviso);
    anelAviso.rotation.x = -Math.PI / 2;
    anelAviso.position.y = 0.01;
    anelAviso.visible = false;
    anelAviso.userData.sombra = false;
    anelAviso.userData.dinamico = true;
    g.add(anelAviso);

    // feixe de luz do alerta crítico (aparece de longe)
    const matFeixe = new THREE.MeshBasicMaterial({
        color: COR.critico, map: texFeixe, transparent: true, opacity: 0, side: THREE.DoubleSide,
        blending: THREE.AdditiveBlending, depthWrite: false, toneMapped: false,
    });
    // começa no topo da impressora (de perto, por dentro dele ela ficava rosada)
    const feixe = new THREE.Mesh(new THREE.CylinderGeometry(0.35, 0.6, 7, 40, 1, true), matFeixe);
    feixe.position.y = topo + 3.5;
    feixe.visible = false;
    feixe.userData.sombra = false;
    feixe.userData.dinamico = true;
    g.add(feixe);

    // rótulo flutuante
    const div = document.createElement("div");
    div.className = "v3d-rotulo";
    const objRotulo = new CSS2DObject(div);
    objRotulo.position.set(0, topo + 0.42, 0);
    g.add(objRotulo);

    g.userData = {
        dados: d, pivoPorta, nivel, matNivel, compCartucho, matLed, matAnel, matAviso, anelAviso, feixe, matFeixe,
        div, matCorpo, matCorpo2, topo, ctxTela, texTela,
        topoBandeja: topoCorpo, xBandeja, D, s, pilha, matFolha,
        folhas: [], fila: 0, proxFolha: 0, imprimindoAte: 0,
        portaAlvo: 0, elevacao: 0,
    };

    juntarPecasFixas(g);
    juntarPecasFixas(pivoPorta);
    juntarPecasFixas(pivoPainel);
    atualizarImpressora(g, d, true);
    return g;
}

// Junta as peças fixas da impressora em um bloco por material: o visual é
// o mesmo, mas a placa de vídeo desenha ~10 objetos em vez de ~40.
function juntarPecasFixas(g) {
    const grupos = new Map();
    g.children.slice().forEach((m) => {
        if (!m.isMesh || m.userData.dinamico) return;
        const chave = m.material.uuid + (m.castShadow ? "|s" : "");
        if (!grupos.has(chave)) grupos.set(chave, { material: m.material, sombra: m.castShadow, geos: [] });
        m.updateMatrix();
        let geo = m.geometry.index ? m.geometry.toNonIndexed() : m.geometry.clone();
        geo.applyMatrix4(m.matrix);
        ["uv1", "uv2"].forEach((a) => geo.deleteAttribute(a));
        grupos.get(chave).geos.push(geo);
        g.remove(m);
    });
    grupos.forEach(({ material, sombra, geos }) => {
        const unida = new THREE.Mesh(mergeGeometries(geos), material);
        unida.castShadow = sombra;
        unida.userData.sombra = sombra;
        unida.receiveShadow = true;
        g.add(unida);
        geos.forEach((geo) => geo.dispose());
    });
}

function atualizarImpressora(g, d, primeira = false) {

    const u = g.userData;
    const anterior = u.dados;
    u.dados = d;
    const cor = corToner(d);
    const online = d.status === "Online";

    // páginas novas desde a última busca -> folhas saindo
    let novas = 0;
    if (primeira) novas = d.imprimindo || 0;
    else if (anterior && d.contador > anterior.contador) novas = d.contador - anterior.contador;
    if (novas > 0 && online) {
        u.fila = Math.min(u.fila + Math.min(novas, 6), 8);
        u.imprimindoAte = performance.now() + 75000;
    }

    u.matNivel.color.set(cor);
    u.matNivel.emissive.set(cor);
    const frac = Math.max(0.03, (d.toner ?? 0) / 100);
    u.nivel.scale.x = u.compCartucho * 0.96 * frac;
    u.nivel.position.x = -u.compCartucho * 0.48 + (u.compCartucho * 0.96 * frac) / 2;
    u.nivel.visible = d.toner != null;

    u.matLed.color.set(online ? "#33e07a" : "#4a5158");
    u.matAnel.color.set(cor);
    u.matCorpo.color.set(online ? "#eceef1" : "#a7aeb5");
    u.matCorpo2.color.set(online ? "#dde2e7" : "#99a1a9");

    const aviso = temAviso(d);
    u.anelAviso.visible = aviso;
    if (aviso) u.matAviso.color.set(corAviso(d));
    u.critico = alertaCritico(d);
    u.feixe.visible = u.critico;
    if (!u.critico) { u.matCorpo.emissive.set("#000000"); u.matCorpo.emissiveIntensity = 0; }

    desenharTela(u.ctxTela, { ...d, imprimindo: performance.now() < u.imprimindoAte });
    u.texTela.needsUpdate = true;

    const imprimindo = performance.now() < u.imprimindoAte;
    u.div.innerHTML =
        `<span class="nome">${esc(d.nome)}${online ? "" : " · offline"}</span>` +
        `<span class="pct" style="background:${cor}">${textoPct(d)}</span>` +
        (imprimindo ? `<span class="pct" style="background:#1fa3d6" title="imprimiu no último minuto">🖨</span>` : "") +
        (aviso ? `<div class="aviso" style="background:${corAviso(d)}">⚠ ${esc(d.avisos[0].texto)}${d.avisos.length > 1 ? ` +${d.avisos.length - 1}` : ""}</div>` : "");
}

// folha saindo da impressora (animada no laço principal)
function soltarFolha(g) {
    const u = g.userData;
    const folha = caixa(0.42 * u.s, 0.004, 0.58 * u.s, u.matFolha, u.xBandeja, u.topoBandeja + 0.05, -u.D * 0.36);
    folha.castShadow = false;
    folha.userData.t = 0;
    g.add(folha);
    u.folhas.push(folha);
}

function animarFolhas(g, dt, agora) {
    const u = g.userData;

    // enquanto estiver "imprimindo" (imprimiu no último minuto), segue
    // saindo uma folha de vez em quando
    if (u.fila === 0 && agora < u.imprimindoAte && agora >= u.proxFolha + 1800 && u.dados.status === "Online") {
        u.fila = 1;
    }

    if (u.fila > 0 && agora >= u.proxFolha) {
        soltarFolha(g);
        u.fila -= 1;
        u.proxFolha = agora + 900;
    }

    for (let i = u.folhas.length - 1; i >= 0; i--) {
        const f = u.folhas[i];
        f.userData.t += dt / 1.3;
        const t = Math.min(1, f.userData.t);
        // sai do fundo, desliza pra frente e assenta na pilha
        const k = suavizarSaida(Math.min(1, t / 0.75));
        f.position.z = THREE.MathUtils.lerp(-u.D * 0.36, -u.D * 0.02, k);
        f.scale.z = 0.58 * u.s * THREE.MathUtils.lerp(0.25, 1, k);
        f.position.y = u.topoBandeja + 0.05 - 0.02 * suavizar(Math.max(0, (t - 0.6) / 0.4));
        f.rotation.x = -0.12 * (1 - k);
        if (t >= 1) {
            g.remove(f);
            u.folhas.splice(i, 1);
            // a pilha cresce um pouquinho (até um limite)
            u.pilha.scale.y = Math.min(u.pilha.scale.y + 0.002, 0.03);
            u.pilha.position.y = u.topoBandeja + 0.022 + u.pilha.scale.y / 2;
        }
    }

    // LED pisca enquanto imprime
    const ativo = agora < u.imprimindoAte && u.dados.status === "Online";
    const online = u.dados.status === "Online";
    const aviso = temAviso(u.dados);
    u.matLed.color.set(!online ? "#4a5158" : aviso ? corAviso(u.dados) : "#33e07a");
    u.matLed.emissive.set(!online ? "#000000" : aviso ? corAviso(u.dados) : "#33e07a");
    u.matLed.emissiveIntensity = !online ? 0
        : aviso ? (Math.sin(agora / 250) > 0 ? 2.6 : 0.2)
        : ativo ? (Math.sin(agora / 160) > 0 ? 2.4 : 0.3) : 1.4;
    if (aviso && !(selecionada && g !== selecionada)) {
        u.matAviso.opacity = 0.35 + 0.55 * (0.5 + 0.5 * Math.sin(agora / 220));
    }

    // acabou o tempo de "imprimindo": tira o selo
    if (u.imprimindoMostrado && !ativo) atualizarImpressora(g, u.dados);
    u.imprimindoMostrado = ativo;
}

// ------------------------------------------------------------
// sala: ilhas por setor
// ------------------------------------------------------------

const grupoSala = new THREE.Group();
cena.add(grupoSala);
let impressoras3d = [];
let meiaLargura = 10, meiaProfundidade = 10;

function montarSala() {

    grupoSala.clear();
    impressoras3d = [];
    rotulosSetor.length = 0;

    // agrupa por setor (normalizado)
    const grupos = new Map();
    dados.forEach((d) => {
        const k = chaveSetor(d.setor);
        if (!grupos.has(k)) grupos.set(k, { nome: (d.setor || "Sem setor").toUpperCase(), lista: [] });
        grupos.get(k).lista.push(d);
    });
    const ilhas = [...grupos.values()]
        .sort((a, b) => b.lista.length - a.lista.length || a.nome.localeCompare(b.nome))
        .map((ilha) => {
            ilha.lista.sort((a, b) => a.nome.localeCompare(b.nome));
            const cols = Math.min(ilha.lista.length, POR_FILEIRA);
            const fileiras = Math.ceil(ilha.lista.length / POR_FILEIRA);
            ilha.w = cols * PASSO + 0.9;
            ilha.d = fileiras * 3.0 + 1.5;          // 1.5 = faixa da frente com o nome
            return ilha;
        });

    // empacota as ilhas em linhas
    const area = ilhas.reduce((t, i) => t + (i.w + 1.4) * (i.d + 1.4), 0);
    const larguraMax = Math.max(Math.max(...ilhas.map((i) => i.w)), Math.sqrt(area) * 1.35);
    const gap = 1.4;
    let x = 0, z = 0, alturaLinha = 0, larguraTotal = 0;
    ilhas.forEach((ilha) => {
        if (x > 0 && x + ilha.w > larguraMax) {
            z += alturaLinha + gap;
            x = 0;
            alturaLinha = 0;
        }
        ilha.x = x;
        ilha.z = z;
        x += ilha.w + gap;
        alturaLinha = Math.max(alturaLinha, ilha.d);
        larguraTotal = Math.max(larguraTotal, x - gap);
    });
    const profundidadeTotal = z + alturaLinha;
    const cx = larguraTotal / 2, cz = profundidadeTotal / 2;

    ilhas.forEach((ilha) => {
        const ox = ilha.x + ilha.w / 2 - cx;
        const oz = ilha.z + ilha.d / 2 - cz;

        const base = bloco(ilha.w, ALTURA_ILHA, ilha.d, matIlha, ox, ALTURA_ILHA / 2, oz, 0.08);
        base.castShadow = false;
        grupoSala.add(base);

        // nome do setor como etiqueta na frente da ilha (sempre por
        // cima e do mesmo tamanho na tela). Escrito no chão ficava pequeno e a
        // impressora da frente tapava ("COMI…").
        const etiqueta = document.createElement("div");
        etiqueta.className = "v3d-setor";
        etiqueta.innerHTML = `<b>${esc(ilha.nome)}</b><span>${ilha.lista.length}</span>`;
        const objEtiqueta = new CSS2DObject(etiqueta);
        objEtiqueta.position.set(ox, ALTURA_ILHA + 0.05, oz + ilha.d / 2 - 0.35);
        grupoSala.add(objEtiqueta);

        const cols = Math.min(ilha.lista.length, POR_FILEIRA);
        ilha.lista.forEach((d, i) => {
            const g = montarImpressora(d);
            const col = i % POR_FILEIRA, fil = Math.floor(i / POR_FILEIRA);
            const naFileira = Math.min(POR_FILEIRA, ilha.lista.length - fil * POR_FILEIRA);
            g.position.set(
                ox + (col - (naFileira - 1) / 2) * PASSO,
                ALTURA_ILHA,
                oz - ilha.d / 2 + 1.55 + fil * 3.0,
            );
            g.userData.base = g.position.clone();
            grupoSala.add(g);
            impressoras3d.push(g);
        });
    });

    meiaLargura = larguraTotal / 2;
    meiaProfundidade = profundidadeTotal / 2;
    const raio = Math.hypot(meiaLargura, meiaProfundidade) + 6;
    piso.scale.setScalar(raio);

    sol.shadow.camera.left = -raio;
    sol.shadow.camera.right = raio;
    sol.shadow.camera.top = raio;
    sol.shadow.camera.bottom = -raio;
    sol.shadow.camera.updateProjectionMatrix();

    if (grade) cena.remove(grade);
    grade = new THREE.GridHelper(raio * 2, Math.round(raio * 2 / 1.5));
    grade.position.y = 0.002;
    grade.material.transparent = true;
    grade.material.opacity = 0.3;
    cena.add(grade);
    montarMarca(raio);
    aplicarTema();
}

// ------------------------------------------------------------
// câmera
// ------------------------------------------------------------

let transicao = null;

function moverCamera(posicao, alvo, duracao = 1.1) {
    transicao = {
        inicio: performance.now(), duracao,
        dePos: camera.position.clone(), paraPos: posicao.clone(),
        deAlvo: controles.target.clone(), paraAlvo: alvo.clone(),
    };
}

// enquadra a sala inteira, seja qual for o tamanho da tela
function posicaoGeral() {
    const vfov = THREE.MathUtils.degToRad(camera.fov);
    const hfov = 2 * Math.atan(Math.tan(vfov / 2) * camera.aspect);
    const dist = Math.max(
        (meiaLargura + 1.2) / Math.tan(hfov / 2),
        (meiaProfundidade + 2.6) / Math.tan(vfov / 2) * 0.8,     // +marca no chão na frente
    ) * 1.12;
    const dir = new THREE.Vector3(0.16, 0.7, 0.8).normalize();
    const alvo = new THREE.Vector3(0, 0.4, 1.2);
    return { pos: dir.multiplyScalar(dist).add(alvo), alvo };
}

function visaoGeral(animar = true, duracao = 1.1) {
    const { pos, alvo } = posicaoGeral();
    if (animar) moverCamera(pos, alvo, duracao);
    else { camera.position.copy(pos); controles.target.copy(alvo); }
}

// ------------------------------------------------------------
// seleção e painel lateral
// ------------------------------------------------------------

let selecionada = null;
let girarSelecionada = true;
let destacada = null;

function selecionar(g) {

    if (selecionada && selecionada !== g) selecionada.userData.portaAlvo = 0;
    selecionada = g;

    impressoras3d.forEach((outra) => {
        const apagar = Boolean(g) && outra !== g;
        outra.userData.div.classList.toggle("apagado", apagar);
        esmaecer(outra, apagar);
    });

    if (!g) {
        controles.autoRotate = false;
        btnGirar.classList.remove("ativo");
        visaoGeral();
        painelGeral();
        return;
    }

    g.userData.portaAlvo = 1.15;
    const alvo = g.userData.base.clone().add(new THREE.Vector3(0, 1.15, 0));
    const pos = g.userData.base.clone().add(new THREE.Vector3(2.8, 2.5, 5.0));
    moverCamera(pos, alvo);
    painelDetalhe(g.userData.dados);
}

// deixa as outras impressoras quase transparentes pra não taparem a vista
function esmaecer(g, apagar) {
    g.traverse((obj) => {
        if (!obj.isMesh) return;
        const m = obj.material;
        if (m.userData.opacidade === undefined) {
            m.userData.opacidade = m.opacity;
            m.userData.transparente = m.transparent;
            m.userData.depth = m.depthWrite;
        }
        m.transparent = apagar ? true : m.userData.transparente;
        m.opacity = apagar ? m.userData.opacidade * 0.12 : m.userData.opacidade;
        m.depthWrite = apagar ? false : m.userData.depth;
        obj.castShadow = !apagar && obj.userData.sombra === true;
        m.needsUpdate = true;
    });
}

function anel(pct, cor) {
    const r = 48, c = 2 * Math.PI * r;
    const p = pct == null ? 0 : Math.max(0, Math.min(100, pct));
    return `
      <svg width="112" height="112" viewBox="0 0 112 112">
        <circle cx="56" cy="56" r="${r}" fill="none" stroke="var(--border)" stroke-width="10"/>
        <circle cx="56" cy="56" r="${r}" fill="none" stroke="${cor}" stroke-width="10"
                stroke-linecap="round" stroke-dasharray="${(c * p) / 100} ${c}"
                style="transition: stroke-dasharray .8s ease"/>
      </svg>`;
}

function chipStatus(d, imprimindo) {
    if (d.status !== "Online") {
        return `<span class="v3d-chip" style="background:rgba(127,140,141,.15);color:#7f8c8d;">● Offline</span>`;
    }
    const chips = [];
    if (temAviso(d)) {
        const c = corAviso(d);
        chips.push(`<span class="v3d-chip" style="background:${c}22;color:${c};">⚠ ${d.gravidade_aviso === "critico" ? "Parada / precisa de ação" : "Atenção"}</span>`);
    }
    if (imprimindo) chips.push(`<span class="v3d-chip" style="background:rgba(31,163,214,.15);color:#1fa3d6;">🖨 Imprimindo agora</span>`);
    if (d.nivel === "critico") chips.push(`<span class="v3d-chip" style="background:rgba(231,76,60,.15);color:#e74c3c;">● Toner crítico</span>`);
    else if (d.nivel === "baixo") chips.push(`<span class="v3d-chip" style="background:rgba(230,126,34,.15);color:#e67e22;">● Toner baixo</span>`);
    else if (!imprimindo) chips.push(`<span class="v3d-chip" style="background:rgba(46,204,113,.15);color:#27ae60;">● Online</span>`);
    return chips.join(" ");
}

function painelDetalhe(d) {

    const g = impressoras3d.find((x) => x.userData.dados.id === d.id);
    const imprimindo = g && performance.now() < g.userData.imprimindoAte;
    const cor = corToner(d);
    const outros = (d.outros || []).map((o) => `
        <div style="margin:10px 0;">
          <div style="display:flex;justify-content:space-between;font-size:.84rem;">
            <span>${esc(o.descricao || o.tipo)}</span><b>${o.pct == null ? "?" : o.pct + "%"}</b>
          </div>
          <div class="v3d-barra"><div style="width:${o.pct ?? 0}%;background:${corPct(o.pct)}"></div></div>
        </div>`).join("");

    const previsao = d.previsao_dias == null ? "—"
        : d.previsao_dias <= 0 ? "acabando" : `~${d.previsao_dias} dias`;

    painel.innerHTML = `
      <h3>${esc(d.nome)}</h3>
      <div class="v3d-sub">${esc(d.setor || "-")} · ${esc(d.modelo || "modelo desconhecido")}</div>
      ${chipStatus(d, imprimindo)}

      ${temAviso(d) ? `
      <div class="v3d-avisos" style="border-color:${corAviso(d)}">
        ${d.avisos.map((a) => `<div><span style="color:${a.gravidade === "critico" ? COR.critico : COR.baixo}">⚠</span> ${esc(a.texto)}</div>`).join("")}
        <small>no visor da impressora desde ${fmtData(d.aviso_desde)}</small>
      </div>` : ""}

      <div class="v3d-medidor">
        <div class="v3d-anel">
          ${anel(d.toner, cor)}
          <div class="valor"><b style="color:${cor}">${textoPct(d)}</b><span>toner</span></div>
        </div>
        <div style="font-size:.84rem;line-height:1.7;">
          <div><span style="color:var(--text-muted)">Acaba em</span> <b>${previsao}</b></div>
          <div><span style="color:var(--text-muted)">Última troca</span> <b>${fmtData(d.ultima_troca)}</b></div>
          ${d.toner_estimado ? `<div style="color:var(--text-muted);font-size:.75rem;">estimado · a impressora informa ${d.toner_sensor}%</div>` : ""}
        </div>
      </div>

      ${outros ? `<div class="v3d-secao">Outros consumíveis</div>${outros}` : ""}

      <div class="v3d-secao">Impressora</div>
      <div class="v3d-linha"><span>Páginas este mês</span><span>${fmt(d.paginas_mes)}</span></div>
      <div class="v3d-linha"><span>Contador total</span><span>${fmt(d.contador)}</span></div>
      <div class="v3d-linha"><span>IP</span><span>${esc(d.ip)}</span></div>
      <div class="v3d-linha"><span>Nº de série</span><span>${esc(d.serial || "—")}</span></div>
      <div class="v3d-linha" title="Contador de páginas e status: lido a cada 1 minuto"><span>Contador lido</span><span>${fmtData(d.ultima_leitura_contador)}${d.fonte_contador ? " · " + (d.fonte_contador === "snmp" ? "SNMP" : "web") : ""}</span></div>
      <div class="v3d-linha" title="Toner e outros consumíveis: lidos a cada 1 hora (impressora sem SNMP: pela página web)"><span>Toner lido</span><span>${fmtData(d.ultima_leitura)}${d.fonte ? " · " + (d.fonte === "snmp" ? "SNMP" : "web") : ""}</span></div>
      ${d.erro ? `<div class="v3d-linha"><span>Aviso</span><span style="color:#e67e22">${esc(d.erro)}</span></div>` : ""}

      <div class="v3d-acoes">
        <button class="btn-lex btn-primary-lex" id="btnAtualizar" title="Lê esta impressora agora (erros, contador e toner)"><i class="bi bi-arrow-clockwise"></i> Atualizar</button>
        <button class="btn-lex" id="btnGiro"><i class="bi bi-arrow-repeat"></i> ${girarSelecionada ? "Parar giro" : "Girar 360°"}</button>
        <a class="btn-lex" href="/historico/${d.id}"><i class="bi bi-clock-history"></i> Histórico</a>
        <button class="btn-lex" id="btnVoltar"><i class="bi bi-arrow-left"></i> Todas</button>
      </div>`;

    document.getElementById("btnGiro").onclick = () => {
        girarSelecionada = !girarSelecionada;
        painelDetalhe(d);
    };
    document.getElementById("btnVoltar").onclick = () => selecionar(null);
    document.getElementById("btnAtualizar").onclick = () => atualizarAgora(d.id);
}

function painelGeral() {

    const total = dados.length;
    const online = dados.filter((d) => d.status === "Online").length;
    const baixos = dados.filter((d) => d.nivel).length;
    const agora = performance.now();
    const imprimindo = impressoras3d.filter((g) => agora < g.userData.imprimindoAte).length;

    const comAviso = dados
        .filter(temAviso)
        .sort((a, b) => (b.gravidade_aviso === "critico") - (a.gravidade_aviso === "critico") || a.nome.localeCompare(b.nome));
    const listaAvisos = comAviso.map((d) => `
          <div class="v3d-item-lista v3d-item-aviso" data-id="${d.id}" style="border-left-color:${corAviso(d)}">
            <div style="grid-column: 1 / -1"><b style="text-align:left">${esc(d.nome)}</b>
              <small style="color:${corAviso(d)};font-weight:600;">⚠ ${d.avisos.map((a) => esc(a.texto)).join(" · ")}</small></div>
          </div>`).join("");

    const lista = [...dados]
        .sort((a, b) => (a.toner ?? 999) - (b.toner ?? 999))
        .map((d) => `
          <div class="v3d-item-lista" data-id="${d.id}">
            <div><b style="text-align:left">${esc(d.nome)}${temAviso(d) ? ` <span style="color:${corAviso(d)}" title="${esc(d.avisos.map((a) => a.texto).join(", "))}">⚠</span>` : ""}</b><small>${esc(d.setor || "-")}${d.status === "Online" ? "" : " · offline"}</small></div>
            <div class="v3d-barra" style="margin:0"><div style="width:${d.toner ?? 0}%;background:${corToner(d)}"></div></div>
            <b style="color:${corToner(d)}">${textoPct(d)}</b>
          </div>`).join("");

    painel.innerHTML = `
      <h3>Todas as impressoras</h3>
      <div class="v3d-sub">Clique numa impressora (aqui ou na sala) pra ver os detalhes.
        ${imprimindo ? `<br><span style="color:#1fa3d6;font-weight:600;">🖨 ${imprimindo} imprimindo agora</span>` : ""}</div>
      <div class="v3d-resumo">
        <div><b>${total}</b><span>impressoras</span></div>
        <div><b style="color:#2ecc71">${online}</b><span>online</span></div>
        <div><b style="color:${baixos ? "#e67e22" : "#2ecc71"}">${baixos}</b><span>toner baixo</span></div>
      </div>
      ${comAviso.length ? `<div class="v3d-secao">Precisam de atenção agora (${comAviso.length})</div>${listaAvisos}` : ""}
      <div class="v3d-secao">Toner (do mais vazio pro mais cheio)</div>
      ${lista}`;

    painel.querySelectorAll(".v3d-item-lista").forEach((el) => {
        el.onclick = () => {
            const g = impressoras3d.find((x) => x.userData.dados.id === Number(el.dataset.id));
            if (g) selecionar(g);
        };
    });
}

// ------------------------------------------------------------
// mouse
// ------------------------------------------------------------

const raio = new THREE.Raycaster();
const ponteiro = new THREE.Vector2();
let inicioClique = null;

function impressoraSob(evento) {
    const r = renderer.domElement.getBoundingClientRect();
    ponteiro.x = ((evento.clientX - r.left) / r.width) * 2 - 1;
    ponteiro.y = -((evento.clientY - r.top) / r.height) * 2 + 1;
    raio.setFromCamera(ponteiro, camera);
    const acerto = raio.intersectObjects(impressoras3d, true)[0];
    let obj = acerto?.object;
    while (obj && !obj.userData.dados) obj = obj.parent;
    return obj || null;
}

renderer.domElement.addEventListener("pointermove", (e) => {
    const g = impressoraSob(e);
    if (g !== destacada) {
        destacada = g;
        renderer.domElement.style.cursor = g ? "pointer" : "grab";
    }
});

renderer.domElement.addEventListener("pointerleave", () => { destacada = null; });

renderer.domElement.addEventListener("pointerdown", (e) => {
    inicioClique = { x: e.clientX, y: e.clientY };
});

// modo TV: qualquer clique (na sala ou no painel) pausa a visão geral
// por 30s, pra dar tempo de ver os detalhes
wrap.addEventListener("pointerdown", () => {
    if (tv) tv.pausaAte = performance.now() + TV_PAUSA;
}, true);

renderer.domElement.addEventListener("pointerup", (e) => {
    if (!inicioClique) return;
    const moveu = Math.hypot(e.clientX - inicioClique.x, e.clientY - inicioClique.y) > 5;
    inicioClique = null;
    if (moveu) return;
    const g = impressoraSob(e);
    if (g) selecionar(g === selecionada ? null : g);
    else if (selecionada) selecionar(null);
});

controles.addEventListener("start", () => { transicao = null; });

btnGeral.onclick = () => selecionar(null);
btnGirar.onclick = () => {
    controles.autoRotate = !controles.autoRotate;
    btnGirar.classList.toggle("ativo", controles.autoRotate);
};

// ------------------------------------------------------------
// modo TV: tela cheia com a visão geral de todas as impressoras girando
// devagar (não para em nenhuma). Se alguém clicar numa impressora, mostra
// os detalhes e volta sozinho pra visão geral depois de 30s parado.
// Dá pra abrir direto num monitor da sala com /visao-3d?tv=1
// ------------------------------------------------------------

let tv = null;

function ligarTV(telaCheia = true) {
    tv = { pausaAte: 0, info: 0, telaCheia: false, geral: false };
    wrap.classList.add("tv");
    btnTV.classList.add("ativo");
    btnTV.innerHTML = `<i class="bi bi-x-lg"></i> Sair da TV`;
    tvInfo.hidden = false;
    if (telaCheia) wrap.requestFullscreen?.().then(() => { if (tv) tv.telaCheia = true; }).catch(() => {});
    navigator.wakeLock?.request("screen").then((t) => { if (tv) tv.trava = t; }).catch(() => {});
}

function desligarTV() {
    if (!tv) return;
    tv.trava?.release().catch(() => {});
    tv = null;
    wrap.classList.remove("tv");
    btnTV.classList.remove("ativo");
    btnTV.innerHTML = `<i class="bi bi-tv"></i> Modo TV`;
    tvInfo.hidden = true;
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    controles.autoRotate = false;
    btnGirar.classList.remove("ativo");
}

function passoTV(agora) {
    if (!tv) return;

    // com alerta crítico, a câmera visita cada impressora em
    // alerta por 12s (uma de cada vez) e volta pra visão geral por 20s.
    const criticas = impressoras3d.filter((g) => g.userData.critico);
    if (agora >= tv.pausaAte && tv.visitaAte && agora < tv.visitaAte && selecionada?.userData.critico) {
        // continua mostrando a impressora em alerta
    } else if (agora >= tv.pausaAte && criticas.length && agora >= (tv.proxVisita || 0)) {
        const g = criticas[(tv.idxVisita = ((tv.idxVisita ?? -1) + 1)) % criticas.length];
        controles.autoRotate = false;
        btnGirar.classList.remove("ativo");
        selecionar(g);
        tv.visitaAte = agora + 12000;
        tv.proxVisita = agora + 12000 + 20000;
        tv.geral = false;
    } else if (agora >= tv.pausaAte) {
        // sem ninguém mexendo: visão geral girando
        tv.visitaAte = 0;
        if (!tv.geral || selecionada) {
            if (selecionada) selecionar(null); else visaoGeral();
            tv.geral = true;
        }
        if (!controles.autoRotate) {
            controles.autoRotate = true;
            btnGirar.classList.add("ativo");
        }
    } else {
        tv.geral = false;
    }

    // legenda embaixo (atualiza 2x por segundo)
    if (agora - tv.info < 500) return;
    tv.info = agora;
    const problemas = dados.filter((d) => temAviso(d) || d.status !== "Online" || d.nivel === "critico" || d.nivel === "baixo").length;
    const emVisita = agora >= tv.pausaAte && agora < (tv.visitaAte || 0) && selecionada?.userData.critico;
    const dv = emVisita ? selecionada.userData.dados : null;
    const motivo = dv && (temAviso(dv) && dv.gravidade_aviso === "critico" ? dv.avisos[0].texto : `toner em ${textoPct(dv)}`);
    const texto = emVisita
        ? `🚨 ${dv.nome} (${dv.setor || "sem setor"}): ${motivo}`
        : agora < tv.pausaAte
        ? `📺 Modo TV pausado · volta pra visão geral em ${Math.ceil((tv.pausaAte - agora) / 1000)}s`
        : problemas
            ? `📺 Modo TV · ${problemas} impressora${problemas > 1 ? "s" : ""} precisando de atenção`
            : `📺 Modo TV · tudo certo com as impressoras ✅`;
    tvInfo.textContent = texto;
}

btnTV.onclick = () => (tv ? desligarTV() : ligarTV(true));

document.addEventListener("fullscreenchange", () => {
    // saiu da tela cheia (Esc / F11): sai do modo TV junto
    if (!document.fullscreenElement && tv?.telaCheia) desligarTV();
});

document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && selecionada) selecionar(null);
});

// ------------------------------------------------------------
// tamanho e animação
// ------------------------------------------------------------

function redimensionar() {
    const w = palco.clientWidth, h = palco.clientHeight;
    renderer.setSize(w, h);
    rotulos.setSize(w, h);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
}

new ResizeObserver(redimensionar).observe(palco);

const relogio = new THREE.Clock();

function animar() {

    requestAnimationFrame(animar);
    const dt = Math.min(relogio.getDelta(), 0.25);
    const tempo = relogio.elapsedTime;
    const agora = performance.now();

    if (transicao) {
        const t = Math.min(1, (agora - transicao.inicio) / (transicao.duracao * 1000));
        const k = suavizar(t);
        camera.position.lerpVectors(transicao.dePos, transicao.paraPos, k);
        controles.target.lerpVectors(transicao.deAlvo, transicao.paraAlvo, k);
        if (t >= 1) transicao = null;
    }

    impressoras3d.forEach((g) => {
        const u = g.userData;
        u.pivoPorta.rotation.x += (u.portaAlvo - u.pivoPorta.rotation.x) * Math.min(1, dt * 6);

        // sobe um pouco quando o mouse passa por cima (ou quando selecionada)
        const alvoElev = g === selecionada ? 0.15 : g === destacada ? 0.12 : 0;
        u.elevacao += (alvoElev - u.elevacao) * Math.min(1, dt * 8);
        g.position.y = u.base.y + u.elevacao;

        if (g === selecionada && girarSelecionada) {
            g.rotation.y += dt * 0.6;
        } else if (g !== selecionada) {
            g.rotation.y += (0 - g.rotation.y) * Math.min(1, dt * 4);
        }

        if (u.dados.nivel === "critico" && u.dados.status === "Online" && !(selecionada && g !== selecionada)) {
            u.matAnel.opacity = 0.55 + 0.4 * Math.sin(tempo * 4);
        }

        // alerta crítico pulsando (feixe + corpo avermelhado)
        if (u.critico && !(selecionada && g !== selecionada)) {
            const pulso = 0.5 + 0.5 * Math.sin(tempo * 3.2);
            const perto = g === selecionada;      // de perto, mais discreto
            u.matFeixe.opacity = (perto ? 0.12 : 0.35) + (perto ? 0.15 : 0.45) * pulso;
            u.matCorpo.emissive.set(COR.critico);
            u.matCorpo.emissiveIntensity = (perto ? 0.03 : 0.08) + (perto ? 0.12 : 0.32) * pulso;
        } else if (u.critico) {
            u.matCorpo.emissiveIntensity = 0;
        }

        animarFolhas(g, dt, agora);

        // de longe mostra só o %, de perto o nome também; com o mouse em cima
        // (ou selecionada) o nome aparece mesmo de longe
        const longe = g !== destacada && g !== selecionada && camera.position.distanceTo(g.position) > 15;
        if (longe !== u.longe) {
            u.div.classList.toggle("longe", longe);
            u.longe = longe;
        }
    });

    passoTV(agora);
    controles.update();
    renderer.render(cena, camera);
    rotulos.render(cena, camera);
}

// ------------------------------------------------------------
// dados
// ------------------------------------------------------------

async function buscar() {
    const r = await fetch("/api/impressoras-3d", { credentials: "same-origin" });
    if (!r.ok) throw new Error("HTTP " + r.status);
    return r.json();
}

async function iniciar() {
    try {
        const json = await buscar();
        dados = json.impressoras;
        limites = json.limites;
        montarSala();
        redimensionar();

        // entrada: a câmera "voa" de longe e de cima até a sala
        const { pos, alvo } = posicaoGeral();
        camera.position.copy(pos.clone().multiplyScalar(2.2).add(new THREE.Vector3(-pos.length() * 0.6, pos.length() * 0.4, 0)));
        controles.target.copy(alvo);
        moverCamera(pos, alvo, 2.6);

        painelGeral();
        carregando.remove();
        animar();

        // /visao-3d?tv=1 -> já abre no modo TV (pra deixar num monitor);
        // recarrega a cada 6h pra não acumular memória em dias ligada
        if (new URLSearchParams(location.search).has("tv")) {
            ligarTV(false);     // tela cheia só com clique (regra do navegador): F11
            setTimeout(() => location.reload(), 6 * 3600 * 1000);
        }
    } catch (erro) {
        carregando.innerHTML = `<i class="bi bi-exclamation-triangle"></i>&nbsp; Não deu pra carregar as impressoras (${esc(erro.message)}). Recarregue a página.`;
        console.error(erro);
    }
}

// botão "Atualizar" do painel: pede ao servidor uma leitura SNMP dessa
// impressora na hora e redesenha (sem esperar o ciclo de 1 minuto)
let atualizando = false;
async function atualizarAgora(id) {
    if (atualizando) return;
    atualizando = true;
    const btn = document.getElementById("btnAtualizar");
    if (btn) { btn.disabled = true; btn.innerHTML = `<i class="bi bi-arrow-clockwise"></i> Lendo…`; }
    let erro = null;
    try {
        const corpo = new FormData();
        corpo.append("csrf_token", wrap.dataset.csrf || "");
        const r = await fetch(`/api/impressoras-3d/${id}/atualizar`, { method: "POST", body: corpo, credentials: "same-origin" });
        const j = await r.json().catch(() => ({}));
        if (!r.ok || !j.ok) erro = j.erro || `HTTP ${r.status}`;
    } catch (e) {
        erro = e.message;
    }
    await atualizar(true);
    atualizando = false;
    const novo = document.getElementById("btnAtualizar");
    if (novo) {
        novo.innerHTML = erro ? `<i class="bi bi-exclamation-triangle"></i> Sem resposta` : `<i class="bi bi-check2"></i> Atualizado`;
        novo.title = erro ? `Não respondeu: ${erro}` : "Lido agora";
        setTimeout(() => {
            const b = document.getElementById("btnAtualizar");
            if (b) b.innerHTML = `<i class="bi bi-arrow-clockwise"></i> Atualizar`;
        }, 2500);
    }
}

async function atualizar(forcar = false) {
    if (document.hidden && !forcar) return;
    try {
        const json = await buscar();
        limites = json.limites;
        const ids = (lista) => lista.map((d) => d.id).sort().join(",");
        if (ids(json.impressoras) !== ids(dados)) {
            dados = json.impressoras;
            const idSel = selecionada?.userData.dados.id;
            montarSala();
            selecionada = null;
            if (tv) tv.geral = false;
            const g = impressoras3d.find((x) => x.userData.dados.id === idSel);
            g ? selecionar(g) : painelGeral();
            return;
        }
        dados = json.impressoras;
        const porId = new Map(dados.map((d) => [d.id, d]));
        impressoras3d.forEach((g) => atualizarImpressora(g, porId.get(g.userData.dados.id)));
        selecionada ? painelDetalhe(selecionada.userData.dados) : painelGeral();
    } catch (erro) {
        console.warn("atualização da visão 3D falhou:", erro);
    }
}

setInterval(atualizar, INTERVALO_DADOS);

// o bipe (alerta_som.js) avisa quando o que está crítico muda: redesenha
// na hora, pra impressora ficar vermelha junto com o bipe
window.addEventListener("lex:alertas-mudaram", (e) => {
    const redesenho = atualizar(true).then(() => new Promise((ok) => requestAnimationFrame(() => requestAnimationFrame(ok))));
    e.detail?.espera?.push(redesenho);
});
iniciar();
