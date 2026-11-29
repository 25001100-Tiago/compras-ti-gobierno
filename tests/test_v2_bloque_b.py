"""v2 · Bloque B.

(a) ``EjecucionGrafo.reanudar`` no aprueba una especificación sin la firma técnica previa del ``analista_ti``.
(b) Flujo "Microsoft 365 E5 → Justificación Técnica de tenant → Especificación y Dictamen sin marca explícita".
(c) ABC de documentos RAG en ``/api/rag/documentos`` con indexación real de vectores y purga en la baja.
"""
from __future__ import annotations

import io
import json
import re
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from docx import Document

from agentes.comun import AprobacionSinFirmaTecnica, aplicar_decision_director
from agentes.esquemas import DecisionDirector
from agentes.grafo_dictamen import ejecutar_grafo_dictamen
from agentes.grafo_especificacion import ejecutar_grafo_especificacion
from conftest import auth_de
from core.models import (
    BitacoraGobernanza, DocumentoPrecedenteRAG, EvaluacionOferta, ExpedienteCompra, FragmentoDocumentoRAG,
    JustificacionTecnica, verificar_sello_justificacion,
)
from mcp_server import herramientas
from test_flujo_multiagente import _respuesta_por_defecto, _roles, deps_mock
from test_v2_rbac_insumos import GUION_SOFTWARE

JSON = "application/json"
TOKEN = "clave-de-prueba-director"


@pytest.fixture(autouse=True)
def _config(settings, tmp_path):
    settings.AGENTES_MLFLOW_HABILITADO = False
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.DIRECTOR_TOKEN = TOKEN


def _texto_docx(contenido: bytes) -> str:
    doc = Document(io.BytesIO(contenido))
    return "\n".join([p.text for p in doc.paragraphs] + [c.text for t in doc.tables for f in t.rows for c in f.cells])


def _sin_marcas(texto: str) -> bool:
    return not herramientas.detectar_marcas(texto) and not re.search(r"\bE5\b", texto)


def _firmar(client, expediente_id: int, rol: str = "analista_ti"):
    return client.post(f"/api/expedientes/{expediente_id}/firmar", **auth_de(rol))


# =========================================================================== (a) reanudar sin firma técnica
@pytest.fixture
def ejecucion_pausada(semilla):
    expediente = ExpedienteCompra.objects.create(codigo_expediente="EXP-B-REAN", unidad_requirente="Unidad de Prueba",
                                                 oficio_solicitud_texto="Oficio de prueba " * 5)
    ejecucion = ejecutar_grafo_especificacion(expediente, deps_mock(GUION_SOFTWARE))
    assert ejecucion.pausado and ejecucion.estado["estado_flujo"] == "PENDIENTE_REVISION_HUMANA"
    return expediente, ejecucion


@pytest.mark.django_db
def test_reanudar_no_aprueba_sin_firma_tecnica_previa(ejecucion_pausada):
    expediente, ejecucion = ejecucion_pausada
    pasos_antes = BitacoraGobernanza.objects.filter(expediente=expediente).count()

    with pytest.raises(AprobacionSinFirmaTecnica, match="firma técnica previa del rol 'analista_ti'"):
        ejecucion.reanudar(DecisionDirector(aprobado=True, nombre_director="Ing. Directora de TI"))
    with pytest.raises(AprobacionSinFirmaTecnica):  # también con un dict crudo
        ejecucion.reanudar({"aprobado": True, "nombre_director": "Ing. Directora de TI"})
    # Tampoco llamando directamente al servicio que aplica la decisión.
    with pytest.raises(AprobacionSinFirmaTecnica):
        aplicar_decision_director(expediente_id=expediente.pk, oferta_id=None, ultimo_hash="",
                                  decision=DecisionDirector(aprobado=True, nombre_director="Ing. Directora de TI"))

    expediente.refresh_from_db()
    assert ejecucion.pausado  # el grafo sigue esperando
    assert expediente.estado == ExpedienteCompra.Estado.PENDIENTE_REVISION_DIRECTOR
    assert expediente.aprobado_por_director is False and expediente.hash_firma_director == ""
    assert BitacoraGobernanza.objects.filter(expediente=expediente).count() == pasos_antes  # nada se escribió
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.pk)


