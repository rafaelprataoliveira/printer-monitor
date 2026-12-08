"""
Monitor em tempo real (SNMP), rodando em segundo plano DENTRO do painel
(app.py), que já fica ligado o tempo todo:

  - a cada 1 minuto: contador de páginas de todas as impressoras
    (1 pacote por impressora, ~1-2s pra todas) -> painel e relatórios
    ("este mês", por setor) em tempo real; também detecta impressora que
    saiu da rede
  - a cada 1 hora: toner, cilindro e kit de manutenção + alertas de toner
    por e-mail

Impressoras sem SNMP (ou com acesso restrito) seguem pela página web nas
coletas das 08h e 17h.
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from database import (
    conectar,
    salvar_consumiveis_snmp,
    atualizar_contador_snmp,
    marcar_offline_snmp,
    sincronizar_ocorrencias,
)
from services.snmp import SnmpErro, ler_consumiveis, ler_estado

INTERVALO_CONTADOR = 60         # segundos
INTERVALO_CONSUMIVEIS = 3600    # segundos
PARALELO = 8                    # impressoras lidas ao mesmo tempo

# Falhas seguidas (sem resposta) até marcar Offline: 1 pacote perdido na
# rede não pode derrubar o status.
FALHAS_PARA_OFFLINE = 3

# E-mail de alerta só em horário comercial: um toner que baixa de madrugada
# é avisado na primeira leitura depois das 07h (o nível não é marcado como
# avisado até o e-mail sair).
HORA_INICIO_ALERTAS = 7
HORA_FIM_ALERTAS = 19

log = logging.getLogger("consumiveis")

# Estado das últimas leituras, mostrado no painel
estado = {
    "ultima_leitura_contador": None,
    "ultima_leitura": None,         # consumíveis (toner etc.)
    "duracao": None,
    "com_snmp": 0,
    "sem_snmp": {},                 # nome -> motivo
}

_falhas = {}                        # impressora_id -> falhas seguidas

# As leituras SNMP rodam em paralelo, mas a gravação no banco é uma por vez
# (várias threads gravando juntas no SQLite davam "database is locked").
_trava_banco = threading.Lock()

# Atividade ao vivo (tela 3D): páginas impressas entre as duas últimas
# leituras do contador. impressora_id -> (paginas, time.time())
atividade = {}
_ultimo_contador = {}               # impressora_id -> último contador lido

# Situação ao vivo (sem papel, atolada, porta aberta...), lida junto com o
# contador a cada minuto. impressora_id -> {"avisos", "gravidade", "desde"}
situacao = {}
situacao_lida = set()               # ids já lidos desde que o painel subiu


def aviso_toner(id_):
    """
    "critico" / "baixo" se a PRÓPRIA impressora está avisando sem toner /
    pouco toner agora; None se não avisa; "?" se ainda não foi lida desde
    que o painel subiu (não dá pra saber).
    """

    if id_ not in situacao_lida:
        return "?"
    from services.ocorrencias import tipo_problema
    tipos = {tipo_problema(a["texto"]) for a in situacao.get(id_, {}).get("avisos", [])}
    if "Sem toner" in tipos:
        return "critico"
    if "Toner baixo" in tipos:
        return "baixo"
    return None


def _registrar_situacao(id_, leitura):

    from services.ocorrencias import ajustar_gravidade, tipo_problema

    situacao_lida.add(id_)

    # mesma gravidade pra tela 3D, bipe/sino e relatório
    avisos = ajustar_gravidade(leitura["avisos"])
    gravidade = None
    if avisos:
        gravidade = "critico" if any(a["gravidade"] == "critico" for a in avisos) else "atencao"

    # histórico (relatório de ocorrências): abre/fecha no banco
    try:
        with _trava_banco:
            sincronizar_ocorrencias(id_, avisos, tipo_problema)
    except Exception:
        log.exception("erro ao gravar ocorrências da impressora %s", id_)

    if not avisos:
        situacao.pop(id_, None)
        return

    anterior = situacao.get(id_)
    mesmos = anterior and anterior["avisos"] == avisos
    if not mesmos:
        log.info("impressora %s: %s", id_, "; ".join(f"{a['texto']} ({a['gravidade']})" for a in avisos))
    situacao[id_] = {
        "avisos": avisos,
        "gravidade": gravidade,
        "desde": anterior["desde"] if mesmos else datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _registrar_contador(id_, contador):
    """Grava o contador e anota se a impressora imprimiu desde a última leitura."""

    anterior = _ultimo_contador.get(id_)
    if anterior is not None and contador and 0 < contador - anterior < 5000:
        atividade[id_] = (contador - anterior, time.time())
    if contador:
        _ultimo_contador[id_] = contador
    with _trava_banco:
        atualizar_contador_snmp(id_, contador)


def paginas_recentes(id_, janela=150):
    """Páginas impressas na última leitura, se ela foi há menos de `janela` s."""

    paginas, quando = atividade.get(id_, (0, 0))
    return paginas if time.time() - quando < janela else 0
_iniciado = False
_pausa_alertas_ate = 0.0


def _impressoras():

    conn = conectar()
    lista = conn.execute("SELECT id, nome, ip FROM impressoras").fetchall()
    conn.close()

    return lista


def _registrar_falha(id_, erro):

    if "sem resposta" not in str(erro):
        return      # respondeu, só não informa (SNMP restrito): não é offline

    _falhas[id_] = _falhas.get(id_, 0) + 1

    if _falhas[id_] == FALHAS_PARA_OFFLINE:
        situacao.pop(id_, None)
        with _trava_banco:
            marcar_offline_snmp(id_)
            sincronizar_ocorrencias(id_, [], str)


# =========================
# CONTADOR (a cada minuto)
# =========================

def _contador_uma(impressora):

    id_, nome, ip = impressora

    try:
        leitura = ler_estado(ip)
        _registrar_situacao(id_, leitura)
        _registrar_contador(id_, leitura["contador"])
        _falhas[id_] = 0
    except SnmpErro as erro:
        _registrar_falha(id_, erro)
    except Exception:
        log.exception("erro ao gravar contador de %s", nome)


def ler_contadores():

    with ThreadPoolExecutor(PARALELO) as executor:
        list(executor.map(_contador_uma, _impressoras()))

    estado["ultima_leitura_contador"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# =========================
# CONSUMÍVEIS (a cada hora)
# =========================

def _consumiveis_uma(impressora):

    id_, nome, ip = impressora

    try:
        leitura = ler_consumiveis(ip)
        with _trava_banco:
            salvar_consumiveis_snmp(id_, ip, leitura)
        if leitura["contador"]:
            _registrar_contador(id_, leitura["contador"])
        _falhas[id_] = 0
        return nome, None
    except SnmpErro as erro:
        _registrar_falha(id_, erro)
        return nome, str(erro)
    except Exception as erro:
        log.exception("erro ao gravar consumíveis de %s", nome)
        return nome, f"{type(erro).__name__}: {erro}"


def ler_todas():

    impressoras = _impressoras()

    inicio = time.monotonic()

    with ThreadPoolExecutor(PARALELO) as executor:
        resultados = list(executor.map(_consumiveis_uma, impressoras))

    sem_snmp = {nome: motivo for nome, motivo in resultados if motivo}

    log.info(
        "SNMP: %d responderam | sem SNMP: %s",
        len(resultados) - len(sem_snmp),
        ", ".join(sorted(sem_snmp)) or "nenhuma"
    )

    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    estado.update({
        "ultima_leitura": agora,
        "ultima_leitura_contador": agora,
        "duracao": round(time.monotonic() - inicio, 1),
        "com_snmp": len(resultados) - len(sem_snmp),
        "sem_snmp": sem_snmp,
    })


def ler_agora(id_):
    """
    Lê uma impressora na hora (botão "Atualizar" da tela 3D): erros do
    visor, contador e toner, sem esperar o próximo ciclo. Retorna None se
    deu certo, ou o motivo da falha.
    """

    conn = conectar()
    linha = conn.execute("SELECT id, nome, ip FROM impressoras WHERE id = ?", (id_,)).fetchone()
    conn.close()

    if not linha:
        return "impressora não encontrada"

    _, nome, ip = linha

    try:
        leitura = ler_estado(ip)
    except SnmpErro as erro:
        return str(erro)

    _registrar_situacao(id_, leitura)
    _registrar_contador(id_, leitura["contador"])
    _falhas[id_] = 0

    try:
        consumiveis = ler_consumiveis(ip)
        with _trava_banco:
            salvar_consumiveis_snmp(id_, ip, consumiveis)
    except SnmpErro:
        pass                    # toner fica com a última leitura; o resto já foi
    except Exception:
        log.exception("erro ao gravar consumíveis de %s", nome)

    return None


def _alertas():
    """
    Se o envio falhar (servidor de e-mail fora, senha trocada...), espera
    30 min antes de tentar de novo.
    """

    global _pausa_alertas_ate

    if not HORA_INICIO_ALERTAS <= datetime.now().hour < HORA_FIM_ALERTAS:
        return False

    if time.monotonic() < _pausa_alertas_ate:
        return False

    from services.alertas_toner import processar

    for frase in processar(resumo=False):
        if "ERRO" in frase:
            log.warning("%s (nova tentativa em 30 min)", frase)
            _pausa_alertas_ate = time.monotonic() + 30 * 60
            return False
        if "enviado" in frase:
            log.info(frase)

    return True


# =========================
# LAÇO
# =========================

def _laco():

    proxima_leitura_consumiveis = 0.0
    alertas_pendentes = False

    while True:

        inicio = time.monotonic()

        try:
            if inicio >= proxima_leitura_consumiveis:
                ler_todas()
                proxima_leitura_consumiveis = inicio + INTERVALO_CONSUMIVEIS
                alertas_pendentes = True
            else:
                ler_contadores()

            # alerta depois da leitura de toner; se estava fora do horário
            # (ou o e-mail falhou), tenta de novo nos minutos seguintes
            if alertas_pendentes and _alertas():
                alertas_pendentes = False

        except Exception:
            log.exception("falha no monitor")

        time.sleep(max(5, INTERVALO_CONTADOR - (time.monotonic() - inicio)))


def iniciar():
    """Sobe o monitor em segundo plano (uma vez só)."""

    global _iniciado

    if _iniciado:
        return

    _iniciado = True

    threading.Thread(target=_laco, name="monitor-snmp", daemon=True).start()
