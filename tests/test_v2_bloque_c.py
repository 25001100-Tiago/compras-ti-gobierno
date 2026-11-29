"""v2 · Bloque C — Documento final generado desde la plantilla institucional cargada en la base RAG.

``POST /api/expedientes/{id}/generar-documento`` (permiso ``plantillas.generar``) llena la plantilla activa con los
datos aprobados: especificación neutral, código de insumo si aplica, anexo de Justificación Técnica y bloque de
firmas al pie (Firma Técnica + Vo.Bo. + hash de verificación de la bitácora), en .docx o .pdf.
"""
from __future__ import annotations

import hashlib
import io
import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from docx import Document

from agentes.grafo_dictamen import ejecutar_grafo_dictamen
from conftest import auth_de
from core.models import BitacoraGobernanza, CatalogoInsumo, ExpedienteCompra
from mcp_server import herramientas
from test_v2_bloque_b import (  # noqa: F401  (fixture expediente_e5)
    MOTIVO_TENANT, REQUISITO_TENANT, TOKEN, _aprobar_especificacion_e5, _deps_e5, _oferta_e5, _sin_marcas,
    expediente_e5,
)
from test_v2_rbac_insumos import _expediente_listo

JSON = "application/json"


@pytest.fixture(autouse=True)
def _config(settings, tmp_path):
    settings.AGENTES_MLFLOW_HABILITADO = False
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.DIRECTOR_TOKEN = TOKEN


def _generar(client, expediente_id: int, rol: str = "analista_ti", **cuerpo):
    return client.post(f"/api/expedientes/{expediente_id}/generar-documento", data=json.dumps(cuerpo),
                       content_type=JSON, **auth_de(rol))


def _texto_docx(contenido: bytes) -> str:
    doc = Document(io.BytesIO(contenido))
    partes = [p.text for p in doc.paragraphs] + [c.text for t in doc.tables for f in t.rows for c in f.cells]
    for s in doc.sections:
        partes += [p.text for p in s.header.paragraphs]
    return "\n".join(partes)


def _texto_pdf(contenido: bytes) -> str:
    import pymupdf

    import unicodedata

    with pymupdf.open(stream=contenido, filetype="pdf") as pdf:  # NFKC: el PDF usa ligaduras ("ﬁ")
        return unicodedata.normalize("NFKC", "\n".join(p.get_text() for p in pdf))


def _aprobar(client, expediente: ExpedienteCompra) -> None:
    assert client.post(f"/api/expedientes/{expediente.pk}/firmar").status_code == 200
    r = client.post(f"/api/expedientes/{expediente.pk}/visto-bueno", data=json.dumps({"aprobado": True}),
                    content_type=JSON, **auth_de("directordti"))
    assert r.status_code == 200, r.content


@pytest.fixture
def aprobado_hardware(client, semilla):
    expediente = _expediente_listo("EXP-C-HW", "equipo_computo", CatalogoInsumo.objects.get(codigo_insumo="70002"))
    _aprobar(client, expediente)
    return expediente


@pytest.fixture
def aprobado_software(client, semilla):
    expediente = _expediente_listo("EXP-C-SW", "software_licencias")
    _aprobar(client, expediente)
    return expediente


def _subir_plantilla(client, nombre: str, contenido: bytes, titulo: str, tipo="plantilla_especificacion",
                     institucional=True):
    r = client.post("/api/rag/documentos", {
        "titulo": titulo, "tipo_documento": tipo, "version": "2026.1",
        "metadatos": json.dumps({"plantilla_institucional": institucional}),
        "archivo": SimpleUploadedFile(nombre, contenido)}, **auth_de("admin"))
    assert r.status_code == 201, r.content
    return r.json()["id"]


def _plantilla_docx() -> bytes:
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "Expediente {{codigo_expediente}} — uso oficial"
    doc.add_heading("MINISTERIO DE PRUEBAS — DIRECCIÓN DE TI", level=1)
    doc.add_paragraph("Especificación: {{titulo}} · Unidad: {{unidad_requirente}}")
    doc.add_paragraph("{{TABLA_CARACTERISTICAS}}")
    doc.add_paragraph("{{BLOQUE_FIRMAS}}")  # en medio a propósito: las firmas deben ir al pie
    doc.add_paragraph("Texto institucional final de la plantilla.")
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


