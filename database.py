import sqlite3
import os
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash

# Caminho fixo, ancorado na pasta onde este arquivo está — assim o banco
# usado é sempre o mesmo, não importa de qual pasta você rode "py app.py".
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "impressoras.db")


def conectar():
    # timeout: espera até 30s se outro processo/thread estiver gravando
    # (painel, monitor SNMP de 1 em 1 minuto e coleta usam o mesmo banco)
    return sqlite3.connect(DB, timeout=30)


def criar_banco():

    conn = conectar()

    # WAL: leituras e gravações não se bloqueiam (antes, uma gravação
    # travava até as leituras do painel). Fica salvo no próprio arquivo.
    conn.execute("PRAGMA journal_mode=WAL")

    cur = conn.cursor()

    # =========================
    # TABELA IMPRESSORAS
    # =========================

    cur.execute("""
    CREATE TABLE IF NOT EXISTS impressoras(

        id INTEGER PRIMARY KEY AUTOINCREMENT,

        nome TEXT NOT NULL,

        setor TEXT NOT NULL,

        ip TEXT UNIQUE NOT NULL,

        modelo TEXT,

        serial TEXT,

        contador INTEGER DEFAULT 0,

        status TEXT DEFAULT 'Offline',

        ultima_coleta TEXT,

        ultimo_erro TEXT,

        toner_pct INTEGER

    )
    """)

    # Migração: se o banco já existia (criado antes desta coluna existir),
    # adiciona a coluna sem apagar nada. Se já existir, ignora o erro.
    try:
        cur.execute("ALTER TABLE impressoras ADD COLUMN toner_pct INTEGER")
    except Exception:
        pass

    # Colunas do toner por SNMP / estimativa (mesma lógica de migração):
    #   toner_estimado      % estimado pelas páginas impressas (alguns modelos
    #                       só informam o toner de 10 em 10%)
    #   toner_fonte         'snmp' ou 'web'
    #   toner_atualizado    quando o toner foi lido pela última vez
    #   toner_capacidade    rendimento do cartucho em páginas (informado por SNMP)
    #   toner_base_contador contador de páginas quando o % mudou pela última vez
    for coluna in (
        "toner_estimado INTEGER",
        "toner_fonte TEXT",
        "toner_atualizado TEXT",
        "toner_capacidade INTEGER",
        "toner_base_contador INTEGER",
        # contador de páginas lido por SNMP a cada minuto
        "contador_fonte TEXT",
        "contador_atualizado TEXT",
    ):
        try:
            cur.execute(f"ALTER TABLE impressoras ADD COLUMN {coluna}")
        except Exception:
            pass

    # =========================
    # TABELA HISTÓRICO
    # =========================

    cur.execute("""
    CREATE TABLE IF NOT EXISTS historico(

        id INTEGER PRIMARY KEY AUTOINCREMENT,

        impressora_id INTEGER NOT NULL,

        contador INTEGER NOT NULL,

        data_coleta TEXT NOT NULL,

        FOREIGN KEY(impressora_id)
        REFERENCES impressoras(id)

    )
    """)

    # =========================
    # TABELA USUÁRIOS
    # =========================

    cur.execute("""
    CREATE TABLE IF NOT EXISTS usuarios(

        id INTEGER PRIMARY KEY AUTOINCREMENT,

        nome TEXT NOT NULL,

        usuario TEXT UNIQUE NOT NULL,

        senha_hash TEXT NOT NULL

    )
    """)

    # =========================
    # CONTROLE DE TONER
    # toner_leituras: cada vez que o % muda (guarda quando o valor apareceu
    #                 pela primeira vez — base da previsão de término)
    # toner_trocas:   cada troca de toner (detectada quando o % sobe muito
    #                 de uma coleta pra outra, ou registrada à mão)
    # toner_alertas:  último nível já avisado por e-mail, pra não repetir
    #                 o mesmo aviso a cada coleta
    # envios_email:   e-mails periódicos já enviados (resumo semanal)
    # =========================

    cur.execute("""
    CREATE TABLE IF NOT EXISTS toner_leituras(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        impressora_id INTEGER NOT NULL,
        toner_pct INTEGER NOT NULL,
        data TEXT NOT NULL,
        FOREIGN KEY(impressora_id) REFERENCES impressoras(id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS toner_trocas(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        impressora_id INTEGER NOT NULL,
        data TEXT NOT NULL,
        pct_antes INTEGER,
        pct_depois INTEGER,
        origem TEXT NOT NULL DEFAULT 'automatica',
        FOREIGN KEY(impressora_id) REFERENCES impressoras(id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS toner_alertas(
        impressora_id INTEGER PRIMARY KEY,
        nivel TEXT NOT NULL,
        data TEXT NOT NULL
    )
    """)

    # Ocorrências (erros do visor lidos por SNMP; impressora fora da rede
    # não conta — pode ser só desligada ou IP trocado):
    # uma linha por episódio, aberta quando o erro aparece e fechada
    # (fim) quando some. Base do relatório de ocorrências.
    cur.execute("""
    CREATE TABLE IF NOT EXISTS ocorrencias(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        impressora_id INTEGER NOT NULL,
        tipo TEXT NOT NULL,
        descricao TEXT NOT NULL,
        gravidade TEXT NOT NULL,
        inicio TEXT NOT NULL,
        fim TEXT
    )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS ix_ocorrencias_periodo ON ocorrencias(inicio, fim)")
    cur.execute("CREATE INDEX IF NOT EXISTS ix_ocorrencias_abertas ON ocorrencias(impressora_id, fim)")

    # Consumíveis lidos por SNMP (toner, cilindro, kit de manutenção...),
    # uma linha por item de cada impressora, sempre com a leitura mais recente
    cur.execute("""
    CREATE TABLE IF NOT EXISTS consumiveis(
        impressora_id INTEGER NOT NULL,
        indice INTEGER NOT NULL,
        tipo TEXT NOT NULL,
        descricao TEXT,
        nivel INTEGER,
        maximo INTEGER,
        pct INTEGER,
        atualizado TEXT NOT NULL,
        PRIMARY KEY(impressora_id, indice),
        FOREIGN KEY(impressora_id) REFERENCES impressoras(id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS envios_email(
        tipo TEXT NOT NULL,
        referencia TEXT NOT NULL,
        data TEXT NOT NULL,
        PRIMARY KEY(tipo, referencia)
    )
    """)

    conn.commit()

    conn.close()

    criar_usuario_padrao()


# =========================
# LOGIN / USUÁRIOS
# =========================

def criar_usuario_padrao():
    """
    Se ainda não existir nenhum usuário cadastrado, cria um admin padrão:
    usuário: admin  |  senha: admin123
    (o administrador deve trocar essa senha em Minha Conta assim que possível)
    """

    conn = conectar()

    cur = conn.cursor()

    cur.execute("SELECT COUNT(*) FROM usuarios")

    total = cur.fetchone()[0]

    if total == 0:

        cur.execute("""

            INSERT INTO usuarios (nome, usuario, senha_hash)
            VALUES (?, ?, ?)

        """, (
            "Administrador",
            "admin",
            generate_password_hash("admin123")
        ))

        conn.commit()

    conn.close()


def verificar_login(usuario, senha):

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        SELECT id, nome, senha_hash
        FROM usuarios
        WHERE usuario = ?

    """, (usuario,))

    linha = cur.fetchone()

    conn.close()

    if linha and check_password_hash(linha[2], senha):
        return {"id": linha[0], "nome": linha[1]}

    return None


def obter_usuario(usuario_id):

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        SELECT id, nome, usuario
        FROM usuarios
        WHERE id = ?

    """, (usuario_id,))

    linha = cur.fetchone()

    conn.close()

    return linha


def alterar_senha(usuario_id, senha_atual, senha_nova):
    """
    Troca a senha só se a senha atual bater. Retorna True/False.
    """

    conn = conectar()

    cur = conn.cursor()

    cur.execute("SELECT senha_hash FROM usuarios WHERE id = ?", (usuario_id,))

    linha = cur.fetchone()

    if not linha or not check_password_hash(linha[0], senha_atual):
        conn.close()
        return False

    cur.execute(
        "UPDATE usuarios SET senha_hash = ? WHERE id = ?",
        (generate_password_hash(senha_nova), usuario_id)
    )

    conn.commit()

    conn.close()

    return True


# =========================
# LISTAR
# =========================

def listar_impressoras():

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        SELECT

            id,

            nome,

            setor,

            ip,

            modelo,

            contador,

            status,

            ultima_coleta,

            COALESCE(toner_estimado, toner_pct),

            ultimo_erro

        FROM impressoras

        ORDER BY nome

    """)

    dados = cur.fetchall()

    conn.close()

    return dados


# =========================
# ADICIONAR
# =========================

def adicionar_impressora(nome, setor, ip):

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        INSERT INTO impressoras

        (

            nome,

            setor,

            ip

        )

        VALUES

        (

            ?,?,?

        )

    """, (nome, setor, ip))

    conn.commit()

    conn.close()


# =========================
# HISTÓRICO
# =========================

def salvar_historico(ip, contador):

    # Não salva se o contador for zero
    if contador <= 0:
        return

    conn = conectar()

    cur = conn.cursor()

    # Localiza o ID da impressora
    cur.execute("""

        SELECT id

        FROM impressoras

        WHERE ip=?

    """, (ip,))

    linha = cur.fetchone()

    if not linha:

        conn.close()

        return

    impressora_id = linha[0]

    # Busca o último contador salvo
    cur.execute("""

        SELECT contador

        FROM historico

        WHERE impressora_id=?

        ORDER BY id DESC

        LIMIT 1

    """, (impressora_id,))

    ultimo = cur.fetchone()

    # Evita gravar o mesmo contador novamente
    if ultimo and ultimo[0] == contador:

        conn.close()

        return

    # Salva novo histórico
    cur.execute("""

        INSERT INTO historico

        (

            impressora_id,

            contador,

            data_coleta

        )

        VALUES

        (

            ?,

            ?,

            datetime('now','localtime')

        )

    """, (

        impressora_id,

        contador

    ))

    conn.commit()

    conn.close()


# =========================
# ATUALIZAR
# =========================

def atualizar_impressora(ip, modelo, contador, toner_pct=None):

    conn = conectar()

    cur = conn.cursor()

    # Se o SNMP está lendo o contador (a cada minuto), a coleta pela web não
    # mexe nele: os dois contadores da impressora diferem em algumas
    # páginas, e misturar as fontes faria o histórico somar errado.
    cur.execute("""
        SELECT COALESCE(contador_fonte, '') = 'snmp'
               AND COALESCE(contador_atualizado, '') >= datetime('now','localtime','-15 minutes')
        FROM impressoras WHERE ip=?
    """, (ip,))

    linha = cur.fetchone()

    contador_por_snmp = bool(linha and linha[0])

    cur.execute("""

        UPDATE impressoras

        SET

            modelo=?,

            contador=CASE WHEN ? THEN contador ELSE ? END,

            contador_fonte=CASE WHEN ? THEN contador_fonte ELSE 'web' END,

            status='Online',

            ultima_coleta=datetime('now','localtime'),

            ultimo_erro=NULL

        WHERE ip=?

    """, (

        modelo,

        contador_por_snmp,

        contador,

        contador_por_snmp,

        ip

    ))

    # Toner lido pela página web: só vale se o SNMP não leu na última hora
    # (o SNMP é mais completo e mais frequente; a web é a reserva).
    cur.execute("""

        UPDATE impressoras

        SET

            toner_pct=?,

            toner_estimado=NULL,

            toner_fonte='web',

            toner_atualizado=datetime('now','localtime')

        WHERE ip=?

          AND NOT (
              -- COALESCE: com NULL a comparação daria NULL e o UPDATE
              -- nunca valeria pras impressoras que nunca leram por SNMP
              COALESCE(toner_fonte, '') = 'snmp'
              AND COALESCE(toner_atualizado, '') >= datetime('now','localtime','-1 hour')
          )

    """, (

        toner_pct,

        ip

    ))

    toner_da_web = cur.rowcount > 0

    conn.commit()

    conn.close()

    if not contador_por_snmp:

        salvar_historico(

            ip,

            contador

        )

    if toner_da_web and toner_pct is not None:
        registrar_leitura_toner(ip, toner_pct)


def atualizar_contador_snmp(impressora_id, contador):
    """
    Contador de páginas lido por SNMP (a cada minuto). Atualiza o valor ao
    vivo e o histórico com UMA linha por hora: dentro da mesma hora a linha
    é atualizada, na hora seguinte entra uma nova. Assim os relatórios
    ("este mês", por setor...) ficam em tempo real sem o banco crescer
    1.440 linhas/dia por impressora.
    """

    if not contador or contador <= 0:
        return

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""
        UPDATE impressoras
        -- contador não volta pra trás: um valor um pouco menor é só a
        -- diferença entre o contador da web e o do SNMP na troca de fonte.
        -- Queda grande (placa trocada / contador zerado) é aceita.
        SET contador=CASE
                WHEN :c < COALESCE(contador, 0) AND COALESCE(contador, 0) - :c < 1000
                THEN contador ELSE :c
            END,
            contador_fonte='snmp',
            contador_atualizado=datetime('now','localtime'),
            status='Online',
            ultima_coleta=datetime('now','localtime'),
            -- respondeu: limpa os erros de "fora da rede" (os de leitura
            -- da página web continuam, pra aparecer no painel)
            ultimo_erro=CASE WHEN ultimo_erro IN ('Sem resposta na rede', 'Impressora Offline')
                             THEN NULL ELSE ultimo_erro END
        WHERE id=:id
    """, {"c": contador, "id": impressora_id})

    cur.execute("""
        SELECT id, contador, substr(data_coleta, 1, 13) = strftime('%Y-%m-%d %H', 'now', 'localtime')
        FROM historico
        WHERE impressora_id=?
        ORDER BY id DESC LIMIT 1
    """, (impressora_id,))

    ultima = cur.fetchone()

    # Não grava se não mudou, nem se for MENOR que o último registro: na
    # passagem da web pro SNMP o contador do SNMP pode estar algumas páginas
    # abaixo; espera ele passar, pra não contar páginas a mais.
    if ultima is None or contador > ultima[1]:

        if ultima is not None and ultima[2]:
            cur.execute("""
                UPDATE historico
                SET contador=?, data_coleta=datetime('now','localtime')
                WHERE id=?
            """, (contador, ultima[0]))
        else:
            cur.execute("""
                INSERT INTO historico (impressora_id, contador, data_coleta)
                VALUES (?, ?, datetime('now','localtime'))
            """, (impressora_id, contador))

    conn.commit()

    conn.close()


