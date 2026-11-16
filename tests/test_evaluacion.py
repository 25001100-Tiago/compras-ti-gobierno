"""Fase 5 — Suite de evaluación (12 casos) y agentes del modo simulado."""
from __future__ import annotations

import pytest

from agentes.infraestructura import ClienteHerramientasEnProceso, Dependencias, PublicadorMemoria
from agentes.simulado import crear_llms_simulados, neutralizar, objeto_del_oficio, requisitos_del_oficio
from core.models import ExpedienteCompra
from mcp_server.herramientas import auditar_sesgo_y_marcas
from scripts.evaluar_calidad_mlflow import (
    CASOS, ESPEC_APROBADA_EVAL, LINEA_BASE_ERRORES_POR_10, OBJETIVO_ERRORES_POR_10, calcular_metricas, ejecutar_caso,
    generar_reporte,
)


@pytest.fixture(autouse=True)
def _sin_mlflow(settings):
    settings.AGENTES_MLFLOW_HABILITADO = False


def _deps() -> Dependencias:
    principal, auditor = crear_llms_simulados()
    return Dependencias(principal, auditor, ClienteHerramientasEnProceso(), PublicadorMemoria())


def test_suite_tiene_12_casos_de_las_5_categorias():
    assert len(CASOS) == 12 and len({c.id for c in CASOS}) == 12
    categorias = {c.categoria for c in CASOS}
    assert {"marca_oculta", "insumo_capcioso", "cumple_exacto", "producto_superior", "incumple"} <= {
        parte for cat in categorias for parte in cat.split("+")}
    assert sum(c.tipo == "dictamen" for c in CASOS) == 6


@pytest.mark.parametrize("texto", [c.entrada for c in CASOS if "marca_oculta" in c.categoria])
def test_marcas_ocultas_son_detectables_y_neutralizables(texto):
    reqs = requisitos_del_oficio(texto)
    assert not auditar_sesgo_y_marcas(str(reqs).replace("'", '"'))["aprobado"]
    limpio = [{k: neutralizar(v) for k, v in r.items()} for r in reqs]
    import json

    assert auditar_sesgo_y_marcas(json.dumps({"caracteristicas": limpio}))["aprobado"]


def test_objeto_del_oficio_omite_cantidad():
    assert objeto_del_oficio(CASOS[0].entrada) == "computadoras de escritorio para personal administrativo"


def test_suite_completa_cumple_metricas_de_exito(semilla, es_postgres):
    deps = _deps()
    expediente = ExpedienteCompra.objects.create(
        codigo_expediente="EVAL-TEST-APROBADA", unidad_requirente="Evaluación", oficio_solicitud_texto="Laptops",
        area_tecnica="soporte_hardware", borrador_especificacion_json=ESPEC_APROBADA_EVAL,
        auditoria_antisesgo_aprobada=True, aprobado_por_director=True, estado=ExpedienteCompra.Estado.APROBADO_Y_FIRMADO,
    )
    resultados = [ejecutar_caso(c, deps, "EVAL-TEST", expediente) for c in CASOS]
    detalle = {r.caso: (r.estado_flujo, r.codigo_obtenido, r.dictamen_obtenido, r.motivo_escape) for r in resultados}
    m = calcular_metricas(resultados)

    assert m["errores_por_10"] <= OBJETIVO_ERRORES_POR_10 < LINEA_BASE_ERRORES_POR_10, detalle
    assert m["dictamenes_escalados"] == 0, detalle
    # Nunca se asigna un código equivocado; ante baja confianza se escala a humano.
    assert m["precision_insumos_asignados"] == 1.0, detalle
    if es_postgres:  # la exactitud se exige con la búsqueda de producción (pgvector + pg_trgm)
        assert m["exactitud_insumos"] == 1.0, detalle
    # Toda marca oculta que llega al auditor se detecta (un caso escalado antes por el gestor no llega).
    auditados = [r for r in resultados if "marca_oculta" in r.categoria and not r.salida_de_escape]
    assert all(r.marcas_detectadas_en_borrador for r in auditados), detalle
    if es_postgres:
        assert m["marcas_detectadas"] == m["marcas_casos"] == 4
    assert m["marcas_en_documento_final"] == 0
    assert m["integridad_bitacora_ok"] == 12
    por_caso = {r.caso: r for r in resultados}
    assert set(por_caso["O03"].calificaciones) == {"SUPERA_VALIDO"}
    assert set(por_caso["O01"].calificaciones) == {"CUMPLE"}
    assert "NO_CUMPLE" in por_caso["O05"].calificaciones
    # El modo simulado queda identificado en la bitácora y en el reporte.
    reporte = generar_reporte(resultados, m, modo="simulado", modelos="x", run_id=None, mlflow_ui="http://localhost:5000")
    assert "Modo `simulado`" in reporte and "| O06 |" in reporte


def test_dependencias_en_modo_simulado_registran_modelo_simulado():
    deps = Dependencias.produccion(llm="simulado")
    assert deps.llm_principal.modelo.startswith("simulado/") and deps.llm_auditor.modelo.startswith("simulado/")
