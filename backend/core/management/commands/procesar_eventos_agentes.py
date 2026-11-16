"""Consumidor Kafka del agent-worker: procesa eventos de expedientes en segundo plano."""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from core.eventos import deserializar, procesar_evento

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Consume eventos del bus Kafka y ejecuta los agentes correspondientes."

    def add_arguments(self, parser):
        parser.add_argument("--max-reintentos", type=int, default=30)

    def handle(self, *args, **options):
        from kafka import KafkaConsumer
        from kafka.errors import NoBrokersAvailable

        consumidor = None
        for intento in range(1, options["max_reintentos"] + 1):
            try:
                consumidor = KafkaConsumer(
                    settings.KAFKA_TOPIC_EXPEDIENTES,
                    bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
                    group_id="agent-worker",
                    value_deserializer=deserializar,
                    auto_offset_reset="earliest",
                    enable_auto_commit=True,
                )
                break
            except NoBrokersAvailable:
                logger.warning("Kafka no disponible (intento %s); reintentando en 5 s", intento)
                time.sleep(5)
        if consumidor is None:
            raise SystemExit("No fue posible conectar con Kafka.")

        self.stdout.write(self.style.SUCCESS(
            f"agent-worker escuchando '{settings.KAFKA_TOPIC_EXPEDIENTES}' en {settings.KAFKA_BOOTSTRAP_SERVERS}"
        ))
        # Latido para el healthcheck de Docker: se renueva en cada ciclo de poll (y tras cada evento).
        latido = Path(os.environ.get("AGENT_WORKER_LATIDO", "/tmp/agent-worker.latido"))
        while True:
            latido.touch()
            for mensajes in consumidor.poll(timeout_ms=5000).values():
                for mensaje in mensajes:
                    try:
                        resultado = procesar_evento(mensaje.value)
                        logger.info("Evento procesado %s → %s", mensaje.value, resultado)
                    except Exception:  # el worker no debe morir por un evento defectuoso
                        logger.exception("Error procesando evento %s", mensaje.value)
                    latido.touch()
