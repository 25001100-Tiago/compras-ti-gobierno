"""Generación de documentos oficiales en Word (.docx) listos para firma del Director de TI.

a) Especificación Técnica (sin marcas): código de insumo, características mínimas, garantías y SLAs.
b) Dictamen Técnico de Evaluación de Oferta: tabla requisito por requisito, dictamen binario
   "SÍ CUMPLE" / "NO CUMPLE" y bloque de firma con el hash de la bitácora.

Mientras el Director no apruebe, el documento lleva la leyenda de BORRADOR.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from pydantic import BaseModel, Field, field_validator

ETIQUETA_DICTAMEN = {"SI_CUMPLE": "SÍ CUMPLE", "NO_CUMPLE": "NO CUMPLE", "PENDIENTE": "PENDIENTE"}
ETIQUETA_CALIFICACION = {"CUMPLE": "CUMPLE", "SUPERA_VALIDO": "SUPERA (VÁLIDO)", "NO_CUMPLE": "NO CUMPLE"}


class DocumentoConMarcasError(ValueError):
    """La especificación contiene marcas/sesgos y no puede exportarse como oficial."""

    def __init__(self, hallazgos: list[dict]):
        self.hallazgos = hallazgos
        detalle = "; ".join(f"{h['tipo']}: {h['fragmento']}" for h in hallazgos[:5])
        super().__init__(f"La especificación no supera la auditoría anti-sesgo: {detalle}")


# --------------------------------------------------------------------------- contratos
class Caracteristica(BaseModel):
    caracteristica: str
    especificacion_minima: str


class EspecificacionTecnica(BaseModel):
    codigo_expediente: str
    titulo: str
    unidad_requirente: str
    codigo_insumo: str
    nombre_insumo: str
    renglon_presupuestario: str
    cantidad: int = Field(gt=0)
    unidad_medida: str = "unidad"
    justificacion: str = ""
    caracteristicas: list[Caracteristica] = Field(min_length=1)
    garantia: str
    slas: list[str] = Field(default_factory=list)
    condiciones_entrega: str = ""
    excepciones_compatibilidad: list[dict] = Field(default_factory=list)
    hash_bitacora: str = ""
    aprobado_por_director: bool = False
    nombre_director: str = "Director(a) de Tecnologías de la Información"
    fecha: datetime = Field(default_factory=datetime.now)


class ItemMatriz(BaseModel):
    requisito: str
    especificacion_minima: str
    ofertado_por_proveedor: str
    pagina_evidencia: int | str
    calificacion_item: Literal["CUMPLE", "SUPERA_VALIDO", "NO_CUMPLE"]
    justificacion: str = ""


class DictamenTecnico(BaseModel):
    codigo_expediente: str
    titulo_especificacion: str = ""
    nombre_proveedor: str
    nit_proveedor: str
    monto_ofertado_gtq: Decimal
    matriz: list[ItemMatriz] = Field(min_length=1)
    dictamen_binario: Literal["SI_CUMPLE", "NO_CUMPLE"]
    observaciones: str = ""
    hash_bitacora: str = Field(min_length=64, max_length=64)
    integridad_verificada: bool = False
    aprobado_por_director: bool = False
    nombre_director: str = "Director(a) de Tecnologías de la Información"
    fecha: datetime = Field(default_factory=datetime.now)

    @field_validator("dictamen_binario")
    @classmethod
    def _coherente(cls, valor, info):
        matriz = info.data.get("matriz") or []
        esperado = "NO_CUMPLE" if any(i.calificacion_item == "NO_CUMPLE" for i in matriz) else "SI_CUMPLE"
        if matriz and valor != esperado:
            raise ValueError(f"Dictamen {valor} incoherente con la matriz (se esperaba {esperado}).")
        return valor


# --------------------------------------------------------------------------- utilidades de formato
def _documento_base(titulo: str, subtitulo: str, borrador: bool) -> Document:
    doc = Document()
    estilo = doc.styles["Normal"]
    estilo.font.name = "Arial"
    estilo.font.size = Pt(10.5)
    for seccion in doc.sections:
        encabezado = seccion.header.paragraphs[0]
        encabezado.text = "GOBIERNO DE GUATEMALA — Departamento de Tecnologías de la Información"
        encabezado.alignment = WD_ALIGN_PARAGRAPH.CENTER
        pie = seccion.footer.paragraphs[0]
        pie.text = "Documento generado con asistencia de IA y sujeto a revisión técnica humana obligatoria."
        pie.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if borrador:
        aviso = doc.add_paragraph()
        aviso.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = aviso.add_run("BORRADOR — PENDIENTE DE REVISIÓN Y FIRMA DEL DIRECTOR DE TI")
        run.bold = True
        run.font.color.rgb = RGBColor(0xC0, 0x00, 0x00)
    doc.add_heading(titulo, level=0)
    p = doc.add_paragraph(subtitulo)
    p.runs[0].italic = True
    return doc


def _sombrear(celda, color_hex: str) -> None:
    tc_pr = celda._tc.get_or_add_tcPr()
    sombra = OxmlElement("w:shd")
    sombra.set(qn("w:val"), "clear")
    sombra.set(qn("w:color"), "auto")
    sombra.set(qn("w:fill"), color_hex)
    tc_pr.append(sombra)


def _tabla(doc: Document, encabezados: list[str], filas: list[list[str]]):
    tabla = doc.add_table(rows=1, cols=len(encabezados))
    tabla.style = "Table Grid"
    tabla.alignment = WD_TABLE_ALIGNMENT.CENTER
    for celda, texto in zip(tabla.rows[0].cells, encabezados):
        celda.text = texto
        celda.paragraphs[0].runs[0].bold = True
        _sombrear(celda, "D9E2F3")
    for fila in filas:
        celdas = tabla.add_row().cells
        for celda, texto in zip(celdas, fila):
            celda.text = str(texto)
    return tabla


def _campos(doc: Document, pares: list[tuple[str, str]]) -> None:
    for etiqueta, valor in pares:
        p = doc.add_paragraph()
        p.add_run(f"{etiqueta}: ").bold = True
        p.add_run(str(valor))


def _bloque_firma(doc: Document, *, hash_bitacora: str, aprobado: bool, nombre_director: str,
                  fecha: datetime, integridad: bool | None = None) -> None:
    doc.add_heading("Revisión técnica y firma", level=1)
    _campos(doc, [
        ("Hash de bitácora (SHA-256)", hash_bitacora or "— no registrado —"),
        ("Fecha de generación", fecha.strftime("%d/%m/%Y %H:%M")),
    ])
    if integridad is not None:
        _campos(doc, [("Integridad de la bitácora verificada", "SÍ" if integridad else "NO — NO FIRMAR")])
    _campos(doc, [("Estado", "APROBADO POR EL DIRECTOR" if aprobado else "PENDIENTE DE REVISIÓN HUMANA")])
    doc.add_paragraph()
    doc.add_paragraph("_" * 45).alignment = WD_ALIGN_PARAGRAPH.CENTER
    firma = doc.add_paragraph(nombre_director)
    firma.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph("Firma y sello").alignment = WD_ALIGN_PARAGRAPH.CENTER


# --------------------------------------------------------------------------- a) Especificación
def generar_especificacion_docx(
    datos: EspecificacionTecnica | dict, ruta_salida: str | Path, *, validar_marcas: bool = True
) -> Path:
    espec = datos if isinstance(datos, EspecificacionTecnica) else EspecificacionTecnica.model_validate(datos)

    if validar_marcas:
        from mcp_server.herramientas import auditar_sesgo_y_marcas

        auditoria = auditar_sesgo_y_marcas(espec.model_dump_json())
        bloqueantes = [h for h in auditoria["hallazgos"] if h["severidad"] == "alta"]
        if bloqueantes:
            raise DocumentoConMarcasError(bloqueantes)

    doc = _documento_base(
        "ESPECIFICACIÓN TÉCNICA",
        f"{espec.titulo} — Expediente {espec.codigo_expediente}",
        borrador=not espec.aprobado_por_director,
    )
    doc.add_heading("1. Datos generales", level=1)
    _campos(doc, [
        ("Unidad requirente", espec.unidad_requirente),
        ("Código de insumo (Catálogo de Insumos)", espec.codigo_insumo),
        ("Nombre del insumo", espec.nombre_insumo),
        ("Renglón presupuestario", espec.renglon_presupuestario),
        ("Cantidad", f"{espec.cantidad} {espec.unidad_medida}"),
    ])
    if espec.justificacion:
        doc.add_heading("2. Justificación técnica", level=1)
        doc.add_paragraph(espec.justificacion)

    doc.add_heading("3. Características técnicas mínimas", level=1)
    doc.add_paragraph(
        "Las características son mínimas: se aceptan ofertas con prestaciones iguales o superiores. "
        "No se exige marca ni modelo específico."
    )
    _tabla(doc, ["No.", "Característica", "Especificación mínima"],
           [[str(i), c.caracteristica, c.especificacion_minima] for i, c in enumerate(espec.caracteristicas, 1)])

    doc.add_heading("4. Garantía", level=1)
    doc.add_paragraph(espec.garantia)

    doc.add_heading("5. Niveles de servicio (SLA)", level=1)
    for sla in espec.slas or ["Sin SLA adicional especificado."]:
        doc.add_paragraph(sla, style="List Bullet")

    if espec.condiciones_entrega:
        doc.add_heading("6. Condiciones de entrega", level=1)
        doc.add_paragraph(espec.condiciones_entrega)

    if espec.excepciones_compatibilidad:
        doc.add_heading("7. Excepciones de compatibilidad justificadas", level=1)
        for exc in espec.excepciones_compatibilidad:
            doc.add_paragraph(f"{exc.get('marca', '')}: {exc.get('justificacion', '')}", style="List Bullet")

    _bloque_firma(doc, hash_bitacora=espec.hash_bitacora, aprobado=espec.aprobado_por_director,
                  nombre_director=espec.nombre_director, fecha=espec.fecha)

    ruta = Path(ruta_salida)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    doc.save(ruta)
    return ruta


# --------------------------------------------------------------------------- b) Dictamen
def generar_dictamen_docx(datos: DictamenTecnico | dict, ruta_salida: str | Path) -> Path:
    dictamen = datos if isinstance(datos, DictamenTecnico) else DictamenTecnico.model_validate(datos)
    doc = _documento_base(
        "DICTAMEN TÉCNICO DE EVALUACIÓN DE OFERTA",
        f"Expediente {dictamen.codigo_expediente}"
        + (f" — {dictamen.titulo_especificacion}" if dictamen.titulo_especificacion else ""),
        borrador=not dictamen.aprobado_por_director,
    )
    doc.add_heading("1. Datos del oferente", level=1)
    _campos(doc, [
        ("Proveedor", dictamen.nombre_proveedor),
        ("NIT", dictamen.nit_proveedor),
        ("Monto ofertado", f"Q {dictamen.monto_ofertado_gtq:,.2f}"),
    ])

    doc.add_heading("2. Verificación requisito por requisito", level=1)
    doc.add_paragraph(
        "Regla de producto superior: una característica que supera el mínimo requerido se califica "
        "como SUPERA (VÁLIDO) y se considera cumplimiento."
    )
    tabla = _tabla(
        doc,
        ["No.", "Requisito", "Especificación mínima", "Ofertado", "Pág.", "Calificación", "Justificación"],
        [
            [str(i), it.requisito, it.especificacion_minima, it.ofertado_por_proveedor,
             str(it.pagina_evidencia), ETIQUETA_CALIFICACION[it.calificacion_item], it.justificacion]
            for i, it in enumerate(dictamen.matriz, 1)
        ],
    )
    for fila, item in zip(tabla.rows[1:], dictamen.matriz):
        _sombrear(fila.cells[5], "F4CCCC" if item.calificacion_item == "NO_CUMPLE" else "D9EAD3")

    doc.add_heading("3. Dictamen", level=1)
    resultado = doc.add_paragraph()
    resultado.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = resultado.add_run(f"DICTAMEN: {ETIQUETA_DICTAMEN[dictamen.dictamen_binario]}")
    run.bold = True
    run.font.size = Pt(16)
    run.font.color.rgb = RGBColor(0x00, 0x70, 0x30) if dictamen.dictamen_binario == "SI_CUMPLE" else RGBColor(0xC0, 0x00, 0x00)
    if dictamen.observaciones:
        doc.add_paragraph(dictamen.observaciones)

    _bloque_firma(doc, hash_bitacora=dictamen.hash_bitacora, aprobado=dictamen.aprobado_por_director,
                  nombre_director=dictamen.nombre_director, fecha=dictamen.fecha,
                  integridad=dictamen.integridad_verificada)

    ruta = Path(ruta_salida)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    doc.save(ruta)
    return ruta


def dictamen_desde_oferta(oferta, ruta_salida: str | Path) -> Path:
    """Exporta el dictamen de una ``EvaluacionOferta`` ya sellada en la bitácora."""
    from core.models import BitacoraGobernanza

    if oferta.salida_de_escape_activa or oferta.dictamen_binario == "PENDIENTE":
        raise ValueError("La oferta está en salida de escape o pendiente: requiere decisión humana.")
    if not oferta.hash_dictamen_final:
        raise ValueError("El dictamen no está sellado en la bitácora (use core.models.sellar_dictamen).")
    datos = DictamenTecnico(
        codigo_expediente=oferta.expediente.codigo_expediente,
        nombre_proveedor=oferta.nombre_proveedor,
        nit_proveedor=oferta.nit_proveedor,
        monto_ofertado_gtq=oferta.monto_ofertado_gtq,
        matriz=oferta.matriz_evaluacion_json,
        dictamen_binario=oferta.dictamen_binario,
        hash_bitacora=oferta.hash_dictamen_final,
        integridad_verificada=BitacoraGobernanza.verificar_integridad_expediente(oferta.expediente_id),
        aprobado_por_director=oferta.aprobado_por_director,
    )
    return generar_dictamen_docx(datos, ruta_salida)
