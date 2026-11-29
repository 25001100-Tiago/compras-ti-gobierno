"""Servidor MCP (Model Context Protocol) de herramientas deterministas para los agentes.

Ejecutar:
    python -m mcp_server.server                              # stdio (clientes locales)
    python -m mcp_server.server --transport streamable-http  # HTTP en MCP_HOST:MCP_PORT/mcp

Las herramientas consultan PostgreSQL (pgvector + pg_trgm) a través del ORM de Django. Como el ORM
es síncrono y FastMCP corre en un event loop, cada llamada se ejecuta en un hilo de trabajo.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any, Callable

RAIZ = Path(__file__).resolve().parent.parent
for ruta in (str(RAIZ / "backend"), str(RAIZ)):
    if ruta not in sys.path:
        sys.path.insert(0, ruta)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

import anyio  # noqa: E402
from django.db import close_old_connections, connections  # noqa: E402
from mcp.server.fastmcp import FastMCP  # noqa: E402

from mcp_server import herramientas  # noqa: E402

mcp = FastMCP(
    "compras-ti-herramientas",
    instructions=(
        "Herramientas deterministas para redactar especificaciones técnicas sin marcas y evaluar ofertas "
        "de TI del Gobierno de Guatemala. Úselas en lugar de suponer: si una herramienta indica "
        "'requiere_revision_humana' o 'salida_de_escape', active la Salida de Escape."
    ),
    host=os.environ.get("MCP_HOST", "127.0.0.1"),
    port=int(os.environ.get("MCP_PORT", "8765")),
)


async def _en_hilo(funcion: Callable[..., dict], *args: Any) -> dict[str, Any]:
    def ejecutar() -> dict[str, Any]:
        close_old_connections()
        try:
            return funcion(*args)
        finally:
            # Las conexiones de Django son por hilo: se cierran para no dejar sesiones huérfanas
            # en los hilos del pool de anyio.
            connections.close_all()

    return await anyio.to_thread.run_sync(ejecutar)


@mcp.tool()
async def buscar_codigo_insumo(descripcion_bien: str, area_tecnica: str,
                               categoria_compra: str | None = None) -> dict[str, Any]:
    """Busca el código del Catálogo de Insumos (Guatecompras) que corresponde a un bien o servicio de TI.

    Realiza búsqueda híbrida (similitud semántica pgvector + similitud léxica pg_trgm) dentro del área
    técnica y devuelve candidatos únicos (sin códigos genéricos duplicados) con su puntaje.

    Args:
        descripcion_bien: descripción en lenguaje natural del bien/servicio (perfil de uso incluido,
            p. ej. "laptop liviana para directores" vs "estación de trabajo para programadores").
        area_tecnica: una de ciberseguridad, infraestructura_nube, desarrollo_software, soporte_hardware.
        categoria_compra: equipo_computo / accesorios (código OBLIGATORIO) o software_licencias /
            desarrollo_servicios (código OPCIONAL: si no hay uno aplicable no se exige revisión humana).

    Returns:
        candidatos ordenados, codigo_recomendado (None si hay ambigüedad o baja confianza),
        codigo_obligatorio y requiere_revision_humana + motivo.
    """
    return await _en_hilo(herramientas.buscar_codigo_insumo, descripcion_bien, area_tecnica, 5, categoria_compra)


@mcp.tool()
async def auditar_sesgo_y_marcas(especificacion_json: str, permitir_excepciones: bool = False) -> dict[str, Any]:
    """Audita una especificación técnica o un dictamen (JSON) contra sesgos que limitan la libre competencia.

    Detecta: menciones a marcas o líneas de producto registradas (Intel, AMD, Cisco, Fortinet, Dell, HP,
    Microsoft, etc.), plazos irrealizables (entrega inmediata, < 3 días, disponibilidad 100 %) y
    contradicciones técnicas. Modo ESTRICTO por defecto (documentos finales: ninguna marca, ni siquiera en
    ``excepciones_compatibilidad``; la compatibilidad se documenta en el anexo de Justificación Técnica).
    ``permitir_excepciones=True`` reproduce el modo heredado que exime marcas justificadas.

    Returns:
        aprobado (False si hay hallazgos de severidad alta), hallazgos con campo/fragmento/sugerencia y
        excepciones_aplicadas.
    """
    return await _en_hilo(herramientas.auditar_sesgo_y_marcas, especificacion_json, permitir_excepciones)


@mcp.tool()
async def consultar_plantillas_rag(area_tecnica: str, requerimiento: str,
                                   tipo_documento: str = "plantilla_especificacion") -> dict[str, Any]:
    """Recupera los documentos RAG activos e indexados más similares al requerimiento.

    Búsqueda híbrida sobre los documentos del área técnica (con respaldo en todo el acervo si el área no tiene
    documentos) y, para cada uno, los fragmentos indexados más relevantes del índice vectorial.
    ``tipo_documento``: plantilla_especificacion (defecto), plantilla_dictamen, normativa o guia_tecnica.
    Use el contenido devuelto como base y cite el título del documento.
    """
    return await _en_hilo(herramientas.consultar_plantillas_rag, area_tecnica, requerimiento, 3, tipo_documento)


@mcp.tool()
async def verificar_regla_producto_superior(requisito_minimo: str, ofertado_proveedor: str) -> dict[str, Any]:
    """Compara numéricamente un requisito mínimo con lo ofertado por el proveedor.

    Soporta RAM/almacenamiento (MB/GB/TB), núcleos/hilos/vCPU, throughput (Mbps/Gbps/GbE), frecuencia,
    SLA (%), tiempos (horas/días/meses/años, detectando si menor es mejor, p. ej. tiempo de respuesta),
    peso, puertos, etc. Califica CUMPLE, SUPERA_VALIDO (producto superior, cuenta como cumplimiento) o
    NO_CUMPLE; si no puede interpretar los valores devuelve REVISION_HUMANA con salida_de_escape=True.
    """
    return await _en_hilo(herramientas.verificar_regla_producto_superior, requisito_minimo, ofertado_proveedor)


def main() -> None:
    parser = argparse.ArgumentParser(description="Servidor MCP de herramientas deterministas")
    parser.add_argument("--transport", default="stdio", choices=["stdio", "sse", "streamable-http"])
    args = parser.parse_args()
    mcp.run(transport=args.transport)


if __name__ == "__main__":
    main()
