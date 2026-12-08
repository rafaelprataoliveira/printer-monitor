"""
Alertas de toner por e-mail.

Roda logo depois de cada coleta automática (coletar_agora.py):

  - Alerta: quando o toner de alguma impressora cai para "baixo" (<= 20%)
    ou "crítico" (<= 10%), manda UM e-mail com as impressoras que mudaram
    de nível. Cada nível é avisado uma vez só por cartucho: depois que o
    toner é trocado (detectado automaticamente), o aviso volta a valer.

  - Resumo semanal: no dia configurado (padrão segunda), na primeira coleta
    do dia, manda o resumo com trocas da semana/mês, toners acabando e a
    sugestão de pedido ao fornecedor, separada por modelo.

Configuração em config_email.json (fora do git, tem senha). Modelo em
config_email.exemplo.json.
"""

import json
import smtplib
import ssl
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from html import escape
from pathlib import Path

from database import (
    situacao_toners,
    salvar_nivel_avisado,
    listar_trocas,
    trocas_por_mes,
    contar_trocas,
    envio_ja_feito,
    marcar_envio,
    listar_outros_consumiveis,
    relatorio_impressoras_mes,
    resumo_por_setor_mes,
    contadores_por_mes,
    contadores_inicio_fim,
    meses_disponiveis,
    conectar,
)

PASTA_APP = Path(__file__).resolve().parent.parent
ARQUIVO_CONFIG = PASTA_APP / "config_email.json"

PADROES = {
    "ativo": True,
    "smtp_servidor": "",
    "smtp_porta": 587,
    "seguranca": "starttls",
    "usuario": "",
    "senha": "",
    "remetente": "",
    "destinatarios": [],
    "toner_baixo": 20,
    "toner_critico": 10,
    "toner_atencao": 30,
    "resumo_semanal": True,
    "relatorio_mensal": True,
    "resumo_semanal_dia": "sexta",
    "destinatarios_mensal": [],
    "endereco_painel": "",
}

DIAS_SEMANA = ["segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo"]

RANK = {None: 0, "baixo": 1, "critico": 2}

# Uma impressora sem coleta há mais que isso fica marcada no e-mail
# (o % mostrado pode estar desatualizado).
DIAS_LEITURA_VELHA = 3


class ConfigEmailErro(Exception):
    pass


# =========================
# CONFIGURAÇÃO / ENVIO
# =========================

def carregar_config():
    """
    Lê config_email.json. Retorna None se o arquivo não existe.
    Lança ConfigEmailErro se faltar algo obrigatório.
    """

    if not ARQUIVO_CONFIG.exists():
        return None

    try:
        dados = json.loads(ARQUIVO_CONFIG.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as erro:
        raise ConfigEmailErro(f"config_email.json inválido: {erro}")

    cfg = {**PADROES, **{k: v for k, v in dados.items() if not k.startswith("_")}}

    for campo in ("destinatarios", "destinatarios_mensal"):
        if isinstance(cfg[campo], str):
            cfg[campo] = [
                e.strip() for e in cfg[campo].replace(";", ",").split(",")
                if e.strip()
            ]

    faltando = [
        campo for campo in ("smtp_servidor", "remetente", "destinatarios")
        if not cfg[campo]
    ]

    if faltando:
        raise ConfigEmailErro(
            "config_email.json: preencha " + ", ".join(faltando)
        )

    return cfg


def enviar_email(cfg, assunto, html, texto, destinatarios=None, anexos=()):
    """
    anexos: [(nome_arquivo, bytes, "tipo/subtipo"), ...]
    destinatarios: se não informado, usa a lista do config (equipe de T.I.)
    """

    msg = EmailMessage()
    msg["Subject"] = assunto
    msg["From"] = cfg["remetente"]
    msg["To"] = ", ".join(destinatarios or cfg["destinatarios"])
    msg.set_content(texto)
    msg.add_alternative(html, subtype="html")

    for nome, conteudo, tipo in anexos:
        principal, sub = tipo.split("/")
        msg.add_attachment(conteudo, maintype=principal, subtype=sub, filename=nome)

    porta = int(cfg["smtp_porta"])
    seguranca = (cfg["seguranca"] or "").lower()
    contexto = ssl.create_default_context()

    if seguranca == "ssl":
        smtp = smtplib.SMTP_SSL(cfg["smtp_servidor"], porta, timeout=30, context=contexto)
    else:
        smtp = smtplib.SMTP(cfg["smtp_servidor"], porta, timeout=30)

    with smtp:
        if seguranca == "starttls":
            smtp.starttls(context=contexto)
        if cfg["usuario"]:
            smtp.login(cfg["usuario"], cfg["senha"])
        smtp.send_message(msg)


# =========================
# REGRAS
# =========================

def nivel_do_toner(pct, cfg):

    if pct is None:
        return None

    if pct <= cfg["toner_critico"]:
        return "critico"

    if pct <= cfg["toner_baixo"]:
        return "baixo"

    return None


def nivel_com_aviso(t, cfg):
    """
    Nível do toner pelo %; quando o cartucho não informa % (nível -3,
    "tem algum"), vale o aviso da própria impressora ("Pouco toner" /
    "Sem toner", lido a cada minuto). Marca t["aviso_impressora"].
    """

    nivel = nivel_do_toner(t["pct"], cfg)
    t["aviso_impressora"] = False
    if nivel is None and t["pct"] is None:
        from services.monitor_consumiveis import aviso_toner
        aviso = aviso_toner(t["id"])
        if aviso in ("baixo", "critico"):
            t["aviso_impressora"] = True
            return aviso
    return nivel


def _aviso_lido(id_):
    from services.monitor_consumiveis import aviso_toner
    return aviso_toner(id_) != "?"


def _pct_txt(t):
    if t["pct"] is None:
        return "aviso da impressora" if t.get("aviso_impressora") else "sem %"
    return f"{'~' if t.get('estimado') else ''}{t['pct']}%"


def _ordem_pct(t):
    return t["pct"] if t["pct"] is not None else -1


def leitura_velha(ultima_coleta):

    if not ultima_coleta:
        return True

    try:
        quando = datetime.strptime(ultima_coleta, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return True

    return datetime.now() - quando > timedelta(days=DIAS_LEITURA_VELHA)


def sugestao_pedido(toners, cfg, dias_horizonte=21):
    """
    {modelo: quantidade} de toners a pedir: impressoras já em nível baixo
    ou com previsão de acabar dentro do horizonte (3 semanas por padrão).
    """

    pedido = {}

    for t in toners:

        precisa = (
            nivel_com_aviso(t, cfg) is not None
            or (t["previsao_dias"] is not None and t["previsao_dias"] <= dias_horizonte)
        )

        if precisa:
            modelo = t["modelo"] or "Modelo desconhecido"
            pedido[modelo] = pedido.get(modelo, 0) + 1

    return dict(sorted(pedido.items(), key=lambda item: (-item[1], item[0])))


# =========================
# MONTAGEM DO E-MAIL
# Layout feito com <table> e estilos inline: é o que funciona igual no
# Gmail, Outlook (inclusive o de desktop) e celular.
# =========================

NOME_SISTEMA = "Central de Impressoras · T.I. Empresa"

COR = {
    "critico": "#d64545",
    "baixo": "#e8833a",
    "atencao": "#d9a521",
    "ok": "#3bb273",
    "neutro": "#8a97a6",
    "texto": "#1f2d3d",
    "suave": "#6b7a8c",
    "linha": "#e6eaf0",
    "fundo": "#eef1f5",
    "trilho": "#e8ecf1",
    "azul": "#1f4e79",
}

NOME_NIVEL = {"critico": "CRÍTICO", "baixo": "BAIXO", None: "ATENÇÃO"}

DIAS_EXTENSO = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
                "sexta-feira", "sábado", "domingo"]

FONTE = "font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;"


def _fmt_data(valor):

    if not valor:
        return "-"

    try:
        return datetime.strptime(valor[:19], "%Y-%m-%d %H:%M:%S").strftime("%d/%m %H:%M")
    except ValueError:
        return valor


def _fmt_previsao(dias):

    if dias is None:
        return "-"

    if dias <= 0:
        return "acabando"

    if dias == 1:
        return "~1 dia"

    return f"~{dias} dias"


def _cor_pct(pct, cfg):

    if pct is None:
        return COR["neutro"]
    if pct <= cfg["toner_critico"]:
        return COR["critico"]
    if pct <= cfg["toner_baixo"]:
        return COR["baixo"]
    if pct <= cfg["toner_atencao"]:
        return COR["atencao"]
    return COR["ok"]


def _barra(pct, cor):
    """Barra de progresso em tabela (funciona no Outlook)."""

    pct = max(0, min(100, pct or 0))

    cheio = (
        f'<td width="{pct}%" height="8" bgcolor="{cor}" '
        f'style="background:{cor};height:8px;font-size:0;line-height:0;">&nbsp;</td>'
        if pct > 0 else ""
    )
    vazio = (
        f'<td height="8" bgcolor="{COR["trilho"]}" '
        f'style="background:{COR["trilho"]};height:8px;font-size:0;line-height:0;">&nbsp;</td>'
        if pct < 100 else ""
    )

    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="border-collapse:collapse;border-radius:4px;overflow:hidden;">'
        f"<tr>{cheio}{vazio}</tr></table>"
    )


