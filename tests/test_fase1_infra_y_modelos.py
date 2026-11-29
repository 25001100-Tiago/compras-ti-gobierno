"""Fase 1 — infraestructura, modelos de gobernanza, semilla y health check."""
from __future__ import annotations

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import Client

from core.models import (
    HASH_GENESIS,
    BitacoraGobernanza,
    CatalogoInsumo,
    DocumentoPrecedenteRAG,
    EvaluacionOferta,
    ExpedienteCompra,
    calcular_hash_bitacora,
    registrar_paso_bitacora,
    sellar_dictamen,
)

PERFILES_COMPUTO = [
    "Estación de trabajo para desarrollo de software",
    "Computadora portátil ejecutiva liviana",
    "Computadora de escritorio administrativa",
    "Computadora portátil robusta para soporte técnico de campo",
    "Computadora todo en uno para atención al público",
]


@pytest.fixture
def expediente(db):
    return ExpedienteCompra.objects.create(
        codigo_expediente="DTI-2026-001",
        unidad_requirente="Dirección de Informática",
        oficio_solicitud_texto="Se solicita la adquisición de 10 estaciones de trabajo para desarrollo.",
        area_tecnica="soporte_hardware",
    )


def _item(requisito, minimo, ofertado, calificacion, pagina=1):
    return {
        "requisito": requisito,
        "especificacion_minima": minimo,
        "ofertado_por_proveedor": ofertado,
        "pagina_evidencia": pagina,
        "calificacion_item": calificacion,
        "justificacion": f"{ofertado} frente a mínimo {minimo}",
    }


# ---------------------------------------------------------------- a) semilla
@pytest.mark.django_db
def test_seed_pobla_insumos_diferenciados_y_precedentes_sin_duplicar():
    call_command("seed_datos_ti", verbosity=0)
    insumos_1 = CatalogoInsumo.objects.count()
    precedentes_1 = DocumentoPrecedenteRAG.objects.count()

    call_command("seed_datos_ti", verbosity=0)  # segunda corrida: idempotente
    assert CatalogoInsumo.objects.count() == insumos_1
    assert DocumentoPrecedenteRAG.objects.count() == precedentes_1

    assert insumos_1 >= 20
    areas = set(CatalogoInsumo.objects.values_list("area_tecnica", flat=True))
    assert areas == {"ciberseguridad", "infraestructura_nube", "desarrollo_software", "soporte_hardware"}

    # Cada perfil de equipo de cómputo tiene su propio código (no un código genérico compartido).
    codigos_computo = {
        nombre: CatalogoInsumo.objects.get(nombre=nombre).codigo_insumo for nombre in PERFILES_COMPUTO
    }
    assert len(set(codigos_computo.values())) == len(PERFILES_COMPUTO)
    for nombre in ("Servidor tipo rack 2U para virtualización", "Firewall UTM de nueva generación",
                   "Switch core capa 3 con PoE+"):
        assert CatalogoInsumo.objects.filter(nombre=nombre).exists()
    assert CatalogoInsumo.objects.filter(embedding__isnull=True).count() == 0

    assert precedentes_1 == 8
    assert DocumentoPrecedenteRAG.objects.filter(tipo_documento="plantilla_especificacion").count() == 4
    assert DocumentoPrecedenteRAG.objects.filter(tipo_documento="plantilla_dictamen").count() == 4
    # v2: la semilla queda indexada en el índice vectorial (fragmentos), sin duplicar al re-sembrar.
    assert all(d.estado_indexacion == "indexado" and d.fragmentos.exists() for d in DocumentoPrecedenteRAG.objects.all())
    # Al menos un dictamen histórico aplica la regla de producto superior con "SÍ CUMPLE".
    superiores = [
        d for d in DocumentoPrecedenteRAG.objects.filter(tipo_documento="plantilla_dictamen")
        if d.metadatos.get("regla_producto_superior") and d.metadatos.get("dictamen") == "SI_CUMPLE"
    ]
    assert superiores and all("SUPERA_VALIDO" in d.contenido_markdown for d in superiores)


# ---------------------------------------------------------------- b) bitácora encadenada
@pytest.mark.django_db
def test_bitacora_encadena_hashes_y_verifica_integridad(expediente):
    pasos = [
        ("orquestador", "clasificacion", {"area_tecnica": "soporte_hardware"}),
        ("agente_catalogo", "asignacion_insumo", {"codigo_insumo": "70001"}),
        ("agente_redactor", "borrador_especificacion", {"ram_gb": 64, "nucleos": 12}),
        ("agente_auditor", "auditoria_antisesgo", {"aprobada": True, "observaciones": []}),
    ]
    registros = [
        registrar_paso_bitacora(expediente, agente_rol=rol, fase=fase, salida_estructurada=salida,
                                modelo_llm="openai/gpt-4o-mini", tokens_entrada=100, tokens_salida=50)
        for rol, fase, salida in pasos
    ]

    assert [r.paso_numero for r in registros] == [1, 2, 3, 4]
    assert registros[0].hash_previo == HASH_GENESIS
    for previo, actual in zip(registros, registros[1:]):
        assert actual.hash_previo == previo.hash_actual
    for r in registros:
        assert len(r.hash_actual) == 64
        assert r.hash_actual == calcular_hash_bitacora(r.hash_previo, expediente.id, r.agente_rol, r.salida_estructurada)

    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.id) is True

    # Alteración directa en BD (evadiendo save) de la salida de un paso ⇒ integridad rota.
    BitacoraGobernanza.objects.filter(pk=registros[2].pk).update(salida_estructurada={"ram_gb": 8, "nucleos": 2})
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.id) is False


