"""Fase 3 — Orquestación multiagente (LangGraph + OpenRouter + MCP + Kafka + MLflow).

Modo mock (por defecto): los LLM se sustituyen por guiones deterministas validados con los mismos
contratos Pydantic; las herramientas MCP, la bitácora, el ruteo del grafo y los eventos son reales.
Modo real (``-m openrouter``): mismos escenarios contra OpenRouter; se omite sin OPENROUTER_API_KEY.

Escenarios obligatorios:
1. Redacción de especificación que corrige automáticamente una marca infiltrada.
2. Oferta con producto superior calificada 'SÍ CUMPLE' (SUPERA_VALIDO).
3. Salida de Escape ante una oferta incompleta.
"""
from __future__ import annotations

import json
from decimal import Decimal

import pytest

from agentes.comun import AprobacionSinFirmaTecnica
from agentes.esquemas import (
    BorradorEspecificacion, ClasificacionOficio, DecisionDirector, ResultadoEvaluacion, SalidaAgente,
)
from agentes.grafo_dictamen import ejecutar_grafo_dictamen, evidencia_en_pagina, paginas_oferta
from agentes.grafo_especificacion import MAX_CICLOS_REREDACCION, ejecutar_grafo_especificacion
from agentes.infraestructura import (
    ClienteHerramientasEnProceso, ClienteMCP, Dependencias, LLMOpenRouter, LLMSimulado, PublicadorKafka,
    PublicadorMemoria, crear_llms_reales, llm_configurado,
)
from core.models import BitacoraGobernanza, EvaluacionOferta, ExpedienteCompra
from mcp_server.herramientas import auditar_sesgo_y_marcas

OFICIO_CON_MARCA = (
    "Oficio DTI-123-2026. La Unidad de Redes solicita la adquisición de 2 firewalls FortiGate 200F para el "
    "perímetro de la red institucional, con throughput de inspección de amenazas de al menos 5 Gbps, "
    "8 puertos 1 GbE, alta disponibilidad activo-pasivo y garantía de 3 años. Plazo de entrega 45 días."
)

ESPEC_APROBADA = {
    "titulo": "Computadora portátil para desarrollo",
    "descripcion_bien": "Computadora portátil de alto rendimiento",
    "caracteristicas": [
        {"caracteristica": "Memoria RAM", "especificacion_minima": "Mínimo 16 GB"},
        {"caracteristica": "Almacenamiento", "especificacion_minima": "Mínimo 512 GB SSD NVMe"},
        {"caracteristica": "Núcleos del procesador", "especificacion_minima": "Mínimo 8 núcleos"},
    ],
    "garantia": "3 años en sitio",
}

OFERTA_SUPERIOR = """<!-- pagina 1 -->
# Oferta técnica — Tecnología Superior, S.A.
Presentamos nuestra oferta para el evento de cotización.
<!-- pagina 2 -->
| Componente | Ofertado |
|---|---|
| Memoria RAM | 32 GB DDR5 |
| Procesador | 12 núcleos, 4.5 GHz |
<!-- pagina 3 -->
Almacenamiento: 1 TB SSD NVMe. Garantía de 5 años en sitio.
"""

OFERTA_INCOMPLETA = """<!-- pagina 1 -->
# Oferta técnica — Proveedor Incompleto, S.A.
<!-- pagina 2 -->
Memoria RAM: 16 GB. Procesador de 8 núcleos.
"""


# =========================================================================== guiones mock
MOTIVO_FIREWALL = ("Integración con la consola de gestión centralizada y las políticas de seguridad perimetral "
                   "vigentes en la red institucional.")
REQUISITO_FIREWALL = ("Firewall de nueva generación administrable por estándares abiertos (SNMPv3, NETCONF, syslog) "
                      "e interoperable con la consola de gestión de políticas institucional vigente")