@pytest.mark.django_db
def test_reanudar_rechaza_firma_falsificada_o_borrador_modificado(client, ejecucion_pausada):
    expediente, ejecucion = ejecucion_pausada
    decision = DecisionDirector(aprobado=True, nombre_director="Ing. Directora de TI")
    # Campos de firma escritos a mano, sin registro firma_tecnica en la bitácora.
    from core.models import Usuario

    ExpedienteCompra.objects.filter(pk=expediente.pk).update(
        firmado_por=Usuario.objects.get(username="analista_ti"), hash_firma="f" * 64,
        estado=ExpedienteCompra.Estado.PENDIENTE_VISTO_BUENO)
    with pytest.raises(AprobacionSinFirmaTecnica, match="no consta en la bitácora"):
        ejecucion.reanudar(decision)

    # Firma real… y luego el borrador cambia: la firma ya no cubre lo que se aprobaría.
    ExpedienteCompra.objects.filter(pk=expediente.pk).update(
        firmado_por=None, hash_firma="", estado=ExpedienteCompra.Estado.PENDIENTE_REVISION_DIRECTOR)
    assert _firmar(client, expediente.pk).status_code == 200
    expediente.refresh_from_db()
    borrador = {**expediente.borrador_especificacion_json, "titulo": "Título cambiado tras la firma"}
    ExpedienteCompra.objects.filter(pk=expediente.pk).update(borrador_especificacion_json=borrador)
    with pytest.raises(AprobacionSinFirmaTecnica, match="cambió después de la firma"):
        ejecucion.reanudar(decision)
    assert ejecucion.pausado


@pytest.mark.django_db
def test_reanudar_aprueba_tras_firma_tecnica_y_permite_observar_sin_firma(client, ejecucion_pausada):
    expediente, ejecucion = ejecucion_pausada
    assert _firmar(client, expediente.pk).status_code == 200

    final = ejecucion.reanudar(DecisionDirector(aprobado=True, nombre_director="Ing. Directora de TI"))
    assert final["estado_flujo"] == ExpedienteCompra.Estado.APROBADO
    expediente.refresh_from_db()
    assert expediente.estado == ExpedienteCompra.Estado.APROBADO and expediente.aprobado_por_director is True
    assert len(expediente.hash_firma_director) == 64 and expediente.firmado_por.username == "analista_ti"
    assert _roles(expediente)[-2:] == ["analista_ti", "director_ti"]
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.pk)
    assert client.get(f"/api/expedientes/{expediente.pk}/especificacion.docx").status_code == 200

    # Devolver con observaciones no requiere firma (y deja sin efecto cualquier firma previa).
    otro = ExpedienteCompra.objects.create(codigo_expediente="EXP-B-OBS", unidad_requirente="Unidad de Prueba",
                                           oficio_solicitud_texto="Oficio de prueba " * 5)
    ejecucion_2 = ejecutar_grafo_especificacion(otro, deps_mock(GUION_SOFTWARE))
    estado = ejecucion_2.reanudar({"aprobado": False, "nombre_director": "Ing. Directora de TI",
                                   "observaciones": "Precisar la vigencia del licenciamiento."})
    assert estado["estado_flujo"] == ExpedienteCompra.Estado.OBSERVADO_POR_DIRECTOR
    otro.refresh_from_db()
    assert otro.aprobado_por_director is False and otro.hash_firma == ""


# =========================================================================== (b) Microsoft 365 E5 → tenant
OFICIO_E5 = (
    "Oficio DTI-210-2026. La Dirección de Infraestructura solicita la adquisición de 500 licencias Microsoft 365 E5 "
    "para el personal institucional. Las licencias deben ser compatibles con el tenant institucional existente, por "
    "la integración nativa con la identidad y el correo ya implementados.\n"
    "- Usuarios: Mínimo 500 usuarios\n"
    "- Vigencia: Mínimo 12 meses\n"
    "Plazo de entrega de 30 días calendario."
)
MOTIVO_TENANT = ("Integración nativa con el tenant de identidad institucional existente (directorio, correo y "
                 "políticas de seguridad ya implementados): continuidad operativa sin migración de identidades.")
REQUISITO_TENANT = ("Licenciamiento de productividad y seguridad en la nube con integración nativa y sincronización "
                    "directa con el tenant de identidad institucional vigente")
OFERTA_E5 = """<!-- pagina 1 -->
# Oferta técnica — Soluciones en la Nube, S.A.
<!-- pagina 2 -->
| Requisito | Ofertado |
|---|---|
| Usuarios | 500 usuarios |
| Vigencia | 12 meses |
| Compatibilidad | Microsoft 365 E5 con integración nativa al tenant institucional vigente |
"""


