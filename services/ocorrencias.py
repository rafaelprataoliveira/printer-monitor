"""
Relatório de ocorrências: erros que as impressoras mostram no visor (lidos
por SNMP a cada minuto). Impressora fora da rede não entra: pode ser só
desligada ou com IP trocado, não é erro da impressora.

O texto do visor varia por modelo ("Bandeja 1 vazia", "Carregar Bandeja 1
com Comum A4", "Pouco papel band. 1"...), então cada texto é agrupado num
tipo de problema pra dar pra contar "o que mais acontece".
"""

import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from database import listar_ocorrencias

# (palavras no texto, tipo) — a primeira que bater vale
REGRAS = [
    (("atolad", "atolam", "jam", "obstru"), "Papel atolado"),
    (("pouco papel", "papel baixo", "low paper", "quase vazia"), "Pouco papel"),
    (("vazia", "sem papel", "carregar", "carregue", "no paper", "colocar papel"), "Sem papel"),
    (("porta", "tampa", "door", "cover"), "Porta/tampa aberta"),
    (("bandeja de saida", "saida cheia", "output", "remover papel"), "Bandeja de saída cheia"),
    (("bandeja", "gaveta", "tray"), "Bandeja fora do lugar"),
    (("fusor", "fuser"), "Fusor"),
    (("manuten", "maintenance", "kit"), "Manutenção"),
    (("cilindro", "fotocondutor", "unidade de imagem", "photoconductor", "imaging"), "Cilindro / unidade de imagem"),
    (("sem toner", "toner vazio", "toner empty", "substituir cartucho", "replace cartridge"), "Sem toner"),
    (("pouco toner", "toner baixo", "toner low", "toner quase", "cartucho baixo", "cartridge low"), "Toner baixo"),
    (("cartucho", "toner", "cartridge"), "Cartucho / toner"),
    (("pausa", "offline", "off-line"), "Impressora em pausa"),
    (("servi", "erro", "error", "atencao"), "Erro / chamar assistência"),
]


# Problemas que param a impressora: tocam o bipe do painel
TIPOS_CRITICOS = {
    "Sem papel", "Papel atolado", "Porta/tampa aberta", "Bandeja fora do lugar",
    "Bandeja de saída cheia", "Impressora em pausa", "Erro / chamar assistência",
    "Sem toner", "Fusor",
}


def critica(ocorrencia):
    return ocorrencia["gravidade"] == "critico" or ocorrencia["tipo"] in TIPOS_CRITICOS


def ajustar_gravidade(avisos):
    """
    Avisos lidos da impressora com a gravidade do painel: o que para a
    impressora vira "critico" mesmo quando o modelo marca só como aviso
    (ex.: "Bandeja 1 ausente"). Usado pra tudo — vermelho na tela 3D, bipe,
    sino e relatório —, assim os três sempre concordam.
    """

    resultado = []
    for a in avisos:
        tipo = tipo_problema(a["texto"])
        grav = "critico" if a["gravidade"] == "critico" or tipo in TIPOS_CRITICOS else "atencao"
        resultado.append({"texto": a["texto"], "gravidade": grav})
    return resultado