def _selo(texto, cor):

    return (
        f'<span style="display:inline-block;padding:3px 9px;border-radius:999px;'
        f'background:{cor};color:#ffffff;font-size:11px;font-weight:700;'
        f'letter-spacing:.4px;">{texto}</span>'
    )


def _titulo_secao(texto, detalhe=""):

    extra = (
        f'<div style="font-size:12px;color:{COR["suave"]};margin-top:2px;">{detalhe}</div>'
        if detalhe else ""
    )

    return f"""
    <tr><td style="padding:26px 32px 10px;">
      <div style="font-size:13px;font-weight:700;color:{COR['texto']};text-transform:uppercase;
                  letter-spacing:.6px;border-left:4px solid {COR['azul']};padding-left:10px;">{texto}</div>
      {extra}
    </td></tr>"""


def _cartao_toner(t, cfg):
    """Uma impressora: nome, setor/modelo, % grande, barra e rodapé."""

    nivel = nivel_com_aviso(t, cfg)
    cor = COR[nivel] if t["aviso_impressora"] else _cor_pct(t["pct"], cfg)
    pct_txt = _pct_txt(t)
    selo = _selo(NOME_NIVEL[nivel], cor) if nivel else ""
    if t["aviso_impressora"]:
        # sem número: texto menor no lugar do % grande
        pct_txt = f'<span style="font-size:13px;">{pct_txt}</span>'
    velho = (
        f' · <span style="color:{COR["baixo"]};">leitura antiga</span>'
        if leitura_velha(t["ultima_coleta"]) else ""
    )

    return f"""
    <tr><td style="padding:6px 32px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
             style="border:1px solid {COR['linha']};border-radius:10px;border-collapse:separate;">
        <tr><td style="padding:14px 16px;">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
            <tr>
              <td style="vertical-align:top;">
                <div style="font-size:15px;font-weight:700;color:{COR['texto']};">{escape(t['nome'])}</div>
                <div style="font-size:12px;color:{COR['suave']};margin-top:2px;">
                  {escape(t['setor'] or '-')} · {escape(t['modelo'] or 'modelo desconhecido')}
                </div>
              </td>
              <td style="vertical-align:top;text-align:right;white-space:nowrap;">
                <div style="font-size:24px;font-weight:800;color:{cor};line-height:1;">{pct_txt}</div>
                <div style="margin-top:6px;">{selo}</div>
              </td>
            </tr>
            <tr><td colspan="2" style="padding-top:10px;">{_barra(t['pct'], cor)}</td></tr>
            <tr><td colspan="2" style="padding-top:8px;font-size:12px;color:{COR['suave']};">
              Previsão para acabar: <b style="color:{COR['texto']};">{_fmt_previsao(t['previsao_dias'])}</b>
              &nbsp;·&nbsp; Última leitura: {_fmt_data(t['ultima_coleta'])}{velho}
            </td></tr>
          </table>
        </td></tr>
      </table>
    </td></tr>"""