def guion_e5(rol: str, esquema, ctx: dict) -> dict:
    if rol == "agente_orquestador":
        return {"salida_de_escape": False, "area_tecnica": "desarrollo_software", "cantidad": 500, "confianza": 0.93,
                "bien_o_servicio": "Licenciamiento de productividad y seguridad en la nube",
                "categoria_compra": "software_licencias", "justificacion": "Licencias."}
    if rol == "agente_justificacion_tecnica":
        assert [m["fragmento"] for m in ctx["marcas_detectadas"]] == ["Microsoft 365 E5"]
        return {"salida_de_escape": False, "motivo_tecnico": MOTIVO_TENANT, "categoria_motivo": "compatibilidad",
                "requisitos_neutrales": [{"marca": "Microsoft 365 E5", "requisito_funcional": REQUISITO_TENANT}]}
    if rol == "agente_experto_desarrollo_software":
        # 1.er borrador: la marca del oficio se cuela; tras las observaciones del auditor usa el requisito neutral.
        corregido = bool(ctx["observaciones_auditoria"])
        compat = ctx["requisitos_compatibilidad"][0] if corregido else "Licencias Microsoft 365 E5 o superior"
        return {"salida_de_escape": False, "titulo": "Licenciamiento de productividad y seguridad en la nube",
                "descripcion_bien": "Licenciamiento de productividad y seguridad en la nube", "cantidad": 500,
                "caracteristicas": [{"caracteristica": "Usuarios", "especificacion_minima": "Mínimo 500 usuarios"},
                                    {"caracteristica": "Vigencia", "especificacion_minima": "Mínimo 12 meses"},
                                    {"caracteristica": "Compatibilidad", "especificacion_minima": compat}],
                "condiciones_entrega": "Plazo de entrega de 30 días calendario"}
    if rol == "agente_gestor_insumos":  # candidatos ambiguos: elige el primero (solo entre los recibidos)
        return {"salida_de_escape": False, "codigo_insumo": ctx["candidatos"][0]["codigo_insumo"],
                "justificacion": "Primer candidato (prueba)."}
    if rol == "agente_evaluador_ofertas":
        return {"salida_de_escape": False, "items": [
            {"requisito": "Usuarios", "especificacion_minima": "Mínimo 500 usuarios",
             "ofertado_por_proveedor": "500 usuarios", "pagina_evidencia": 2, "calificacion_item": "CUMPLE"},
            {"requisito": "Vigencia", "especificacion_minima": "Mínimo 12 meses",
             "ofertado_por_proveedor": "12 meses", "pagina_evidencia": 2, "calificacion_item": "CUMPLE"},
            {"requisito": "Compatibilidad", "especificacion_minima": ctx["especificacion_aprobada"]["caracteristicas"][2]["especificacion_minima"],
             "ofertado_por_proveedor": "Microsoft 365 E5 con integración nativa al tenant institucional vigente",
             "pagina_evidencia": 2, "calificacion_item": "CUMPLE",
             "justificacion": "Microsoft 365 E5 se integra con el tenant existente."},
        ]}
    return _respuesta_por_defecto(rol, esquema, ctx)


def guion_auditor_marcas(rol: str, esquema, ctx: dict) -> dict:
    if rol == "agente_auditor_compras":
        hallazgos = [f"Marca: {m['fragmento']}" for m in herramientas.detectar_marcas(json.dumps(ctx["especificacion"]))]
        return {"salida_de_escape": False, "aprobado": not hallazgos, "hallazgos": hallazgos}
    return _respuesta_por_defecto(rol, esquema, ctx)


def _deps_e5():
    return deps_mock(guion_e5, guion_aud=guion_auditor_marcas)


@pytest.fixture
def expediente_e5(semilla):
    expediente = ExpedienteCompra.objects.create(codigo_expediente="EXP-B-TENANT", unidad_requirente="Dirección de Infraestructura",
                                                 oficio_solicitud_texto=OFICIO_E5)
    return expediente, ejecutar_grafo_especificacion(expediente, _deps_e5())


def test_detectar_y_neutralizar_marca_con_modelo():
    assert herramientas.detectar_marcas(OFICIO_E5) == [{"marca": "Microsoft", "fragmento": "Microsoft 365 E5"}]
    assert herramientas.detectar_marcas("switches compatibles con infraestructura Cisco Catalyst 9300") == [
        {"marca": "Cisco", "fragmento": "Cisco Catalyst 9300"}]
    neutral = herramientas.neutralizar_marcas("Licencias Microsoft 365 E5 (500 usuarios)",
                                              {"microsoft 365 e5": REQUISITO_TENANT})
    assert neutral["texto"] == f"Licencias {REQUISITO_TENANT} (500 usuarios)"
    assert neutral["reemplazos"][0]["fragmento"] == "Microsoft 365 E5"
    assert herramientas.neutralizar_marcas("Firewall FortiGate 200F")["texto"] == "Firewall [marca/modelo omitido]"
    assert _sin_marcas(neutral["texto"])