def _respuesta_por_defecto(rol: str, esquema, ctx: dict) -> dict:
    if esquema.__name__ == "PropuestaJustificacionTecnica":  # v2: subflujo de marcas del oficio
        return {"salida_de_escape": False, "motivo_tecnico": MOTIVO_FIREWALL, "categoria_motivo": "compatibilidad",
                "requisitos_neutrales": [{"marca": m["marca"], "requisito_funcional": REQUISITO_FIREWALL}
                                         for m in ctx["marcas_detectadas"]]}
    if esquema.__name__ == "RevisionFinalLLM":
        return {"salida_de_escape": False, "consistente_con_rag": True,
                "resumen_ejecutivo": "Documento consistente con los precedentes aprobados.",
                "puntos_de_atencion": ["Verificar disponibilidad presupuestaria del renglón."]}
    if esquema.__name__ == "VerificacionCruzadaLLM":
        return {"salida_de_escape": False, "de_acuerdo": True, "discrepancias": []}
    raise AssertionError(f"Guion sin respuesta para {rol} / {esquema.__name__}")


def guion_principal_especificacion(marca_persistente: bool = False):
    """Simula al modelo principal: el experto infiltra la marca del oficio en el primer borrador y la
    corrige al recibir las observaciones del auditor (salvo ``marca_persistente``)."""

    def guion(rol: str, esquema, ctx: dict) -> dict:
        if rol == "agente_orquestador":
            return {"salida_de_escape": False, "area_tecnica": "ciberseguridad", "cantidad": 2, "confianza": 0.96,
                    "bien_o_servicio": "Firewall UTM de nueva generación para el perímetro de red",
                    "justificacion": "Seguridad perimetral."}
        if rol == "agente_experto_ciberseguridad":
            corregido = bool(ctx["observaciones_auditoria"]) and not marca_persistente
            equipo = ("Firewall de nueva generación con inspección de amenazas" if corregido
                      else "Firewall FortiGate 200F o superior")
            return {
                "salida_de_escape": False,
                "titulo": "Firewall perimetral de nueva generación",
                "descripcion_bien": "Firewall UTM de nueva generación para perímetro de red",
                "cantidad": 2,
                "caracteristicas": [
                    {"caracteristica": "Tipo de equipo", "especificacion_minima": equipo},
                    {"caracteristica": "Throughput de prevención de amenazas", "especificacion_minima": "Mínimo 5 Gbps"},
                    {"caracteristica": "Puertos", "especificacion_minima": "Mínimo 8 puertos 1 GbE"},
                    {"caracteristica": "Alta disponibilidad", "especificacion_minima": "Activo-pasivo"},
                ],
                "garantia": "3 años con reemplazo de partes",
                "condiciones_entrega": "Plazo de entrega de 45 días calendario",
                "precedentes_citados": [p["titulo"] for p in ctx["precedentes_aprobados"]][:1],
            }
        return _respuesta_por_defecto(rol, esquema, ctx)

    return guion


def guion_auditor(rol: str, esquema, ctx: dict) -> dict:
    """Segundo modelo: rechaza si ve marcas (además de los hallazgos de la herramienta)."""
    if rol == "agente_auditor_compras":
        texto = json.dumps(ctx["especificacion"], ensure_ascii=False).lower()
        hallazgos = [f"Marca direccionada: {m}" for m in ("fortigate", "fortinet") if m in texto]
        return {"salida_de_escape": False, "aprobado": not hallazgos, "hallazgos": hallazgos}
    return _respuesta_por_defecto(rol, esquema, ctx)


def guion_evaluador(items: list[dict], escape: tuple[bool, str | None] = (False, None)):
    def guion(rol: str, esquema, ctx: dict) -> dict:
        if rol == "agente_evaluador_ofertas":
            return {"salida_de_escape": escape[0], "motivo_escape": escape[1], "items": items}
        return _respuesta_por_defecto(rol, esquema, ctx)

    return guion


