"""
Testa a configuração de e-mail mandando um e-mail de teste para os
destinatários do config_email.json (só a equipe, nunca o fornecedor). Não
marca nada como enviado: os alertas, o relatório semanal e o mensal de
verdade continuam funcionando normalmente.

    venv\\Scripts\\python.exe testar_email.py                 (relatório semanal)
    venv\\Scripts\\python.exe testar_email.py mensal          (relatório do mês passado)
    venv\\Scripts\\python.exe testar_email.py mensal 2026-10  (relatório de um mês)
"""

import sys
from datetime import date

from database import criar_banco
from services.alertas_toner import (
    ConfigEmailErro, carregar_config, enviar_email, montar_resumo,
    montar_relatorio_mensal, _mes_anterior
)

criar_banco()

try:
    cfg = carregar_config()
except ConfigEmailErro as erro:
    sys.exit(f"ERRO: {erro}")

if cfg is None:
    sys.exit("ERRO: falta o config_email.json (copie o config_email.exemplo.json e preencha)")

if len(sys.argv) > 1 and sys.argv[1] == "mensal":
    mes = sys.argv[2] if len(sys.argv) > 2 else _mes_anterior(date.today().strftime("%Y-%m"))
    assunto, html, texto, anexos = montar_relatorio_mensal(cfg, mes)
else:
    assunto, html, texto = montar_resumo(cfg)
    anexos = ()

try:
    enviar_email(cfg, "[TESTE] " + assunto, html, texto, anexos=anexos)
except Exception as erro:
    sys.exit(f"ERRO ao enviar: {type(erro).__name__}: {erro}")

print(f"E-mail de teste enviado ({assunto}) para: " + ", ".join(cfg["destinatarios"]))
