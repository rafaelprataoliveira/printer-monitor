"""Situação ao vivo das impressoras (SNMP): toner e erros sem bit (fusor)."""

from services import snmp
from services.ocorrencias import ajustar_gravidade, critica, tipo_problema


class _SessaoFalsa:
    """Responde GETNEXT a partir de um dicionário {oid: valor}."""

    dados = {}

    def __init__(self, ip):
        self.oids = sorted(self.dados, key=lambda o: [int(x) for x in o.split(".")])

    def fechar(self):
        pass

    def getnext(self, oid, bruto=False):
        chave = [int(x) for x in oid.split(".")]
        for o in self.oids:
            if [int(x) for x in o.split(".")] > chave:
                return o, self.dados[o]
        return None, None

    def coluna(self, base, limite=20):
        return {int(o.split(".")[-1]): v for o, v in self.dados.items() if o.startswith(base + ".")}


def _impressora(monkeypatch, bits=b"\x00\x00", dispositivo=2, alertas=()):
    dados = {
        snmp.OID_CONTADOR + ".1": 1000,
        snmp.OID_STATUS + ".1": 3,
        snmp.OID_ERROS + ".1": bits,
        snmp.OID_DISPOSITIVO + ".1": dispositivo,
        "1.3.6.1.2.1.43.99.1": 0,       # algo depois da tabela de alertas
    }
    for i, (texto, gravidade) in enumerate(alertas, start=1):
        dados[f"{snmp.OID_ALERTA_TEXTO}.{i}"] = texto.encode("utf-8")
        dados[f"{snmp.OID_ALERTA_GRAVIDADE}.{i}"] = gravidade
    monkeypatch.setattr(_SessaoFalsa, "dados", dados)
    monkeypatch.setattr(snmp, "Sessao", _SessaoFalsa)
    return snmp.ler_estado("1.2.3.4")


def test_sem_problema(monkeypatch):
    assert _impressora(monkeypatch)["avisos"] == []


def test_toner_baixo_da_impressora_aparece(monkeypatch):
    leitura = _impressora(monkeypatch, bits=b"\x20\x00", alertas=[("Pouco toner", 4)])
    assert leitura["avisos"] == [{"texto": "Pouco toner", "gravidade": "atencao"}]
    assert tipo_problema("Pouco toner") == tipo_problema("Toner Low") == "Toner baixo"


def test_sem_toner_e_critico(monkeypatch):
    leitura = _impressora(monkeypatch, bits=b"\x10\x00")
    assert leitura["avisos"] == [{"texto": "Sem toner", "gravidade": "critico"}]


def test_erro_de_fusor_sem_bit_ligado(monkeypatch):
    leitura = _impressora(monkeypatch, alertas=[("920.01 Erro de serviço do fusor", 3)])
    assert leitura["avisos"] == [{"texto": "920.01 Erro de serviço do fusor", "gravidade": "critico"}]
    av = ajustar_gravidade(leitura["avisos"])
    assert critica({"gravidade": av[0]["gravidade"], "tipo": tipo_problema(av[0]["texto"])})
    assert tipo_problema("920.01 Erro de serviço do fusor") == "Fusor"


def test_parada_sem_texto_avisa(monkeypatch):
    leitura = _impressora(monkeypatch, dispositivo=5)
    assert leitura["gravidade"] == "critico"
    assert leitura["avisos"][0]["texto"].startswith("Impressora parada")


def test_fusor_mesmo_falando_em_manutencao():
    assert tipo_problema("Fusor: manutenção necessária") == "Fusor"
    assert tipo_problema("Manutenção de rotina necessária") == "Manutenção"


def test_email_inclui_toner_baixo_avisado_pela_impressora(monkeypatch):
    from services import alertas_toner, monitor_consumiveis as monitor

    t = {"id": 77, "nome": "ADM-01", "setor": "Administrativo", "modelo": "Lexmark MS8000",
         "pct": None, "estimado": None, "previsao_dias": None, "ultima_coleta": None,
         "nivel_avisado": None}
    monkeypatch.setattr(alertas_toner, "situacao_toners", lambda: [dict(t)])
    monkeypatch.setitem(monitor.situacao, 77, {"avisos": [{"texto": "Pouco toner", "gravidade": "atencao"}]})
    monkeypatch.setattr(monitor, "situacao_lida", {77})
    enviados, avisados = [], []
    monkeypatch.setattr(alertas_toner, "enviar_email", lambda cfg, assunto, html, texto: enviados.append((assunto, texto)))
    monkeypatch.setattr(alertas_toner, "salvar_nivel_avisado", lambda id_, nivel: avisados.append((id_, nivel)))

    frase = alertas_toner.verificar_alertas(dict(alertas_toner.PADROES))

    assert "enviado" in frase
    assert "ADM-01" in enviados[0][0] and "aviso da impressora" in enviados[0][1]
    assert avisados == [(77, "baixo")]


def test_email_nao_avisa_antes_de_ler_a_impressora(monkeypatch):
    from services import alertas_toner, monitor_consumiveis as monitor

    t = {"id": 78, "nome": "X", "setor": "", "modelo": "", "pct": None, "estimado": None,
         "previsao_dias": None, "ultima_coleta": None, "nivel_avisado": "baixo"}
    monkeypatch.setattr(alertas_toner, "situacao_toners", lambda: [dict(t)])
    monkeypatch.setattr(monitor, "situacao_lida", set())
    avisados = []
    monkeypatch.setattr(alertas_toner, "salvar_nivel_avisado", lambda id_, nivel: avisados.append((id_, nivel)))

    assert "nenhum" in alertas_toner.verificar_alertas(dict(alertas_toner.PADROES))
    assert avisados == []       # não rearma sem saber (o painel acabou de subir)