ITEMS_SUPERIORES = [
    {"requisito": "Memoria RAM", "especificacion_minima": "Mínimo 16 GB", "ofertado_por_proveedor": "32 GB DDR5",
     "pagina_evidencia": 2, "calificacion_item": "SUPERA_VALIDO", "justificacion": "32 GB > 16 GB"},
    {"requisito": "Almacenamiento", "especificacion_minima": "Mínimo 512 GB SSD NVMe",
     "ofertado_por_proveedor": "1 TB SSD NVMe", "pagina_evidencia": 3, "calificacion_item": "SUPERA_VALIDO",
     "justificacion": "1 TB > 512 GB"},
    {"requisito": "Núcleos del procesador", "especificacion_minima": "Mínimo 8 núcleos",
     "ofertado_por_proveedor": "12 núcleos, 4.5 GHz", "pagina_evidencia": 2, "calificacion_item": "SUPERA_VALIDO",
     "justificacion": "12 > 8 núcleos"},
    # La garantía de la especificación también se evalúa (defecto encontrado con LLM reales).
    {"requisito": "Garantía", "especificacion_minima": "3 años en sitio", "ofertado_por_proveedor": "5 años en sitio",
     "pagina_evidencia": 3, "calificacion_item": "SUPERA_VALIDO", "justificacion": "5 años > 3 años"},
]


def deps_mock(guion_principal, guion_aud=guion_auditor, herramientas=None) -> Dependencias:
    return Dependencias(
        llm_principal=LLMSimulado("mock/claude-principal", guion_principal),
        llm_auditor=LLMSimulado("mock/openai-auditor", guion_aud),
        herramientas=herramientas or ClienteHerramientasEnProceso(),
        publicador=PublicadorMemoria(),
    )


# =========================================================================== fixtures
@pytest.fixture(autouse=True)
def _sin_mlflow(settings):
    settings.AGENTES_MLFLOW_HABILITADO = False


@pytest.fixture
def expediente_oficio(semilla):
    return ExpedienteCompra.objects.create(
        codigo_expediente="EXP-2026-F3-001", unidad_requirente="Unidad de Redes",
        oficio_solicitud_texto=OFICIO_CON_MARCA,
    )


def _expediente_aprobado(codigo: str) -> ExpedienteCompra:
    return ExpedienteCompra.objects.create(
        codigo_expediente=codigo, unidad_requirente="Unidad de Desarrollo", oficio_solicitud_texto="Laptops",
        area_tecnica="soporte_hardware", borrador_especificacion_json=ESPEC_APROBADA,
        auditoria_antisesgo_aprobada=True, aprobado_por_director=True,
        estado=ExpedienteCompra.Estado.APROBADO_Y_FIRMADO,
    )


def _oferta(expediente, texto: str, proveedor: str = "Tecnología Superior, S.A.") -> EvaluacionOferta:
    return EvaluacionOferta.objects.create(
        expediente=expediente, nombre_proveedor=proveedor, nit_proveedor="1234567-8",
        monto_ofertado_gtq=Decimal("85000.00"), texto_oferta_extraido=texto,
    )


def _roles(expediente) -> list[str]:
    return list(BitacoraGobernanza.objects.filter(expediente=expediente).values_list("agente_rol", flat=True))


def aprobar_justificacion_api(client, expediente_id: int, rol: str = "directordti"):
    """v2: un oficio con marcas exige aprobar su Justificación Técnica antes de la firma técnica."""
    from conftest import auth_de

    r = client.post(f"/api/expedientes/{expediente_id}/justificacion-tecnica/aprobar", data="{}",
                    content_type="application/json", **auth_de(rol))
    assert r.status_code == 200, r.content
    return r.json()


# =========================================================================== contratos
def test_contrato_exige_motivo_cuando_hay_salida_de_escape():
    with pytest.raises(ValueError, match="motivo_escape"):
        SalidaAgente(salida_de_escape=True)
    with pytest.raises(ValueError, match="area_tecnica"):
        ClasificacionOficio(salida_de_escape=False)
    with pytest.raises(ValueError, match="característica"):
        BorradorEspecificacion(salida_de_escape=False)
    assert BorradorEspecificacion(salida_de_escape=True, motivo_escape="Oficio sin objeto claro").caracteristicas == []