def _linha_compacta(nome, detalhe, pct, cor, rotulo, largura_rotulo=58, cor_rotulo=None):
    """Linha simples com barra (listas longas: toners em atenção, kits)."""

    return f"""
    <tr><td style="padding:0 32px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
             style="border-bottom:1px solid {COR['linha']};">
        <tr>
          <td style="padding:10px 0;vertical-align:middle;">
            <div style="font-size:14px;font-weight:600;color:{COR['texto']};">{nome}</div>
            <div style="font-size:12px;color:{COR['suave']};">{detalhe}</div>
          </td>
          <td width="130" style="padding:10px 0 10px 12px;vertical-align:middle;">
            {_barra(pct, cor)}
          </td>
          <td width="{largura_rotulo}" style="padding:10px 0 10px 10px;text-align:right;vertical-align:middle;
                               font-size:15px;font-weight:800;color:{cor_rotulo or cor};white-space:nowrap;">{rotulo}</td>
        </tr>
      </table>
    </td></tr>"""


def _linhas_toners(toners, cfg):

    return "".join(
        _linha_compacta(
            escape(t["nome"]),
            f"{escape(t['setor'] or '-')} · {escape(t['modelo'] or '-')}"
            + (f" · previsão {_fmt_previsao(t['previsao_dias'])}" if t["previsao_dias"] is not None else ""),
            t["pct"],
            COR[nivel_com_aviso(t, cfg)] if t.get("aviso_impressora") else _cor_pct(t["pct"], cfg),
            _pct_txt(t),
            largura_rotulo=58 if t["pct"] is not None else 110,
        )
        for t in toners
    )


def _texto_toners(toners, cfg):

    return "\n".join(
        f"- {t['nome']} ({t['setor']}, {t['modelo'] or '-'}): {_pct_txt(t)} "
        f"{NOME_NIVEL[nivel_com_aviso(t, cfg)]} | previsão: {_fmt_previsao(t['previsao_dias'])}"
        for t in toners
    )


def _bloco_pedido(pedido):
    """Caixa destacada com a sugestão de pedido, por modelo."""

    if not pedido:
        html = f"""
        <tr><td style="padding:4px 32px;">
          <div style="background:#eef7f1;border-radius:10px;padding:14px 16px;font-size:14px;color:#2f7a4f;">
            ✔ Nenhum toner precisa ser pedido agora.
          </div>
        </td></tr>"""
        return html, "Nenhum toner precisa ser pedido agora."

    total = sum(pedido.values())

    linhas = "".join(f"""
          <tr>
            <td style="padding:8px 0;font-size:14px;color:{COR['texto']};border-top:1px solid #d6e4f2;">
              Toner {escape(modelo)}
            </td>
            <td style="padding:8px 0;text-align:right;border-top:1px solid #d6e4f2;">
              <span style="display:inline-block;min-width:34px;text-align:center;padding:3px 10px;border-radius:999px;
                           background:{COR['azul']};color:#ffffff;font-size:13px;font-weight:700;">{qtd}×</span>
            </td>
          </tr>""" for modelo, qtd in pedido.items())

    html = f"""
    <tr><td style="padding:4px 32px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
             style="background:#f2f7fc;border-radius:10px;border-collapse:separate;">
        <tr><td style="padding:14px 18px;">
          <div style="font-size:12px;color:{COR['suave']};margin-bottom:6px;">
            Total: <b style="color:{COR['texto']};">{total} toner(s)</b> · baixo agora ou acabando em até 3 semanas
          </div>
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0">{linhas}</table>
        </td></tr>
      </table>
    </td></tr>"""

    texto = "\n".join(f"- {qtd}x toner para {modelo}" for modelo, qtd in pedido.items())

    return html, texto


def _cartoes_numeros(numeros):
    """Faixa de indicadores: [(valor, rótulo, cor), ...]."""

    largura = 100 // len(numeros)

    celulas = "".join(f"""
          <td width="{largura}%" style="padding:0 4px;">
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
                   style="background:#f6f8fb;border-radius:10px;border-collapse:separate;">
              <tr><td style="padding:14px 6px;text-align:center;">
                <div style="font-size:26px;font-weight:800;color:{cor};line-height:1;">{valor}</div>
                <div style="font-size:11px;color:{COR['suave']};margin-top:6px;text-transform:uppercase;
                            letter-spacing:.4px;">{rotulo}</div>
              </td></tr>
            </table>
          </td>""" for valor, rotulo, cor in numeros)

    return f"""
    <tr><td style="padding:22px 28px 0;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>{celulas}</tr></table>
    </td></tr>"""


VAZIO_TROCAS = ("Ainda sem trocas registradas: o histórico começa na instalação e vai se "
                "formando conforme os toners forem trocados.")


def _grafico_meses(historico, vazio=VAZIO_TROCAS, fmt=str, cor=None, cor_clara="#9db7d3"):
    """Barrinhas verticais por mês (o último mês fica destacado)."""

    cor = cor or COR["azul"]

    if not any(q for _, q in historico):
        return _vazio(vazio)

    maximo = max(q for _, q in historico)

    barras = "".join(f"""
          <td style="vertical-align:bottom;text-align:center;padding:0 6px;">
            <div style="font-size:12px;font-weight:700;color:{COR['texto']};margin-bottom:4px;white-space:nowrap;">{fmt(qtd)}</div>
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
              <tr><td height="{max(3, round(qtd / maximo * 70))}" bgcolor="{cor if i == len(historico) - 1 else cor_clara}"
                      style="background:{cor if i == len(historico) - 1 else cor_clara};
                             border-radius:4px 4px 0 0;font-size:0;line-height:0;">&nbsp;</td></tr>
            </table>
            <div style="font-size:11px;color:{COR['suave']};margin-top:6px;">{mes[5:]}/{mes[2:4]}</div>
          </td>""" for i, (mes, qtd) in enumerate(historico))

    return f"""
    <tr><td style="padding:4px 32px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
        <tr>{barras}</tr>
      </table>
    </td></tr>"""


