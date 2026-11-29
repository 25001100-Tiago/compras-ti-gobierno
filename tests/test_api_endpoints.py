"""Fase 4 — Pruebas de integración de la API Django Ninja (carga, SSE, bitácora, gobernanza, .docx)."""
from __future__ import annotations

import io
import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from docx import Document

from agentes.grafo_dictamen import ejecutar_grafo_dictamen
from agentes.grafo_especificacion import ejecutar_grafo_especificacion
from conftest import auth_de
from core.models import BitacoraGobernanza, EvaluacionOferta, ExpedienteCompra
from test_flujo_multiagente import (
    ESPEC_APROBADA, ITEMS_SUPERIORES, OFERTA_SUPERIOR, OFICIO_CON_MARCA, aprobar_justificacion_api, deps_mock,
    guion_evaluador, guion_principal_especificacion,
)

TOKEN = "clave-de-prueba-director"
CABECERA_DIRECTOR = {"HTTP_X_DIRECTOR_TOKEN": TOKEN}


@pytest.fixture(autouse=True)
def _config(settings, tmp_path, monkeypatch):
    settings.AGENTES_MLFLOW_HABILITADO = False
    settings.DIRECTOR_TOKEN = TOKEN
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.SSE_INTERVALO_SEGUNDOS = 0.05


@pytest.fixture
def eventos(monkeypatch):
    publicados: list[dict] = []
    monkeypatch.setattr("api.endpoints.publicar_evento", lambda evento: publicados.append(evento))
    return publicados


def _pdf(texto_por_pagina: list[str]) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    for texto in texto_por_pagina:
        doc.new_page().insert_text((72, 72), texto, fontsize=11)
    return doc.tobytes()


def _docx_paginas(parrafos_por_pagina: list[list[str]]) -> bytes:
    from docx.enum.text import WD_BREAK

    doc = Document()
    for i, parrafos in enumerate(parrafos_por_pagina):
        for p in parrafos:
            doc.add_paragraph(p)
        if i < len(parrafos_por_pagina) - 1:
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _sse(respuesta) -> list[tuple[str, dict]]:
    crudo = b"".join(respuesta.streaming_content).decode()
    eventos = []
    for bloque in crudo.split("\n\n"):
        lineas = dict(linea.split(": ", 1) for linea in bloque.splitlines() if ": " in linea and not linea.startswith(":"))
        if "event" in lineas:
            eventos.append((lineas["event"], json.loads(lineas["data"])))
    return eventos


def _texto_docx(contenido: bytes) -> str:
    doc = Document(io.BytesIO(contenido))
    partes = [p.text for p in doc.paragraphs]
    for tabla in doc.tables:
        partes += [c.text for fila in tabla.rows for c in fila.cells]
    return "\n".join(partes)


def _revision(client, expediente_id: int, cabeceras=None, **cuerpo):
    # v2: la revisión exige el JWT del rol directordti además de X-Director-Token. Con ``cabeceras`` explícitas
    # se usa la identidad por defecto del cliente (analista_ti).
    cabeceras = {**CABECERA_DIRECTOR, **auth_de("directordti")} if cabeceras is None else cabeceras
    datos = {"accion": "aprobar_y_firmar", "nombre_director": "Ing. Directora de TI", **cuerpo}
    return client.post(f"/api/expedientes/{expediente_id}/revision-director", data=json.dumps(datos),
                       content_type="application/json", **cabeceras)


def _expediente_aprobado(codigo: str) -> ExpedienteCompra:
    return ExpedienteCompra.objects.create(
        codigo_expediente=codigo, unidad_requirente="Unidad de Desarrollo", oficio_solicitud_texto="Laptops",
        area_tecnica="soporte_hardware", borrador_especificacion_json=ESPEC_APROBADA,
        auditoria_antisesgo_aprobada=True, aprobado_por_director=True, estado=ExpedienteCompra.Estado.APROBADO_Y_FIRMADO,
    )