def marcar_offline_snmp(impressora_id):
    """Impressora que respondia por SNMP parou de responder."""

    conn = conectar()

    conn.execute("""
        UPDATE impressoras
        SET status='Offline', ultimo_erro='Sem resposta na rede'
        WHERE id=? AND contador_fonte='snmp'
    """, (impressora_id,))

    conn.commit()

    conn.close()


def estimar_toner(pct, contador, base_contador, capacidade):
    """
    % estimado pelas páginas impressas desde que a impressora mudou de
    faixa. Ex.: a impressora informa 20%, cartucho de 36.000 páginas, 1.800
    páginas desde que entrou nos 20% -> ~15%. Nunca desce até a faixa
    seguinte (se tivesse chegado lá, a impressora já estaria informando).
    """

    if pct is None or contador is None or base_contador is None or not capacidade:
        return None

    usado = max(0, contador - base_contador) * 100 / capacidade

    piso = max(pct - 9, 0) if pct >= 10 else 0

    return max(piso, min(pct, round(pct - usado)))


def salvar_consumiveis_snmp(impressora_id, ip, leitura):
    """
    Grava a leitura SNMP: tabela consumiveis (todos os itens) e o toner na
    tabela impressoras, com o % estimado. Retorna o % de toner gravado
    (ou None se a impressora não informou toner).
    """

    conn = conectar()

    cur = conn.cursor()

    cur.execute(
        "DELETE FROM consumiveis WHERE impressora_id=?",
        (impressora_id,)
    )

    if leitura.get("serial"):
        cur.execute(
            "UPDATE impressoras SET serial=? WHERE id=?",
            (leitura["serial"], impressora_id)
        )

    # modelo pelo SNMP só se a coleta web nunca preencheu (ex.: impressora sem página web)
    if leitura.get("modelo"):
        cur.execute(
            "UPDATE impressoras SET modelo=? WHERE id=? AND (modelo IS NULL OR modelo='' OR modelo='Desconhecido')",
            (leitura["modelo"], impressora_id)
        )

    toner = None

    for item in leitura["itens"]:

        cur.execute("""
            INSERT INTO consumiveis
            (impressora_id, indice, tipo, descricao, nivel, maximo, pct, atualizado)
            VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now','localtime'))
        """, (
            impressora_id, item["indice"], item["tipo"], item["descricao"],
            item["nivel"], item["maximo"], item["pct"]
        ))

        if item["tipo"] == "toner" and item["pct"] is not None and toner is None:
            toner = item

    if toner is None:
        if leitura.get("toner_desconhecido"):
            # cartucho não informa o nível: fica "sem leitura" em vez do
            # último % e o alerta é rearmado pra quando voltar a informar
            cur.execute("""
                UPDATE impressoras
                SET toner_pct=NULL, toner_estimado=NULL, toner_fonte='snmp',
                    toner_atualizado=datetime('now','localtime'), toner_base_contador=NULL
                WHERE id=?
            """, (impressora_id,))
            cur.execute("DELETE FROM toner_alertas WHERE impressora_id=?", (impressora_id,))
        elif any(item["tipo"] == "toner" for item in leitura["itens"]):
            # tem toner mas sem número (nível -3 = "tem algum", -2 =
            # desconhecido): não deixa o último % parado na tela (ex.: 70%
            # com a impressora avisando "Pouco toner"); o aviso da própria
            # impressora vem pela situação ao vivo (ler_estado)
            cur.execute("""
                UPDATE impressoras
                SET toner_pct=NULL, toner_estimado=NULL, toner_fonte='snmp',
                    toner_atualizado=datetime('now','localtime')
                WHERE id=?
            """, (impressora_id,))
        conn.commit()
        conn.close()
        return None

    cur.execute("""
        SELECT toner_pct, toner_base_contador
        FROM impressoras WHERE id=?
    """, (impressora_id,))

    pct_anterior, base = cur.fetchone()

    pct = toner["pct"]
    contador = leitura["contador"]

    # capacidade só faz sentido se a unidade for páginas (7 = impressões)
    capacidade = toner["maximo"] if toner["unidade"] == 7 else None

    # mudou de faixa (ou trocou o cartucho): recomeça a contagem de páginas
    if contador is not None and (base is None or pct != pct_anterior or contador < base):
        base = contador

    cur.execute("""
        UPDATE impressoras
        SET toner_pct=?,
            toner_estimado=?,
            toner_fonte='snmp',
            toner_atualizado=datetime('now','localtime'),
            toner_capacidade=?,
            toner_base_contador=?
        WHERE id=?
    """, (
        pct,
        estimar_toner(pct, contador, base, capacidade),
        capacidade,
        base,
        impressora_id
    ))

    conn.commit()

    conn.close()

    registrar_leitura_toner(ip, pct)

    return pct


