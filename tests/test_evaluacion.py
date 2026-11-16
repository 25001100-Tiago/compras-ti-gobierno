"""Fase 5 — Suite de evaluación (24 casos), estadística de la métrica (a) y agentes del modo simulado."""
from __future__ import annotations

import json

import pytest

from agentes.infraestructura import ClienteHerramientasEnProceso, Dependencias, PublicadorMemoria
from agentes.simulado import crear_llms_simulados, neutralizar, objeto_del_oficio, requisitos_del_oficio
from core.models import ExpedienteCompra
from mcp_server.herramientas import auditar_sesgo_y_marcas
from scripts.evaluar_calidad_mlflow import (
    CASOS, ESPEC_APROBADA_EVAL, LINEA_BASE_ERRORES_POR_10, OBJETIVO_ERRORES_POR_10, calcular_metricas, ejecutar_caso,
    generar_reporte, limite_superior_clopper_pearson, n_minimo_sin_errores,
)


@pytest.fixture(autouse=True)
def _sin_mlflow(settings):
    settings.AGENTES_MLFLOW_HABILITADO = False


def _deps() -> Dependencias:
    principal, auditor = crear_llms_simulados()
    return Dependencias(principal, auditor, ClienteHerramientasEnProceso(), PublicadorMemoria())


def test_suite_tiene_24_casos_balanceados():
    assert len(CASOS) == 24 and len({c.id for c in CASOS}) == 24
    assert sum(c.tipo == "especificacion" for c in CASOS) == 12
    assert sum(c.tipo == "dictamen" for c in CASOS) == 12
    partes = {p for c in CASOS for p in c.categoria.split("+")}
    assert {"marca_oculta", "insumo_capcioso", "cumple_exacto", "producto_superior", "incumple", "salida_de_escape"} <= partes
    assert sum(c.dictamen_esperado == "PENDIENTE" for c in CASOS) == 2


@pytest.mark.parametrize("caso", [c for c in CASOS if "marca_oculta" in c.categoria], ids=lambda c: c.id)
def test_marcas_ocultas_son_detectables_y_neutralizables(caso):
    reqs = requisitos_del_oficio(caso.entrada)
    assert not auditar_sesgo_y_marcas(json.dumps({"caracteristicas": reqs}))["aprobado"]
    limpio = [{k: neutralizar(v) for k, v in r.items()} for r in reqs]
    assert auditar_sesgo_y_marcas(json.dumps({"caracteristicas": limpio}))["aprobado"], limpio


def test_objeto_del_oficio_omite_cantidad():
    assert objeto_del_oficio(CASOS[0].entrada) == "computadoras de escritorio para personal administrativo"


def test_limite_clopper_pearson_y_tamano_muestral():
    # 0 errores en 12 dictámenes: límite superior 95 % = 1 - 0.05^(1/12) ≈ 0.221
    assert limite_superior_clopper_pearson(0, 12) == pytest.approx(1 - 0.05 ** (1 / 12), abs=1e-6)
    assert limite_superior_clopper_pearson(0, 59) <= 0.05 < limite_superior_clopper_pearson(0, 58)
    assert n_minimo_sin_errores(0.05) == 59
    assert limite_superior_clopper_pearson(12, 12) == 1.0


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
    assert m["dictamenes_correctos"] == 12, detalle
    assert m["escapes_activados_correctamente"] == m["escapes_esperados"] == 2, detalle
    assert m["dictamenes_escalados_indebidos"] == 0, detalle
    assert m["fallos_tecnicos_llm"] == 0, detalle
    # Nunca se asigna un código equivocado; ante baja confianza se escala a humano.
    assert m["precision_insumos_asignados"] == 1.0, detalle
    assert m["marcas_en_documento_final"] == 0, detalle
    assert m["integridad_bitacora_ok"] == 24
    if es_postgres:  # exactitud y control de marcas con la búsqueda de producción (pgvector + pg_trgm)
        assert m["exactitud_insumos"] == 1.0, detalle
        assert m["marcas_controladas"] == m["marcas_casos"] == 8, detalle
    por_caso = {r.caso: r for r in resultados}
    assert set(por_caso["O04"].calificaciones) == {"SUPERA_VALIDO"}
    assert set(por_caso["O03"].calificaciones) == {"CUMPLE"}  # 16384 MB = 16 GB; 480 min = 8 h; 36 meses = 3 años
    assert "NO_CUMPLE" in por_caso["O07"].calificaciones
    assert "Garantía" in (por_caso["O11"].motivo_escape or "")
    reporte = generar_reporte(resultados, m, modo="simulado", modelos="x", run_id=None, mlflow_ui="http://localhost:5010")
    assert "Modo `simulado`" in reporte and "| O12 |" in reporte and "Clopper-Pearson" in reporte


def test_dependencias_en_modo_simulado_registran_modelo_simulado():
    deps = Dependencias.produccion(llm="simulado")
    assert deps.llm_principal.modelo.startswith("simulado/") and deps.llm_auditor.modelo.startswith("simulado/")
