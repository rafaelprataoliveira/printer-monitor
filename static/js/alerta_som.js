// ============================================================
// Printer Monitor — bipe de erro crítico (todas as páginas)
//
// A cada 10s pergunta ao painel quais erros críticos estão acontecendo
// (sem papel, atolamento, porta aberta...). Erro NOVO = bipe + aviso no
// canto da tela. Cada ocorrência toca uma vez só (a lista do que já tocou
// fica no navegador, então recarregar a página ou ter duas abas abertas
// não repete). O sino do topo mostra quantos estão abertos agora.
//
// Navegador só deixa tocar som depois de um clique na página: até lá o
// aviso aparece com "clique pra ativar o som" e o bipe toca no clique.
// ============================================================

(function () {
    "use strict";

    const INTERVALO = 10000;
    const CHAVE_VISTOS = "lex_alertas_vistos";
    const CHAVE_SOM = "lex_som";

    const btnSom = document.getElementById("btnSom");
    const sino = document.getElementById("sinoAlertas");
    const contagem = document.getElementById("sinoContagem");
    if (!sino) return;                        // página sem o topo (login)

    // ---------------- estado no navegador ----------------
    function ler(chave, padrao) {
        try { const v = localStorage.getItem(chave); return v === null ? padrao : JSON.parse(v); }
        catch (e) { return padrao; }
    }
    function gravar(chave, valor) {
        try { localStorage.setItem(chave, JSON.stringify(valor)); } catch (e) { /* modo privado */ }
    }

    let somLigado = ler(CHAVE_SOM, true);

    function pintarBotaoSom() {
        if (!btnSom) return;
        btnSom.innerHTML = somLigado ? '<i class="bi bi-volume-up"></i>' : '<i class="bi bi-volume-mute"></i>';
        btnSom.title = somLigado ? "Bipe de erro crítico: LIGADO (clique pra desligar)" : "Bipe de erro crítico: DESLIGADO (clique pra ligar)";
        btnSom.style.color = somLigado ? "" : "var(--red)";
    }
    pintarBotaoSom();

    // ---------------- som (gerado na hora, sem arquivo) ----------------
    let ctx = null;
    let bipePendente = false;

    function contexto() {
        if (!ctx) {
            const AC = window.AudioContext || window.webkitAudioContext;
            if (!AC) return null;
            ctx = new AC();
        }
        return ctx;
    }

    function liberado() {
        return ctx && ctx.state === "running";
    }

    // qualquer clique/tecla na página libera o som
    function destravar() {
        const c = contexto();
        if (!c) return;
        c.resume().then(() => {
            atualizarAvisoSom();
            if (bipePendente && somLigado) { bipePendente = false; bipe(); }
        }).catch(() => {});
    }
    ["pointerdown", "keydown", "touchstart"].forEach((ev) =>
        document.addEventListener(ev, destravar, { capture: true, passive: true }));

    // 3 bipes alternando agudo/grave, tipo alarme curto (~1,3s)
    function bipe() {
        const c = contexto();
        if (!c || c.state !== "running") { bipePendente = true; atualizarAvisoSom(); return; }
        const t0 = c.currentTime + 0.02;
        [0, 1, 2].forEach((i) => {
            [[988, 0], [740, 0.18]].forEach(([freq, atraso]) => {
                const ini = t0 + i * 0.42 + atraso;
                const osc = c.createOscillator();
                const vol = c.createGain();
                osc.type = "square";
                osc.frequency.value = freq;
                vol.gain.setValueAtTime(0.0001, ini);
                vol.gain.exponentialRampToValueAtTime(0.18, ini + 0.015);
                vol.gain.exponentialRampToValueAtTime(0.0001, ini + 0.16);
                osc.connect(vol).connect(c.destination);
                osc.start(ini);
                osc.stop(ini + 0.17);
            });
        });
    }

    if (btnSom) {
        btnSom.addEventListener("click", () => {
            somLigado = !somLigado;
            gravar(CHAVE_SOM, somLigado);
            pintarBotaoSom();
            if (somLigado) { destravar(); setTimeout(bipe, 50); }   // toca um de teste
            atualizarAvisoSom();
        });
    }

    // ---------------- avisos na tela ----------------
    const estilo = document.createElement("style");
    estilo.textContent = `
      .lex-alertas { position: fixed; right: 18px; bottom: 18px; z-index: 6000; display: flex; flex-direction: column;
                     gap: 10px; max-width: min(380px, calc(100vw - 36px)); }
      .lex-alerta { background: var(--bg-elevated); color: var(--text); border: 1px solid var(--border); border-left: 5px solid var(--red);
                    border-radius: 12px; box-shadow: 0 10px 30px rgba(0,0,0,.35); padding: 12px 14px 12px 14px; cursor: pointer;
                    animation: lex-entra .35s ease-out, lex-brilho 1.2s ease-in-out 3; position: relative; }
      .lex-alerta b { display: block; font-size: .95rem; }
      .lex-alerta .t { color: var(--red); font-weight: 800; font-size: .8rem; text-transform: uppercase; letter-spacing: .4px; }
      .lex-alerta .d { font-size: .85rem; margin-top: 2px; }
      .lex-alerta .h { font-size: .72rem; color: var(--text-muted); margin-top: 4px; }
      .lex-alerta .x { position: absolute; top: 6px; right: 9px; border: none; background: none; color: var(--text-muted); font-size: 1rem; cursor: pointer; }
      .lex-som-bloqueado { background: #e67e22; color: #fff; border-radius: 10px; padding: 8px 12px; font-size: .8rem; font-weight: 700;
                           box-shadow: 0 6px 18px rgba(0,0,0,.3); cursor: pointer; text-align: center; }
      @keyframes lex-entra { from { transform: translateX(30px); opacity: 0; } }
      @keyframes lex-brilho { 50% { box-shadow: 0 0 0 4px rgba(231,76,60,.45), 0 10px 30px rgba(0,0,0,.35); } }
      #sinoContagem.contando { width: auto; height: auto; min-width: 17px; padding: 0 4px; font-size: .62rem; font-weight: 800;
                               color: #fff; line-height: 13px; border-radius: 99px; top: 3px; right: 2px; text-align: center; }
      #sinoAlertas.com-alerta i { color: var(--red); animation: lex-sino 1s ease-in-out infinite; display: inline-block; }
      @keyframes lex-sino { 0%, 100% { transform: rotate(0); } 20% { transform: rotate(14deg); } 40% { transform: rotate(-12deg); } 60% { transform: rotate(6deg); } }
    `;
    document.head.appendChild(estilo);

    const caixa = document.createElement("div");
    caixa.className = "lex-alertas";
    document.body.appendChild(caixa);

    const avisoSom = document.createElement("div");
    avisoSom.className = "lex-som-bloqueado";
    avisoSom.textContent = "🔇 Clique em qualquer lugar pra ativar o som dos alertas";
    avisoSom.hidden = true;
    caixa.appendChild(avisoSom);

    function atualizarAvisoSom() {
        avisoSom.hidden = !(somLigado && bipePendente && !liberado());
    }

    const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

    function mostrar(o) {
        const el = document.createElement("div");
        el.className = "lex-alerta";
        el.title = "Abrir a Visão 3D";
        el.innerHTML = `<button class="x" title="Fechar">✕</button>
          <span class="t">⚠ ${esc(o.tipo)}</span>
          <b>${esc(o.impressora)}${o.setor ? " · " + esc(o.setor) : ""}</b>
          <div class="d">${esc(o.descricao)}</div>
          <div class="h">desde ${esc((o.inicio || "").slice(11, 16))}</div>`;
        el.querySelector(".x").onclick = (e) => { e.stopPropagation(); el.remove(); };
        el.onclick = () => { location.href = "/visao-3d"; };
        caixa.insertBefore(el, avisoSom);
        setTimeout(() => el.remove(), 60000);
        while (caixa.querySelectorAll(".lex-alerta").length > 4) caixa.querySelector(".lex-alerta").remove();
    }

    function pintarSino(lista) {
        const n = lista.length;
        sino.classList.toggle("com-alerta", n > 0);
        sino.title = n ? `${n} erro(s) crítico(s) agora: ` + lista.map((o) => `${o.impressora} (${o.tipo})`).join(", ") : "Nenhum erro crítico agora";
        contagem.hidden = n === 0;
        contagem.classList.toggle("contando", n > 0);
        contagem.textContent = n > 9 ? "9+" : n ? String(n) : "";
    }

    // ---------------- consulta ----------------
    let ultimaAssinatura = null;

    async function verificar() {
        let lista;
        try {
            const r = await fetch("/api/alertas-criticos", { credentials: "same-origin", headers: { Accept: "application/json" } });
            if (!r.ok || !(r.headers.get("content-type") || "").includes("json")) return;   // deslogado etc.
            lista = (await r.json()).criticos || [];
        } catch (e) {
            return;
        }

        pintarSino(lista);

        // mudou o que está crítico: a tela 3D atualiza na hora (vermelho e
        // bipe juntos, sem esperar o ciclo de 30s dela)
        // A página pode pendurar uma promessa em detail.espera (a tela 3D
        // pendura o redesenho): o bipe só toca depois disso, no mesmo
        // instante em que a impressora fica vermelha (no máximo 4s de espera).
        const assinatura = lista.map((o) => o.id).sort().join(",");
        if (ultimaAssinatura !== null && assinatura !== ultimaAssinatura) {
            const espera = [];
            window.dispatchEvent(new CustomEvent("lex:alertas-mudaram", { detail: { lista, espera } }));
            if (espera.length) {
                await Promise.race([Promise.all(espera).catch(() => {}), new Promise((ok) => setTimeout(ok, 4000))]);
            }
        }
        ultimaAssinatura = assinatura;

        const vistos = ler(CHAVE_VISTOS, null);
        if (vistos === null) {
            // primeira vez neste navegador: o que já estava aberto não toca
            gravar(CHAVE_VISTOS, lista.map((o) => o.id));
            return;
        }

        const novos = lista.filter((o) => !vistos.includes(o.id));
        if (!novos.length) return;

        novos.forEach(mostrar);
        if (somLigado) bipe();
        gravar(CHAVE_VISTOS, vistos.concat(novos.map((o) => o.id)).slice(-500));
    }

    verificar();
    setInterval(verificar, INTERVALO);
})();