def _paragrafo(html):

    return f"""
    <tr><td style="padding:22px 32px 0;font-size:14px;line-height:1.6;color:{COR['texto']};">{html}</td></tr>"""


def _vazio(texto):

    return f"""
    <tr><td style="padding:2px 32px;font-size:13px;color:{COR['suave']};">{texto}</td></tr>"""


NOTA_TONER = '"~" = estimado pelas páginas impressas (alguns modelos só informam o toner de 10 em 10%).'


def _envelope(titulo, subtitulo, cor_topo, corpo_html, cfg, previa="",
              botao_texto="Abrir o controle de toner", botao_caminho="/consumiveis", nota=NOTA_TONER):
    """Moldura do e-mail: faixa colorida no topo, conteúdo e rodapé."""

    agora = datetime.now()
    data_extenso = f"{DIAS_EXTENSO[agora.weekday()].capitalize()}, {agora:%d/%m/%Y · %H:%M}"

    botao = ""
    if cfg["endereco_painel"] and botao_texto:
        endereco = escape(cfg["endereco_painel"].rstrip("/"))
        botao = f"""
    <tr><td align="center" style="padding:30px 32px 6px;">
      <table role="presentation" cellpadding="0" cellspacing="0"><tr>
        <td bgcolor="{COR['azul']}" style="border-radius:8px;background:{COR['azul']};">
          <a href="{endereco}{botao_caminho}" target="_blank"
             style="display:inline-block;padding:12px 26px;font-size:14px;font-weight:700;
                    color:#ffffff;text-decoration:none;border-radius:8px;">{botao_texto}</a>
        </td>
      </tr></table>
      <div style="font-size:11px;color:{COR['suave']};margin-top:8px;">Abre só dentro da rede da empresa</div>
    </td></tr>"""

    return f"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(titulo)}</title></head>
<body style="margin:0;padding:0;background:{COR['fundo']};">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;">{escape(previa)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" bgcolor="{COR['fundo']}"
       style="background:{COR['fundo']};{FONTE}">
  <tr><td align="center" style="padding:28px 12px;">
    <table role="presentation" width="640" cellpadding="0" cellspacing="0"
           style="width:100%;max-width:640px;background:#ffffff;border-radius:14px;overflow:hidden;
                  border-collapse:separate;{FONTE}">
      <tr><td bgcolor="{cor_topo}" style="background:{cor_topo};padding:26px 32px 24px;">
        <div style="font-size:11px;font-weight:700;letter-spacing:1.4px;text-transform:uppercase;
                    color:rgba(255,255,255,.78);">🖨️ {NOME_SISTEMA}</div>
        <div style="font-size:24px;font-weight:800;color:#ffffff;margin-top:10px;line-height:1.25;">{escape(titulo)}</div>
        <div style="font-size:13px;color:rgba(255,255,255,.85);margin-top:6px;">{escape(subtitulo)}</div>
      </td></tr>
      {corpo_html}
      {botao}
      <tr><td style="padding:26px 32px 28px;">
        <div style="border-top:1px solid {COR['linha']};padding-top:16px;font-size:11px;line-height:1.6;
                    color:{COR['suave']};text-align:center;">
          {data_extenso}<br>
          E-mail automático da {NOME_SISTEMA}. Os dados são lidos direto das impressoras.
          {"<br>" + nota if nota else ""}
        </div>
      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""


def _nomes(lista, limite=3):

    nomes = [t["nome"] for t in lista]

    if len(nomes) <= limite:
        return ", ".join(nomes)

    return ", ".join(nomes[:limite]) + f" e +{len(nomes) - limite}"


# =========================
# ALERTA (a cada leitura de toner)
# =========================

def verificar_alertas(cfg):
    """
    Manda o e-mail de alerta se alguma impressora piorou de nível desde o
    último aviso. Retorna uma frase pro log.
    """

    toners = situacao_toners()

    novos = []

    for t in toners:

        nivel = nivel_com_aviso(t, cfg)

        if RANK[nivel] > RANK[t["nivel_avisado"]]:
            novos.append((t, nivel))

        # sem %, e a impressora parou de avisar (cartucho trocado): libera
        # o próximo aviso. "?" = ainda não lida desde que a API subiu.
        elif (
            nivel is None
            and t["nivel_avisado"]
            and t["pct"] is None
            and _aviso_lido(t["id"])
        ):
            salvar_nivel_avisado(t["id"], "")

        # Voltou a um nível bom sem a troca ter sido detectada (ex.: cartucho
        # sacudido, ou troca por um usado): libera o aviso de novo. A folga de
        # 15 pontos evita avisar repetido quando o % oscila entre 20 e 30.
        elif (
            nivel is None
            and t["nivel_avisado"]
            and t["pct"] is not None
            and t["pct"] > cfg["toner_baixo"] + 15
        ):
            salvar_nivel_avisado(t["id"], "")

    if not novos:
        return "alerta: nenhum toner novo em nível baixo"

    baixos = sorted(
        [t for t in toners if nivel_com_aviso(t, cfg)],
        key=_ordem_pct
    )

    novos_toners = [t for t, _ in sorted(novos, key=lambda item: _ordem_pct(item[0]))]
    criticos = [t for t, nivel in novos if nivel == "critico"]

    if criticos:
        assunto = f"🔴 Toner crítico: {_nomes(criticos)}"
        titulo = "Toner crítico" if len(criticos) == 1 else f"Toner crítico em {len(criticos)} impressoras"
        cor_topo = COR["critico"]
    else:
        assunto = f"🟠 Toner baixo: {_nomes(novos_toners)}"
        titulo = "Toner baixo" if len(novos) == 1 else f"Toner baixo em {len(novos)} impressoras"
        cor_topo = COR["baixo"]

    subtitulo = "Hora de providenciar o toner com o fornecedor."

    pedido = sugestao_pedido(toners, cfg)
    pedido_html, pedido_texto = _bloco_pedido(pedido)

    outros_baixos = [t for t in baixos if t["id"] not in {n["id"] for n in novos_toners}]

    corpo = (
        _paragrafo(
            f"O toner {'desta impressora' if len(novos) == 1 else 'destas impressoras'} entrou em nível "
            f"<b style='color:{COR['baixo']};'>baixo (até {cfg['toner_baixo']}%)</b> ou "
            f"<b style='color:{COR['critico']};'>crítico (até {cfg['toner_critico']}%)</b>:"
        )
        + "<tr><td style='height:8px;'></td></tr>"
        + "".join(_cartao_toner(t, cfg) for t in novos_toners)
        + _titulo_secao("Sugestão de pedido ao fornecedor")
        + pedido_html
        + (
            _titulo_secao(f"Outras com toner baixo ({len(outros_baixos)})", "Já avisadas antes")
            + _linhas_toners(outros_baixos, cfg)
            if outros_baixos else ""
        )
    )

    texto = (
        f"{titulo}\n\nNovos avisos:\n{_texto_toners(novos_toners, cfg)}\n\n"
        f"Todas com toner baixo agora:\n{_texto_toners(baixos, cfg)}\n\n"
        f"Sugestão de pedido:\n{pedido_texto}\n"
    )

    previa = " · ".join(f"{t['nome']} {_pct_txt(t)}" for t in novos_toners)

    enviar_email(cfg, assunto, _envelope(titulo, subtitulo, cor_topo, corpo, cfg, previa), texto)

    # só marca como avisado depois que o e-mail saiu: se falhar, tenta de
    # novo na próxima leitura
    for t, nivel in novos:
        salvar_nivel_avisado(t["id"], nivel)

    return f"alerta: e-mail enviado ({len(novos)} impressora(s))"


