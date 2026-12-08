"""
Faz uma cópia do banco (impressoras.db) na pasta backups/ e apaga as cópias
com mais de DIAS_GUARDAR dias. Usado pela tarefa agendada "Backup Impressoras"
(todo dia às 18h), mas também pode ser rodado na mão:

    venv\\Scripts\\python.exe backup.py

Usa a API de backup do próprio SQLite, então a cópia sai consistente mesmo
se o painel ou a coleta estiverem gravando no banco na mesma hora.
"""

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from database import DB

DIAS_GUARDAR = 30

PASTA_BACKUPS = Path(__file__).resolve().parent / "backups"
PASTA_BACKUPS.mkdir(exist_ok=True)

PASTA_LOGS = Path(__file__).resolve().parent / "logs"
PASTA_LOGS.mkdir(exist_ok=True)

agora = datetime.now()
destino = PASTA_BACKUPS / f"impressoras_{agora:%Y%m%d_%H%M%S}.db"

origem = sqlite3.connect(DB)
copia = sqlite3.connect(destino)

with copia:
    origem.backup(copia)

copia.close()
origem.close()

# ---- remove backups antigos ----
limite = agora - timedelta(days=DIAS_GUARDAR)
removidos = 0

for arquivo in PASTA_BACKUPS.glob("impressoras_*.db"):
    if datetime.fromtimestamp(arquivo.stat().st_mtime) < limite:
        arquivo.unlink()
        removidos += 1

linha = (
    f"{agora:%Y-%m-%d %H:%M:%S} | backup {destino.name} "
    f"({destino.stat().st_size // 1024} KB) | {removidos} antigo(s) removido(s)\n"
)

with open(PASTA_LOGS / "backup.log", "a", encoding="utf-8") as log:
    log.write(linha)

print(linha, end="")