@pytest.mark.django_db
def test_alterar_dictamen_sellado_en_bd_rompe_integridad(expediente):
    oferta = EvaluacionOferta.objects.create(
        expediente=expediente, nombre_proveedor="Proveedor X", nit_proveedor="1234567-8",
        monto_ofertado_gtq=Decimal("150000.00"),
        matriz_evaluacion_json=[_item("Memoria RAM", "64 GB", "32 GB", "NO_CUMPLE", 3)],
    )
    assert oferta.dictamen_binario == "NO_CUMPLE"
    for rol in ("orquestador", "agente_extractor", "agente_evaluador"):
        registrar_paso_bitacora(expediente, agente_rol=rol, fase="evaluacion", salida_estructurada={"rol": rol})
    sellar_dictamen(oferta)
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.id) is True

    # Alguien cambia el dictamen directamente en la base de datos.
    EvaluacionOferta.objects.filter(pk=oferta.pk).update(dictamen_binario="SI_CUMPLE")
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.id) is False


@pytest.mark.django_db
def test_bitacora_es_append_only(expediente):
    reg = registrar_paso_bitacora(expediente, agente_rol="orquestador", fase="x", salida_estructurada={"a": 1})
    reg.salida_estructurada = {"a": 2}
    with pytest.raises(ValidationError):
        reg.save()
    with pytest.raises(ValidationError):
        reg.delete()


# ---------------------------------------------------------------- c) regla de producto superior
@pytest.mark.django_db
def test_supera_valido_produce_si_cumple(expediente):
    oferta = EvaluacionOferta.objects.create(
        expediente=expediente, nombre_proveedor="Proveedor A, S.A.", nit_proveedor="9876543-2",
        monto_ofertado_gtq=Decimal("245000.50"),
        matriz_evaluacion_json=[
            _item("Memoria RAM", "64 GB", "128 GB", "SUPERA_VALIDO", 4),
            _item("Núcleos", "12", "16", "SUPERA_VALIDO", 4),
            _item("Garantía", "36 meses", "36 meses", "CUMPLE", 9),
        ],
    )
    oferta.refresh_from_db()
    assert oferta.dictamen_binario == "SI_CUMPLE"


@pytest.mark.django_db
def test_un_no_cumple_produce_no_cumple_y_escape_deja_pendiente(expediente):
    matriz = [_item("RAM", "64 GB", "128 GB", "SUPERA_VALIDO"), _item("Garantía", "36 meses", "12 meses", "NO_CUMPLE")]
    oferta = EvaluacionOferta.objects.create(
        expediente=expediente, nombre_proveedor="P", nit_proveedor="1", monto_ofertado_gtq=1, matriz_evaluacion_json=matriz
    )
    assert oferta.dictamen_binario == "NO_CUMPLE"
    oferta.salida_de_escape_activa = True
    oferta.motivo_salida_escape = "Evidencia ilegible en página 7"
    oferta.save()
    assert oferta.dictamen_binario == "PENDIENTE"


@pytest.mark.django_db
def test_calificacion_invalida_es_rechazada(expediente):
    with pytest.raises(ValidationError):
        EvaluacionOferta.objects.create(
            expediente=expediente, nombre_proveedor="P", nit_proveedor="1", monto_ofertado_gtq=1,
            matriz_evaluacion_json=[_item("RAM", "64 GB", "64 GB", "CASI_CUMPLE")],
        )


# ---------------------------------------------------------------- d) health check
@pytest.mark.django_db
def test_health_endpoint_reporta_conteos(semilla):
    respuesta = Client().get("/api/health")
    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert datos["status"] == "ok"
    assert datos["insumos"] == CatalogoInsumo.objects.count() >= 20
    assert datos["precedentes"] == 8
    assert datos["precedentes_especificacion"] == 4 and datos["precedentes_dictamen"] == 4


# ---------------------------------------------------------------- extra: worker de eventos
@pytest.mark.django_db
def test_worker_procesa_evento_expediente_recibido(expediente):
    from core.eventos import EVENTO_EXPEDIENTE_RECIBIDO, procesar_evento

    resultado = procesar_evento({"tipo": EVENTO_EXPEDIENTE_RECIBIDO, "expediente_id": expediente.id})
    expediente.refresh_from_db()
    assert resultado["ignorado"] is False
    assert expediente.estado == ExpedienteCompra.Estado.EN_PROCESO_AGENTES
    assert expediente.bitacora.count() == 1
    # Reprocesar el mismo evento es idempotente.
    assert procesar_evento({"tipo": EVENTO_EXPEDIENTE_RECIBIDO, "expediente_id": expediente.id})["ignorado"] is True


@pytest.mark.postgres
@pytest.mark.django_db
def test_extensiones_postgres_instaladas():
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute("SELECT extname FROM pg_extension")
        extensiones = {fila[0] for fila in cur.fetchall()}
    assert {"vector", "pg_trgm"} <= extensiones