# =========================
# RESUMO SEMANAL
# =========================

def montar_resumo(cfg):
    """(assunto, html, texto) do resumo semanal. Usado também no teste."""

    hoje = date.today()
    inicio_semana = (hoje - timedelta(days=7)).isoformat()
    inicio_mes = hoje.replace(day=1).isoformat()

    toners = situacao_toners()

    trocas_semana = listar_trocas(desde=inicio_semana)
    total_mes = contar_trocas(inicio_mes)
    historico_meses = trocas_por_mes(6)

    pedido = sugestao_pedido(toners, cfg)
    pedido_html, pedido_texto = _bloco_pedido(pedido)

    # trocas da semana
    if trocas_semana:
        trocas_html = "".join(f"""
    <tr><td style="padding:0 32px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-bottom:1px solid {COR['linha']};">
        <tr>
          <td width="92" style="padding:10px 0;font-size:12px;color:{COR['suave']};white-space:nowrap;">{_fmt_data(data)}</td>
          <td style="padding:10px 0;">
            <div style="font-size:14px;font-weight:600;color:{COR['texto']};">{escape(nome)}</div>
            <div style="font-size:12px;color:{COR['suave']};">{escape(setor or '-')} · {escape(modelo or '-')}</div>
          </td>
          <td style="padding:10px 0;text-align:right;">{_selo('MANUAL', COR['neutro']) if origem == 'manual' else _selo('TROCADO', COR['ok'])}</td>
        </tr>
      </table>
    </td></tr>""" for _, data, nome, setor, modelo, _, _, origem in trocas_semana)
        trocas_texto = "\n".join(
            f"- {_fmt_data(data)} {nome} ({setor}, {modelo or '-'})"
            for _, data, nome, setor, modelo, _, _, _ in trocas_semana
        )
    else:
        trocas_html = _vazio("Nenhuma troca de toner nos últimos 7 dias.")
        trocas_texto = "Nenhuma troca nos últimos 7 dias."

    # nível de todas as impressoras, da mais vazia pra mais cheia
    com_leitura = sorted([t for t in toners if t["pct"] is not None], key=lambda t: t["pct"])
    sem_leitura = sorted(t["nome"] for t in toners if t["pct"] is None)

    todos_html = _linhas_toners(com_leitura, cfg)
    if sem_leitura:
        todos_html += _vazio("Sem leitura de toner: " + ", ".join(escape(n) for n in sem_leitura))
    todos_texto = _texto_toners(com_leitura, cfg) + (
        f"\nSem leitura de toner: {', '.join(sem_leitura)}" if sem_leitura else ""
    )

    # cilindros / kits de manutenção / fusores no fim da vida (lidos por SNMP)
    outros = [
        linha for linha in listar_outros_consumiveis()
        if linha[5] is not None and linha[5] <= cfg["toner_baixo"]
    ]

    if outros:
        outros_html = "".join(
            _linha_compacta(
                escape(nome),
                f"{escape(descricao or tipo)} · {escape(setor or '-')} · {escape(modelo or '-')}",
                pct, _cor_pct(pct, cfg), f"{pct}%"
            )
            for nome, setor, modelo, tipo, descricao, pct, _ in outros
        )
        outros_texto = "\n".join(
            f"- {nome} ({setor}, {modelo or '-'}): {descricao or tipo} em {pct}%"
            for nome, setor, modelo, tipo, descricao, pct, _ in outros
        )
    else:
        outros_html = _vazio(f"Nenhum cilindro ou kit abaixo de {cfg['toner_baixo']}%.")
        outros_texto = "Nenhum."

    n_baixos = sum(1 for t in toners if nivel_do_toner(t["pct"], cfg))
    n_pedir = sum(pedido.values())

    assunto = (
        f"📊 Relatório semanal de toner: {n_baixos} com toner baixo, "
        f"{n_pedir} para pedir"
    )

    inicio_fmt = (hoje - timedelta(days=7)).strftime("%d/%m")

    corpo = (
        _cartoes_numeros([
            (n_pedir, "Para pedir", COR["azul"]),
            (n_baixos, "Toner baixo", COR["baixo"] if n_baixos else COR["ok"]),
            (len(trocas_semana), "Trocas 7 dias", COR["texto"]),
            (total_mes, "Trocas no mês", COR["texto"]),
        ])
        + _titulo_secao("Sugestão de pedido ao fornecedor")
        + pedido_html
        + _titulo_secao(f"Nível de toner de todas as impressoras ({len(com_leitura)})", "Da mais vazia pra mais cheia")
        + todos_html
        + _titulo_secao(f"Cilindros e kits de manutenção ({len(outros)})", f"Abaixo de {cfg['toner_baixo']}% de vida útil")
        + outros_html
        + _titulo_secao(f"Trocas da semana ({len(trocas_semana)})")
        + trocas_html
        + _titulo_secao("Trocas por mês", "Últimos 6 meses")
        + _grafico_meses(historico_meses)
    )

    texto = (
        f"Relatório semanal de toner\n\n"
        f"Para pedir: {n_pedir} | Toner baixo: {n_baixos} | "
        f"Trocas nos últimos 7 dias: {len(trocas_semana)} | neste mês: {total_mes}\n\n"
        f"Sugestão de pedido:\n{pedido_texto}\n\n"
        f"Nível de toner de todas as impressoras:\n{todos_texto}\n\n"
        f"Cilindros e kits abaixo de {cfg['toner_baixo']}%:\n{outros_texto}\n\n"
        f"Trocas da semana:\n{trocas_texto}\n\n"
        "Trocas por mês: " + ", ".join(f"{m}: {q}" for m, q in historico_meses) + "\n"
    )

    html = _envelope(
        "Relatório semanal de toner",
        f"Semana de {inicio_fmt} a {hoje:%d/%m} · níveis, o que pedir e o que foi trocado",
        COR["azul"],
        corpo,
        cfg,
        previa=f"{n_pedir} toner(s) para pedir · {n_baixos} com toner baixo · {len(trocas_semana)} troca(s) na semana",
    )

    return assunto, html, texto


