import hmac
import os
import secrets
from functools import wraps
from pathlib import Path

from flask import Flask, render_template, request, redirect, flash, session, url_for, abort, jsonify

from database import (
    criar_banco,
    listar_impressoras,
    adicionar_impressora,
    excluir_impressora,
    historico,
    resumo_por_setor,
    paginas_por_mes,
    contadores_mes_atual,
    total_paginas_mes_atual,
    resumo_por_setor_mes_atual,
    resumo_por_setor_mes,
    meses_disponiveis,
    relatorio_impressoras_mes,
    ultima_atualizacao_geral,
    verificar_login,
    obter_usuario,
    alterar_senha,
    obter_impressora_por_id,
    editar_impressora,
    situacao_toners,
    listar_trocas,
    trocas_por_mes,
    contar_trocas,
    registrar_troca_manual,
    excluir_troca,
    listar_outros_consumiveis,
    conectar as conectar_db
)

from services.monitor_consumiveis import estado as monitor_estado

from services.impressoras import (
    atualizar_uma,
    atualizar_todas
)

PASTA_APP = Path(__file__).resolve().parent


def carregar_chave_secreta():
    """
    A chave que assina o cookie de sessão não pode ficar no código: quem a
    conhece consegue forjar um login. Ela é gerada aleatoriamente na primeira
    execução e guardada em .secret_key (fora do git). A variável de ambiente
    SECRET_KEY, se definida, tem prioridade.
    """

    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]

    arquivo = PASTA_APP / ".secret_key"

    if not arquivo.exists():
        arquivo.write_text(secrets.token_hex(32), encoding="utf-8")

    return arquivo.read_text(encoding="utf-8").strip()


app = Flask(__name__)

app.secret_key = carregar_chave_secreta()

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)

criar_banco()


# =========================
# PROTEÇÃO CSRF
# Todo formulário POST precisa mandar o token da sessão no campo
# "csrf_token" — assim outro site não consegue disparar ações em nome
# de quem está logado.
# =========================

def gerar_csrf_token():

    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(16)

    return session["csrf_token"]


@app.before_request
def verificar_csrf():

    if request.method != "POST":
        return

    token_sessao = session.get("csrf_token", "")
    token_form = request.form.get("csrf_token", "")

    if not token_sessao or not hmac.compare_digest(token_sessao, token_form):
        abort(400, "Formulário expirado ou inválido. Recarregue a página e tente de novo.")


def login_required(rota):

    @wraps(rota)
    def rota_protegida(*args, **kwargs):

        if not session.get("usuario_id"):
            return redirect(url_for("login"))

        return rota(*args, **kwargs)

    return rota_protegida


@app.context_processor
def injetar_contexto_global():
    return {
        "ultima_atualizacao": ultima_atualizacao_geral(),
        "usuario_logado": session.get("usuario_nome", "Visitante"),
        "csrf_token": gerar_csrf_token
    }


@app.route("/login", methods=["GET", "POST"])
def login():

    if session.get("usuario_id"):
        return redirect("/")

    if request.method == "POST":

        usuario = verificar_login(
            request.form.get("usuario", "").strip(),
            request.form.get("senha", "")
        )

        if usuario:

            # sessão nova a cada login (evita reaproveitar um cookie antigo)
            session.clear()
            session["usuario_id"] = usuario["id"]
            session["usuario_nome"] = usuario["nome"]

            return redirect("/")

        flash("Usuário ou senha inválidos.", "danger")

    return render_template("login.html")


@app.route("/logout")
def logout():

    session.clear()

    return redirect("/login")


@app.route("/")
@login_required
def index():

    setores_resumo = resumo_por_setor()
    meses_dados = paginas_por_mes()
    setores_resumo_mes = resumo_por_setor_mes_atual()

    return render_template(

        "dashboard.html",

        impressoras=listar_impressoras(),

        resumo_setor=setores_resumo,

        setores=[s[0] for s in setores_resumo],

        valores_setor=[s[2] or 0 for s in setores_resumo],

        meses=[m[0] for m in meses_dados],

        valores_mensal=[m[1] for m in meses_dados],

        total_mes_atual=total_paginas_mes_atual(),

        setores_mes=[s[0] for s in setores_resumo_mes],

        valores_setor_mes=[s[1] for s in setores_resumo_mes],

        pagina_ativa="dashboard",


    )