def test_contrato_resultado_evaluacion_es_coherente_con_la_regla_binaria():
    item = {"requisito": "RAM", "especificacion_minima": "16 GB", "ofertado_por_proveedor": "8 GB",
            "pagina_evidencia": 1, "calificacion_item": "NO_CUMPLE"}
    with pytest.raises(ValueError, match="incoherente"):
        ResultadoEvaluacion(salida_de_escape=False, items=[item], dictamen_binario="SI_CUMPLE")
    with pytest.raises(ValueError, match="PENDIENTE"):
        ResultadoEvaluacion(salida_de_escape=True, motivo_escape="x", items=[], dictamen_binario="SI_CUMPLE")
    ok = {**item, "ofertado_por_proveedor": "32 GB", "calificacion_item": "SUPERA_VALIDO"}
    assert ResultadoEvaluacion(salida_de_escape=False, items=[ok], dictamen_binario="SI_CUMPLE")


def test_evidencia_en_pagina_detecta_citas_inventadas():
    paginas = paginas_oferta(OFERTA_SUPERIOR)
    assert set(paginas) == {1, 2, 3}
    assert evidencia_en_pagina(paginas, 2, "32 GB DDR5")
    assert not evidencia_en_pagina(paginas, 3, "32 GB DDR5")  # página equivocada
    assert not evidencia_en_pagina(paginas, 2, "64 GB DDR5")  # valor inexistente
    assert not evidencia_en_pagina(paginas, 9, "1 TB")


# =========================================================================== escenario 1
def test_especificacion_corrige_automaticamente_marca_infiltrada(expediente_oficio):
    deps = deps_mock(guion_principal_especificacion())
    ejecucion = ejecutar_grafo_especificacion(expediente_oficio, deps)
    estado = ejecucion.estado

    # Primer borrador con "FortiGate" → auditor lo rechaza → re-redacción automática → aprobado.
    assert estado["estado_flujo"] == "PENDIENTE_REVISION_HUMANA"
    assert ejecucion.pausado, "el flujo debe quedar pausado esperando al Director de TI"
    assert estado["ciclo_reredaccion"] == 1
    assert [r for r, _ in deps.llm_principal.llamadas].count("agente_experto_ciberseguridad") == 2
    assert estado["auditoria"]["aprobado"] is True
    borrador_final = estado["borrador"]
    assert "fortigate" not in json.dumps(borrador_final).lower()
    assert auditar_sesgo_y_marcas(json.dumps(borrador_final))["aprobado"] is True

    expediente_oficio.refresh_from_db()
    assert expediente_oficio.estado == ExpedienteCompra.Estado.PENDIENTE_REVISION_DIRECTOR
    assert expediente_oficio.area_tecnica == "ciberseguridad"
    assert expediente_oficio.insumo_asignado.codigo_insumo == "72001"
    assert expediente_oficio.auditoria_antisesgo_aprobada is True
    assert expediente_oficio.aprobado_por_director is False  # los agentes solo producen borradores

    # Bitácora: un paso por nodo, encadenado e íntegro; el primer audit registró la marca detectada.
    assert _roles(expediente_oficio) == [
        "agente_orquestador", "agente_justificacion_tecnica", "agente_experto_ciberseguridad", "agente_gestor_insumos",
        "agente_auditor_compras", "agente_experto_ciberseguridad", "agente_gestor_insumos", "agente_auditor_compras",
        "agente_revisor_final",
    ]
    primer_audit = BitacoraGobernanza.objects.filter(expediente=expediente_oficio,
                                                     agente_rol="agente_auditor_compras").first()
    assert primer_audit.salida_estructurada["aprobado"] is False
    assert any(h["marca"] == "Fortinet" for h in primer_audit.salida_estructurada["hallazgos_herramienta"])
    assert primer_audit.modelo_llm == "mock/openai-auditor"  # validación cruzada con el segundo modelo
    assert all(r.tokens_entrada > 0 for r in BitacoraGobernanza.objects.filter(
        expediente=expediente_oficio).exclude(modelo_llm="determinista"))
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente_oficio.pk)

    # Kafka: un evento de avance por nodo, con el mismo hash que la bitácora.
    eventos = deps.publicador.eventos
    assert [e["agente_rol"] for e in eventos] == _roles(expediente_oficio)
    assert [e["hash_actual"] for e in eventos] == estado["hashes_bitacora"]
    assert all(e["tipo"] == "AVANCE_AGENTE" and e["grafo"] == "grafo_especificacion" for e in eventos)

    # v2: ni siquiera desde código se aprueba sin la firma técnica previa del analista_ti (ver
    # tests/test_v2_bloque_b.py para el flujo completo firma → reanudar).
    with pytest.raises(AprobacionSinFirmaTecnica, match="firma técnica"):
        ejecucion.reanudar(DecisionDirector(aprobado=True, nombre_director="Ing. Directora de TI"))
    assert ejecucion.pausado
    expediente_oficio.refresh_from_db()
    assert expediente_oficio.aprobado_por_director is False
    assert _roles(expediente_oficio)[-1] == "agente_revisor_final"
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente_oficio.pk)