@pytest.mark.django_db
def test_oficio_con_marca_activa_justificacion_y_la_especificacion_sale_sin_marca(client, expediente_e5):
    expediente, ejecucion = expediente_e5
    estado = ejecucion.estado
    # El expediente NO se rechaza: se documenta la justificación y la especificación se redacta sin marca.
    assert estado["estado_flujo"] == "PENDIENTE_REVISION_HUMANA" and ejecucion.pausado
    assert estado["marcas_oficio"] == [{"marca": "Microsoft", "fragmento": "Microsoft 365 E5"}]
    assert estado["ciclo_reredaccion"] == 1  # el auditor bloqueó la marca colada en el primer borrador
    assert _roles(expediente)[:3] == ["agente_orquestador", "agente_justificacion_tecnica",
                                      "agente_experto_desarrollo_software"]
    borrador = estado["borrador"]
    assert _sin_marcas(json.dumps(borrador, ensure_ascii=False))
    assert borrador["caracteristicas"][2]["especificacion_minima"] == REQUISITO_TENANT
    assert herramientas.auditar_sesgo_y_marcas(json.dumps(borrador))["aprobado"] is True

    # Anexo registrado en el expediente y sellado en la bitácora.
    j = JustificacionTecnica.objects.get(expediente=expediente)
    assert j.estado == JustificacionTecnica.Estado.PROPUESTA and j.propuesta_por_agente
    assert j.motivo_tecnico == MOTIVO_TENANT and j.requisitos_neutrales[0]["requisito_funcional"] == REQUISITO_TENANT
    assert verificar_sello_justificacion(j)
    sello = BitacoraGobernanza.objects.get(expediente=expediente, agente_rol="agente_justificacion_tecnica")
    assert sello.salida_estructurada["hash_contenido"] == j.hash_contenido()
    primer_audit, audit_final = BitacoraGobernanza.objects.filter(expediente=expediente,
                                                                  agente_rol="agente_auditor_compras")
    assert any(h["marca"] == "Microsoft" for h in primer_audit.salida_estructurada["hallazgos_herramienta"])
    assert audit_final.salida_estructurada["anexo_justificacion"] == {
        "requerido": True, "existe": True, "estado": "propuesta", "sellado_en_bitacora": True}
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.pk)

    detalle = client.get(f"/api/expedientes/{expediente.pk}").json()
    assert detalle["justificacion_tecnica"]["estado"] == "propuesta" and detalle["justificacion_tecnica"]["sellada"]
    assert _sin_marcas(json.dumps(detalle["borrador_especificacion"], ensure_ascii=False))


@pytest.mark.django_db
def test_auditor_escala_si_el_anexo_no_esta_sellado(semilla, monkeypatch):
    monkeypatch.setattr("agentes.grafo_especificacion.verificar_sello_justificacion", lambda j: False)
    expediente = ExpedienteCompra.objects.create(codigo_expediente="EXP-B-TENANT-NS", unidad_requirente="X",
                                                 oficio_solicitud_texto=OFICIO_E5)
    estado = ejecutar_grafo_especificacion(expediente, _deps_e5()).estado
    assert estado["estado_flujo"] == "ESCAPE_HUMANO"
    assert "anexo sellado" in estado["motivo_escape"]


@pytest.mark.django_db
def test_endpoints_de_justificacion_permisos_edicion_y_aprobacion(client, expediente_e5):
    expediente, _ = expediente_e5
    url = f"/api/expedientes/{expediente.pk}/justificacion-tecnica"
    for rol, esperado in (("analista_ti", 200), ("directordti", 200), ("admin", 403), ("auditor", 403),
                          ("solicitante", 403)):
        assert client.get(url, **auth_de(rol)).status_code == esperado
    r = client.get(url).json()
    assert r["estado"] == "propuesta" and r["sello"]["verificado"] and r["editable"]
    assert r["marcas_detectadas"][0]["fragmento"] == "Microsoft 365 E5"

    # Sin justificación aprobada no hay firma técnica.
    firma = _firmar(client, expediente.pk)
    assert firma.status_code == 409 and "Justificación Técnica" in firma.json()["detail"]

    # Edición: el requisito funcional no puede nombrar marcas.
    edicion = {"motivo_tecnico": MOTIVO_TENANT, "categoria_motivo": "compatibilidad",
               "requisitos_neutrales": [{"marca": "Microsoft 365 E5", "requisito_funcional": "Licencias Office 365 E5"}]}
    r = client.put(url, data=json.dumps(edicion), content_type=JSON)
    assert r.status_code == 400 and "neutrales" in r.json()["detail"]
    edicion["requisitos_neutrales"][0]["requisito_funcional"] = REQUISITO_TENANT
    assert client.put(url, data=json.dumps(edicion), content_type=JSON, **auth_de("directordti")).status_code == 200
    r = client.put(url, data=json.dumps(edicion), content_type=JSON)  # analista_ti documenta la versión final
    assert r.status_code == 200 and r.json()["estado"] == "documentada" and r.json()["sello"]["verificado"]
    registro = BitacoraGobernanza.objects.filter(expediente=expediente).order_by("-paso_numero").first()
    assert (registro.fase, registro.accion, registro.rol_usuario) == (
        "justificacion_tecnica", "justificacion_editada", "analista_ti")
    assert registro.salida_estructurada["justificacion_tecnica"]["motivo_tecnico"] == MOTIVO_TENANT

    # Segregación: quien documentó no aprueba; el Director sí.
    aprobar = f"{url}/aprobar"
    r = client.post(aprobar, data="{}", content_type=JSON)
    assert r.status_code == 409 and "Segregación" in r.json()["detail"]
    r = client.post(aprobar, data=json.dumps({"observaciones": "Conforme."}), content_type=JSON, **auth_de("directordti"))
    assert r.status_code == 200, r.content
    aprobada = r.json()
    assert aprobada["estado"] == "aprobada" and aprobada["aprobado_por"]["username"] == "directordti"
    assert aprobada["sello"]["accion"] == "justificacion_aprobada" and aprobada["sello"]["verificado"]
    assert client.post(aprobar, data="{}", content_type=JSON, **auth_de("directordti")).status_code == 409

    # Una alteración del anexo fuera del flujo rompe el sello y bloquea la firma.
    JustificacionTecnica.objects.filter(expediente=expediente).update(motivo_tecnico="Motivo alterado sin sellar " * 3)
    r = _firmar(client, expediente.pk)
    assert r.status_code == 409 and "sello" in r.json()["detail"]
    JustificacionTecnica.objects.filter(expediente=expediente).update(motivo_tecnico=MOTIVO_TENANT)

    assert _firmar(client, expediente.pk).status_code == 200
    # Después de la firma técnica el anexo ya no se modifica.
    assert client.put(url, data=json.dumps(edicion), content_type=JSON).status_code == 409
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.pk)