# =========================================================================== carga de oficios
@pytest.mark.django_db
def test_crear_expediente_con_texto_dispara_flujo_en_kafka(client, eventos):
    r = client.post("/api/expedientes", {"unidad_requirente": "Unidad de Redes", "texto_oficio": OFICIO_CON_MARCA})
    assert r.status_code == 202, r.content
    cuerpo = r.json()
    assert cuerpo["evento_publicado"] is True and cuerpo["estado"] == "RECIBIDO"
    assert cuerpo["url_stream"] == f"/api/expedientes/{cuerpo['expediente_id']}/stream"
    assert eventos == [{"tipo": "EXPEDIENTE_RECIBIDO", "expediente_id": cuerpo["expediente_id"]}]
    assert ExpedienteCompra.objects.get(pk=cuerpo["expediente_id"]).oficio_solicitud_texto == OFICIO_CON_MARCA


@pytest.mark.django_db
def test_crear_expediente_con_pdf_extrae_texto_con_paginas(client, eventos):
    pdf = SimpleUploadedFile("oficio.pdf", _pdf(["Oficio DTI-77-2026 solicitud de firewalls", "Anexo tecnico pagina dos"]),
                             content_type="application/pdf")
    r = client.post("/api/expedientes", {"unidad_requirente": "Unidad de Redes", "archivo": pdf,
                                         "codigo_expediente": "EXP-PDF-001"})
    assert r.status_code == 202, r.content
    expediente = ExpedienteCompra.objects.get(codigo_expediente="EXP-PDF-001")
    assert "<!-- pagina 2 -->" in expediente.oficio_solicitud_texto
    assert "Anexo tecnico" in expediente.oficio_solicitud_texto
    assert expediente.archivo_oficio.name.startswith("oficios/")


@pytest.mark.django_db
def test_carga_rechaza_formato_no_admitido_vacio_y_codigo_duplicado(client, eventos):
    exe = SimpleUploadedFile("malicioso.exe", b"MZ....", content_type="application/octet-stream")
    assert client.post("/api/expedientes", {"unidad_requirente": "X", "archivo": exe}).status_code == 400
    assert client.post("/api/expedientes", {"unidad_requirente": "X", "texto_oficio": "corto"}).status_code == 400
    datos = {"unidad_requirente": "X", "texto_oficio": OFICIO_CON_MARCA, "codigo_expediente": "EXP-DUP"}
    assert client.post("/api/expedientes", datos).status_code == 202
    assert client.post("/api/expedientes", datos).status_code == 409
    assert len(eventos) == 1


@pytest.mark.django_db
def test_si_kafka_falla_el_expediente_queda_registrado(client, monkeypatch):
    def falla(evento):
        raise ConnectionError("broker caído")

    monkeypatch.setattr("api.endpoints.publicar_evento", falla)
    r = client.post("/api/expedientes", {"unidad_requirente": "X", "texto_oficio": OFICIO_CON_MARCA})
    assert r.status_code == 202 and r.json()["evento_publicado"] is False


# =========================================================================== carga de ofertas
@pytest.mark.django_db
def test_oferta_requiere_especificacion_aprobada_y_dispara_dictamen(client, eventos):
    pendiente = ExpedienteCompra.objects.create(codigo_expediente="EXP-NOAPR", unidad_requirente="X",
                                                oficio_solicitud_texto="Laptops")
    base = {"nombre_proveedor": "Tecnología Superior, S.A.", "nit_proveedor": "1234567-8", "monto_ofertado_gtq": "85000.00"}
    assert client.post("/api/ofertas", {**base, "expediente_id": pendiente.pk,
                                        "texto_oferta": OFERTA_SUPERIOR}).status_code == 409

    aprobado = _expediente_aprobado("EXP-APR")
    docx = SimpleUploadedFile("oferta.docx", _docx_paginas([["Oferta técnica"], ["Memoria RAM: 32 GB DDR5"]]))
    r = client.post("/api/ofertas", {**base, "expediente_id": aprobado.pk, "archivo": docx})
    assert r.status_code == 202, r.content
    oferta = EvaluacionOferta.objects.get(pk=r.json()["oferta_id"])
    assert "<!-- pagina 2 -->" in oferta.texto_oferta_extraido and "32 GB" in oferta.texto_oferta_extraido
    assert oferta.archivo_oferta.name.startswith("ofertas/")
    assert eventos == [{"tipo": "EVALUAR_OFERTA", "oferta_id": oferta.pk, "expediente_id": aprobado.pk}]