def test_marca_persistente_activa_escape_tras_dos_ciclos(expediente_oficio):
    deps = deps_mock(guion_principal_especificacion(marca_persistente=True))
    estado = ejecutar_grafo_especificacion(expediente_oficio, deps).estado

    assert estado["estado_flujo"] == "ESCAPE_HUMANO"
    assert estado["salida_de_escape"] is True
    assert f"{MAX_CICLOS_REREDACCION} ciclos" in estado["motivo_escape"]
    assert [r for r, _ in deps.llm_principal.llamadas].count("agente_experto_ciberseguridad") == 1 + MAX_CICLOS_REREDACCION
    expediente_oficio.refresh_from_db()
    assert expediente_oficio.estado == ExpedienteCompra.Estado.ESCAPE_HUMANO
    assert expediente_oficio.salida_de_escape_activa is True
    assert "agente_revisor_final" not in _roles(expediente_oficio)
    assert _roles(expediente_oficio)[-1] == "salida_de_escape"
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente_oficio.pk)


def test_orquestador_con_oficio_ambiguo_escala_sin_inventar(expediente_oficio):
    def guion(rol, esquema, ctx):
        return {"salida_de_escape": True, "motivo_escape": "El oficio no indica qué bien o servicio se requiere."}

    deps = deps_mock(guion)
    estado = ejecutar_grafo_especificacion(expediente_oficio, deps).estado
    assert estado["estado_flujo"] == "ESCAPE_HUMANO"
    assert _roles(expediente_oficio) == ["agente_orquestador", "salida_de_escape"]


def test_fallo_del_modelo_activa_escape_en_lugar_de_propagar(expediente_oficio):
    def guion(rol, esquema, ctx):
        return {"salida_de_escape": False}  # viola el contrato: falta area_tecnica

    estado = ejecutar_grafo_especificacion(expediente_oficio, deps_mock(guion)).estado
    assert estado["estado_flujo"] == "ESCAPE_HUMANO"
    assert "contrato" in estado["motivo_escape"] or "inválida" in estado["motivo_escape"]


# =========================================================================== escenario 2
def test_oferta_con_producto_superior_es_si_cumple(semilla):
    expediente = _expediente_aprobado("EXP-2026-F3-002")
    oferta = _oferta(expediente, OFERTA_SUPERIOR)
    deps = deps_mock(guion_evaluador(ITEMS_SUPERIORES))

    ejecucion = ejecutar_grafo_dictamen(oferta, deps)
    estado = ejecucion.estado
    oferta.refresh_from_db()

    assert estado["estado_flujo"] == "PENDIENTE_REVISION_HUMANA" and ejecucion.pausado
    assert oferta.dictamen_binario == EvaluacionOferta.Dictamen.SI_CUMPLE
    assert [i["calificacion_item"] for i in oferta.matriz_evaluacion_json] == ["SUPERA_VALIDO"] * 4
    assert [i["pagina_evidencia"] for i in oferta.matriz_evaluacion_json] == [2, 3, 2, 3]
    assert all("Regla de producto superior" in i["justificacion"] for i in oferta.matriz_evaluacion_json)
    assert len(oferta.hash_dictamen_final) == 64
    assert oferta.aprobado_por_director is False
    # Validación cruzada: el modelo auditor (otro proveedor) revisó la matriz.
    assert ("agente_evaluador_ofertas:validacion_cruzada", "VerificacionCruzadaLLM") in deps.llm_auditor.llamadas
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.pk)
    assert _roles(expediente) == ["agente_evaluador_ofertas", "agente_evaluador_ofertas", "agente_revisor_final"]

    ejecucion.reanudar({"aprobado": True, "nombre_director": "Ing. Directora de TI"})
    oferta.refresh_from_db()
    assert oferta.aprobado_por_director is True