def _aprobar_especificacion_e5(client, expediente: ExpedienteCompra) -> None:
    url = f"/api/expedientes/{expediente.pk}/justificacion-tecnica/aprobar"
    assert client.post(url, data="{}", content_type=JSON, **auth_de("directordti")).status_code == 200
    assert _firmar(client, expediente.pk).status_code == 200
    r = client.post(f"/api/expedientes/{expediente.pk}/visto-bueno", data=json.dumps({"aprobado": True}),
                    content_type=JSON, **auth_de("directordti"))
    assert r.status_code == 200, r.content


def _oferta_e5(expediente: ExpedienteCompra) -> EvaluacionOferta:
    expediente.refresh_from_db()  # el grafo actualizó el borrador en BD
    return EvaluacionOferta.objects.create(expediente=expediente, nombre_proveedor="Soluciones en la Nube, S.A.",
                                           nit_proveedor="7654321-0", monto_ofertado_gtq=Decimal("950000.00"),
                                           texto_oferta_extraido=OFERTA_E5)


@pytest.mark.django_db
def test_flujo_e5_especificacion_y_dictamen_oficiales_sin_marca_explicita(client, expediente_e5):
    expediente, _ = expediente_e5
    _aprobar_especificacion_e5(client, expediente)

    # Especificación oficial (.docx): ninguna marca ni modelo; sí el requisito funcional del tenant.
    especificacion = client.get(f"/api/expedientes/{expediente.pk}/especificacion.docx")
    assert especificacion.status_code == 200
    texto = _texto_docx(especificacion.content)
    assert _sin_marcas(texto) and "microsoft" not in texto.lower(), (
        herramientas.detectar_marcas(texto), re.findall(r".{30}\bE5\b.{30}", texto))
    assert "tenant de identidad institucional vigente" in texto

    # Dictamen: la oferta nombra "Microsoft 365 E5"; la cita se verifica en su página y se traduce.
    oferta = _oferta_e5(expediente)
    estado = ejecutar_grafo_dictamen(oferta, _deps_e5()).estado
    assert estado["estado_flujo"] == "PENDIENTE_REVISION_HUMANA", estado.get("motivo_escape")
    oferta.refresh_from_db()
    assert oferta.dictamen_binario == EvaluacionOferta.Dictamen.SI_CUMPLE and len(oferta.hash_dictamen_final) == 64
    matriz = json.dumps(oferta.matriz_evaluacion_json, ensure_ascii=False)
    assert _sin_marcas(matriz) and "microsoft" not in matriz.lower()
    compat = oferta.matriz_evaluacion_json[2]
    assert compat["ofertado_por_proveedor"].startswith(REQUISITO_TENANT) and compat["pagina_evidencia"] == 2
    evaluacion = estado["evaluacion"]
    assert evaluacion["auditoria_antisesgo_dictamen"]["aprobado"] is True
    assert evaluacion["evidencia_literal_oferta"][0]["ofertado_literal"].startswith("Microsoft 365 E5")
    assert evaluacion["anexo_justificacion"] == {"requerido": True, "sellado_en_bitacora": True}
    sello = BitacoraGobernanza.objects.get(hash_actual=oferta.hash_dictamen_final)
    assert _sin_marcas(json.dumps(sello.salida_estructurada["matriz_evaluacion"], ensure_ascii=False))

    r = client.post(f"/api/expedientes/{expediente.pk}/revision-director",
                    data=json.dumps({"accion": "aprobar_y_firmar", "nombre_director": "Ing. Directora de TI",
                                     "oferta_id": oferta.pk}),
                    content_type=JSON, HTTP_X_DIRECTOR_TOKEN=TOKEN, **auth_de("directordti"))
    assert r.status_code == 200, r.content
    dictamen = client.get(f"/api/ofertas/{oferta.pk}/dictamen.docx")
    assert dictamen.status_code == 200
    texto = _texto_docx(dictamen.content)
    assert "DICTAMEN: SÍ CUMPLE" in texto and _sin_marcas(texto) and "microsoft" not in texto.lower()
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.pk)


