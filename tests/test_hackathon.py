"""Mejoras del hackathon: exportación de la bitácora SHA-256, trazas MLflow resilientes y benchmark de modelos."""
import json

import pytest

from conftest import auth_de
from core.models import HASH_GENESIS, BitacoraGobernanza, ExpedienteCompra, Usuario, registrar_paso_bitacora

pytestmark = pytest.mark.django_db


@pytest.fixture
def expediente_con_bitacora():
    e = ExpedienteCompra.objects.create(codigo_expediente="EXP-HACK-001", unidad_requirente="Unidad de Redes",
                                        oficio_solicitud_texto="Oficio de prueba para la exportación de bitácora")
    registrar_paso_bitacora(e, agente_rol="agente_orquestador", fase="clasificacion",
                            salida_estructurada={"area_tecnica": "ciberseguridad"}, modelo_llm="openai/gpt-4o-mini",
                            tokens_entrada=1000, tokens_salida=500, latencia_ms=800)
    registrar_paso_bitacora(e, agente_rol="agente_auditor_compras", fase="auditoria_antisesgo",
                            salida_estructurada={"aprobado": True}, modelo_llm="modelo/desconocido",
                            tokens_entrada=200, tokens_salida=100, latencia_ms=300)
    registrar_paso_bitacora(e, agente_rol="analista_ti", fase="firma_tecnica", salida_estructurada={"firma": "ok"},
                            usuario=Usuario.objects.get(username="analista_ti"), accion="firma_tecnica")
    return e


# --------------------------------------------------------------------------- exportación de bitácora
@pytest.mark.parametrize("rol", ["auditor", "admin"])
def test_exportar_bitacora_json_con_cadena_completa(client, expediente_con_bitacora, rol):
    e = expediente_con_bitacora
    r = client.get(f"/api/expedientes/{e.pk}/bitacora/exportar", **auth_de(rol))
    assert r.status_code == 200
    assert f"bitacora_{e.codigo_expediente}.json" in r["Content-Disposition"]
    datos = json.loads(r.content)
    assert datos["integridad_valida"] is True and datos["total_registros"] == 3
    assert datos["exportado_por"] == rol
    cadena = datos["cadena"]
    assert cadena[0]["hash_anterior"] == HASH_GENESIS
    for previo, actual in zip(cadena, cadena[1:]):
        assert actual["hash_anterior"] == previo["hash_actual"]
    for c in cadena:
        assert set(c) >= {"usuario", "rol", "accion", "hash_contenido", "hash_anterior", "hash_actual",
                          "integridad_valida"}
        assert len(c["hash_contenido"]) == 64 and c["integridad_valida"] is True
    assert (cadena[2]["usuario"], cadena[2]["rol"], cadena[2]["accion"]) == ("analista_ti", "analista_ti", "firma_tecnica")
    assert cadena[0]["usuario"] is None  # paso de agente, sin actor humano
    assert datos["hash_final"] == cadena[-1]["hash_actual"]


def test_exportar_bitacora_txt_legible(client, expediente_con_bitacora):
    r = client.get(f"/api/expedientes/{expediente_con_bitacora.pk}/bitacora/exportar?formato=txt", **auth_de("auditor"))
    assert r.status_code == 200 and r["Content-Type"].startswith("text/plain")
    texto = r.content.decode("utf-8")
    assert "CADENA SHA-256" in texto and "Integridad de la cadena: VÁLIDA" in texto
    assert texto.count("hash_actual:") == 3 and "accion: firma_tecnica" in texto


@pytest.mark.parametrize("rol", ["analista_ti", "directordti", "solicitante"])
def test_exportar_bitacora_solo_auditor_y_admin(client, expediente_con_bitacora, rol):
    r = client.get(f"/api/expedientes/{expediente_con_bitacora.pk}/bitacora/exportar", **auth_de(rol))
    assert r.status_code == 403


def test_exportar_bitacora_exige_jwt(anonimo, expediente_con_bitacora):
    assert anonimo.get(f"/api/expedientes/{expediente_con_bitacora.pk}/bitacora/exportar").status_code == 401