def listar_outros_consumiveis():
    """Cilindros, kits, fusores... (tudo menos toner), do mais gasto pro menos."""

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""
        SELECT i.nome, i.setor, i.modelo, c.tipo, c.descricao, c.pct, c.atualizado
        FROM consumiveis c
        JOIN impressoras i ON i.id = c.impressora_id
        WHERE c.tipo <> 'toner'
        ORDER BY c.pct IS NULL, c.pct, i.nome
    """)

    dados = cur.fetchall()

    conn.close()

    return dados


# =========================
# STATUS
# =========================

def atualizar_status(ip, status, erro=None):

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        UPDATE impressoras

        SET

            -- se o SNMP está respondendo (a cada minuto), a impressora está
            -- na rede: a falha foi só da página web, não marca Offline
            status=CASE
                WHEN COALESCE(contador_fonte, '') = 'snmp'
                     AND COALESCE(contador_atualizado, '') >= datetime('now','localtime','-15 minutes')
                THEN 'Online'
                ELSE ?
            END,

            ultimo_erro=CASE
                WHEN COALESCE(contador_fonte, '') = 'snmp'
                     AND COALESCE(contador_atualizado, '') >= datetime('now','localtime','-15 minutes')
                THEN 'Falha na leitura da página web (contador e consumíveis seguem por SNMP)'
                ELSE ?
            END

        WHERE ip=?

    """, (

        status,

        erro,

        ip

    ))

    conn.commit()

    conn.close()


