from database import (
    listar_impressoras,
    atualizar_impressora,
    atualizar_status,
    conectar
)

from services.coletor import coletar_impressora


def buscar_ip(id):

    conn = conectar()

    cur = conn.cursor()

    cur.execute(
        "SELECT ip FROM impressoras WHERE id=?",
        (id,)
    )

    linha = cur.fetchone()

    conn.close()

    if linha:

        return linha[0]

    return None


def atualizar_uma(id):

    ip = buscar_ip(id)

    if not ip:

        return False

    try:

        dados = coletar_impressora(ip)

        atualizar_impressora(

            ip,

            dados["modelo"],

            dados["contador"],

            dados.get("toner")

        )

        return True

    except Exception as erro:

        # "Impressora Offline" = não respondeu na rede. Qualquer outro erro
        # = respondeu, mas a leitura da página falhou: continua Online, com
        # o erro registrado pra aparecer no painel.
        offline = str(erro) == "Impressora Offline"

        atualizar_status(

            ip,

            "Offline" if offline else "Online",

            str(erro) if offline else f"Falha na coleta: {erro}"

        )

        return False


def atualizar_todas():

    impressoras = listar_impressoras()

    total = 0

    sucesso = 0

    erro = 0

    for impressora in impressoras:

        total += 1

        if atualizar_uma(impressora[0]):

            sucesso += 1

        else:

            erro += 1

    return {

        "total": total,

        "sucesso": sucesso,

        "erro": erro

    }


def obter_impressora(id):

    conn = conectar()

    cur = conn.cursor()

    cur.execute("""

        SELECT *

        FROM impressoras

        WHERE id=?

    """, (id,))

    dados = cur.fetchone()

    conn.close()

    return dados