PLANTILLA_MD = """# FORMATO INSTITUCIONAL DE ESPECIFICACIÓN (Markdown)
Expediente **{{codigo_expediente}}** — {{titulo}}

## Código de insumo ({{codigo_insumo_obligatorio}})
{{BLOQUE_INSUMO}}

## Requisitos
{{TABLA_CARACTERISTICAS}}

Campo sin dato: {{campo_inexistente}}

{{BLOQUE_FIRMAS}}
"""


# =========================================================================== plantilla integrada
@pytest.mark.django_db
def test_genera_docx_con_insumo_y_firmas_al_pie_con_hash_de_verificacion(client, aprobado_hardware):
    e = aprobado_hardware
    r = _generar(client, e.pk)
    assert r.status_code == 200, r.content
    assert r["Content-Type"].startswith("application/vnd.openxmlformats") and "attachment" in r["Content-Disposition"]
    assert r["X-Plantilla-Origen"] == "predeterminada"
    texto = _texto_docx(r.content)
    assert "ESPECIFICACIÓN TÉCNICA" in texto and "Bien de prueba" in texto and "EXP-C-HW" in texto
    assert "Memoria RAM" in texto and "Mínimo 16 GB" in texto
    assert "70002" in texto and "Código obligatorio" in texto
    assert "{{" not in texto

    # Bloque de firmas: la última tabla del documento, con nombre, rol y fecha de cada firma.
    doc = Document(io.BytesIO(r.content))
    firmas = [[c.text for c in fila.cells] for fila in doc.tables[-1].rows]
    assert firmas[0][0] == "Etapa"
    assert firmas[1][:3] == ["Firma Técnica", "Analista de TI de Pruebas", "Analista de TI (analista_ti)"]
    assert firmas[2][:3] == ["Visto Bueno", "Director(a) de TI de Pruebas", "Director(a) de TI (directordti)"]
    assert all(len(f[3]) == 16 for f in firmas[1:])  # dd/mm/aaaa hh:mm
    vobo = BitacoraGobernanza.objects.get(expediente=e, fase="visto_bueno")
    assert r["X-Hash-Verificacion"] == vobo.hash_actual == firmas[2][4]
    assert f"Hash de verificación (BitacoraGobernanza): {vobo.hash_actual}" in doc.paragraphs[-2].text

    # La generación queda registrada en la bitácora con el SHA-256 del archivo.
    registro = BitacoraGobernanza.objects.filter(expediente=e).order_by("-paso_numero").first()
    assert (registro.fase, registro.accion, registro.rol_usuario) == ("generacion_documento", "generar_documento", "analista_ti")
    assert registro.salida_estructurada["hash_documento"] == hashlib.sha256(r.content).hexdigest() == r["X-Hash-Documento"]
    assert registro.hash_actual == r["X-Hash-Bitacora"]
    assert BitacoraGobernanza.verificar_integridad_expediente(e.pk)


@pytest.mark.django_db
def test_codigo_de_insumo_opcional_aparece_como_no_aplica_y_genera_pdf(client, aprobado_software):
    r = _generar(client, aprobado_software.pk, formato="pdf")
    assert r.status_code == 200, r.content
    assert r["Content-Type"] == "application/pdf" and r.content[:5] == b"%PDF-"
    texto = " ".join(_texto_pdf(r.content).split())  # el PDF parte las celdas en varias líneas
    assert "No aplica" in texto and "opcional" in texto
    for esperado in ("EXP-C-SW", "Firma Técnica", "Visto Bueno", "Analista de TI de Pruebas",
                     "Director(a) de TI de Pruebas", f"Hash de verificación (BitacoraGobernanza): {r['X-Hash-Verificacion']}"):
        assert esperado in texto, (esperado, texto[texto.find("Hash de"):][:200])


