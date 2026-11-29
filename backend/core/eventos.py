"""Bus de eventos (Kafka) para disparar el procesamiento asíncrono de expedientes por los agentes."""
from __future__ import annotations

import json
import logging
from typing import Any, Callable

from django.conf import settings
from django.db import transaction

from .models import ExpedienteCompra, registrar_paso_bitacora

logger = logging.getLogger(__name__)

EVENTO_EXPEDIENTE_RECIBIDO = "EXPEDIENTE_RECIBIDO"


def serializar(evento: dict[str, Any]) -> bytes:
    return json.dumps(evento, ensure_ascii=False).encode("utf-8")


def deserializar(crudo: bytes) -> dict[str, Any]:
    return json.loads(crudo.decode("utf-8"))


def publicar_evento(evento: dict[str, Any], *, productor=None) -> None:
    """Publica un evento en el tópico de expedientes. ``productor`` permite inyectar un doble en pruebas."""
    if productor is None:
        from kafka import KafkaProducer  # import diferido: no requerido para pruebas unitarias

        productor = KafkaProducer(bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS, value_serializer=serializar)
    productor.send(settings.KAFKA_TOPIC_EXPEDIENTES, evento)
    productor.flush()


def _manejar_expediente_recibido(evento: dict[str, Any]) -> dict[str, Any]:
    with transaction.atomic():
        expediente = ExpedienteCompra.objects.select_for_update().get(pk=evento["expediente_id"])
        if expediente.estado != ExpedienteCompra.Estado.RECIBIDO:
            return {"ignorado": True, "motivo": f"estado actual {expediente.estado}"}
        expediente.estado = ExpedienteCompra.Estado.EN_PROCESO_AGENTES
        expediente.save(update_fields=["estado", "actualizado_en"])
        registro = registrar_paso_bitacora(
            expediente,
            agente_rol="orquestador",
            fase="recepcion",
            entrada_resumen={"evento": evento.get("tipo"), "codigo_expediente": expediente.codigo_expediente},
            salida_estructurada={"estado": expediente.estado},
            modelo_llm="determinista",
        )
    resultado: dict[str, Any] = {"ignorado": False, "hash": registro.hash_actual}
    if settings.AGENTES_AUTO_EJECUTAR:
        resultado["grafo"] = _manejar_generar_especificacion({"expediente_id": expediente.pk})
    return resultado


def _resumen_ejecucion(ejecucion) -> dict[str, Any]:
    estado = ejecucion.estado
    return {"estado_flujo": estado.get("estado_flujo"), "salida_de_escape": estado.get("salida_de_escape", False),
            "motivo_escape": estado.get("motivo_escape"), "pasos": len(estado.get("hashes_bitacora", []))}


def _manejar_generar_especificacion(evento: dict[str, Any]) -> dict[str, Any]:
    from agentes.grafo_especificacion import ejecutar_grafo_especificacion
    from agentes.infraestructura import llm_configurado

    if not llm_configurado():
        return {"ignorado": True, "motivo": "LLM no configurado (LLM_PROVIDER=" + settings.LLM_PROVIDER + ")"}
    expediente = ExpedienteCompra.objects.get(pk=evento["expediente_id"])
    return _resumen_ejecucion(
        ejecutar_grafo_especificacion(expediente, observaciones_director=evento.get("observaciones_director", ""))
    )


def _manejar_evaluar_oferta(evento: dict[str, Any]) -> dict[str, Any]:
    from agentes.grafo_dictamen import ejecutar_grafo_dictamen
    from agentes.infraestructura import llm_configurado

    from .models import EvaluacionOferta

    if not llm_configurado():
        return {"ignorado": True, "motivo": "LLM no configurado (LLM_PROVIDER=" + settings.LLM_PROVIDER + ")"}
    oferta = EvaluacionOferta.objects.select_related("expediente").get(pk=evento["oferta_id"])
    return _resumen_ejecucion(ejecutar_grafo_dictamen(oferta))


EVENTO_GENERAR_ESPECIFICACION = "GENERAR_ESPECIFICACION"
EVENTO_EVALUAR_OFERTA = "EVALUAR_OFERTA"

MANEJADORES: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    EVENTO_EXPEDIENTE_RECIBIDO: _manejar_expediente_recibido,
    EVENTO_GENERAR_ESPECIFICACION: _manejar_generar_especificacion,
    EVENTO_EVALUAR_OFERTA: _manejar_evaluar_oferta,
}


def procesar_evento(evento: dict[str, Any]) -> dict[str, Any]:
    manejador = MANEJADORES.get(evento.get("tipo", ""))
    if manejador is None:
        logger.warning("Evento sin manejador: %s", evento)
        return {"ignorado": True, "motivo": "tipo desconocido"}
    return manejador(evento)
