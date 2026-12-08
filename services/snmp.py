"""
Leitura de consumíveis por SNMP (Printer-MIB, RFC 3805), sem dependências:
o protocolo é implementado aqui mesmo, só com socket (SNMP v1, GETNEXT).

Por que SNMP: responde em milissegundos (a leitura pela página web abre um
navegador e leva ~20s por impressora), então dá pra ler os consumíveis a
cada 15 minutos sem pesar nada. A página web continua como reserva pras
impressoras que não respondem por SNMP.
"""

import socket

# Comunidade de leitura. "public" é o padrão de fábrica da Lexmark; se a
# empresa usar outra, troque aqui.
COMUNIDADE = b"public"

TIMEOUT = 2.0
TENTATIVAS = 2

# prtMarkerSuppliesTable
OID_SUPRIMENTOS = "1.3.6.1.2.1.43.11.1.1"   # + .coluna.1.índice
COL_TIPO = 5        # 3 = toner
COL_DESCRICAO = 6
COL_UNIDADE = 7     # 7 = impressões (páginas), 19 = percentual
COL_MAXIMO = 8
COL_NIVEL = 9       # -2 = desconhecido, -3 = "tem algum" (sem número)

# sysDescr: "Lexmark <modelo> version ..." (modelo)
OID_DESCRICAO = "1.3.6.1.2.1.1.1"

# prtGeneralSerialNumber: número de série
OID_SERIAL = "1.3.6.1.2.1.43.5.1.1.17"

# prtMarkerLifeCount: contador de páginas do mecanismo
OID_CONTADOR = "1.3.6.1.2.1.43.10.2.1.4.1"


class SnmpErro(Exception):
    pass


# =========================
# CODIFICAÇÃO BER (o mínimo pra GETNEXT)
# =========================

def _len(n):
    if n < 128:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tipo, valor):
    return bytes([tipo]) + _len(len(valor)) + valor