# =========================
# EXCLUIR
# =========================

def excluir_impressora(id):

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        DELETE FROM impressoras

        WHERE id=?

    """, (id,))

    conn.commit()

    conn.close()


# =========================
# HISTÓRICO DA IMPRESSORA
# =========================

def historico(id):

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        SELECT

            contador,

            data_coleta

        FROM historico

        WHERE impressora_id=?

        ORDER BY data_coleta DESC

    """, (id,))

    dados = cur.fetchall()

    conn.close()

    return dados


# =========================
# RESUMO POR SETOR (Dashboard)
# =========================

def resumo_por_setor():

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        SELECT

            setor,

            COUNT(*) AS qtd_impressoras,

            SUM(contador) AS total_paginas,

            SUM(CASE WHEN status='Offline' THEN 1 ELSE 0 END) AS offline

        FROM impressoras

        GROUP BY setor

        ORDER BY total_paginas DESC

    """)

    dados = cur.fetchall()

    conn.close()

    return dados


# =========================
# PÁGINAS IMPRESSAS POR MÊS (Dashboard)
# Calcula a diferença entre leituras consecutivas do histórico de cada
# impressora e soma por mês — dá o volume impresso, não o contador total.
# =========================

def paginas_por_mes():

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        SELECT impressora_id, contador, data_coleta

        FROM historico

        -- leituras zeradas (coletas que falharam no início do projeto)
        -- não são contador de verdade: contar a partir delas soma o
        -- contador inteiro da impressora como se fosse impresso no mês
        WHERE contador > 0

        ORDER BY impressora_id, data_coleta

    """)

    linhas = cur.fetchall()

    conn.close()

    por_mes = {}
    anterior = {}

    for impressora_id, contador, data in linhas:

        mes = data[:7]  # 'YYYY-MM'

        if impressora_id in anterior:

            contador_anterior = anterior[impressora_id]

            delta = contador - contador_anterior

            if delta > 0:
                por_mes[mes] = por_mes.get(mes, 0) + delta

        anterior[impressora_id] = contador

    meses_ordenados = sorted(por_mes.keys())

    return [(m, por_mes[m]) for m in meses_ordenados]