def test_exportar_bitacora_senala_el_registro_alterado(client, expediente_con_bitacora):
    e = expediente_con_bitacora
    antes = BitacoraGobernanza.objects.filter(expediente=e).count()
    BitacoraGobernanza.objects.filter(expediente=e, paso_numero=2).update(salida_estructurada={"aprobado": False})
    datos = json.loads(client.get(f"/api/expedientes/{e.pk}/bitacora/exportar", **auth_de("auditor")).content)
    assert datos["integridad_valida"] is False
    assert [c["integridad_valida"] for c in datos["cadena"]] == [True, False, True]
    assert BitacoraGobernanza.objects.filter(expediente=e).count() == antes  # exportar no escribe en la bitácora


# --------------------------------------------------------------------------- trazas MLflow resilientes
def test_metricas_traza_expediente(expediente_con_bitacora, monkeypatch):
    from agentes.infraestructura import metricas_traza_expediente

    monkeypatch.delenv("LLM_PRECIOS_USD_POR_MILLON", raising=False)
    e = expediente_con_bitacora
    hashes = list(BitacoraGobernanza.objects.filter(expediente=e).values_list("hash_actual", flat=True))
    parametros, metricas = metricas_traza_expediente(
        {"expediente_id": e.pk}, {"hashes_bitacora": hashes, "ciclo_reredaccion": 1}, 1234)
    assert parametros["modelos"] == "openai/gpt-4o-mini, modelo/desconocido"
    assert parametros["antisesgo_resultado"] == "no_aprobado" and parametros["costo_estimado_completo"] is False
    assert metricas["latencia_ms"] == 1234 and metricas["latencia_llm_ms"] == 1100
    assert (metricas["tokens_entrada"], metricas["tokens_salida"]) == (1200, 600)
    assert metricas["costo_estimado_usd"] == pytest.approx((1000 * 0.15 + 500 * 0.60) / 1e6)
    assert metricas["antisesgo_aprobado"] == 0.0 and metricas["ciclos_reredaccion"] == 1.0

    ExpedienteCompra.objects.filter(pk=e.pk).update(auditoria_antisesgo_aprobada=True)
    parametros, metricas = metricas_traza_expediente({"expediente_id": e.pk}, {"hashes_bitacora": hashes}, 10)
    assert parametros["antisesgo_resultado"] == "aprobado" and metricas["antisesgo_aprobado"] == 1.0
    # En el grafo de dictamen la auditoría anti-sesgo de la especificación no aplica.
    parametros, metricas = metricas_traza_expediente({"expediente_id": e.pk, "oferta_id": 7}, {}, 10)
    assert parametros["antisesgo_resultado"] == "no_aplica" and "antisesgo_aprobado" not in metricas


def test_precio_modelo_admite_tabla_por_entorno(monkeypatch):
    from agentes.infraestructura import precio_modelo

    assert precio_modelo("openai/gpt-4o-mini") == (0.15, 0.60)
    assert precio_modelo("modelo/desconocido") is None
    monkeypatch.setenv("LLM_PRECIOS_USD_POR_MILLON", '{"modelo/desconocido": [1, 2]}')
    assert precio_modelo("modelo/desconocido") == (1.0, 2.0)
    monkeypatch.setenv("LLM_PRECIOS_USD_POR_MILLON", "no-es-json")
    assert precio_modelo("openai/gpt-4o-mini") == (0.15, 0.60)


def test_traza_nunca_rompe_la_solicitud(expediente_con_bitacora):
    from agentes.infraestructura import registrar_traza_expediente

    class CorridaRota:
        activa = True

        def registrar(self, parametros, metricas):
            raise ConnectionError("MLflow apagado")

    registrar_traza_expediente(CorridaRota(), {"expediente_id": expediente_con_bitacora.pk}, {}, 5)
    registrar_traza_expediente(CorridaRota(), {}, {"hashes_bitacora": object()}, 5)  # ni con un estado inválido


