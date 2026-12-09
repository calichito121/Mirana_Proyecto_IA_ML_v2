"""Comprueba en tu computadora que el proyecto esté completo y que sus módulos se puedan importar.

Uso:  python verificar_instalacion.py
"""
import importlib
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))
faltan = [f for f in (RAIZ / "MANIFIESTO.txt").read_text(encoding="utf-8").split() if not (RAIZ / f).exists()] if (RAIZ / "MANIFIESTO.txt").exists() else []
print("Archivos faltantes:", faltan or "ninguno")
malos = []
for archivo in sorted(RAIZ.glob("modules/**/*.py")) + sorted(RAIZ.glob("database/*.py")) + sorted(RAIZ.glob("config/*.py")):
    if archivo.name == "__init__.py":
        continue
    nombre = ".".join(archivo.relative_to(RAIZ).with_suffix("").parts)
    try:
        importlib.import_module(nombre)
    except Exception as exc:  # noqa: BLE001
        malos.append((nombre, repr(exc)))
print("Módulos con error:", malos or "ninguno")
sys.exit(1 if faltan or malos else 0)
