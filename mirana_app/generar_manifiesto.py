"""Genera MANIFIESTO.txt: la lista de archivos obligatorios para que la app arranque (la app la usa para avisar si falta alguno).

Uso:  python generar_manifiesto.py
"""
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
patrones = ["app.py", "requirements.txt", ".streamlit/config.toml", "config/*.py", "database/*.py", "database/schema.sql",
            "modules/*.py", "modules/asistente/*.py", "ui/*.py", "assets/*", "models/*"]
archivos = sorted({str(p.relative_to(RAIZ)).replace("\\", "/") for pat in patrones for p in RAIZ.glob(pat) if p.is_file() and "__pycache__" not in p.parts})
(RAIZ / "MANIFIESTO.txt").write_text("\n".join(archivos) + "\n", encoding="utf-8")
print(f"MANIFIESTO.txt: {len(archivos)} archivos obligatorios")
