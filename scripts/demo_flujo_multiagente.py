"""Demostración end-to-end de la Fase 3 contra la infraestructura real del docker-compose.

Ejecuta el grafo de especificación (marca infiltrada → re-redacción) y el de dictamen (producto
superior) con:
- herramientas consumidas por protocolo MCP (``MCP_URL``, streamable-http),
- eventos de avance publicados en Kafka (``eventos-compras-ti``),
- trazas de LangChain/LangGraph en MLflow (``mlflow.langchain.autolog``),
- LLM real (OpenRouter) si hay ``OPENROUTER_API_KEY``; si no, el guion simulado de las pruebas.

Uso:
    docker compose run --rm -e MCP_URL=http://mcp-server:8765/mcp backend python scripts/demo_flujo_multiagente.py
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RAIZ / "backend"), str(RAIZ), str(RAIZ / "tests")]
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402

from agentes.grafo_dictamen import ejecutar_grafo_dictamen  # noqa: E402
from agentes.grafo_especificacion import ejecutar_grafo_especificacion  # noqa: E402
from agentes.infraestructura import (  # noqa: E402
    Dependencias, LLMSimulado, PublicadorKafka, crear_cliente_herramientas, openrouter_configurado,
)
from core.models import BitacoraGobernanza, EvaluacionOferta, ExpedienteCompra  # noqa: E402
from test_flujo_multiagente import (  # noqa: E402
    ESPEC_APROBADA, ITEMS_SUPERIORES, OFERTA_SUPERIOR, OFICIO_CON_MARCA, guion_auditor, guion_evaluador,
    guion_principal_especificacion,
)


def dependencias(guion_principal) -> Dependencias:
    if openrouter_configurado():
        base = Dependencias.produccion()
        return Dependencias(base.llm_principal, base.llm_auditor, crear_cliente_herramientas(), PublicadorKafka())
    return Dependencias(LLMSimulado("mock/claude-principal", guion_principal),
                        LLMSimulado("mock/openai-auditor", guion_auditor),
                        crear_cliente_herramientas(), PublicadorKafka())


def main() -> None:
    sufijo = uuid.uuid4().hex[:6].upper()
    print(f"modo_llm={'openrouter' if openrouter_configurado() else 'simulado'} mcp={settings.MCP_URL or 'en-proceso'} "
          f"kafka_topico={settings.KAFKA_TOPIC_AVANCE_AGENTES} mlflow={settings.MLFLOW_TRACKING_URI}")

    expediente = ExpedienteCompra.objects.create(
        codigo_expediente=f"DEMO-F3-{sufijo}", unidad_requirente="Unidad de Redes", oficio_solicitud_texto=OFICIO_CON_MARCA,
    )
    deps = dependencias(guion_principal_especificacion())
    ejecucion = ejecutar_grafo_especificacion(expediente, deps)
    e = ejecucion.estado
    print(f"especificacion: estado={e['estado_flujo']} ciclos={e.get('ciclo_reredaccion')} "
          f"insumo={e.get('asignacion_insumo', {}).get('codigo_insumo')} pausado={ejecucion.pausado}")
    for r in BitacoraGobernanza.objects.filter(expediente=expediente):
        print(f"  #{r.paso_numero} {r.agente_rol:32} modelo={r.modelo_llm:22} tokens={r.tokens_entrada}+{r.tokens_salida} "
              f"{r.latencia_ms}ms hash={r.hash_actual[:16]}")
    ejecucion.reanudar({"aprobado": True, "nombre_director": "Director(a) de TI (demo)"})
    print("integridad_especificacion:", BitacoraGobernanza.verificar_integridad_expediente(expediente.pk))

    aprobado = ExpedienteCompra.objects.create(
        codigo_expediente=f"DEMO-F3-{sufijo}-D", unidad_requirente="Unidad de Desarrollo", oficio_solicitud_texto="Laptops",
        area_tecnica="soporte_hardware", borrador_especificacion_json=ESPEC_APROBADA, auditoria_antisesgo_aprobada=True,
        aprobado_por_director=True, estado=ExpedienteCompra.Estado.APROBADO_Y_FIRMADO,
    )
    oferta = EvaluacionOferta.objects.create(expediente=aprobado, nombre_proveedor="Tecnología Superior, S.A.",
                                             nit_proveedor="1234567-8", monto_ofertado_gtq="85000.00",
                                             texto_oferta_extraido=OFERTA_SUPERIOR)
    ejecucion = ejecutar_grafo_dictamen(oferta, dependencias(guion_evaluador(ITEMS_SUPERIORES)))
    oferta.refresh_from_db()
    print(f"dictamen: estado={ejecucion.estado['estado_flujo']} dictamen={oferta.dictamen_binario} "
          f"items={json.dumps([i['calificacion_item'] for i in oferta.matriz_evaluacion_json])} "
          f"hash={oferta.hash_dictamen_final[:16]}")
    print("integridad_dictamen:", BitacoraGobernanza.verificar_integridad_expediente(aprobado.pk))
    print(f"CODIGOS {expediente.codigo_expediente} {aprobado.codigo_expediente}")


if __name__ == "__main__":
    main()