@app.route("/impressoras")
@login_required
def pagina_impressoras():

    status = request.args.get("status", "todas")
    visao = request.args.get("visao", "total")

    todas = listar_impressoras()

    if status == "online":
        filtradas = [i for i in todas if i[6] == "Online"]
    elif status == "offline":
        filtradas = [i for i in todas if i[6] == "Offline"]
    else:
        filtradas = todas

    contadores_mes = contadores_mes_atual()
    total_paginas_mes = sum(contadores_mes.values())

    return render_template(

        "impressoras.html",

        impressoras=filtradas,

        visao=visao,

        contadores_mes=contadores_mes if visao == "mensal" else {},

        total_paginas_mes=total_paginas_mes,

        pagina_ativa="impressoras",


    )


@app.route("/configuracoes")
@login_required
def configuracoes():

    return render_template(
        "configuracoes.html",
        pagina_ativa="configuracoes",
    )


@app.route("/conta", methods=["GET", "POST"])
@login_required
def conta():

    if request.method == "POST":

        senha_atual = request.form.get("senha_atual", "")
        senha_nova = request.form.get("senha_nova", "")
        senha_confirma = request.form.get("senha_confirma", "")

        if senha_nova != senha_confirma:
            flash("A nova senha e a confirmação não são iguais.", "danger")

        elif len(senha_nova) < 6:
            flash("A nova senha precisa ter pelo menos 6 caracteres.", "danger")

        elif alterar_senha(session["usuario_id"], senha_atual, senha_nova):
            flash("Senha alterada com sucesso.", "success")

        else:
            flash("Senha atual incorreta.", "danger")

        return redirect("/conta")

    usuario = obter_usuario(session["usuario_id"])

    return render_template(
        "conta.html",
        pagina_ativa="conta",
        usuario_nome=usuario[1] if usuario else session.get("usuario_nome"),
        usuario_login=usuario[2] if usuario else "",
    )


@app.route("/consumiveis")
@login_required
def consumiveis():

    from datetime import date, timedelta

    from services.alertas_toner import (
        PADROES, ConfigEmailErro, carregar_config, nivel_do_toner,
        sugestao_pedido, leitura_velha
    )

    try:
        cfg = carregar_config()
        email_status = "ok" if cfg and cfg["ativo"] else ("desativado" if cfg else "sem_config")
    except ConfigEmailErro as erro:
        cfg = None
        email_status = str(erro)

    limites = cfg or PADROES

    toners = situacao_toners()

    for t in toners:
        t["nivel"] = nivel_do_toner(t["pct"], limites)
        t["leitura_velha"] = leitura_velha(t["ultima_coleta"])

    # mais urgentes primeiro; sem leitura de toner no fim
    toners.sort(key=lambda t: (t["pct"] is None, t["pct"] if t["pct"] is not None else 0))

    hoje = date.today()

    return render_template(
        "consumiveis.html",
        pagina_ativa="consumiveis",
        toners=toners,
        limites=limites,
        email_status=email_status,
        pedido=sugestao_pedido(toners, limites),
        trocas_recentes=listar_trocas(limite=30),
        trocas_meses=trocas_por_mes(6),
        trocas_semana=contar_trocas((hoje - timedelta(days=7)).isoformat()),
        trocas_mes=contar_trocas(hoje.replace(day=1).isoformat()),
        outros=listar_outros_consumiveis(),
        monitor=monitor_estado,
    )


@app.route("/visao-3d")
@login_required
def visao_3d():

    return render_template("visao_3d.html", pagina_ativa="visao3d")


