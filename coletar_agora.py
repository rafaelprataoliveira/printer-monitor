"""
Coleta o contador de todas as impressoras cadastradas e grava no histórico.
Usado pela tarefa agendada "Coleta Impressoras" (08h e 17h), mas também
pode ser rodado na mão:

    venv\\Scripts\\python.exe coletar_agora.py
"""

from datetime import datetime
from pathlib import Path

from database import criar_banco
from services.impressoras import atualizar_todas

PASTA_LOGS = Path(__file__).resolve().parent / "logs"
PASTA_LOGS.mkdir(exist_ok=True)

criar_banco()

inicio = datetime.now()
resultado = atualizar_todas()
fim = datetime.now()

linha = (
    f"{inicio:%Y-%m-%d %H:%M:%S} | "
    f"{resultado['sucesso']} ok | {resultado['erro']} falharam | "
    f"{(fim - inicio).seconds}s\n"
)

with open(PASTA_LOGS / "coleta_automatica.log", "a", encoding="utf-8") as log:
    log.write(linha)

print(linha, end="")

# ---- Alertas de toner por e-mail (nunca derruba a coleta) ----
from services.alertas_toner import processar

with open(PASTA_LOGS / "alertas_toner.log", "a", encoding="utf-8") as log:
    for frase in processar():
        log.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} | {frase}\n")
        print(frase)