def resumo_semanal(cfg):

    if not cfg["resumo_semanal"]:
        return "resumo: desligado no config_email.json"

    hoje = date.today()

    dia = (cfg["resumo_semanal_dia"] or "").lower()
    dia = dia.replace("ç", "c").replace("á", "a").replace("-feira", "").strip()

    if dia not in DIAS_SEMANA or DIAS_SEMANA.index(dia) != hoje.weekday():
        return "resumo: hoje não é dia do resumo"

    ano, semana, _ = hoje.isocalendar()
    referencia = f"{ano}-S{semana:02d}"

    if envio_ja_feito("resumo_semanal", referencia):
        return "resumo: já enviado esta semana"

    assunto, html, texto = montar_resumo(cfg)

    enviar_email(cfg, assunto, html, texto)

    marcar_envio("resumo_semanal", referencia)

    return "resumo: e-mail enviado"


# =========================
# RELATÓRIO MENSAL DE IMPRESSÃO
# Sai no começo de cada mês (primeira coleta dos dias 1 a 7, normalmente
# dia 1 às 08h) com o fechamento do mês anterior.
# =========================

MESES_PT = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
            "agosto", "setembro", "outubro", "novembro", "dezembro"]

COR_MENSAL = "#0f766e"


def _fmt_num(n):

    return f"{n:,}".replace(",", ".")


def _mes_anterior(ano_mes):

    ano, mes = int(ano_mes[:4]), int(ano_mes[5:7])
    mes -= 1
    if mes == 0:
        ano, mes = ano - 1, 12
    return f"{ano:04d}-{mes:02d}"


def _mes_seguinte(ano_mes):

    ano, mes = int(ano_mes[:4]), int(ano_mes[5:7])
    mes += 1
    if mes == 13:
        ano, mes = ano + 1, 1
    return f"{ano:04d}-{mes:02d}"


def _nome_mes(ano_mes, com_ano=True):

    nome = MESES_PT[int(ano_mes[5:7]) - 1]
    return f"{nome}/{ano_mes[:4]}" if com_ano else nome


def _dias_uteis(ano_mes):
    """Dias de segunda a sexta do mês (até hoje, se for o mês corrente)."""

    import calendar

    ano, mes = int(ano_mes[:4]), int(ano_mes[5:7])
    ultimo = calendar.monthrange(ano, mes)[1]

    hoje = date.today()
    if (hoje.year, hoje.month) == (ano, mes):
        ultimo = hoje.day

    return sum(1 for d in range(1, ultimo + 1) if date(ano, mes, d).weekday() < 5)


def _variacao(atual, anterior):
    """(texto, cor) da comparação com o mês anterior."""

    if not anterior:
        return None, None

    pct = round((atual - anterior) / anterior * 100)

    if pct > 0:
        return f"▲ {pct}%", COR["baixo"]      # imprimiu mais = mais custo
    if pct < 0:
        return f"▼ {abs(pct)}%", COR["ok"]
    return "= 0%", COR["suave"]


def _total_mes(ano_mes):

    return sum(linha[3] for linha in relatorio_impressoras_mes(ano_mes))


def _dados_mes(cfg, ano_mes):
    """Tudo que o relatório mensal (e-mail e planilha) precisa."""

    inicio_fim = contadores_inicio_fim(ano_mes)

    conn = conectar()
    cadastro = conn.execute("""
        SELECT id, nome, setor, ip, modelo, serial
        FROM impressoras ORDER BY nome
    """).fetchall()
    conn.close()

    toner_atual = {t["id"]: t for t in situacao_toners()}

    proximo = _mes_seguinte(ano_mes)
    trocas = [
        t for t in listar_trocas(desde=f"{ano_mes}-01")
        if t[1] < f"{proximo}-01"
    ]
    trocas_por_nome = {}
    for _, _, nome, _, _, _, _, _ in trocas:
        trocas_por_nome[nome] = trocas_por_nome.get(nome, 0) + 1

    trocas_por_modelo = {}
    for _, _, _, _, modelo, _, _, _ in trocas:
        chave = modelo or "Modelo desconhecido"
        trocas_por_modelo[chave] = trocas_por_modelo.get(chave, 0) + 1

    linhas = []
    for id_, nome, setor, ip, modelo, serial in cadastro:
        inicio, fim = inicio_fim.get(id_, (None, None))
        paginas = (fim - inicio) if inicio is not None and fim - inicio > 0 else 0
        t = toner_atual.get(id_, {})
        linhas.append({
            "nome": nome, "setor": setor, "ip": ip, "modelo": modelo, "serial": serial,
            "inicial": inicio, "final": fim, "paginas": paginas,
            "trocas": trocas_por_nome.get(nome, 0),
            "toner": t.get("pct"), "toner_estimado": t.get("estimado"),
        })

    return linhas, trocas, trocas_por_modelo