@pytest.mark.django_db
def test_auditor_antisesgo_bloquea_marca_que_se_cuela_en_el_dictamen(client, expediente_e5, monkeypatch):
    expediente, _ = expediente_e5
    _aprobar_especificacion_e5(client, expediente)
    # Si la traducción falla y la marca llega a la matriz, el control anti-sesgo la bloquea (Salida de Escape).
    monkeypatch.setattr("agentes.grafo_dictamen.neutralizar_marcas", lambda texto, eq=None: {"texto": texto,
                                                                                              "reemplazos": []})
    oferta = _oferta_e5(expediente)
    estado = ejecutar_grafo_dictamen(oferta, _deps_e5()).estado
    oferta.refresh_from_db()
    assert estado["estado_flujo"] == "ESCAPE_HUMANO" and "anti-sesgo" in estado["motivo_escape"]
    assert "Microsoft" in estado["motivo_escape"]
    assert oferta.dictamen_binario == EvaluacionOferta.Dictamen.PENDIENTE and oferta.hash_dictamen_final == ""


@pytest.mark.django_db
def test_dictamen_escala_si_la_justificacion_no_esta_aprobada(client, expediente_e5):
    expediente, _ = expediente_e5
    _aprobar_especificacion_e5(client, expediente)
    JustificacionTecnica.objects.filter(expediente=expediente).update(estado=JustificacionTecnica.Estado.DOCUMENTADA)
    oferta = _oferta_e5(expediente)
    estado = ejecutar_grafo_dictamen(oferta, _deps_e5()).estado
    assert estado["estado_flujo"] == "ESCAPE_HUMANO" and "Justificación Técnica" in estado["motivo_escape"]


@pytest.mark.django_db
def test_modo_simulado_documenta_motivo_del_oficio_y_no_filtra_la_marca(semilla):
    from agentes.infraestructura import ClienteHerramientasEnProceso, Dependencias, PublicadorMemoria
    from agentes.simulado import crear_llms_simulados

    principal, auditor = crear_llms_simulados()
    expediente = ExpedienteCompra.objects.create(codigo_expediente="EXP-B-SIM", unidad_requirente="X",
                                                 oficio_solicitud_texto=OFICIO_E5)
    estado = ejecutar_grafo_especificacion(
        expediente, Dependencias(principal, auditor, ClienteHerramientasEnProceso(), PublicadorMemoria())).estado
    assert estado["estado_flujo"] == "PENDIENTE_REVISION_HUMANA", estado.get("motivo_escape")
    j = JustificacionTecnica.objects.get(expediente=expediente)
    assert "tenant institucional existente" in j.motivo_tecnico and j.categoria_motivo == "compatibilidad"
    assert "tenant de identidad institucional vigente" in j.requisitos_neutrales[0]["requisito_funcional"]
    assert _sin_marcas(json.dumps(estado["borrador"], ensure_ascii=False))


# =========================================================================== (c) ABC de documentos RAG
TEXTO_GUIA = "\n\n".join(
    [f"## Sección {i}\nLos equipos de cifrado deben soportar criptografía poscuántica ML-KEM con rotación de claves "
     f"cada {i + 1} días y registro de auditoría centralizado en el SIEM institucional." for i in range(12)]
)


def _pdf(paginas: list[str]) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    for texto in paginas:
        doc.new_page().insert_text((72, 72), texto, fontsize=11)
    return doc.tobytes()


def _docx(parrafos: list[str]) -> bytes:
    doc = Document()
    for p in parrafos:
        doc.add_paragraph(p)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _alta(client, titulo: str, archivo, **campos):
    return client.post("/api/rag/documentos", {"titulo": titulo, "archivo": archivo, **campos}, **auth_de("admin"))


def _cambio(client, documento_id: int, datos: dict):
    return client.put(f"/api/rag/documentos/{documento_id}", data=encode_multipart(BOUNDARY, datos),
                      content_type=MULTIPART_CONTENT, **auth_de("admin"))