# =========================================================================== plantillas cargadas
@pytest.mark.django_db
def test_usa_la_plantilla_docx_institucional_activa_cargada_en_rag(client, aprobado_hardware):
    # Una plantilla Markdown más reciente pero NO marcada institucional no gana a la DOCX marcada.
    plantilla_id = _subir_plantilla(client, "formato_dti.docx", _plantilla_docx(), "Formato institucional DTI 2026")
    borrador_id = _subir_plantilla(client, "borrador.md", PLANTILLA_MD.encode(), "Borrador de formato (no oficial)",
                                   institucional=False)

    r = _generar(client, aprobado_hardware.pk)
    assert r.status_code == 200, r.content
    assert (r["X-Plantilla-Origen"], r["X-Plantilla-Id"]) == ("docx", str(plantilla_id))
    texto = _texto_docx(r.content)
    assert "MINISTERIO DE PRUEBAS — DIRECCIÓN DE TI" in texto
    assert "Especificación: Bien de prueba · Unidad: Unidad de Prueba" in texto
    assert "Expediente EXP-C-HW — uso oficial" in texto  # encabezado de página llenado
    assert "{{" not in texto and "Mínimo 16 GB" in texto
    assert "70002" in texto  # el bloque de insumo que la plantilla no ubicaba se agregó
    parrafos = [p.text for p in Document(io.BytesIO(r.content)).paragraphs]
    assert parrafos.index("Texto institucional final de la plantilla.") < parrafos.index("Firmas")  # firmas al pie

    # Dar de baja la plantilla ⇒ ya no se usa: queda la otra con marcadores; sin ninguna, la integrada.
    assert client.delete(f"/api/rag/documentos/{plantilla_id}", **auth_de("admin")).status_code == 200
    assert _generar(client, aprobado_hardware.pk)["X-Plantilla-Origen"] == "markdown"
    assert client.delete(f"/api/rag/documentos/{borrador_id}", **auth_de("admin")).status_code == 200
    assert _generar(client, aprobado_hardware.pk)["X-Plantilla-Origen"] == "predeterminada"


@pytest.mark.django_db
def test_plantilla_markdown_y_marcador_desconocido_sin_inventar(client, aprobado_hardware):
    plantilla_id = _subir_plantilla(client, "formato.md", PLANTILLA_MD.encode(), "Formato Markdown DTI")
    r = _generar(client, aprobado_hardware.pk)
    assert r.status_code == 200 and r["X-Plantilla-Origen"] == "markdown" and r["X-Plantilla-Id"] == str(plantilla_id)
    texto = _texto_docx(r.content)
    assert "FORMATO INSTITUCIONAL DE ESPECIFICACIÓN (Markdown)" in texto and "Código de insumo (Obligatorio)" in texto
    assert "Campo sin dato:" in texto and "{{" not in texto
    registro = BitacoraGobernanza.objects.filter(expediente=aprobado_hardware, fase="generacion_documento").last()
    assert registro.salida_estructurada["advertencias"] == ["Marcador sin dato: {{campo_inexistente}}"]
    assert registro.salida_estructurada["plantilla"]["id"] == plantilla_id


@pytest.mark.django_db
def test_plantilla_con_marca_no_emite_documento(client, aprobado_hardware):
    md = PLANTILLA_MD.replace("## Requisitos", "## Requisitos (compatibles con switches Cisco Catalyst)")
    _subir_plantilla(client, "formato_marca.md", md.encode(), "Formato con marca")
    r = _generar(client, aprobado_hardware.pk)
    assert r.status_code == 409 and "Cisco" in r.json()["detail"]
    assert not BitacoraGobernanza.objects.filter(expediente=aprobado_hardware, fase="generacion_documento").exists()


# =========================================================================== justificación técnica
@pytest.mark.django_db
def test_e5_documento_final_sin_marca_en_el_cuerpo_y_anexo_de_justificacion(client, expediente_e5):
    expediente, _ = expediente_e5
    _aprobar_especificacion_e5(client, expediente)
    r = _generar(client, expediente.pk)
    assert r.status_code == 200, r.content
    doc = Document(io.BytesIO(r.content))
    parrafos = [p.text for p in doc.paragraphs]
    inicio_anexo = parrafos.index("Anexo — Justificación Técnica de compatibilidad")
    assert inicio_anexo < parrafos.index("Firmas")
    cuerpo = "\n".join(parrafos[:inicio_anexo] + [c.text for t in doc.tables[:-2] for f in t.rows for c in f.cells])
    assert _sin_marcas(cuerpo) and REQUISITO_TENANT in cuerpo
    anexo = "\n".join(parrafos[inicio_anexo:] + [c.text for f in doc.tables[-2].rows for c in f.cells])
    assert "Microsoft 365 E5" in anexo and MOTIVO_TENANT in anexo and "NO forma parte de los requisitos" in anexo
    assert "Director(a) de TI de Pruebas (directordti)" in anexo  # aprobación del anexo

    pdf = _generar(client, expediente.pk, formato="pdf")
    assert pdf.status_code == 200 and "Anexo" in _texto_pdf(pdf.content)