# =========================================================================== flujo completo de especificación
@pytest.mark.django_db
def test_flujo_especificacion_monitoreo_sse_firma_y_descarga_docx(client, eventos, semilla):
    r = client.post("/api/expedientes", {"unidad_requirente": "Unidad de Redes", "texto_oficio": OFICIO_CON_MARCA})
    expediente_id = r.json()["expediente_id"]
    # El agent-worker consumiría el evento; aquí se ejecuta el grafo con LLM simulado.
    ejecutar_grafo_especificacion(ExpedienteCompra.objects.get(pk=expediente_id), deps_mock(guion_principal_especificacion()))

    detalle = client.get(f"/api/expedientes/{expediente_id}").json()
    assert detalle["estado"] == "PENDIENTE_REVISION_DIRECTOR"
    assert detalle["insumo"]["codigo_insumo"] == "72001"
    assert detalle["integridad_bitacora"] is True and detalle["url_especificacion_docx"] is None
    assert "fortigate" not in json.dumps(detalle["borrador_especificacion"]).lower()
    assert "FortiGate" in detalle["oficio_solicitud_texto"]  # requerimiento original para la vista comparativa
    assert expediente_id in [e["id"] for e in client.get("/api/expedientes?bandeja=true").json()]

    bitacora = client.get(f"/api/expedientes/{expediente_id}/bitacora").json()
    assert bitacora["integridad_bitacora"] is True
    pasos = bitacora["pasos"]
    assert [p["fase_ui"] for p in pasos] == [1, 1, 2, 3, 3, 2, 3, 3, 3]  # 1, 1 = orquestador + justificación
    assert all(len(p["hash_actual"]) == 64 for p in pasos)
    assert all(a["hash_actual"] == b["hash_previo"] for a, b in zip(pasos, pasos[1:]))

    # SSE: un evento "paso" por registro de bitácora + instantánea de estado.
    sse = _sse(client.get(f"/api/expedientes/{expediente_id}/stream?max_segundos=1"))
    assert [d["agente_rol"] for t, d in sse if t == "paso"] == [p["agente_rol"] for p in pasos]
    assert any(t == "estado" and d["estado"] == "PENDIENTE_REVISION_DIRECTOR" for t, d in sse)
    assert sse[-1][0] == "fin"
    reanudado = _sse(client.get(f"/api/expedientes/{expediente_id}/stream?max_segundos=1", HTTP_LAST_EVENT_ID="7"))
    assert [d["paso_numero"] for t, d in reanudado if t == "paso"] == [8, 9]

    # Gobernanza humana.
    assert client.get(f"/api/expedientes/{expediente_id}/especificacion.docx").status_code == 409
    assert _revision(client, expediente_id, cabeceras={}).status_code == 403
    assert _revision(client, expediente_id, cabeceras={"HTTP_X_DIRECTOR_TOKEN": "otra"}).status_code == 403
    # v2: secuencia obligatoria — sin la firma técnica del analista no hay aprobación del Director.
    sin_firma = _revision(client, expediente_id)
    assert sin_firma.status_code == 409 and "firma técnica" in sin_firma.json()["detail"]
    # v2: el oficio nombra "FortiGate" ⇒ su Justificación Técnica debe aprobarse antes de firmar.
    sin_justificacion = client.post(f"/api/expedientes/{expediente_id}/firmar")
    assert sin_justificacion.status_code == 409 and "Justificación Técnica" in sin_justificacion.json()["detail"]
    aprobar_justificacion_api(client, expediente_id)
    assert client.post(f"/api/expedientes/{expediente_id}/firmar").status_code == 200  # cliente = analista_ti
    r = _revision(client, expediente_id)
    assert r.status_code == 200, r.content
    firma = r.json()
    assert firma["estado"] == "aprobado" and firma["integridad_bitacora"] is True
    assert len(firma["hash_firma_director"]) == 64
    assert firma["url_descarga"] == f"/api/expedientes/{expediente_id}/especificacion.docx"
    assert _revision(client, expediente_id).status_code == 409  # ya no está pendiente

    ultimo = BitacoraGobernanza.objects.filter(expediente_id=expediente_id).order_by("-paso_numero").first()
    assert ultimo.agente_rol == "director_ti" and ultimo.modelo_llm == "humano"
    assert ultimo.hash_actual == firma["hash_bitacora"]

    descarga = client.get(firma["url_descarga"])
    assert descarga.status_code == 200
    assert descarga["Content-Type"].startswith("application/vnd.openxmlformats")
    assert "attachment" in descarga["Content-Disposition"]
    texto = _texto_docx(descarga.content)
    assert "ESPECIFICACIÓN TÉCNICA" in texto and "72001" in texto and firma["hash_bitacora"] in texto
    assert "Ing. Directora de TI" in texto and "BORRADOR" not in texto.upper()
    assert "fortigate" not in texto.lower()