def _buscar(client, q: str, **extra) -> list[dict]:
    r = client.get("/api/rag/buscar", {"q": q, "limite": 20, **extra}, **auth_de("admin"))
    assert r.status_code == 200, r.content
    return r.json()["fragmentos"]


@pytest.mark.django_db
def test_abc_rag_ciclo_completo_indexa_reindexa_y_purga_vectores(client, semilla):
    # ---------------------------------------------------------------- Alta (Markdown) con indexación real
    md = SimpleUploadedFile("guia_cifrado.md", TEXTO_GUIA.encode(), content_type="text/markdown")
    r = _alta(client, "Guía de cifrado institucional", md, tipo_documento="guia_tecnica", version="1.0",
              area_tecnica="ciberseguridad", metadatos=json.dumps({"emisor": "DTI"}))
    assert r.status_code == 201, r.content
    doc = r.json()
    doc_id = doc["id"]
    assert (doc["tipo_documento"], doc["version"], doc["nombre_archivo"], doc["estado_indexacion"], doc["activo"]) == (
        "guia_tecnica", "1.0", "guia_cifrado.md", "indexado", True)
    assert doc["creado_por"]["username"] == "admin" and doc["fecha_carga"] and doc["fecha_indexacion"]
    assert doc["metadatos"] == {"emisor": "DTI"} and doc["total_fragmentos"] >= 2
    fragmentos = FragmentoDocumentoRAG.objects.filter(documento_id=doc_id)
    assert fragmentos.count() == doc["total_fragmentos"]
    assert all(f.embedding is not None and len(f.embedding) == 384 for f in fragmentos)
    assert all(f.metadatos["documento_id"] == doc_id and f.metadatos["tipo_documento"] == "guia_tecnica"
               for f in fragmentos)

    # ---------------------------------------------------------------- Consulta
    listado = client.get("/api/rag/documentos", {"tipo_documento": "guia_tecnica"}, **auth_de("admin")).json()
    assert [d["id"] for d in listado] == [doc_id]
    api_frag = client.get(f"/api/rag/documentos/{doc_id}/fragmentos", **auth_de("admin")).json()
    assert len(api_frag) == doc["total_fragmentos"] and api_frag[0]["dimension_embedding"] == 384
    assert api_frag[0]["metadatos"]["documento_id"] == doc_id
    assert "poscuántica" in client.get(f"/api/rag/documentos/{doc_id}", **auth_de("admin")).json()["contenido_markdown"]
    hallados = _buscar(client, "criptografía poscuántica ML-KEM rotación de claves")
    assert hallados and hallados[0]["documento_id"] == doc_id
    assert {f["documento_id"] for f in _buscar(client, "poscuántica", tipo_documento="guia_tecnica")} == {doc_id}

    # Validaciones del alta.
    exe = SimpleUploadedFile("x.exe", b"MZ", content_type="application/octet-stream")
    assert _alta(client, "Documento ejecutable", exe, tipo_documento="normativa").status_code == 400
    otro = SimpleUploadedFile("a.md", TEXTO_GUIA.encode())
    assert _alta(client, "Documento con tipo inválido", otro, tipo_documento="especificacion").status_code == 400
    otro = SimpleUploadedFile("a.md", TEXTO_GUIA.encode())
    assert _alta(client, "Guía de cifrado institucional", otro, tipo_documento="guia_tecnica").status_code == 409

    # ---------------------------------------------------------------- Cambio: reemplazo del archivo ⇒ re-indexa
    nuevo = SimpleUploadedFile("guia_cifrado_v2.md", ("## Lineamiento\n" + "Los respaldos inmutables deben conservarse "
                                                      "en almacenamiento WORM con retención mínima de 90 días. " * 30
                                                      ).encode())
    r = _cambio(client, doc_id, {"archivo": nuevo, "version": "2.0"})
    assert r.status_code == 200, r.content
    v2 = r.json()
    assert (v2["version"], v2["nombre_archivo"], v2["estado_indexacion"]) == ("2.0", "guia_cifrado_v2.md", "indexado")
    assert "WORM" in v2["contenido_markdown"] and "poscuántica" not in v2["contenido_markdown"]
    # Los vectores viejos desaparecieron del índice: ningún fragmento conserva el texto reemplazado.
    assert not any("poscuántica" in f["contenido"] for f in _buscar(client, "criptografía poscuántica ML-KEM"))
    assert _buscar(client, "respaldos inmutables WORM retención")[0]["documento_id"] == doc_id
    assert {f.metadatos["version"] for f in FragmentoDocumentoRAG.objects.filter(documento_id=doc_id)} == {"2.0"}

    # Cambio solo de metadatos ⇒ también re-indexa (los metadatos viajan con cada vector).
    r = _cambio(client, doc_id, {"tipo_documento": "normativa", "titulo": "Normativa de respaldos inmutables"})
    assert r.status_code == 200 and r.json()["tipo_documento"] == "normativa"
    assert {f.metadatos["tipo_documento"] for f in FragmentoDocumentoRAG.objects.filter(documento_id=doc_id)} == {
        "normativa"}
    assert _cambio(client, doc_id, {"tipo_documento": "otro"}).status_code == 400

    # ---------------------------------------------------------------- Baja: desactiva y purga los vectores
    r = client.delete(f"/api/rag/documentos/{doc_id}", **auth_de("admin"))
    assert r.status_code == 200
    baja = r.json()
    assert (baja["activo"], baja["estado_indexacion"], baja["total_fragmentos"]) == (False, "purgado", 0)
    assert FragmentoDocumentoRAG.objects.filter(documento_id=doc_id).count() == 0
    assert DocumentoPrecedenteRAG.objects.get(pk=doc_id).embedding is None
    assert doc_id not in {f["documento_id"] for f in _buscar(client, "respaldos inmutables WORM")}
    assert client.post(f"/api/rag/documentos/{doc_id}/reindexar", **auth_de("admin")).status_code == 409

    # Reactivar ⇒ vuelve al índice; baja definitiva ⇒ registro y vectores eliminados.
    r = _cambio(client, doc_id, {"activo": "true"})
    assert r.status_code == 200 and r.json()["estado_indexacion"] == "indexado" and r.json()["total_fragmentos"] > 0
    assert client.delete(f"/api/rag/documentos/{doc_id}?definitivo=true", **auth_de("admin")).status_code == 204
    assert client.get(f"/api/rag/documentos/{doc_id}", **auth_de("admin")).status_code == 404
    assert FragmentoDocumentoRAG.objects.filter(documento_id=doc_id).count() == 0