# =========================
# CONTADOR DE UM MÊS QUALQUER (dia 1 até a última leitura daquele mês)
# =========================

def contadores_por_mes(ano_mes):
    """
    {impressora_id: paginas_no_mes}. Ver contadores_inicio_fim.
    """

    resultado = {}

    for impressora_id, (inicio, fim) in contadores_inicio_fim(ano_mes).items():

        if fim - inicio > 0:
            resultado[impressora_id] = fim - inicio

    return resultado


def contadores_inicio_fim(ano_mes):
    """
    Retorna {impressora_id: (contador_inicial, contador_final)} do mês
    informado ('YYYY-MM'). Inicial = última leitura ANTES do mês (se não
    houver, a primeira do próprio mês); final = última leitura do mês.
    Páginas no mês = final - inicial. Uma única coleta no mês já conta o
    que foi impresso desde a coleta anterior. Impressoras sem leitura no
    mês não entram.
    """

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        SELECT impressora_id, contador, data_coleta

        FROM historico

        WHERE data_coleta LIKE ?
          AND contador > 0

        ORDER BY impressora_id, data_coleta

    """, (ano_mes + "%",))

    linhas = cur.fetchall()

    # Última leitura de cada impressora antes do início do mês
    cur.execute("""

        SELECT h.impressora_id, h.contador

        FROM historico h

        WHERE h.data_coleta < ?
          AND h.contador > 0

          AND h.data_coleta = (
              SELECT MAX(h2.data_coleta)
              FROM historico h2
              WHERE h2.impressora_id = h.impressora_id
                AND h2.data_coleta < ?
                AND h2.contador > 0
          )

    """, (ano_mes + "-01", ano_mes + "-01"))

    anteriores = dict(cur.fetchall())

    conn.close()

    primeiro = {}
    ultimo = {}

    for impressora_id, contador, data in linhas:

        if impressora_id not in primeiro:
            primeiro[impressora_id] = anteriores.get(impressora_id, contador)

        ultimo[impressora_id] = contador

    return {i: (primeiro[i], ultimo[i]) for i in primeiro}


def contadores_mes_atual():

    from datetime import datetime

    mes_atual = datetime.now().strftime("%Y-%m")

    return contadores_por_mes(mes_atual)


def total_paginas_mes_atual():

    valores = contadores_mes_atual()

    return sum(valores.values())


# =========================
# RESUMO POR SETOR — MÊS QUALQUER (Dashboard / Relatórios)
# =========================

def resumo_por_setor_mes(ano_mes):

    valores = contadores_por_mes(ano_mes)  # {impressora_id: paginas_no_mes}

    conn = conectar()

    cur = conn.cursor()

    cur.execute("SELECT id, setor FROM impressoras")

    linhas = cur.fetchall()

    conn.close()

    por_setor = {}

    for impressora_id, setor in linhas:

        if impressora_id in valores:
            por_setor[setor] = por_setor.get(setor, 0) + valores[impressora_id]

    ordenado = sorted(por_setor.items(), key=lambda item: -item[1])

    return ordenado


def resumo_por_setor_mes_atual():

    from datetime import datetime

    mes_atual = datetime.now().strftime("%Y-%m")

    return resumo_por_setor_mes(mes_atual)


# =========================
# MESES DISPONÍVEIS NO HISTÓRICO (Relatórios)
# =========================

def meses_disponiveis():
    """
    Lista os meses ('YYYY-MM') que existem no histórico, do mais recente
    pro mais antigo. Sempre inclui o mês atual, mesmo sem coleta ainda,
    pra aparecer selecionável no relatório.
    """

    from datetime import datetime

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        SELECT DISTINCT substr(data_coleta, 1, 7) AS mes

        FROM historico

        ORDER BY mes DESC

    """)

    meses = [linha[0] for linha in cur.fetchall()]

    conn.close()

    mes_atual = datetime.now().strftime("%Y-%m")

    if mes_atual not in meses:
        meses.insert(0, mes_atual)

    return meses


