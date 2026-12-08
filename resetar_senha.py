"""
Reseta a senha do usuário 'admin' de volta para 'admin123'.
Rode uma vez, direto na pasta do projeto:

    py resetar_senha.py
"""

import sqlite3
import os
from werkzeug.security import generate_password_hash

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "impressoras.db")

print(f"Usando o banco em: {DB}")

if not os.path.exists(DB):
    print("ERRO: não achei o arquivo impressoras.db nessa pasta.")
    print("Rode este script dentro da pasta do projeto")
    raise SystemExit(1)

conn = sqlite3.connect(DB)
cur = conn.cursor()

cur.execute("SELECT id, usuario FROM usuarios")
usuarios = cur.fetchall()
print("Usuários encontrados neste banco:", usuarios)

nova_hash = generate_password_hash("admin123")

cur.execute("SELECT COUNT(*) FROM usuarios WHERE usuario = 'admin'")
existe = cur.fetchone()[0]

if existe:
    cur.execute("UPDATE usuarios SET senha_hash = ? WHERE usuario = 'admin'", (nova_hash,))
    print("Senha do usuário 'admin' resetada para: admin123")
else:
    cur.execute(
        "INSERT INTO usuarios (nome, usuario, senha_hash) VALUES (?, ?, ?)",
        ("Administrador", "admin", nova_hash)
    )
    print("Usuário 'admin' não existia neste banco — criado agora com senha: admin123")

conn.commit()
conn.close()

print("Pronto. Tente logar com admin / admin123")