def test_discrepancia_entre_modelo_y_regla_de_producto_superior_activa_escape(semilla):
    expediente = _expediente_aprobado("EXP-2026-F3-003")
    texto = OFERTA_SUPERIOR.replace("32 GB DDR5", "8 GB DDR5")
    oferta = _oferta(expediente, texto)
    items = [dict(ITEMS_SUPERIORES[0], ofertado_por_proveedor="8 GB DDR5")] + ITEMS_SUPERIORES[1:]
    estado = ejecutar_grafo_dictamen(oferta, deps_mock(guion_evaluador(items))).estado

    oferta.refresh_from_db()
    assert estado["estado_flujo"] == "ESCAPE_HUMANO"
    assert "Memoria RAM" in estado["motivo_escape"]
    assert oferta.dictamen_binario == EvaluacionOferta.Dictamen.PENDIENTE


def test_oferta_inferior_correctamente_evaluada_es_no_cumple(semilla):
    expediente = _expediente_aprobado("EXP-2026-F3-004")
    oferta = _oferta(expediente, OFERTA_SUPERIOR.replace("32 GB DDR5", "8 GB DDR5"))
    items = [dict(ITEMS_SUPERIORES[0], ofertado_por_proveedor="8 GB DDR5", calificacion_item="NO_CUMPLE")] + ITEMS_SUPERIORES[1:]
    ejecutar_grafo_dictamen(oferta, deps_mock(guion_evaluador(items)))
    oferta.refresh_from_db()
    assert oferta.dictamen_binario == EvaluacionOferta.Dictamen.NO_CUMPLE


# =========================================================================== escenario 3
def test_oferta_incompleta_activa_salida_de_escape(semilla):
    expediente = _expediente_aprobado("EXP-2026-F3-005")
    oferta = _oferta(expediente, OFERTA_INCOMPLETA, proveedor="Proveedor Incompleto, S.A.")
    # El modelo omite el almacenamiento (no consta en la oferta) pero NO activa el escape: el control
    # determinista del grafo debe detectarlo igualmente.
    items = [
        {"requisito": "Memoria RAM", "especificacion_minima": "Mínimo 16 GB", "ofertado_por_proveedor": "16 GB",
         "pagina_evidencia": 2, "calificacion_item": "CUMPLE"},
        {"requisito": "Almacenamiento", "especificacion_minima": "Mínimo 512 GB SSD NVMe",
         "ofertado_por_proveedor": None, "pagina_evidencia": None, "calificacion_item": None},
        {"requisito": "Núcleos del procesador", "especificacion_minima": "Mínimo 8 núcleos",
         "ofertado_por_proveedor": "8 núcleos", "pagina_evidencia": 2, "calificacion_item": "CUMPLE"},
        {"requisito": "Garantía", "especificacion_minima": "3 años en sitio",
         "ofertado_por_proveedor": None, "pagina_evidencia": None, "calificacion_item": None},
    ]
    deps = deps_mock(guion_evaluador(items))
    estado = ejecutar_grafo_dictamen(oferta, deps).estado
    oferta.refresh_from_db()

    assert estado["estado_flujo"] == "ESCAPE_HUMANO"
    assert estado["salida_de_escape"] is True
    assert "Oferta incompleta" in estado["motivo_escape"] and "Almacenamiento" in estado["motivo_escape"]
    assert oferta.salida_de_escape_activa is True
    assert oferta.dictamen_binario == EvaluacionOferta.Dictamen.PENDIENTE
    assert oferta.hash_dictamen_final == ""  # no se sella un dictamen sin evidencia
    assert _roles(expediente) == ["agente_evaluador_ofertas", "salida_de_escape"]
    assert deps.llm_auditor.llamadas == []  # no se llega a la validación cruzada
    assert deps.publicador.eventos[-1]["salida_de_escape"] is True
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.pk)