# =========================
# RELATÓRIO DETALHADO POR IMPRESSORA — MÊS QUALQUER (Relatórios)
# =========================

def relatorio_impressoras_mes(ano_mes):
    """
    Retorna uma linha por impressora com o total impresso no mês informado
    (0 se não teve leitura suficiente naquele mês) — pronto pra tabela do
    relatório.
    """

    valores = contadores_por_mes(ano_mes)  # {impressora_id: paginas_no_mes}

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        SELECT id, nome, setor, ip

        FROM impressoras

        ORDER BY nome

    """)

    linhas = cur.fetchall()

    conn.close()

    resultado = []

    for impressora_id, nome, setor, ip in linhas:

        resultado.append((
            nome,
            setor,
            ip,
            valores.get(impressora_id, 0)
        ))

    return resultado


# =========================
# ÚLTIMA ATUALIZAÇÃO GERAL (Navbar)
# =========================

def ultima_atualizacao_geral():

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        SELECT MAX(ultima_coleta)

        FROM impressoras

    """)

    linha = cur.fetchone()

    conn.close()

    if linha and linha[0]:
        return linha[0]

    return "—"


# =========================
# EDITAR IMPRESSORA
# =========================

def obter_impressora_por_id(id):

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        SELECT id, nome, setor, ip
        FROM impressoras
        WHERE id = ?

    """, (id,))

    linha = cur.fetchone()

    conn.close()

    return linha


def editar_impressora(id, nome, setor, ip):

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        UPDATE impressoras
        SET nome = ?, setor = ?, ip = ?
        WHERE id = ?

    """, (nome, setor, ip, id))

    conn.commit()

    conn.close()


# =========================
# CONTROLE DE TONER
# =========================

# Se o % sobe pelo menos isso de uma leitura pra outra, conta como troca.
# (o toner só desce com o uso; subir muito = cartucho novo)
SALTO_TROCA = 30


def registrar_leitura_toner(ip, toner_pct):
    """
    Grava a leitura de toner (só quando o valor muda) e detecta troca de
    cartucho. Na troca, zera o alerta já enviado, pra que o próximo
    toner baixo dessa impressora volte a ser avisado.
    """

    conn = conectar()

    cur = conn.cursor()

    cur.execute("SELECT id FROM impressoras WHERE ip=?", (ip,))

    linha = cur.fetchone()

    if not linha:
        conn.close()
        return

    impressora_id = linha[0]

    cur.execute("""
        SELECT toner_pct FROM toner_leituras
        WHERE impressora_id=?
        ORDER BY id DESC LIMIT 1
    """, (impressora_id,))

    ultima = cur.fetchone()

    if ultima and ultima[0] == toner_pct:
        conn.close()
        return

    if ultima and toner_pct - ultima[0] >= SALTO_TROCA:

        cur.execute("""
            INSERT INTO toner_trocas
            (impressora_id, data, pct_antes, pct_depois, origem)
            VALUES (?, datetime('now','localtime'), ?, ?, 'automatica')
        """, (impressora_id, ultima[0], toner_pct))

        cur.execute(
            "DELETE FROM toner_alertas WHERE impressora_id=?",
            (impressora_id,)
        )

    cur.execute("""
        INSERT INTO toner_leituras (impressora_id, toner_pct, data)
        VALUES (?, ?, datetime('now','localtime'))
    """, (impressora_id, toner_pct))

    conn.commit()

    conn.close()


def registrar_troca_manual(impressora_id):
    """
    Troca lançada à mão pelo painel (ex.: impressora offline, ou troca
    feita antes de o controle existir). Também zera o alerta.
    """

    conn = conectar()

    cur = conn.cursor()

    cur.execute(
        "SELECT toner_pct FROM impressoras WHERE id=?",
        (impressora_id,)
    )

    linha = cur.fetchone()

    if not linha:
        conn.close()
        return False

    cur.execute("""
        INSERT INTO toner_trocas
        (impressora_id, data, pct_antes, pct_depois, origem)
        VALUES (?, datetime('now','localtime'), ?, NULL, 'manual')
    """, (impressora_id, linha[0]))

    cur.execute(
        "DELETE FROM toner_alertas WHERE impressora_id=?",
        (impressora_id,)
    )

    conn.commit()

    conn.close()

    return True


def excluir_troca(troca_id):

    conn = conectar()

    conn.execute("DELETE FROM toner_trocas WHERE id=?", (troca_id,))

    conn.commit()

    conn.close()