def _int(i):
    return _tlv(0x02, i.to_bytes(max(1, (i.bit_length() + 8) // 8), "big", signed=True))


def _oid(oid):
    partes = [int(x) for x in oid.split(".")]
    saida = bytes([40 * partes[0] + partes[1]])
    for n in partes[2:]:
        grupo = [n & 0x7F]
        n >>= 7
        while n:
            grupo.insert(0, 0x80 | (n & 0x7F))
            n >>= 7
        saida += bytes(grupo)
    return _tlv(0x06, saida)


def _ler(b, i):
    tipo = b[i]
    tamanho = b[i + 1]
    i += 2
    if tamanho & 0x80:
        k = tamanho & 0x7F
        tamanho = int.from_bytes(b[i:i + k], "big")
        i += k
    return tipo, b[i:i + tamanho], i + tamanho


def _oid_texto(v):
    partes = [v[0] // 40, v[0] % 40]
    n = 0
    for c in v[1:]:
        n = (n << 7) | (c & 0x7F)
        if not c & 0x80:
            partes.append(n)
            n = 0
    return ".".join(map(str, partes))


def _valor(tipo, v):
    # INTEGER, Counter32, Gauge32
    if tipo in (0x02, 0x41, 0x42):
        return int.from_bytes(v, "big", signed=(tipo == 0x02))
    if tipo == 0x04:
        # as Lexmark mandam os textos em cp850 ("Kit manutenção")
        return v.decode("cp850", "replace").strip("\x00").strip()
    return None


# =========================
# CLIENTE
# =========================

class Sessao:

    def __init__(self, ip):
        self.ip = ip
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.settimeout(TIMEOUT)
        self.req_id = 0

    def fechar(self):
        self.sock.close()

    def getnext(self, oid, bruto=False):

        self.req_id += 1

        varbind = _tlv(0x30, _tlv(0x30, _oid(oid) + b"\x05\x00"))
        pdu = _tlv(0xA1, _int(self.req_id) + _int(0) + _int(0) + varbind)
        msg = _tlv(0x30, _int(0) + _tlv(0x04, COMUNIDADE) + pdu)

        for _ in range(TENTATIVAS):
            try:
                self.sock.sendto(msg, (self.ip, 161))
                dados = self.sock.recv(65535)
                break
            except socket.timeout:
                continue
        else:
            raise SnmpErro("sem resposta SNMP")

        try:
            _, seq, _ = _ler(dados, 0)
            i = 0
            _, _, i = _ler(seq, i)          # versão
            _, _, i = _ler(seq, i)          # comunidade
            _, pdu, _ = _ler(seq, i)
            j = 0
            _, _, j = _ler(pdu, j)          # request id
            _, erro, j = _ler(pdu, j)       # error status
            _, _, j = _ler(pdu, j)          # error index
            if int.from_bytes(erro, "big"):
                return None, None           # fim da MIB (noSuchName)
            _, lista, _ = _ler(pdu, j)
            _, vb, _ = _ler(lista, 0)
            _, o, k = _ler(vb, 0)
            tipo, v, _ = _ler(vb, k)
        except (IndexError, ValueError) as erro:
            raise SnmpErro(f"resposta SNMP inválida: {erro}")

        return _oid_texto(o), (bytes(v) if bruto else _valor(tipo, v))

    def coluna(self, base, limite=20):
        """{índice_final: valor} de uma coluna da tabela."""

        resultado = {}
        oid = base

        for _ in range(limite):
            oid, valor = self.getnext(oid)
            if oid is None or not oid.startswith(base + "."):
                break
            resultado[int(oid.split(".")[-1])] = valor

        return resultado


def classificar(descricao, tipo):
    """toner / cilindro / kit / fusor / outro, pelo texto (PT e EN)."""

    d = (descricao or "").lower()

    if "toner" in d and "resíd" not in d and "waste" not in d:
        return "toner"
    if tipo == 3:
        return "toner"
    if any(p in d for p in ("cilindro", "fotocondutor", "imagem", "photoconductor", "drum", "imaging")):
        return "cilindro"
    if "kit" in d or "manut" in d or "maintenance" in d:
        return "kit"
    if "fus" in d:
        return "fusor"
    return "outro"


def ler_contador(ip):
    """
    Só o contador de páginas (1 pacote de ida e volta). Retorna int, ou
    lança SnmpErro se não responder / não informar.
    """

    s = Sessao(ip)

    try:
        oid, valor = s.getnext(OID_CONTADOR)
    finally:
        s.fechar()

    if not oid or not oid.startswith(OID_CONTADOR + ".") or not isinstance(valor, int):
        raise SnmpErro("SNMP não informa o contador (desligado ou com acesso restrito)")

    return valor


def ler_consumiveis(ip):
    """
    Lê os suprimentos de uma impressora. Retorna:
      {"contador": int|None, "serial": str|None,
       "itens": [{"indice", "tipo", "descricao", "nivel", "maximo",
                  "unidade", "pct"}, ...]}
    Lança SnmpErro se a impressora não responder ou não informar os
    suprimentos (SNMP desligado ou com acesso restrito).
    """

    s = Sessao(ip)

    try:
        descricoes = s.coluna(f"{OID_SUPRIMENTOS}.{COL_DESCRICAO}.1")

        if not descricoes:
            raise SnmpErro("SNMP não informa suprimentos (desligado ou com acesso restrito)")

        tipos = s.coluna(f"{OID_SUPRIMENTOS}.{COL_TIPO}.1")
        unidades = s.coluna(f"{OID_SUPRIMENTOS}.{COL_UNIDADE}.1")
        maximos = s.coluna(f"{OID_SUPRIMENTOS}.{COL_MAXIMO}.1")
        niveis = s.coluna(f"{OID_SUPRIMENTOS}.{COL_NIVEL}.1")

        modelo = None
        try:
            oid, valor = s.getnext(OID_DESCRICAO)
            if isinstance(valor, str):
                import re
                m = re.search(r"Lexmark[ \t]+[A-Za-z0-9\-]+", valor)
                if m:
                    modelo = m.group(0)
        except SnmpErro:
            pass

        serial = None
        try:
            oid, valor = s.getnext(OID_SERIAL)
            if oid and oid.startswith(OID_SERIAL + ".") and isinstance(valor, str) and valor:
                serial = valor
        except SnmpErro:
            pass

        contador = None
        try:
            oid, valor = s.getnext(OID_CONTADOR)
            if oid and oid.startswith(OID_CONTADOR) and isinstance(valor, int):
                contador = valor
        except SnmpErro:
            pass

        # bits de erro: dizem se a impressora acha mesmo que o toner acabou
        bits = None
        try:
            oid, valor = s.getnext(OID_ERROS, bruto=True)
            if oid and oid.startswith(OID_ERROS + "."):
                bits = valor or b""
        except SnmpErro:
            pass

    finally:
        s.fechar()

    itens = []

    for indice, descricao in sorted(descricoes.items()):

        nivel = niveis.get(indice)
        maximo = maximos.get(indice)

        pct = None
        if isinstance(nivel, int) and isinstance(maximo, int) and maximo > 0 and nivel >= 0:
            pct = max(0, min(100, round(100 * nivel / maximo)))

        itens.append({
            "indice": indice,
            "tipo": classificar(descricao, tipos.get(indice)),
            "descricao": descricao,
            "nivel": nivel,
            "maximo": maximo,
            "unidade": unidades.get(indice),
            "pct": pct,
        })

    # Cartucho que não informa o nível (remanufaturado/recarregado, chip não
    # reconhecido): a Lexmark manda nível 0 mas imprime normal e NÃO liga o
    # aviso de toner baixo/sem toner — na página dela a barra fica vazia,
    # sem %. Esse 0 vira "desconhecido" (senão dispara alerta de toner
    # crítico falso). Toner acabando de verdade liga o bit 0x20/0x10.
    toner_desconhecido = False
    acusa_toner = bits is not None and len(bits) > 0 and bits[0] & 0x30
    if bits is not None and not acusa_toner:
        for item in itens:
            if item["tipo"] == "toner" and item["pct"] == 0:
                item["pct"] = None
                toner_desconhecido = True

    return {"contador": contador, "serial": serial, "modelo": modelo, "itens": itens,
            "toner_desconhecido": toner_desconhecido}


# =========================
# ESTADO AO VIVO (sem papel, atolamento, porta aberta...)
# =========================

# hrPrinterStatus: 3 = pronta, 4 = imprimindo, 5 = aquecendo
OID_STATUS = "1.3.6.1.2.1.25.3.5.1.1"

# hrPrinterDetectedErrorState: bits (RFC 3805) -> (texto, gravidade)
OID_ERROS = "1.3.6.1.2.1.25.3.5.1.2"
BITS_ERRO = [
    (0, 0x80, "Pouco papel", "atencao"),
    (0, 0x40, "Sem papel", "critico"),
    # Toner: o aviso da PRÓPRIA impressora vale mesmo quando o % não diz
    # nada (cartucho que só informa "tem algum", nível -3) — antes era
    # ignorado aqui e o toner baixo passava sem alerta (04/12/2026).
    (0, 0x20, "Pouco toner", "atencao"),
    (0, 0x10, "Sem toner", "critico"),
    (0, 0x08, "Porta aberta", "critico"),
    (0, 0x04, "Papel atolado", "critico"),
    (0, 0x02, "Impressora em pausa", "critico"),
    (0, 0x01, "Precisa de atenção", "atencao"),
    (1, 0x80, "Bandeja fora do lugar", "critico"),
    (1, 0x40, "Bandeja de saída fora", "atencao"),
    (1, 0x20, "Cartucho ausente", "critico"),
    (1, 0x10, "Bandeja de saída quase cheia", "atencao"),
    (1, 0x08, "Bandeja de saída cheia", "critico"),
    (1, 0x04, "Bandeja vazia", "critico"),
    (1, 0x02, "Manutenção atrasada", "atencao"),
]

# prtAlertTable: textos que a própria impressora mostra no visor
OID_ALERTA_GRAVIDADE = "1.3.6.1.2.1.43.18.1.1.2.1"   # 3 = crítico, 4 = aviso
OID_ALERTA_TEXTO = "1.3.6.1.2.1.43.18.1.1.8.1"

# hrDeviceStatus: 5 = parada (down) — erro de serviço (fusor, laser...)
OID_DISPOSITIVO = "1.3.6.1.2.1.25.3.2.1.5"


def _texto_alerta(v):
    # os alertas vêm em UTF-8 (diferente das descrições dos suprimentos)
    if isinstance(v, bytes):
        try:
            t = v.decode("utf-8")
        except UnicodeDecodeError:
            t = v.decode("cp850", "replace")
        return t.strip("\x00").strip()
    return ""


def ler_estado(ip):
    """
    Contador + situação da impressora: contador, status, bits de erro,
    estado do dispositivo e a tabela de alertas do visor (lida SEMPRE: erro
    de fusor/serviço pode não ligar nenhum bit — antes só era lida quando
    algum bit estava ligado e esses erros passavam). Retorna:
      {"contador": int, "imprimindo": bool,
       "avisos": [{"texto", "gravidade"}], "gravidade": None|"atencao"|"critico"}
    Lança SnmpErro se não responder / não informar o contador.
    """

    s = Sessao(ip)

    try:
        oid, contador = s.getnext(OID_CONTADOR)
        if not oid or not oid.startswith(OID_CONTADOR + ".") or not isinstance(contador, int):
            raise SnmpErro("SNMP não informa o contador (desligado ou com acesso restrito)")

        status = None
        bits = b""
        parada = False
        try:
            oid, valor = s.getnext(OID_STATUS)
            if oid and oid.startswith(OID_STATUS + ".") and isinstance(valor, int):
                status = valor
            oid, valor = s.getnext(OID_ERROS, bruto=True)
            if oid and oid.startswith(OID_ERROS + "."):
                bits = valor or b""
            oid, valor = s.getnext(OID_DISPOSITIVO)
            if oid and oid.startswith(OID_DISPOSITIVO + ".") and valor == 5:
                parada = True
        except SnmpErro:
            pass

        avisos = [
            {"texto": texto, "gravidade": grav}
            for byte, mascara, texto, grav in BITS_ERRO
            if len(bits) > byte and bits[byte] & mascara
        ]

        # texto exato do visor ("Pouco papel band. 1", "Erro do fusor"...):
        # sem alerta ativo, custa 1 pacote só (a resposta já sai da tabela)
        try:
            textos = {}
            o = OID_ALERTA_TEXTO
            for _ in range(10):
                o, v = s.getnext(o, bruto=True)
                if not o or not o.startswith(OID_ALERTA_TEXTO + "."):
                    break
                t = _texto_alerta(v)
                if t:
                    textos[int(o.split(".")[-1])] = t
            if textos:
                gravs = s.coluna(OID_ALERTA_GRAVIDADE, limite=10)
                if avisos:
                    pior = max((a["gravidade"] for a in avisos), key=lambda g: g == "critico")
                else:
                    pior = "critico" if parada else "atencao"
                avisos = [
                    {"texto": t, "gravidade": "critico" if gravs.get(i) == 3 else
                                              "atencao" if gravs.get(i) in (4, 5) else pior}
                    for i, t in sorted(textos.items())
                ] or avisos
        except SnmpErro:
            pass

        # parada (erro de serviço) sem nenhum texto: avisa do mesmo jeito
        if parada and not any(a["gravidade"] == "critico" for a in avisos):
            avisos.append({"texto": "Impressora parada com erro (ver visor)", "gravidade": "critico"})
    finally:
        s.fechar()

    gravidade = None
    if avisos:
        gravidade = "critico" if any(a["gravidade"] == "critico" for a in avisos) else "atencao"

    return {"contador": contador, "imprimindo": status == 4, "avisos": avisos, "gravidade": gravidade}