@pytest.mark.django_db
def test_abc_rag_extrae_pdf_y_docx_con_pagina_y_alimenta_a_los_agentes(client, semilla):
    pdf = SimpleUploadedFile("plantilla.pdf", _pdf([
        "Plantilla de especificacion para firewall con inspeccion TLS 1.3 de al menos 10 Gbps.",
        "Anexo: alta disponibilidad activo-activo con sincronizacion de sesiones."]), content_type="application/pdf")
    r = _alta(client, "Plantilla firewall con inspección TLS", pdf, tipo_documento="plantilla_especificacion",
              area_tecnica="ciberseguridad")
    assert r.status_code == 201, r.content
    pdf_id = r.json()["id"]
    paginas = set(FragmentoDocumentoRAG.objects.filter(documento_id=pdf_id).values_list("pagina", flat=True))
    assert paginas == {1, 2}

    docx = SimpleUploadedFile("dictamen.docx", _docx(["Plantilla de dictamen técnico.",
                                                      "Cada ítem cita la página de la oferta como evidencia."]))
    r = _alta(client, "Plantilla de dictamen con evidencia", docx, tipo_documento="plantilla_dictamen")
    assert r.status_code == 201 and r.json()["total_fragmentos"] >= 1

    # La herramienta MCP de los agentes recupera el documento nuevo con sus fragmentos; tras la baja, ya no.
    rag = herramientas.consultar_plantillas_rag("ciberseguridad", "firewall inspección TLS 1.3 10 Gbps activo-activo")
    assert rag["precedentes"][0]["id"] == pdf_id and rag["precedentes"][0]["fragmentos_relevantes"]
    assert client.delete(f"/api/rag/documentos/{pdf_id}", **auth_de("admin")).status_code == 200
    rag = herramientas.consultar_plantillas_rag("ciberseguridad", "firewall inspección TLS 1.3 10 Gbps activo-activo")
    assert pdf_id not in [p["id"] for p in rag["precedentes"]]


@pytest.mark.django_db
@pytest.mark.postgres
def test_indice_vectorial_de_fragmentos_usa_pgvector_hnsw(client, semilla):
    with connection.cursor() as cursor:
        cursor.execute("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'core_fragmentodocumentorag'")
        indices = dict(cursor.fetchall())
    assert "hnsw" in indices["fragmento_rag_embedding_hnsw"] and "vector_cosine_ops" in indices["fragmento_rag_embedding_hnsw"]
    assert "gin_trgm_ops" in indices["fragmento_rag_contenido_trgm"]
    # La búsqueda en PostgreSQL ordena por distancia coseno de pgvector sobre los fragmentos.
    md = SimpleUploadedFile("g.md", TEXTO_GUIA.encode())
    doc_id = _alta(client, "Guía de cifrado (pgvector)", md, tipo_documento="guia_tecnica").json()["id"]
    hallados = _buscar(client, "criptografía poscuántica ML-KEM")
    assert hallados[0]["documento_id"] == doc_id and hallados[0]["puntaje"]["semantica"] > 0