@app.route("/api/impressoras-3d")
@login_required
def api_impressoras_3d():
    """Dados da tela 3D (atualizados pela página a cada minuto)."""

    from services.alertas_toner import PADROES, ConfigEmailErro, carregar_config, nivel_do_toner

    try:
        limites = carregar_config() or PADROES
    except ConfigEmailErro:
        limites = PADROES

    conn = conectar_db()
    cadastro = {
        linha[0]: linha for linha in conn.execute("""
            SELECT id, ip, serial, contador, ultimo_erro, toner_fonte,
                   contador_atualizado, contador_fonte
            FROM impressoras
        """).fetchall()
    }
    outros = {}
    for impressora_id, tipo, descricao, pct in conn.execute("""
        SELECT impressora_id, tipo, descricao, pct FROM consumiveis
        WHERE tipo <> 'toner' ORDER BY impressora_id, indice
    """).fetchall():
        outros.setdefault(impressora_id, []).append(
            {"tipo": tipo, "descricao": descricao, "pct": pct}
        )
    conn.close()

    mes = contadores_mes_atual()

    from services.monitor_consumiveis import paginas_recentes, situacao

    impressoras = []
    for t in situacao_toners():
        id_, ip, serial, contador, erro, fonte, contador_em, contador_fonte = cadastro.get(
            t["id"], (t["id"], "", None, 0, None, None, None, None))
        impressoras.append({
            "id": t["id"],
            "nome": t["nome"],
            "setor": t["setor"],
            "modelo": t["modelo"],
            "ip": ip,
            "serial": serial,
            "status": t["status"],
            "erro": erro,
            "contador": contador or 0,
            "paginas_mes": mes.get(t["id"], 0),
            "toner": t["pct"],
            "toner_sensor": t["pct_sensor"],
            "toner_estimado": t["estimado"],
            "nivel": nivel_do_toner(t["pct"], limites),
            "previsao_dias": t["previsao_dias"],
            "ultima_troca": t["ultima_troca"],
            "ultima_leitura": t["ultima_coleta"],
            "fonte": fonte,
            # contador/status (a cada minuto) separado do toner (a cada hora)
            "ultima_leitura_contador": contador_em,
            "fonte_contador": contador_fonte,
            "outros": outros.get(t["id"], []),
            # páginas impressas no último minuto (animação de papel saindo)
            "imprimindo": paginas_recentes(t["id"]),
            # sem papel, atolada, porta aberta... (SNMP, a cada minuto)
            "avisos": situacao.get(t["id"], {}).get("avisos", []),
            "gravidade_aviso": situacao.get(t["id"], {}).get("gravidade"),
            "aviso_desde": situacao.get(t["id"], {}).get("desde"),
        })

    return jsonify({
        "impressoras": impressoras,
        "limites": {
            "baixo": limites["toner_baixo"],
            "critico": limites["toner_critico"],
            "atencao": limites["toner_atencao"],
        },
    })


@app.route("/api/impressoras-3d/<int:id>/atualizar", methods=["POST"])
@login_required
def api_impressora_3d_atualizar(id):
    """Botão "Atualizar" da tela 3D: lê essa impressora por SNMP agora."""

    from services.monitor_consumiveis import ler_agora

    erro = ler_agora(id)

    if erro:
        return jsonify({"ok": False, "erro": erro}), 502

    return jsonify({"ok": True})


@app.route("/toner/troca/<int:id>", methods=["POST"])
@login_required
def toner_registrar_troca(id):

    if registrar_troca_manual(id):
        flash("Troca de toner registrada.", "success")
    else:
        flash("Impressora não encontrada.", "danger")

    return redirect("/consumiveis")


@app.route("/toner/troca/<int:id>/excluir", methods=["POST"])
@login_required
def toner_excluir_troca(id):

    excluir_troca(id)

    flash("Troca removida.", "warning")

    return redirect("/consumiveis")


@app.route("/relatorios")
@login_required
def relatorios():

    meses = meses_disponiveis()

    mes_selecionado = request.args.get("mes", meses[0] if meses else "")

    if mes_selecionado not in meses:
        meses.insert(0, mes_selecionado)

    linhas_relatorio = relatorio_impressoras_mes(mes_selecionado)
    resumo_setor_mes = resumo_por_setor_mes(mes_selecionado)

    total_mes = sum(linha[3] for linha in linhas_relatorio)

    return render_template(
        "relatorios.html",
        pagina_ativa="relatorios",
        meses=meses,
        mes_selecionado=mes_selecionado,
        linhas_relatorio=linhas_relatorio,
        resumo_setor_mes=resumo_setor_mes,
        total_mes=total_mes,
    )


@app.route("/api/alertas-criticos")
@login_required
def api_alertas_criticos():
    """Erros críticos acontecendo agora (bipe e sino do topo, todas as páginas)."""

    from database import ocorrencias_abertas
    from services.ocorrencias import critica

    return jsonify({"criticos": [o for o in ocorrencias_abertas() if critica(o)]})


