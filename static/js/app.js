// ============================================================
// Printer Monitor — comportamento de UI (tema, sidebar, relógio, tabela)
// Não mexe em nenhuma rota Flask nem chamada ao backend.
// ============================================================

document.addEventListener("DOMContentLoaded", function () {

    // ---------------- TEMA (dark padrão) ----------------
    const raiz = document.documentElement;
    const temaSalvo = localStorage.getItem("lex_tema") || "dark";
    raiz.setAttribute("data-theme", temaSalvo);

    function aplicarSwitch() {
        document.querySelectorAll(".theme-switch").forEach(function (sw) {
            sw.classList.toggle("on", raiz.getAttribute("data-theme") === "dark");
        });
    }
    aplicarSwitch();

    document.querySelectorAll(".theme-switch").forEach(function (sw) {
        sw.addEventListener("click", function () {
            const atual = raiz.getAttribute("data-theme");
            const novo = atual === "dark" ? "light" : "dark";
            raiz.setAttribute("data-theme", novo);
            localStorage.setItem("lex_tema", novo);
            aplicarSwitch();
        });
    });

    // ---------------- SIDEBAR COLLAPSE ----------------
    const shell = document.querySelector(".app-shell");
    const collapseSalvo = localStorage.getItem("lex_sidebar_collapsed") === "1";
    if (collapseSalvo) shell.classList.add("collapsed");

    const toggleBtn = document.getElementById("toggleSidebar");
    if (toggleBtn) {
        toggleBtn.addEventListener("click", function () {
            shell.classList.toggle("collapsed");
            localStorage.setItem(
                "lex_sidebar_collapsed",
                shell.classList.contains("collapsed") ? "1" : "0"
            );
        });
    }

    // ---------------- SUBMENUS RETRÁTEIS (Impressoras / Consumíveis) ----------------
    document.querySelectorAll(".nav-item-toggle").forEach(function (item) {
        item.addEventListener("click", function () {
            const alvoId = this.getAttribute("data-target");
            const submenu = document.getElementById(alvoId);
            if (!submenu) return;

            const abrir = !submenu.classList.contains("open");
            submenu.classList.toggle("open", abrir);
            this.classList.toggle("open", abrir);

            localStorage.setItem("lex_submenu_" + alvoId, abrir ? "1" : "0");
        });

        // restaura o estado (aberto/fechado) salvo da última vez
        const alvoId = item.getAttribute("data-target");
        const salvo = localStorage.getItem("lex_submenu_" + alvoId) === "1";
        if (salvo) {
            const submenu = document.getElementById(alvoId);
            if (submenu) submenu.classList.add("open");
            item.classList.add("open");
        }
    });

    // ---------------- TABELA: busca, ordenação, paginação ----------------
    const tabela = document.getElementById("tabelaImpressoras");
    if (!tabela) return;

    const corpo = tabela.querySelector("tbody");
    const linhasOriginais = Array.from(corpo.querySelectorAll("tr"));
    const campoBusca = document.getElementById("pesquisa");
    const infoResultado = document.getElementById("infoPaginacao");
    const paginacaoEl = document.getElementById("paginacao");

    const ITENS_POR_PAGINA = 10;
    let linhasFiltradas = linhasOriginais.slice();
    let paginaAtual = 1;
    let ordemColuna = -1;
    let ordemAsc = true;

    function renderizar() {
        corpo.innerHTML = "";

        const totalPaginas = Math.max(1, Math.ceil(linhasFiltradas.length / ITENS_POR_PAGINA));
        if (paginaAtual > totalPaginas) paginaAtual = totalPaginas;

        const inicio = (paginaAtual - 1) * ITENS_POR_PAGINA;
        const pagina = linhasFiltradas.slice(inicio, inicio + ITENS_POR_PAGINA);

        pagina.forEach(function (linha) {
            corpo.appendChild(linha);
        });

        if (infoResultado) {
            const fim = Math.min(inicio + ITENS_POR_PAGINA, linhasFiltradas.length);
            infoResultado.textContent = linhasFiltradas.length
                ? `Mostrando ${inicio + 1}-${fim} de ${linhasFiltradas.length}`
                : "Nenhum resultado";
        }

        if (paginacaoEl) {
            paginacaoEl.innerHTML = "";
            for (let p = 1; p <= totalPaginas; p++) {
                const btn = document.createElement("button");
                btn.textContent = p;
                if (p === paginaAtual) btn.classList.add("active");
                btn.addEventListener("click", function () {
                    paginaAtual = p;
                    renderizar();
                });
                paginacaoEl.appendChild(btn);
            }
        }
    }

    // ---- busca instantânea ----
    if (campoBusca) {
        campoBusca.addEventListener("keyup", function () {
            const termo = this.value.toLowerCase();
            linhasFiltradas = linhasOriginais.filter(function (linha) {
                return linha.innerText.toLowerCase().includes(termo);
            });
            paginaAtual = 1;
            renderizar();
        });
    }

    // ---- ordenação por coluna ----
    tabela.querySelectorAll("thead th[data-col]").forEach(function (th) {
        th.addEventListener("click", function () {
            const col = parseInt(th.getAttribute("data-col"), 10);

            if (ordemColuna === col) {
                ordemAsc = !ordemAsc;
            } else {
                ordemColuna = col;
                ordemAsc = true;
            }

            linhasFiltradas.sort(function (a, b) {
                const va = a.children[col].innerText.trim();
                const vb = b.children[col].innerText.trim();

                const na = parseFloat(va.replace(/\./g, "").replace(",", "."));
                const nb = parseFloat(vb.replace(/\./g, "").replace(",", "."));

                let resultado;
                if (!isNaN(na) && !isNaN(nb)) {
                    resultado = na - nb;
                } else {
                    resultado = va.localeCompare(vb, "pt-BR");
                }

                return ordemAsc ? resultado : -resultado;
            });

            paginaAtual = 1;
            renderizar();
        });
    });

    renderizar();
});
// ---------------- ATUALIZAÇÃO AUTOMÁTICA ----------------
// O contador de páginas é lido por SNMP a cada minuto: Dashboard e
// Impressoras recarregam sozinhos pra mostrar os números ao vivo. Não
// recarrega com a aba escondida, com alguém digitando ou com pesquisa ativa.
(function () {
    const paginasAoVivo = ["/", "/impressoras"];
    if (!paginasAoVivo.includes(window.location.pathname)) return;

    setInterval(function () {
        const ativo = document.activeElement;
        const digitando = ativo && ativo.matches("input, select, textarea");
        const busca = document.getElementById("pesquisa");
        const pesquisando = busca && busca.value.trim() !== "";

        if (!document.hidden && !digitando && !pesquisando) {
            window.location.reload();
        }
    }, 60000);
})();
