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
    return {"ignorado": False, "hash": registro.hash_actual}


MANEJADORES: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    EVENTO_EXPEDIENTE_RECIBIDO: _manejar_expediente_recibido,
}


def procesar_evento(evento: dict[str, Any]) -> dict[str, Any]:
    manejador = MANEJADORES.get(evento.get("tipo", ""))
    if manejador is None:
        logger.warning("Evento sin manejador: %s", evento)
        return {"ignorado": True, "motivo": "tipo desconocido"}
    return manejador(evento)
