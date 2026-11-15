#!/usr/bin/env python
"""Utilidad de línea de comandos de Django para compras-ti-gobierno."""
import os
import sys
from pathlib import Path


def main() -> None:
    raiz = Path(__file__).resolve().parent
    # Permite importar backend/* y paquetes de la raíz del repositorio (p. ej. mcp_server).
    for ruta in (str(raiz), str(raiz.parent)):
        if ruta not in sys.path:
            sys.path.insert(0, ruta)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
