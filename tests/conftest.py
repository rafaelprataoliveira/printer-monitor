import sys
from pathlib import Path

# testes rodam a partir da raiz do projeto (services/ e database.py)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