def test_mlflow_apagado_no_demora_ni_falla(settings, monkeypatch):
    import time

    from agentes import infraestructura as infra

    settings.AGENTES_MLFLOW_HABILITADO = True
    settings.MLFLOW_TRACKING_URI = "http://127.0.0.1:9"  # puerto cerrado
    monkeypatch.setattr(infra, "_MLFLOW_CONFIGURADO", False)
    monkeypatch.setattr(infra, "_MLFLOW_REINTENTAR_DESDE", 0.0)
    inicio = time.perf_counter()
    assert infra.configurar_mlflow() is False
    with infra.CorridaMLflow("prueba", {"grafo": "x"}) as corrida:
        corrida.registrar({"a": 1}, {"b": 2.0})
        infra.registrar_traza_expediente(corrida, {}, {}, 1)
    assert corrida.activa is False
    assert time.perf_counter() - inicio < 5
    assert infra._MLFLOW_REINTENTAR_DESDE > 0  # enfriamiento: no se sondea en cada solicitud


def test_flujo_completo_registra_traza_sin_mlflow(settings, semilla):
    """La ejecución principal del grafo sigue funcionando con la instrumentación y MLflow deshabilitado."""
    from agentes.grafo_especificacion import ejecutar_grafo_especificacion
    from agentes.infraestructura import Dependencias, metricas_traza_expediente
    from agentes.simulado import crear_llms_simulados

    settings.AGENTES_MLFLOW_HABILITADO = False
    e = ExpedienteCompra.objects.create(
        codigo_expediente="EXP-HACK-002", unidad_requirente="Soporte Técnico",
        oficio_solicitud_texto="Oficio DTI-150-2026. Soporte Técnico solicita la adquisición de 20 monitores LED de 24 "
                               "pulgadas:\n- Tamaño: Mínimo 24 pulgadas\n- Resolución: Mínimo 1920x1080\n"
                               "- Garantía: Mínimo 3 años\nPlazo de entrega de 45 días calendario.")
    estado = ejecutar_grafo_especificacion(e, Dependencias(*crear_llms_simulados())).estado
    parametros, metricas = metricas_traza_expediente({"expediente_id": e.pk}, estado, 100)
    assert parametros["modelos"] != "determinista" and metricas["tokens_entrada"] > 0
    assert BitacoraGobernanza.verificar_integridad_expediente(e.pk)


# --------------------------------------------------------------------------- benchmark de modelos
def test_benchmark_tiene_12_casos_anonimizados_y_reporte():
    from mcp_server.herramientas import detectar_marcas
    from scripts.benchmark_modelos import CASOS_BENCHMARK, MODELOS_POR_DEFECTO, FilaModelo, generar_tabla

    assert len(CASOS_BENCHMARK) == 12 and len({c.id for c in CASOS_BENCHMARK}) == 12
    categorias = {c.categoria for c in CASOS_BENCHMARK}
    assert categorias == {"hardware", "accesorios", "software_con_marca", "servicios", "fuera_de_alcance"}
    assert sum(c.categoria == "fuera_de_alcance" for c in CASOS_BENCHMARK) == 2
    assert all(c.debe_escalar for c in CASOS_BENCHMARK if c.categoria == "fuera_de_alcance")
    assert all(detectar_marcas(c.entrada) for c in CASOS_BENCHMARK if c.categoria == "software_con_marca")
    assert MODELOS_POR_DEFECTO == ["deepseek/deepseek-chat", "openai/gpt-4o-mini"]

    filas = [FilaModelo(modelo=m, casos=2, correctos=2, escalados=1, fallos_llm=0, marcas_en_final=0,
                        integridad=2, segundos_promedio=30.5, tokens_promedio=12000, costo_promedio_usd=0.004,
                        costo_total_usd=0.008) for m in MODELOS_POR_DEFECTO]
    tabla = generar_tabla(filas, detalle=[], total_casos=2, prefijo="BM-TEST", run_id=None, mlflow_ui="http://localhost:5000")
    assert "deepseek/deepseek-chat" in tabla and "openai/gpt-4o-mini" in tabla and "2 de 12" in tabla