def _planilha_mensal(linhas, ano_mes):
    """CSV (abre direto no Excel: separador ; e acentos em UTF-8 com BOM)."""

    import csv
    import io

    saida = io.StringIO()
    w = csv.writer(saida, delimiter=";", lineterminator="\r\n")
    w.writerow(["Mês", "Impressora", "Setor", "Modelo", "Nº de série", "IP",
                "Contador inicial", "Contador final", "Páginas no mês",
                "Toners trocados", "Toner atual (%)"])
    for l in linhas:
        w.writerow([
            ano_mes, l["nome"], l["setor"] or "", l["modelo"] or "", l["serial"] or "", l["ip"],
            l["inicial"] if l["inicial"] is not None else "",
            l["final"] if l["final"] is not None else "",
            l["paginas"], l["trocas"],
            l["toner"] if l["toner"] is not None else "",
        ])
    w.writerow([])
    w.writerow(["", "TOTAL", "", "", "", "", "", "",
                sum(l["paginas"] for l in linhas), sum(l["trocas"] for l in linhas), ""])

    return saida.getvalue().encode("utf-8-sig")


def montar_relatorio_mensal(cfg, ano_mes):
    """
    (assunto, html, texto, anexos) do relatório mensal pro fornecedor:
    contador inicial/final e páginas por impressora (com nº de série),
    toners trocados, consumíveis que precisam de reposição e planilha.
    """

    anterior = _mes_anterior(ano_mes)

    linhas, trocas, trocas_por_modelo = _dados_mes(cfg, ano_mes)
    do_anterior = {nome: pag for nome, _, _, pag in relatorio_impressoras_mes(anterior)}

    total = sum(l["paginas"] for l in linhas)
    total_ant = sum(do_anterior.values())
    ativas = [l for l in linhas if l["paginas"] > 0]
    sem_impressao = [l for l in linhas if l["paginas"] == 0]

    var_txt, var_cor = _variacao(total, total_ant)

    toners = situacao_toners()
    pedido = sugestao_pedido(toners, cfg)
    pedido_html, pedido_texto = _bloco_pedido(pedido)

    kits = [
        linha for linha in listar_outros_consumiveis()
        if linha[5] is not None and linha[5] <= cfg["toner_baixo"]
    ]

    meses_tendencia = [ano_mes]
    for _ in range(5):
        meses_tendencia.insert(0, _mes_anterior(meses_tendencia[0]))
    tendencia = [(m, _total_mes(m)) for m in meses_tendencia]

    aviso = ""
    if anterior not in meses_disponiveis():
        aviso = (
            f"⚠ Em {_nome_mes(anterior, False)} o sistema não fez coletas, então as páginas "
            f"impressas naquele mês entram no total de {_nome_mes(ano_mes, False)}."
        )

    # ---------- HTML ----------
    corpo = _cartoes_numeros([
        (_fmt_num(total), "Páginas no mês", COR_MENSAL),
        (var_txt or "-", f"vs {_nome_mes(anterior, False)}", var_cor or COR["suave"]),
        (len(trocas), "Toners trocados", COR["texto"]),
        (len(ativas), "Impressoras ativas", COR["texto"]),
    ])

    if aviso:
        corpo += f"""
    <tr><td style="padding:16px 32px 0;">
      <div style="background:#fff7ea;border-radius:10px;padding:12px 16px;font-size:13px;color:#8a5a12;">{aviso}</div>
    </td></tr>"""

    # contadores por impressora
    corpo += _titulo_secao(
        f"Contadores por impressora ({len(ativas)})",
        "Contador no início e no fim do mês · planilha completa em anexo"
    )
    if ativas:
        maior = max(l["paginas"] for l in ativas)
        corpo += "".join(
            _linha_compacta(
                escape(l["nome"]),
                f"{escape(l['modelo'] or '-')} · série {escape(l['serial'] or '-')}<br>"
                f"{escape(l['setor'] or '-')} · contador {_fmt_num(l['inicial'])} → {_fmt_num(l['final'])}",
                round(l["paginas"] / maior * 100), "#5fa8a0", _fmt_num(l["paginas"]),
                largura_rotulo=80, cor_rotulo=COR["texto"],
            )
            for l in sorted(ativas, key=lambda l: -l["paginas"])
        )
    else:
        corpo += _vazio("Nenhuma impressão registrada no mês.")

    if sem_impressao:
        corpo += _vazio(
            "<br><b>Sem impressões registradas no mês:</b> "
            + ", ".join(escape(l["nome"]) for l in sem_impressao)
        )

    # toners trocados
    corpo += _titulo_secao(f"Toners trocados no mês ({len(trocas)})")
    if trocas:
        corpo += "".join(
            _linha_compacta(
                f"{qtd}× toner {escape(modelo)}", "", 100, COR_MENSAL, f"{qtd}",
                cor_rotulo=COR["texto"],
            )
            for modelo, qtd in sorted(trocas_por_modelo.items(), key=lambda i: -i[1])
        )
        corpo += _vazio(
            "Impressoras: " + ", ".join(
                f"{escape(nome)} ({_fmt_data(data)[:5]})"
                for _, data, nome, _, _, _, _, _ in sorted(trocas, key=lambda t: t[1])
            )
        )
    else:
        corpo += _vazio("Nenhuma troca de toner registrada no mês (o controle de trocas começa na instalação).")

    # reposição
    corpo += _titulo_secao("Toners para reposição", "Toner baixo agora ou com previsão de acabar em até 3 semanas")
    corpo += pedido_html

    if kits:
        corpo += _titulo_secao(f"Kits de manutenção e cilindros no fim da vida útil ({len(kits)})")
        corpo += "".join(
            _linha_compacta(
                escape(nome),
                f"{escape(descricao or tipo)} · {escape(modelo or '-')}",
                pct, _cor_pct(pct, cfg), f"{pct}%"
            )
            for nome, setor, modelo, tipo, descricao, pct, _ in kits
        )

    # tendência
    corpo += _titulo_secao("Últimos 6 meses", "Total de páginas por mês")
    corpo += _grafico_meses(
        tendencia,
        vazio="Ainda sem histórico suficiente.",
        fmt=lambda n: f"{n / 1000:.1f}k".replace(".", ",") if n >= 1000 else str(n),
        cor=COR_MENSAL, cor_clara="#9fd3cc",
    )

    corpo += f"""
    <tr><td style="padding:18px 32px 0;font-size:11px;color:{COR['suave']};line-height:1.5;">
      Contagem pelo contador de páginas de cada impressora (impressões). Em frente e verso,
      cada folha conta como 2 páginas. Contador inicial = última leitura antes do mês;
      final = última leitura do mês.
    </td></tr>"""

    titulo = f"Relatório mensal de impressão · {_nome_mes(ano_mes).capitalize()}"
    subtitulo = (
        f"Empresa · {_fmt_num(total)} páginas em {len(ativas)} impressora(s)"
        + (f" · {var_txt} em relação a {_nome_mes(anterior, False)}" if var_txt else "")
    )

    html = _envelope(
        titulo, subtitulo, COR_MENSAL, corpo, cfg,
        botao_texto=None, nota="",
        previa=f"{_fmt_num(total)} páginas · {len(trocas)} toner(s) trocado(s) · planilha em anexo",
    )

    assunto = f"📄 Relatório mensal de impressão · {_nome_mes(ano_mes)}: {_fmt_num(total)} páginas"

    # ---------- TEXTO ----------
    texto = (
        f"{titulo}\n\n"
        f"Total: {_fmt_num(total)} páginas"
        + (f" ({var_txt} vs {_nome_mes(anterior, False)}: {_fmt_num(total_ant)})" if var_txt else "")
        + f"\nToners trocados: {len(trocas)} | Impressoras ativas: {len(ativas)}\n"
        + (f"\n{aviso}\n" if aviso else "")
        + "\nContadores por impressora (inicial -> final = páginas):\n"
        + "\n".join(
            f"- {l['nome']} ({l['modelo'] or '-'}, série {l['serial'] or '-'}): "
            f"{_fmt_num(l['inicial'])} -> {_fmt_num(l['final'])} = {_fmt_num(l['paginas'])}"
            for l in sorted(ativas, key=lambda l: -l["paginas"])
        )
        + "\n\nToners trocados no mês:\n"
        + ("\n".join(f"- {q}x toner {m}" for m, q in trocas_por_modelo.items()) or "Nenhum.")
        + f"\n\nToners para reposição:\n{pedido_texto}\n"
        + "\nPlanilha completa em anexo.\n"
    )

    anexos = [(
        f"relatorio_impressao_{ano_mes}.csv",
        _planilha_mensal(linhas, ano_mes),
        "text/csv",
    )]

    return assunto, html, texto, anexos


