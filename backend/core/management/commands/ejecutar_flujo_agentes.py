"""Ejecuta manualmente el grafo de Especificación (``--expediente``) o de Dictamen (``--oferta``).

Útil cuando el agent-worker no tiene OPENROUTER_API_KEY: ``--llm simulado`` corre el flujo completo con
agentes deterministas (MCP, Kafka, MLflow y bitácora reales). Imprime un resumen JSON.
"""
from __future__ import annotations

import json
import time

from django.core.management.base import BaseCommand, CommandError

from core.models import EvaluacionOferta, ExpedienteCompra


class Command(BaseCommand):
    help = "Ejecuta el flujo multiagente de un expediente u oferta."

    def add_arguments(self, parser):
        grupo = parser.add_mutually_exclusive_group(required=True)
        grupo.add_argument("--expediente", type=int)
        grupo.add_argument("--oferta", type=int)
        parser.add_argument("--llm", choices=["auto", "openrouter", "claude-cli", "simulado"], default="auto")

    def handle(self, *args, **opciones):
        from agentes.grafo_dictamen import ejecutar_grafo_dictamen
        from agentes.grafo_especificacion import ejecutar_grafo_especificacion
        from agentes.infraestructura import Dependencias, ErrorAgente

        try:
            deps = Dependencias.produccion(llm=opciones["llm"])
        except ErrorAgente as exc:
            raise CommandError(str(exc)) from exc
        inicio = time.perf_counter()
        if opciones["expediente"]:
            ejecucion = ejecutar_grafo_especificacion(ExpedienteCompra.objects.get(pk=opciones["expediente"]), deps)
        else:
            ejecucion = ejecutar_grafo_dictamen(
                EvaluacionOferta.objects.select_related("expediente").get(pk=opciones["oferta"]), deps
            )
        estado = ejecucion.estado
        self.stdout.write(json.dumps({
            "estado_flujo": estado.get("estado_flujo"), "salida_de_escape": estado.get("salida_de_escape", False),
            "motivo_escape": estado.get("motivo_escape"), "pasos": len(estado.get("hashes_bitacora", [])),
            "segundos": round(time.perf_counter() - inicio, 3), "llm": opciones["llm"],
        }, ensure_ascii=False))