def _previsao_dias(leituras):
    """
    Estima em quantos dias o toner acaba, pela velocidade de queda do %
    desde a última troca. leituras = [(pct, data), ...] em ordem.
    Precisa de pelo menos 10 pontos de queda em 3+ dias; senão None
    (as impressoras informam o % de 10 em 10, então menos que isso é ruído).
    """

    from datetime import datetime

    # só considera o ciclo atual: a partir da última vez que o % subiu
    inicio = 0
    for i in range(1, len(leituras)):
        if leituras[i][0] > leituras[i - 1][0]:
            inicio = i

    ciclo = leituras[inicio:]

    if len(ciclo) < 2:
        return None

    pct_ini, data_ini = ciclo[0]
    pct_fim, data_fim = ciclo[-1]

    queda = pct_ini - pct_fim

    formato = "%Y-%m-%d %H:%M:%S"
    dias = (
        datetime.strptime(data_fim, formato) - datetime.strptime(data_ini, formato)
    ).total_seconds() / 86400

    if queda < 10 or dias < 3:
        return None

    por_dia = queda / dias

    return round(pct_fim / por_dia)


def situacao_toners():
    """
    Uma linha por impressora com tudo que o controle de toner precisa:
    dict com id, nome, setor, modelo, status, ultima_coleta, pct,
    ultima_troca, trocas_90d, previsao_dias, nivel_avisado.
    """

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""
        SELECT id, nome, setor, modelo, status,
               COALESCE(toner_atualizado, ultima_coleta),
               toner_pct, toner_estimado, toner_fonte, toner_capacidade
        FROM impressoras
        ORDER BY nome
    """)

    impressoras = cur.fetchall()

    # ritmo de impressão (páginas/dia) dos últimos 14 dias, pelo histórico
    # de contador — base da previsão quando o rendimento do cartucho é conhecido
    cur.execute("""
        SELECT impressora_id, MIN(contador), MAX(contador),
               MIN(data_coleta), MAX(data_coleta)
        FROM historico
        WHERE data_coleta >= datetime('now','localtime','-14 days')
          AND contador > 0
        GROUP BY impressora_id
    """)

    ritmo = {}
    for impressora_id, c_min, c_max, d_min, d_max in cur.fetchall():
        dias = (
            datetime.strptime(d_max, "%Y-%m-%d %H:%M:%S")
            - datetime.strptime(d_min, "%Y-%m-%d %H:%M:%S")
        ).total_seconds() / 86400
        if dias >= 3 and c_max > c_min:
            ritmo[impressora_id] = (c_max - c_min) / dias

    cur.execute("""
        SELECT impressora_id, toner_pct, data
        FROM toner_leituras
        ORDER BY impressora_id, id
    """)

    leituras = {}
    for impressora_id, pct, data in cur.fetchall():
        leituras.setdefault(impressora_id, []).append((pct, data))

    cur.execute("""
        SELECT impressora_id, MAX(data),
               SUM(CASE WHEN data >= datetime('now','localtime','-90 days')
                        THEN 1 ELSE 0 END)
        FROM toner_trocas
        GROUP BY impressora_id
    """)

    trocas = {i: (ultima, qtd) for i, ultima, qtd in cur.fetchall()}

    cur.execute("SELECT impressora_id, nivel FROM toner_alertas")

    avisados = dict(cur.fetchall())

    conn.close()

    resultado = []

    for (id_, nome, setor, modelo, status, ultima_coleta,
         pct_sensor, estimado, fonte, capacidade) in impressoras:

        ultima_troca, trocas_90d = trocas.get(id_, (None, 0))

        # "pct" é o valor usado em tudo (alertas, tela, e-mail): o estimado
        # quando existe, senão o que a impressora informa
        pct = estimado if estimado is not None else pct_sensor

        # previsão: pelo ritmo de páginas/dia quando sabemos o rendimento do
        # cartucho; senão pela velocidade de queda do % (menos precisa)
        if pct is not None and capacidade and id_ in ritmo:
            previsao = round(pct / 100 * capacidade / ritmo[id_])
        else:
            previsao = _previsao_dias(leituras.get(id_, []))

        resultado.append({
            "id": id_,
            "nome": nome,
            "setor": setor,
            "modelo": modelo,
            "status": status,
            "ultima_coleta": ultima_coleta,
            "pct": pct,
            "pct_sensor": pct_sensor,
            "estimado": estimado is not None and estimado != pct_sensor,
            "fonte": fonte,
            "ultima_troca": ultima_troca,
            "trocas_90d": trocas_90d or 0,
            "previsao_dias": previsao,
            # "" = aviso liberado de novo (toner voltou a um nível bom)
            "nivel_avisado": avisados.get(id_) or None,
        })

    return resultado


def listar_trocas(desde=None, limite=None):
    """
    Trocas de toner, da mais recente pra mais antiga.
    desde = 'YYYY-MM-DD' (opcional).
    """

    conn = conectar()

    cur = conn.cursor()

    sql = """
        SELECT t.id, t.data, i.nome, i.setor, i.modelo,
               t.pct_antes, t.pct_depois, t.origem
        FROM toner_trocas t
        JOIN impressoras i ON i.id = t.impressora_id
    """

    parametros = []

    if desde:
        sql += " WHERE t.data >= ?"
        parametros.append(desde)

    sql += " ORDER BY t.data DESC"

    if limite:
        sql += " LIMIT ?"
        parametros.append(limite)

    cur.execute(sql, parametros)

    dados = cur.fetchall()

    conn.close()

    return dados


def trocas_por_mes(meses=6):
    """
    [(YYYY-MM, quantidade), ...] dos últimos N meses, incluindo os meses
    sem nenhuma troca (com 0), do mais antigo pro mais recente.
    """

    from datetime import date

    hoje = date.today()

    lista = []
    ano, mes = hoje.year, hoje.month
    for _ in range(meses):
        lista.append(f"{ano:04d}-{mes:02d}")
        mes -= 1
        if mes == 0:
            ano, mes = ano - 1, 12

    lista.reverse()

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""
        SELECT substr(data, 1, 7), COUNT(*)
        FROM toner_trocas
        WHERE substr(data, 1, 7) >= ?
        GROUP BY 1
    """, (lista[0],))

    contagem = dict(cur.fetchall())

    conn.close()

    return [(m, contagem.get(m, 0)) for m in lista]