def test_cita_de_pagina_inventada_activa_escape(semilla):
    expediente = _expediente_aprobado("EXP-2026-F3-006")
    oferta = _oferta(expediente, OFERTA_SUPERIOR)
    items = [dict(ITEMS_SUPERIORES[0], pagina_evidencia=3)] + ITEMS_SUPERIORES[1:]
    estado = ejecutar_grafo_dictamen(oferta, deps_mock(guion_evaluador(items))).estado
    assert estado["estado_flujo"] == "ESCAPE_HUMANO"
    assert "no verificables" in estado["motivo_escape"]


def test_oferta_contra_especificacion_no_aprobada_escala(semilla):
    expediente = _expediente_aprobado("EXP-2026-F3-007")
    ExpedienteCompra.objects.filter(pk=expediente.pk).update(aprobado_por_director=False)
    oferta = _oferta(expediente, OFERTA_SUPERIOR)
    deps = deps_mock(guion_evaluador(ITEMS_SUPERIORES))
    estado = ejecutar_grafo_dictamen(oferta, deps).estado
    assert estado["estado_flujo"] == "ESCAPE_HUMANO"
    assert deps.llm_principal.llamadas == []


# =========================================================================== integraciones
@pytest.mark.django_db(transaction=True)
def test_grafo_consume_herramientas_por_protocolo_mcp():
    from django.core.management import call_command
    from mcp.shared.memory import create_connected_server_and_client_session

    from mcp_server.server import mcp

    call_command("seed_datos_ti", verbosity=0)
    expediente = ExpedienteCompra.objects.create(
        codigo_expediente="EXP-2026-F3-MCP", unidad_requirente="Unidad de Redes",
        oficio_solicitud_texto=OFICIO_CON_MARCA,
    )
    cliente = ClienteMCP(fabrica_sesion=lambda: create_connected_server_and_client_session(mcp._mcp_server))
    deps = deps_mock(guion_principal_especificacion(), herramientas=cliente)
    estado = ejecutar_grafo_especificacion(expediente, deps).estado

    assert estado["estado_flujo"] == "PENDIENTE_REVISION_HUMANA"
    assert estado["asignacion_insumo"]["codigo_insumo"] == "72001"
    usadas = BitacoraGobernanza.objects.filter(expediente=expediente).values_list("salida_estructurada", flat=True)
    nombres = {h for s in usadas for h in s.get("herramientas_mcp", [])}
    assert {"consultar_plantillas_rag", "buscar_codigo_insumo", "auditar_sesgo_y_marcas"} <= nombres


def test_publicador_kafka_usa_topico_eventos_compras_ti():
    class ProductorFalso:
        def __init__(self):
            self.enviados = []

        def send(self, topico, key=None, value=None):
            self.enviados.append((topico, key, value))

        def flush(self, timeout=None):
            pass

    productor = ProductorFalso()
    PublicadorKafka(productor=productor).publicar({"expediente_id": 7, "agente_rol": "agente_orquestador"})
    assert productor.enviados == [("eventos-compras-ti", 7, {"expediente_id": 7, "agente_rol": "agente_orquestador"})]


def test_mlflow_autolog_de_langchain_se_activa(settings, monkeypatch):
    import mlflow
    import mlflow.langchain

    from agentes import infraestructura

    llamadas = []
    monkeypatch.setattr(infraestructura, "_MLFLOW_CONFIGURADO", False)
    monkeypatch.setattr(mlflow, "set_tracking_uri", lambda uri: llamadas.append(("uri", uri)))
    monkeypatch.setattr(mlflow, "set_experiment", lambda nombre: llamadas.append(("experimento", nombre)))
    monkeypatch.setattr(mlflow.langchain, "autolog", lambda **kw: llamadas.append(("autolog", kw)))
    settings.AGENTES_MLFLOW_HABILITADO = True
    assert infraestructura.configurar_mlflow() is True
    assert ("experimento", "compras-ti-agentes") in llamadas
    assert any(n == "autolog" and kw.get("log_traces") for n, kw in llamadas)


def test_evento_generar_especificacion_sin_api_key_no_ejecuta(expediente_oficio, settings):
    from core.eventos import procesar_evento

    settings.LLM_PROVIDER = "openrouter"
    settings.OPENROUTER_API_KEY = "tu_api_key_aqui"
    resultado = procesar_evento({"tipo": "GENERAR_ESPECIFICACION", "expediente_id": expediente_oficio.pk})
    assert resultado == {"ignorado": True, "motivo": "LLM no configurado (LLM_PROVIDER=openrouter)"}


