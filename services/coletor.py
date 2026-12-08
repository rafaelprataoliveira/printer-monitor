from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup
from pathlib import Path
from datetime import datetime
import requests
import re

PASTA_LOGS = Path(__file__).resolve().parent.parent / "logs"
PASTA_LOGS.mkdir(exist_ok=True)

# Rótulos conhecidos que costumam aparecer perto do contador de páginas,
# em impressoras Lexmark (PT e EN). A ordem importa: os primeiros são
# testados antes.
ROTULOS_CONTADOR = [
    r"Total de páginas impressas",
    r"Total geral de páginas",
    r"Impressões totais",
    r"Contagem de impressões",
    r"Page count",
    r"Total pages printed",
    r"Total Impressions",
]

ROTULOS_MODELO = [
    # [ \t] em vez de \s: o \s aceitava quebra de linha e capturava lixo
    # (ex.: "Lexmark \n\n\nID")
    r"Lexmark[ \t]+[A-Za-z0-9\-]+",
    r"Modelo[:\s]+([A-Za-z0-9\-]+)",
    r"Model[:\s]+([A-Za-z0-9\-]+)",
]


DIAS_MANTER_DEBUG = 30


class ColetaErro(Exception):
    pass


def limpar_debug_antigos():

    limite = datetime.now().timestamp() - DIAS_MANTER_DEBUG * 86400

    for arquivo in PASTA_LOGS.glob("debug_*.txt"):
        try:
            if arquivo.stat().st_mtime < limite:
                arquivo.unlink()
        except OSError:
            pass


def verificar_online(ip):

    try:

        resposta = requests.get(
            f"http://{ip}",
            timeout=5
        )

        resposta.raise_for_status()

        return True

    except Exception:

        return False


def esperar_frame(page, nome, tentativas=20):

    for _ in range(tentativas):

        frame = page.frame(name=nome)

        if frame:

            return frame

        page.wait_for_timeout(500)

    return None


def coletar_impressora(ip):

    if not verificar_online(ip):
        raise ColetaErro("Impressora Offline")

    with sync_playwright() as p:

        browser = p.chromium.launch(
            headless=True
        )

        page = browser.new_page()

        page.goto(
            f"http://{ip}",
            wait_until="domcontentloaded",
            # modelos antigos às vezes passam de 20s
            timeout=60000
        )

        try:
            page.wait_for_load_state("load", timeout=30000)
        except Exception:
            pass

        menu = esperar_frame(page, "Directory")

        principal = esperar_frame(page, "Main")

        if menu is None:
            browser.close()
            raise ColetaErro("Frame Directory não encontrado")

        if principal is None:
            browser.close()
            raise ColetaErro("Frame Main não encontrado")

        # ---- TONER: a página inicial ("Status do dispositivo") já mostra
        # o percentual, ex.: "Toner preto ~90%" ou
        # "Cartucho Preto ~79%", conforme o modelo. Alguns só mostram
        # "Baixo"/"OK", sem número — nesse caso fica None. ----
        toner_pct = None
        try:
            html_inicial = principal.content()
            texto_inicial = BeautifulSoup(html_inicial, "html.parser").get_text(" ")
            m_toner = re.search(
                r"(?:Toner|Cartucho)\s+\w+\D{0,15}?(\d{1,3})\s*%",
                texto_inicial,
                re.IGNORECASE
            )
            if m_toner:
                toner_pct = int(m_toner.group(1))
        except Exception:
            pass

        # ---- MODELO: o título da página é "Lexmark <modelo>" em todos os
        # modelos vistos; mais confiável que procurar na página de estatísticas
        modelo_titulo = None
        try:
            m_titulo = re.search(r"Lexmark[ \t]+[A-Za-z0-9\-]+", page.title())
            if m_titulo:
                modelo_titulo = m_titulo.group(0)
        except Exception:
            pass

        menu.get_by_text("Relatórios").click()

        page.wait_for_timeout(1000)

        principal = esperar_frame(page, "Main")

        principal.wait_for_load_state("load", timeout=10000)

        principal.get_by_text("Estat. do dispositivo").click()

        # Marcador que só aparece na listagem do MENU de Relatórios (não na
        # página de estatísticas em si). Presente em toda variação de modelo
        # que já vimos até agora — mais confiável que depender de itens
        # específicos do menu, que mudam de modelo pra modelo.
        MARCADOR_MENU = "Relatórios do Servidor de impressão"

        html = ""
        for tentativa in range(4):

            page.wait_for_timeout(2500 + tentativa * 2000)

            principal = esperar_frame(page, "Main")

            if principal is None:
                continue

            try:
                principal.wait_for_load_state("load", timeout=10000)
            except Exception:
                pass

            html = principal.content()

            texto_check = BeautifulSoup(html, "html.parser").get_text(" ")

            ainda_no_menu = MARCADOR_MENU in texto_check

            # frame em branco = ainda carregando; não pode contar como sucesso
            carregou = bool(texto_check.strip())

            if carregou and not ainda_no_menu:
                break

            # ainda preso no menu: clica de novo e tenta mais uma vez
            try:
                principal.get_by_text("Estat. do dispositivo").click()
            except Exception:
                pass

        browser.close()

    soup = BeautifulSoup(
        html,
        "html.parser"
    )

    texto = soup.get_text("\n")
    linhas = [l.strip() for l in texto.split("\n") if l.strip()]

    modelo = "Desconhecido"
    contador = 0
    serial = ""
    contador_encontrado_por_rotulo = False

    # ---- MODELO (fallback se o título não trouxe) ----
    if modelo_titulo:
        modelo = modelo_titulo
    else:
        for padrao in ROTULOS_MODELO:
            m = re.search(padrao, texto, re.IGNORECASE)
            if m:
                modelo = m.group(0) if m.groups() == () else m.group(1)
                break

    # ---- SERIAL ----
    s = re.search(
        r"Serial(?: Number)?[:\s]+([A-Za-z0-9]+)",
        texto,
        re.IGNORECASE
    )
    if s:
        serial = s.group(1)

    # ---- CONTADOR: procura primeiro por linhas com um rótulo conhecido ----
    for i, linha in enumerate(linhas):
        for rotulo in ROTULOS_CONTADOR:
            if re.search(rotulo, linha, re.IGNORECASE):
                # o número pode estar na mesma linha ou na linha seguinte
                candidatos = re.findall(r"\d[\d.,]*\d|\d", linha)
                if not candidatos and i + 1 < len(linhas):
                    candidatos = re.findall(r"\d[\d.,]*\d|\d", linhas[i + 1])
                if candidatos:
                    valor = candidatos[0].replace(".", "").replace(",", "")
                    if valor.isdigit():
                        contador = int(valor)
                        contador_encontrado_por_rotulo = True
                        break
        if contador_encontrado_por_rotulo:
            break

    # ---- CONTADOR: fallback (comportamento antigo) se nenhum rótulo bateu ----
    if not contador_encontrado_por_rotulo:
        numeros = re.findall(r"\b\d{6,}\b", texto)
        if numeros:
            contador = max(map(int, numeros))

    # ---- Se algo não foi identificado, salva a página pra depuração ----
    if modelo == "Desconhecido" or contador == 0:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        arquivo_debug = PASTA_LOGS / f"debug_{ip}_{timestamp}.txt"
        arquivo_debug.write_text(texto, encoding="utf-8")
        limpar_debug_antigos()

    return {

        "modelo": modelo,

        "contador": contador,

        "serial": serial,

        "toner": toner_pct,

        "status": "Online"

    }