@pytest.mark.django_db
def test_solicitar_correccion_reenvia_observaciones_a_los_agentes(client, eventos, semilla):
    expediente = ExpedienteCompra.objects.create(codigo_expediente="EXP-CORR", unidad_requirente="Unidad de Redes",
                                                 oficio_solicitud_texto=OFICIO_CON_MARCA)
    ejecutar_grafo_especificacion(expediente, deps_mock(guion_principal_especificacion()))
    assert _revision(client, expediente.pk, accion="solicitar_correccion", observaciones="corto").status_code == 400

    obs = "Agregar soporte de VPN SSL para 200 usuarios concurrentes."
    r = _revision(client, expediente.pk, accion="solicitar_correccion", observaciones=obs)
    assert r.status_code == 200 and r.json()["estado"] == "OBSERVADO_POR_DIRECTOR"
    assert r.json()["url_descarga"] is None
    assert eventos[-1] == {"tipo": "GENERAR_ESPECIFICACION", "expediente_id": expediente.pk, "observaciones_director": obs}
    expediente.refresh_from_db()
    assert expediente.estado == "OBSERVADO_POR_DIRECTOR" and not expediente.aprobado_por_director

    # El worker re-ejecuta el grafo: el experto recibe la observación desde el primer borrador.
    vistos = []
    base = guion_principal_especificacion()

    def guion(rol, esquema, ctx):
        if rol.startswith("agente_experto"):
            vistos.append(list(ctx["observaciones_auditoria"]))
        return base(rol, esquema, ctx)

    estado = ejecutar_grafo_especificacion(expediente, deps_mock(guion), observaciones_director=obs).estado
    assert any(obs in o for o in vistos[0])
    assert estado["estado_flujo"] == "PENDIENTE_REVISION_HUMANA"
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.pk)