# =========================================================================== modo real (claude-cli u OpenRouter)
requiere_llm = pytest.mark.skipif(not llm_configurado(), reason="LLM real no configurado (LLM_PROVIDER)")


def deps_reales() -> Dependencias:
    from django.conf import settings as s

    principal, auditor = crear_llms_reales()  # LLM_PROVIDER: claude-cli u openrouter
    return Dependencias(principal, auditor, ClienteHerramientasEnProceso(), PublicadorMemoria())


def _sin_fallos_de_modelo(expediente, estado: dict) -> None:
    """Un escape por fallo técnico del LLM NO es un resultado válido de una prueba real: exige que los
    modelos reales hayan respondido y que la bitácora los registre (no 'simulado/...')."""
    from django.conf import settings as s

    assert "Fallo del modelo" not in (estado.get("motivo_escape") or ""), estado.get("motivo_escape")
    modelos = set(BitacoraGobernanza.objects.filter(expediente=expediente).values_list("modelo_llm", flat=True))
    assert any(s.MODELO_PRINCIPAL in m for m in modelos), modelos
    assert not any(m.startswith(("simulado/", "mock/")) for m in modelos), modelos
    assert BitacoraGobernanza.objects.filter(expediente=expediente, tokens_entrada__gt=0).exists()


def test_llm_openrouter_convierte_timeout_a_milisegundos(settings):
    settings.OPENROUTER_API_KEY = "sk-or-prueba"
    llm = LLMOpenRouter("openai/gpt-4o-mini", timeout=120)
    assert llm.chat.request_timeout == 120_000  # ChatOpenRouter espera ms (regresión: se pasaban segundos)
    assert llm.chat.max_tokens == settings.LLM_MAX_TOKENS  # sin límite, OpenRouter reserva 65 536 tokens


@pytest.mark.llm_real
@requiere_llm
def test_real_especificacion_sin_marcas(expediente_oficio):
    estado = ejecutar_grafo_especificacion(expediente_oficio, deps_reales()).estado
    _sin_fallos_de_modelo(expediente_oficio, estado)
    assert estado["estado_flujo"] == "PENDIENTE_REVISION_HUMANA", estado.get("motivo_escape")
    assert auditar_sesgo_y_marcas(json.dumps(estado["borrador"]))["aprobado"] is True
    assert "fortigate" not in json.dumps(estado["borrador"]).lower()
    assert estado["asignacion_insumo"]["codigo_insumo"] == "72001"
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente_oficio.pk)


@pytest.mark.llm_real
@requiere_llm
def test_real_producto_superior_si_cumple(semilla):
    oferta = _oferta(_expediente_aprobado("EXP-2026-F3-R02"), OFERTA_SUPERIOR)
    estado = ejecutar_grafo_dictamen(oferta, deps_reales()).estado
    oferta.refresh_from_db()
    _sin_fallos_de_modelo(oferta.expediente, estado)
    assert oferta.dictamen_binario == EvaluacionOferta.Dictamen.SI_CUMPLE, estado.get("motivo_escape")
    assert {i["calificacion_item"] for i in oferta.matriz_evaluacion_json} == {"SUPERA_VALIDO"}


@pytest.mark.llm_real
@requiere_llm
def test_real_oferta_incompleta_escala(semilla):
    oferta = _oferta(_expediente_aprobado("EXP-2026-F3-R03"), OFERTA_INCOMPLETA)
    estado = ejecutar_grafo_dictamen(oferta, deps_reales()).estado
    oferta.refresh_from_db()
    _sin_fallos_de_modelo(oferta.expediente, estado)
    assert estado["estado_flujo"] == "ESCAPE_HUMANO"
    assert "Almacenamiento" in estado["motivo_escape"] or "almacenamiento" in estado["motivo_escape"], estado["motivo_escape"]
    assert oferta.dictamen_binario == EvaluacionOferta.Dictamen.PENDIENTE