def _normalizar(texto):
    t = unicodedata.normalize("NFD", (texto or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def tipo_problema(texto):
    t = _normalizar(texto)
    for palavras, tipo in REGRAS:
        if any(p in t for p in palavras):
            return tipo
    return "Outros"


# =========================
# PERÍODOS DO FILTRO
# =========================

PERIODOS = [
    ("hoje", "Hoje"),
    ("ontem", "Ontem"),
    ("7d", "Últimos 7 dias"),
    ("semana", "Esta semana"),
    ("mes", "Este mês"),
    ("mes_passado", "Mês passado"),
    ("30d", "Últimos 30 dias"),
    ("90d", "Últimos 90 dias"),
    ("personalizado", "Personalizado"),
]


def intervalo(periodo, de=None, ate=None, agora=None):
    """(início, fim exclusivo, rótulo) do período escolhido."""

    agora = agora or datetime.now()
    hoje = agora.replace(hour=0, minute=0, second=0, microsecond=0)
    amanha = hoje + timedelta(days=1)

    if periodo == "ontem":
        return hoje - timedelta(days=1), hoje, "Ontem"
    if periodo == "7d":
        return amanha - timedelta(days=7), amanha, "Últimos 7 dias"
    if periodo == "semana":
        return hoje - timedelta(days=hoje.weekday()), amanha, "Esta semana"
    if periodo == "mes":
        return hoje.replace(day=1), amanha, "Este mês"
    if periodo == "mes_passado":
        fim = hoje.replace(day=1)
        return (fim - timedelta(days=1)).replace(day=1), fim, "Mês passado"
    if periodo == "30d":
        return amanha - timedelta(days=30), amanha, "Últimos 30 dias"
    if periodo == "90d":
        return amanha - timedelta(days=90), amanha, "Últimos 90 dias"
    if periodo == "personalizado":
        try:
            i = datetime.strptime(de, "%Y-%m-%d")
            f = datetime.strptime(ate, "%Y-%m-%d") + timedelta(days=1)
            if f > i:
                return i, f, f"{i:%d/%m/%Y} a {f - timedelta(days=1):%d/%m/%Y}"
        except (TypeError, ValueError):
            pass
    return hoje, amanha, "Hoje"


# =========================
# RELATÓRIO
# =========================

def _dt(texto):
    return datetime.strptime(texto, "%Y-%m-%d %H:%M:%S") if texto else None


def fmt_duracao(segundos):
    segundos = int(segundos or 0)
    if segundos < 60:
        return f"{segundos}s" if segundos else "—"
    minutos = segundos // 60
    if minutos < 60:
        return f"{minutos} min"
    horas, minutos = divmod(minutos, 60)
    if horas < 24:
        return f"{horas}h{minutos:02d}"
    dias, horas = divmod(horas, 24)
    return f"{dias}d {horas}h"


def montar(periodo="7d", de=None, ate=None, impressora_id=None, setor=None, tipo=None, agora=None):

    agora = agora or datetime.now()
    inicio, fim, rotulo = intervalo(periodo, de, ate, agora)
    limite = min(fim, agora)

    todas = listar_ocorrencias(inicio.strftime("%Y-%m-%d %H:%M:%S"), fim.strftime("%Y-%m-%d %H:%M:%S"))

    # opções dos filtros saem do período inteiro (antes de filtrar)
    opcoes = {
        "impressoras": sorted({(o["impressora_id"], o["impressora"]) for o in todas}, key=lambda x: x[1].lower()),
        "setores": sorted({o["setor"] for o in todas if o["setor"]}),
        "tipos": sorted({o["tipo"] for o in todas}),
    }

    lista = [
        o for o in todas
        if (not impressora_id or o["impressora_id"] == impressora_id)
        and (not setor or o["setor"] == setor)
        and (not tipo or o["tipo"] == tipo)
    ]

    for o in lista:
        ini = _dt(o["inicio"])
        fim_real = _dt(o["fim"]) or agora           # aberta: conta até agora
        o["aberta"] = o["fim"] is None
        # duração dentro do período (uma ocorrência longa não conta inteira)
        o["segundos"] = max(0.0, (min(fim_real, limite) - max(ini, inicio)).total_seconds())
        o["duracao"] = fmt_duracao(o["segundos"])
        o["duracao_total"] = fmt_duracao((fim_real - ini).total_seconds())

    # por equipamento
    por_impressora = {}
    for o in lista:
        p = por_impressora.setdefault(o["impressora_id"], {
            "id": o["impressora_id"], "impressora": o["impressora"], "setor": o["setor"],
            "modelo": o["modelo"], "total": 0, "segundos": 0.0, "tipos": Counter(),
            "ultima": "", "aberta": False,
        })
        p["total"] += 1
        p["segundos"] += o["segundos"]
        p["tipos"][o["tipo"]] += 1
        p["ultima"] = max(p["ultima"], o["inicio"])
        p["aberta"] = p["aberta"] or o["aberta"]
    ranking = sorted(por_impressora.values(), key=lambda p: (-p["total"], -p["segundos"]))
    for p in ranking:
        p["duracao"] = fmt_duracao(p["segundos"])
        p["principal"] = p["tipos"].most_common(1)[0]

    # por tipo de problema
    por_tipo = {}
    for o in lista:
        t = por_tipo.setdefault(o["tipo"], {"tipo": o["tipo"], "total": 0, "segundos": 0.0, "impressoras": Counter()})
        t["total"] += 1
        t["segundos"] += o["segundos"]
        t["impressoras"][o["impressora"]] += 1
    tipos = sorted(por_tipo.values(), key=lambda t: -t["total"])
    for t in tipos:
        t["duracao"] = fmt_duracao(t["segundos"])
        t["media"] = fmt_duracao(t["segundos"] / t["total"])
        t["mais_afetada"] = t["impressoras"].most_common(1)[0]

    # colunas da matriz equipamento x tipo: os tipos mais frequentes
    colunas = [t["tipo"] for t in tipos[:6]]

    # ocorrências que começaram em cada dia (gráfico de barras)
    por_dia = Counter(o["inicio"][:10] for o in lista)
    serie = []
    d = inicio
    while d < limite and len(serie) < 120:
        serie.append({"dia": d.strftime("%d/%m"), "total": por_dia.get(d.strftime("%Y-%m-%d"), 0)})
        d += timedelta(days=1)

    return {
        "rotulo": rotulo,
        "inicio": inicio,
        "fim": fim - timedelta(days=1),
        "lista": lista,
        "ranking": ranking,
        "tipos": tipos,
        "colunas": colunas,
        "serie": serie,
        "opcoes": opcoes,
        "resumo": {
            "total": len(lista),
            "impressoras": len(ranking),
            "abertas": sum(1 for o in lista if o["aberta"]),
            # tempo com a impressora parada (ocorrências críticas: sem papel,
            # atolada, porta aberta...)
            "parado": fmt_duracao(sum(o["segundos"] for o in lista if o["gravidade"] == "critico")),
            "mais_comum": tipos[0]["tipo"] if tipos else None,
        },
    }