# =========================================================================== flujo de dictamen
@pytest.mark.django_db
def test_flujo_dictamen_bandeja_aprobacion_y_descarga(client, eventos, semilla):
    expediente = _expediente_aprobado("EXP-DICT")
    r = client.post("/api/ofertas", {"expediente_id": expediente.pk, "nombre_proveedor": "Tecnología Superior, S.A.",
                                     "nit_proveedor": "1234567-8", "monto_ofertado_gtq": "85000.00",
                                     "texto_oferta": OFERTA_SUPERIOR})
    oferta = EvaluacionOferta.objects.get(pk=r.json()["oferta_id"])
    ejecutar_grafo_dictamen(oferta, deps_mock(guion_evaluador(ITEMS_SUPERIORES)))

    bandeja = {e["id"]: e for e in client.get("/api/expedientes?bandeja=true").json()}
    assert bandeja[expediente.pk]["ofertas_pendientes_director"] == 1
    detalle = client.get(f"/api/expedientes/{expediente.pk}").json()
    (o,) = detalle["ofertas"]
    assert o["dictamen_binario"] == "SI_CUMPLE" and o["pendiente_director"] is True
    assert [i["calificacion_item"] for i in o["matriz_evaluacion"]] == ["SUPERA_VALIDO"] * 4
    assert [i["pagina_evidencia"] for i in o["matriz_evaluacion"]] == [2, 3, 2, 3]
    assert client.get(f"/api/ofertas/{oferta.pk}/dictamen.docx").status_code == 409

    r = _revision(client, expediente.pk, oferta_id=oferta.pk)
    assert r.status_code == 200, r.content
    assert r.json()["url_descarga"] == f"/api/ofertas/{oferta.pk}/dictamen.docx"
    assert _revision(client, expediente.pk, oferta_id=oferta.pk).status_code == 409
    texto = _texto_docx(client.get(r.json()["url_descarga"]).content)
    assert "DICTAMEN: SÍ CUMPLE" in texto and "SUPERA" in texto
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.pk)
    assert expediente.pk not in [e["id"] for e in client.get("/api/expedientes?bandeja=true").json()]


# =========================================================================== reglas de gobernanza
@pytest.mark.django_db
def test_no_se_firma_con_salida_de_escape(client, eventos, semilla):
    expediente = ExpedienteCompra.objects.create(codigo_expediente="EXP-ESC", unidad_requirente="X",
                                                 oficio_solicitud_texto=OFICIO_CON_MARCA)
    ejecutar_grafo_especificacion(expediente, deps_mock(guion_principal_especificacion(marca_persistente=True)))
    detalle = client.get(f"/api/expedientes/{expediente.pk}").json()
    assert detalle["estado"] == "ESCAPE_HUMANO" and detalle["salida_de_escape_activa"] is True
    assert "ciclos" in detalle["motivo_salida_escape"]
    assert expediente.pk in [e["id"] for e in client.get("/api/expedientes?bandeja=true").json()]
    assert _revision(client, expediente.pk).status_code == 409
    # Puede, en cambio, devolverlo a los agentes con instrucciones.
    r = _revision(client, expediente.pk, accion="solicitar_correccion",
                  observaciones="Describir el firewall por throughput y estándares, sin marcas.")
    assert r.status_code == 200


@pytest.mark.django_db
def test_bitacora_alterada_bloquea_la_firma(client, eventos, semilla):
    expediente = ExpedienteCompra.objects.create(codigo_expediente="EXP-TAMPER", unidad_requirente="X",
                                                 oficio_solicitud_texto=OFICIO_CON_MARCA)
    ejecutar_grafo_especificacion(expediente, deps_mock(guion_principal_especificacion()))
    # Manipulación directa en BD (saltándose el modelo append-only).
    BitacoraGobernanza.objects.filter(expediente=expediente, paso_numero=2).update(salida_estructurada={"x": 1})
    assert client.get(f"/api/expedientes/{expediente.pk}/bitacora").json()["integridad_bitacora"] is False
    r = _revision(client, expediente.pk)
    assert r.status_code == 409 and "íntegra" in r.json()["detail"]


@pytest.mark.django_db
def test_firma_deshabilitada_sin_director_token(client, settings):
    settings.DIRECTOR_TOKEN = ""
    expediente = ExpedienteCompra.objects.create(codigo_expediente="EXP-NOTOKEN", unidad_requirente="X",
                                                 oficio_solicitud_texto="x" * 30)
    assert _revision(client, expediente.pk).status_code == 503


@pytest.mark.django_db
def test_recursos_inexistentes_devuelven_404(client):
    assert client.get("/api/expedientes/999999").status_code == 404
    assert client.get("/api/expedientes/999999/stream?max_segundos=1").status_code == 404
    assert client.get("/api/ofertas/999999/dictamen.docx").status_code == 404