@pytest.mark.django_db
def test_genera_dictamen_desde_plantilla_sin_marcas(client, expediente_e5):
    expediente, _ = expediente_e5
    _aprobar_especificacion_e5(client, expediente)
    oferta = _oferta_e5(expediente)
    ejecutar_grafo_dictamen(oferta, _deps_e5())
    assert _generar(client, expediente.pk, tipo="dictamen", oferta_id=oferta.pk).status_code == 409  # sin aprobar
    r = client.post(f"/api/expedientes/{expediente.pk}/revision-director",
                    data=json.dumps({"accion": "aprobar_y_firmar", "nombre_director": "Ing. Directora de TI",
                                     "oferta_id": oferta.pk}),
                    content_type=JSON, HTTP_X_DIRECTOR_TOKEN=TOKEN, **auth_de("directordti"))
    assert r.status_code == 200
    oferta.refresh_from_db()
    r = _generar(client, expediente.pk, tipo="dictamen", oferta_id=oferta.pk)
    assert r.status_code == 200, r.content
    texto = _texto_docx(r.content)
    assert "DICTAMEN TÉCNICO" in texto and "DICTAMEN: SÍ CUMPLE" in texto and "Soluciones en la Nube, S.A." in texto
    assert "Aprobación del dictamen" in texto and r["X-Hash-Verificacion"] == oferta.hash_dictamen_final
    assert _sin_marcas(texto) and "microsoft" not in texto.lower()


# =========================================================================== gobernanza
@pytest.mark.django_db
@pytest.mark.parametrize("rol, esperado", [
    ("analista_ti", 200), ("directordti", 403), ("auditor", 403), ("admin", 403), ("solicitante", 403)])
def test_generar_documento_exige_permiso_plantillas_generar(client, aprobado_hardware, rol, esperado):
    assert _generar(client, aprobado_hardware.pk, rol=rol).status_code == esperado


@pytest.mark.django_db
def test_no_se_genera_sin_firma_y_vobo_ni_con_bitacora_alterada(client, semilla):
    pendiente = _expediente_listo("EXP-C-PEND", "equipo_computo", CatalogoInsumo.objects.get(codigo_insumo="70002"))
    r = _generar(client, pendiente.pk)
    assert r.status_code == 409 and "Visto Bueno" in r.json()["detail"]
    assert client.post(f"/api/expedientes/{pendiente.pk}/firmar").status_code == 200
    assert _generar(client, pendiente.pk).status_code == 409  # firmado, sin Vo.Bo.

    # Aprobado por la vía heredada sin firma técnica registrada: tampoco.
    heredado = _expediente_listo("EXP-C-LEG", "equipo_computo", CatalogoInsumo.objects.get(codigo_insumo="70002"),
                                 aprobado_por_director=True)
    ExpedienteCompra.objects.filter(pk=heredado.pk).update(estado=ExpedienteCompra.Estado.APROBADO_Y_FIRMADO)
    r = _generar(client, heredado.pk)
    assert r.status_code == 409 and "Firma Técnica" in r.json()["detail"]

    # Bitácora alterada ⇒ no se emite.
    aprobado = _expediente_listo("EXP-C-TAMP", "equipo_computo", CatalogoInsumo.objects.get(codigo_insumo="70002"))
    _aprobar(client, aprobado)
    BitacoraGobernanza.objects.filter(expediente=aprobado, fase="firma_tecnica").update(salida_estructurada={"x": 1})
    r = _generar(client, aprobado.pk)
    assert r.status_code == 409 and "íntegra" in r.json()["detail"]
    assert _generar(client, aprobado.pk, formato="odt").status_code == 422


def test_neutralidad_de_las_plantillas_integradas():
    from servicios.generador_plantilla import PLANTILLA_DICTAMEN, PLANTILLA_ESPECIFICACION

    for plantilla in (PLANTILLA_ESPECIFICACION, PLANTILLA_DICTAMEN):
        assert not herramientas.detectar_marcas(plantilla)
        assert "{{BLOQUE_FIRMAS}}" in plantilla
