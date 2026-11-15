"""Servidor MCP de herramientas deterministas (esqueleto de Fase 1; herramientas en Fase 2)."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
for ruta in (str(RAIZ / "backend"), str(RAIZ)):
    if ruta not in sys.path:
        sys.path.insert(0, ruta)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from mcp.server.fastmcp import FastMCP  # noqa: E402

mcp = FastMCP(
    "compras-ti-herramientas",
    host=os.environ.get("MCP_HOST", "127.0.0.1"),
    port=int(os.environ.get("MCP_PORT", "8765")),
)


@mcp.tool()
def estado_sistema() -> dict:
    """Devuelve el conteo de insumos y precedentes disponibles para las herramientas."""
    from core.models import CatalogoInsumo, DocumentoPrecedenteRAG

    return {"insumos": CatalogoInsumo.objects.count(), "precedentes": DocumentoPrecedenteRAG.objects.count()}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--transport", default="stdio", choices=["stdio", "sse", "streamable-http"])
    args = parser.parse_args()
    mcp.run(transport=args.transport)


if __name__ == "__main__":
    main()