@app.route("/relatorios/ocorrencias")
@login_required
def relatorio_ocorrencias():
    """Erros do visor e falta de comunicação: o que mais acontece, onde e quando."""

    from services import ocorrencias as oc
    from database import primeira_ocorrencia

    periodo = request.args.get("periodo", "7d")
    if periodo not in dict(oc.PERIODOS):
        periodo = "7d"

    filtros = {
        "periodo": periodo,
        "de": request.args.get("de") or None,
        "ate": request.args.get("ate") or None,
        "impressora_id": request.args.get("impressora", type=int),
        "setor": request.args.get("setor") or None,
        "tipo": request.args.get("tipo") or None,
    }

    dados = oc.montar(**filtros)

    if request.args.get("formato") == "csv":
        import csv
        import io
        from flask import Response

        saida = io.StringIO()
        w = csv.writer(saida, delimiter=";")
        w.writerow(["Impressora", "Setor", "Modelo", "Tipo", "Texto no visor", "Gravidade",
                    "Início", "Fim", "Duração no período", "Duração total"])
        for o in dados["lista"]:
            w.writerow([o["impressora"], o["setor"], o["modelo"] or "", o["tipo"], o["descricao"],
                        "Crítico" if o["gravidade"] == "critico" else "Atenção",
                        o["inicio"], o["fim"] or "em aberto", o["duracao"], o["duracao_total"]])
        nome = f"ocorrencias_{dados['inicio']:%Y%m%d}_{dados['fim']:%Y%m%d}.csv"
        return Response("\ufeff" + saida.getvalue(), mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename={nome}"})

    return render_template(
        "relatorio_ocorrencias.html",
        pagina_ativa="relatorios",
        dados=dados,
        filtros=filtros,
        periodos=oc.PERIODOS,
        desde=primeira_ocorrencia(),
        maior_dia=max([d["total"] for d in dados["serie"]] or [0]),
    )


@app.route("/historico-geral")
@login_required
def historico_geral():

    return render_template(
        "historico_geral.html",
        impressoras=listar_impressoras(),
        pagina_ativa="historico",
    )


@app.route("/adicionar", methods=["GET", "POST"])
@login_required
def adicionar():

    if request.method == "POST":

        try:

            adicionar_impressora(

                request.form["nome"],

                request.form["setor"],

                request.form["ip"]

            )

            flash(

                "Impressora cadastrada com sucesso.",

                "success"

            )

        except Exception as erro:

            flash(

                str(erro),

                "danger"

            )

        return redirect("/impressoras")

    return render_template(
        "adicionar.html",
        pagina_ativa="impressoras",
    )


@app.route("/editar/<int:id>", methods=["GET", "POST"])
@login_required
def editar(id):

    impressora = obter_impressora_por_id(id)

    if not impressora:
        flash("Impressora não encontrada.", "danger")
        return redirect("/impressoras")

    if request.method == "POST":

        try:

            editar_impressora(
                id,
                request.form["nome"],
                request.form["setor"],
                request.form["ip"]
            )

            flash("Impressora atualizada com sucesso.", "success")

        except Exception as erro:

            flash(str(erro), "danger")

        return redirect("/impressoras")

    return render_template(
        "editar.html",
        impressora=impressora,
        pagina_ativa="impressoras",
    )


@app.route("/atualizar/<int:id>", methods=["POST"])
@login_required
def atualizar(id):

    if atualizar_uma(id):

        flash(

            "Impressora atualizada.",

            "success"

        )

    else:

        flash(

            "Erro ao atualizar impressora.",

            "danger"

        )

    return redirect("/impressoras")


@app.route("/atualizar_todas", methods=["POST"])
@login_required
def atualizar_todas_rota():

    resultado = atualizar_todas()

    flash(

        f"{resultado['sucesso']} atualizadas | {resultado['erro']} falharam",

        "info"

    )

    return redirect("/impressoras")


@app.route("/historico/<int:id>")
@login_required
def ver_historico(id):

    return render_template(

        "historico.html",

        historico=historico(id),

        pagina_ativa="historico",


    )


@app.route("/excluir/<int:id>", methods=["POST"])
@login_required
def excluir(id):

    excluir_impressora(id)

    flash(

        "Impressora removida.",

        "warning"

    )

    return redirect("/impressoras")


if __name__ == "__main__":

    # waitress: servidor próprio pra produção (o app.run do Flask é só pra
    # desenvolvimento). Porta configurável pela variável de ambiente PORTA.
    import logging
    from logging.handlers import RotatingFileHandler

    from waitress import serve

    # o painel roda via pythonw (sem console): erros vão pra logs/painel.log
    (PASTA_APP / "logs").mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        handlers=[RotatingFileHandler(
            PASTA_APP / "logs" / "painel.log",
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8"
        )]
    )

    # leitura de consumíveis por SNMP a cada 1 minuto, em segundo plano
    from services.monitor_consumiveis import iniciar as iniciar_monitor
    iniciar_monitor()

    serve(
        app,
        host="0.0.0.0",
        port=int(os.environ.get("PORTA", 5000)),
        threads=8
    )