def contar_trocas(desde, ate=None):

    conn = conectar()

    cur = conn.cursor()

    if ate:
        cur.execute(
            "SELECT COUNT(*) FROM toner_trocas WHERE data >= ? AND data < ?",
            (desde, ate)
        )
    else:
        cur.execute(
            "SELECT COUNT(*) FROM toner_trocas WHERE data >= ?",
            (desde,)
        )

    total = cur.fetchone()[0]

    conn.close()

    return total


def salvar_nivel_avisado(impressora_id, nivel):

    conn = conectar()

    conn.execute("""
        INSERT INTO toner_alertas (impressora_id, nivel, data)
        VALUES (?, ?, datetime('now','localtime'))
        ON CONFLICT(impressora_id) DO UPDATE
        SET nivel=excluded.nivel, data=excluded.data
    """, (impressora_id, nivel))

    conn.commit()

    conn.close()


def envio_ja_feito(tipo, referencia):

    conn = conectar()

    cur = conn.cursor()

    cur.execute(
        "SELECT 1 FROM envios_email WHERE tipo=? AND referencia=?",
        (tipo, referencia)
    )

    feito = cur.fetchone() is not None

    conn.close()

    return feito


def marcar_envio(tipo, referencia):

    conn = conectar()

    conn.execute("""
        INSERT OR REPLACE INTO envios_email (tipo, referencia, data)
        VALUES (?, ?, datetime('now','localtime'))
    """, (tipo, referencia))

    conn.commit()

    conn.close()


if __name__ == "__main__":

    criar_banco()

    print("Banco criado com sucesso.")

# =========================
# OCORRÊNCIAS (erros do visor)
# =========================


def sincronizar_ocorrencias(impressora_id, avisos, tipo_de):
    """
    Deixa abertas no banco exatamente as ocorrências que a impressora está
    mostrando agora (lista de {"texto", "gravidade"}): abre as novas e
    fecha (fim = agora) as que sumiram. `tipo_de(texto)` dá a categoria.
    """

    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = conectar()

    abertas = {
        descricao: id_ for id_, descricao in conn.execute(
            "SELECT id, descricao FROM ocorrencias WHERE impressora_id=? AND fim IS NULL",
            (impressora_id,)
        ).fetchall()
    }
    atuais = {a["texto"]: a["gravidade"] for a in avisos}

    for descricao, id_ in abertas.items():
        if descricao not in atuais:
            conn.execute("UPDATE ocorrencias SET fim=? WHERE id=?", (agora, id_))

    for texto, gravidade in atuais.items():
        if texto not in abertas:
            conn.execute("""
                INSERT INTO ocorrencias (impressora_id, tipo, descricao, gravidade, inicio)
                VALUES (?, ?, ?, ?, ?)
            """, (impressora_id, tipo_de(texto), texto, gravidade, agora))

    conn.commit()
    conn.close()


def listar_ocorrencias(de, ate):
    """
    Ocorrências que tocam o período [de, ate) (texto 'AAAA-MM-DD HH:MM:SS'),
    com a impressora. Abertas contam até agora.
    """

    conn = conectar()
    linhas = conn.execute("""
        SELECT o.id, o.impressora_id, i.nome, COALESCE(i.setor, ''), i.modelo,
               o.tipo, o.descricao, o.gravidade, o.inicio, o.fim
        FROM ocorrencias o
        JOIN impressoras i ON i.id = o.impressora_id
        WHERE o.inicio < ? AND (o.fim IS NULL OR o.fim >= ?)
        ORDER BY o.inicio DESC
    """, (ate, de)).fetchall()
    conn.close()

    chaves = ("id", "impressora_id", "impressora", "setor", "modelo",
              "tipo", "descricao", "gravidade", "inicio", "fim")
    return [dict(zip(chaves, l)) for l in linhas]


def ocorrencias_abertas():
    """Ocorrências acontecendo agora (fim vazio), com a impressora."""

    conn = conectar()
    linhas = conn.execute("""
        SELECT o.id, i.nome, COALESCE(i.setor, ''), o.tipo, o.descricao, o.gravidade, o.inicio
        FROM ocorrencias o
        JOIN impressoras i ON i.id = o.impressora_id
        WHERE o.fim IS NULL
        ORDER BY o.inicio DESC
    """).fetchall()
    conn.close()

    chaves = ("id", "impressora", "setor", "tipo", "descricao", "gravidade", "inicio")
    return [dict(zip(chaves, l)) for l in linhas]


def primeira_ocorrencia():

    conn = conectar()
    linha = conn.execute("SELECT MIN(inicio) FROM ocorrencias").fetchone()
    conn.close()

    return linha[0] if linha else None