def destinatarios_mensal(cfg):
    """Fornecedor + equipe de T.I. (que recebe uma cópia), sem repetir."""

    lista = []
    for email in list(cfg["destinatarios_mensal"]) + list(cfg["destinatarios"]):
        if email.lower() not in [e.lower() for e in lista]:
            lista.append(email)
    return lista


def relatorio_mensal(cfg):
    """Manda o fechamento do mês anterior, uma vez, na primeira semana do mês."""

    if not cfg["relatorio_mensal"]:
        return "mensal: desligado no config_email.json"

    hoje = date.today()

    # só na primeira semana: se o PC ficar desligado no dia 1, sai assim que
    # voltar; e ligar o sistema no meio do mês não dispara o do mês passado
    if hoje.day > 7:
        return "mensal: fora da primeira semana do mês"

    referencia = _mes_anterior(hoje.strftime("%Y-%m"))

    if envio_ja_feito("relatorio_mensal", referencia):
        return "mensal: já enviado"

    assunto, html, texto, anexos = montar_relatorio_mensal(cfg, referencia)

    enviar_email(cfg, assunto, html, texto, destinatarios=destinatarios_mensal(cfg), anexos=anexos)

    marcar_envio("relatorio_mensal", referencia)

    return f"mensal: e-mail de {referencia} enviado"


# =========================
# ENTRADA (chamada pelo coletar_agora.py)
# =========================

def processar(resumo=True):
    """
    Roda alerta (+ resumo semanal, se resumo=True). Nunca lança exceção:
    devolve as frases pro log, pra uma falha de e-mail não atrapalhar a
    coleta. O monitor de 1 em 1 minuto chama com resumo=False; o resumo
    sai só pela coleta das 08h (coletar_agora.py).
    """

    try:
        cfg = carregar_config()
    except ConfigEmailErro as erro:
        return [f"ERRO {erro}"]

    if cfg is None:
        return ["e-mail não configurado (falta config_email.json)"]

    if not cfg["ativo"]:
        return ["e-mail desativado no config_email.json"]

    resultados = []

    etapas = (verificar_alertas, resumo_semanal, relatorio_mensal) if resumo else (verificar_alertas,)

    for etapa in etapas:
        try:
            resultados.append(etapa(cfg))
        except Exception as erro:
            resultados.append(f"ERRO em {etapa.__name__}: {type(erro).__name__}: {erro}")

    return resultados
