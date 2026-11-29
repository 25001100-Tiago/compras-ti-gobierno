"""Generación del documento final a partir de la plantilla institucional cargada en la base RAG (v2 · Bloque C).

Toma la plantilla institucional ACTIVA de ``/api/rag/documentos`` (``plantilla_especificacion`` o
``plantilla_dictamen``, en DOCX o Markdown) y la llena con los datos APROBADOS del expediente:

- especificaciones técnicas neutrales (control anti-sesgo estricto: el cuerpo no puede nombrar marcas);
- código de insumo, solo si aplica según la categoría de compra;
- anexo de Justificación Técnica, si el oficio inicial nombró marcas (único lugar donde aparece la marca);
- bloque de firmas AL PIE con nombre, rol y fecha de la Firma Técnica (``analista_ti``) y del Visto Bueno
  (``directordti``), más el hash de verificación de ``BitacoraGobernanza``.

Marcadores de la plantilla
--------------------------
Campos en línea ``{{campo}}`` (``CAMPOS_ESPECIFICACION`` / ``CAMPOS_DICTAMEN``) y bloques en un párrafo propio
(``{{TABLA_CARACTERISTICAS}}``, ``{{BLOQUE_INSUMO}}``, ``{{SLAS}}``, ``{{ANEXO_JUSTIFICACION}}``,
``{{TABLA_EVALUACION}}``, ``{{RESULTADO_DICTAMEN}}``, ``{{BLOQUE_FIRMAS}}``). Un bloque obligatorio que la plantilla
no ubica se agrega al final; el bloque de firmas va SIEMPRE al pie. Un campo desconocido se deja vacío y se
informa en ``advertencias`` (nunca se inventa un valor).

Selección de plantilla: documentos activos e indexados del tipo, en DOCX o Markdown, con
``metadatos.plantilla_institucional = true`` o con marcadores ``{{…}}``; gana la marcada como institucional y,
entre iguales, la más reciente. Sin plantilla cargada se usa la plantilla integrada (``origen = predeterminada``).

Cada generación se registra en la bitácora (fase ``generacion_documento``) con el SHA-256 del archivo.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional

from django.utils import timezone

from core.models import (
    BitacoraGobernanza, DocumentoPrecedenteRAG, EvaluacionOferta, ExpedienteCompra, JustificacionTecnica, Rol,
    Usuario, motivo_justificacion_no_aprobada, registrar_paso_bitacora, registro_sello_justificacion,
)

TipoDocumento = Literal["especificacion", "dictamen"]
Formato = Literal["docx", "pdf"]
TIPO_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
EXTENSIONES_PLANTILLA = {".docx", ".md", ".markdown"}
FASE_GENERACION = "generacion_documento"

_MARCADOR = re.compile(r"\{\{\s*([A-Za-z_]\w*)\s*\}\}")
_MARCADOR_PAGINA = re.compile(r"<!--\s*pagina\s+\d+\s*-->", re.IGNORECASE)

BLOQUES_ESPECIFICACION = ("BLOQUE_INSUMO", "TABLA_CARACTERISTICAS", "SLAS", "ANEXO_JUSTIFICACION", "BLOQUE_FIRMAS")
BLOQUES_DICTAMEN = ("TABLA_EVALUACION", "RESULTADO_DICTAMEN", "ANEXO_JUSTIFICACION", "BLOQUE_FIRMAS")
# Si la plantilla no los ubica, se agregan al final (antes de las firmas).
_OBLIGATORIOS = {"especificacion": ("BLOQUE_INSUMO", "TABLA_CARACTERISTICAS", "ANEXO_JUSTIFICACION"),
                 "dictamen": ("TABLA_EVALUACION", "RESULTADO_DICTAMEN")}

ETIQUETA_DICTAMEN = {"SI_CUMPLE": "SÍ CUMPLE", "NO_CUMPLE": "NO CUMPLE", "PENDIENTE": "PENDIENTE"}
ETIQUETA_CALIFICACION = {"CUMPLE": "CUMPLE", "SUPERA_VALIDO": "SUPERA (VÁLIDO)", "NO_CUMPLE": "NO CUMPLE"}

PLANTILLA_ESPECIFICACION = """# ESPECIFICACIÓN TÉCNICA
## {{titulo}}

**Expediente:** {{codigo_expediente}} · **Unidad requirente:** {{unidad_requirente}} · **Fecha de emisión:** {{fecha_emision}}

**Área técnica:** {{area_tecnica}} · **Categoría de compra:** {{categoria_compra}}

## 1. Objeto y cantidad
{{descripcion_bien}} — Cantidad: {{cantidad}} {{unidad_medida}}.

{{justificacion}}

## 2. Código de insumo
{{BLOQUE_INSUMO}}

## 3. Características técnicas mínimas
Se aceptan bienes y servicios con características iguales o superiores a las mínimas descritas.

{{TABLA_CARACTERISTICAS}}

## 4. Garantía, niveles de servicio y entrega
**Garantía:** {{garantia}}

{{SLAS}}

**Condiciones de entrega:** {{condiciones_entrega}}

{{ANEXO_JUSTIFICACION}}

{{BLOQUE_FIRMAS}}
"""

PLANTILLA_DICTAMEN = """# DICTAMEN TÉCNICO
## {{titulo}}

**Expediente:** {{codigo_expediente}} · **Fecha de emisión:** {{fecha_emision}}

**Proveedor:** {{nombre_proveedor}} (NIT {{nit_proveedor}}) · **Monto ofertado:** Q {{monto_ofertado_gtq}}

## 1. Verificación requisito por requisito
Regla de producto superior: una característica que supera el mínimo exigido se califica SUPERA (VÁLIDO) y cuenta como cumplimiento.

{{TABLA_EVALUACION}}

## 2. Dictamen
{{RESULTADO_DICTAMEN}}

{{BLOQUE_FIRMAS}}
"""


class ErrorGeneracion(Exception):
    """El documento no puede emitirse; ``estado`` es el código HTTP sugerido (404, 409…)."""

    def __init__(self, estado: int, mensaje: str) -> None:
        super().__init__(mensaje)
        self.estado = estado


@dataclass
class Bloque:
    tipo: Literal["titulo", "parrafo", "lista", "tabla"]
    texto: str = ""
    nivel: int = 1
    items: list[str] = field(default_factory=list)
    encabezados: list[str] = field(default_factory=list)
    filas: list[list[str]] = field(default_factory=list)
    anexo: bool = False  # parte del anexo de Justificación Técnica (puede nombrar la marca)

    def textos(self) -> list[str]:
        return [self.texto, *self.items, *self.encabezados, *[c for f in self.filas for c in f]]


@dataclass
class Firma:
    etapa: str
    nombre: str
    rol: str
    fecha: str
    hash: str


@dataclass
class DocumentoGenerado:
    contenido: bytes
    nombre_archivo: str
    content_type: str
    formato: str
    plantilla: dict[str, Any]
    hash_documento: str
    hash_verificacion: str
    hash_bitacora: str
    advertencias: list[str] = field(default_factory=list)


# =========================================================================== datos aprobados
def _fecha(valor: Any) -> str:
    if not valor:
        return "—"
    if isinstance(valor, str):
        from django.utils.dateparse import parse_datetime

        valor = parse_datetime(valor) or valor
        if isinstance(valor, str):
            return valor
    return timezone.localtime(valor).strftime("%d/%m/%Y %H:%M")


def _nombre_rol(codigo: str) -> str:
    rol = Rol.objects.filter(codigo=codigo).first()
    return f"{rol.nombre} ({codigo})" if rol else codigo


def _firma_desde_registro(registro: BitacoraGobernanza, etapa: str, rol_por_defecto: str) -> Firma:
    salida = registro.salida_estructurada or {}
    actor = salida.get("actor_humano") or {}
    nombre = actor.get("nombre_completo") or salida.get("nombre_director") or "—"
    return Firma(etapa=etapa, nombre=nombre, rol=_nombre_rol(actor.get("rol") or rol_por_defecto),
                 fecha=_fecha(salida.get("fecha") or registro.creado_en), hash=registro.hash_actual)


def _firmas_especificacion(e: ExpedienteCompra) -> list[Firma]:
    """Firma Técnica (analista_ti) y Visto Bueno (directordti) que constan en la bitácora."""
    firma = (BitacoraGobernanza.objects.filter(expediente=e, fase="firma_tecnica", rol_usuario="analista_ti")
             .order_by("-paso_numero").first())
    if firma is None or firma.salida_estructurada.get("hash_firma") != e.hash_firma or not e.hash_firma:
        raise ErrorGeneracion(409, "No consta la Firma Técnica del analista de TI en la bitácora.")
    vobo = (BitacoraGobernanza.objects.filter(expediente=e, agente_rol="director_ti", evaluacion_oferta__isnull=True,
                                              paso_numero__gt=firma.paso_numero).order_by("-paso_numero").first())
    if vobo is None or not (vobo.salida_estructurada or {}).get("aprobado", True):
        raise ErrorGeneracion(409, "No consta el Visto Bueno del Director de TI posterior a la firma técnica.")
    return [_firma_desde_registro(firma, "Firma Técnica", "analista_ti"),
            _firma_desde_registro(vobo, "Visto Bueno", "directordti")]


def _validar_expediente(e: ExpedienteCompra) -> None:
    if not e.aprobado_por_director or e.estado not in {ExpedienteCompra.Estado.APROBADO,
                                                       ExpedienteCompra.Estado.APROBADO_Y_FIRMADO}:
        raise ErrorGeneracion(409, "El expediente no está aprobado: el documento final requiere la Firma Técnica y "
                                   "el Visto Bueno del Director de TI.")
    if not BitacoraGobernanza.verificar_integridad_expediente(e.pk):
        raise ErrorGeneracion(409, "La cadena de hashes de la bitácora no es íntegra: no se emite el documento.")
    if e.codigo_insumo_obligatorio and not e.insumo_asignado_id:
        raise ErrorGeneracion(409, f"La categoría '{e.categoria_compra or 'sin clasificar'}' exige código de insumo.")
    motivo = motivo_justificacion_no_aprobada(e)
    if motivo:
        raise ErrorGeneracion(409, motivo)


def _campos_comunes(e: ExpedienteCompra) -> dict[str, str]:
    b = e.borrador_especificacion_json or {}
    insumo = e.insumo_asignado
    return {
        "codigo_expediente": e.codigo_expediente, "unidad_requirente": e.unidad_requirente,
        "titulo": b.get("titulo") or "Especificación técnica", "fecha_emision": _fecha(timezone.now()),
        "area_tecnica": e.get_area_tecnica_display() or "—", "categoria_compra": e.get_categoria_compra_display() or "—",
        "descripcion_bien": b.get("descripcion_bien") or b.get("titulo") or "—",
        "cantidad": str(b.get("cantidad") or 1), "unidad_medida": b.get("unidad_medida") or "unidad",
        "justificacion": b.get("justificacion") or "", "garantia": b.get("garantia") or "Según condiciones generales.",
        "condiciones_entrega": b.get("condiciones_entrega") or "—",
        "codigo_insumo": insumo.codigo_insumo if insumo else "No aplica",
        "nombre_insumo": insumo.nombre if insumo else "", "renglon_presupuestario": insumo.renglon_presupuestario if insumo else "—",
        "codigo_insumo_obligatorio": "Obligatorio" if e.codigo_insumo_obligatorio else "Opcional",
    }


# =========================================================================== bloques
def _bloque_insumo(e: ExpedienteCompra) -> list[Bloque]:
    categoria = e.get_categoria_compra_display() or "sin clasificar"
    insumo = e.insumo_asignado
    if insumo is None:  # solo llega aquí si la categoría lo hace opcional
        return [Bloque("parrafo", f"No aplica: el código de insumo es opcional para la categoría «{categoria}» y no se "
                                  "asignó uno.")]
    regla = "obligatorio" if e.codigo_insumo_obligatorio else "opcional"
    return [Bloque("tabla", encabezados=["Código de insumo", "Nombre", "Renglón presupuestario"],
                   filas=[[insumo.codigo_insumo, insumo.nombre, insumo.renglon_presupuestario]]),
            Bloque("parrafo", f"Código {regla} para la categoría «{categoria}».")]


def _bloque_caracteristicas(e: ExpedienteCompra) -> list[Bloque]:
    filas = [[str(i), c.get("caracteristica", ""), c.get("especificacion_minima", "")]
             for i, c in enumerate((e.borrador_especificacion_json or {}).get("caracteristicas") or [], 1)]
    return [Bloque("tabla", encabezados=["No.", "Característica", "Especificación mínima"], filas=filas)]


def _bloque_slas(e: ExpedienteCompra) -> list[Bloque]:
    slas = (e.borrador_especificacion_json or {}).get("slas") or []
    return [Bloque("lista", items=[str(s) for s in slas])] if slas else []


def _bloque_anexo(e: ExpedienteCompra) -> list[Bloque]:
    j = JustificacionTecnica.objects.filter(expediente=e).select_related("aprobado_por").first()
    if j is None:
        return []
    sello = registro_sello_justificacion(j)
    aprobador = (f"{j.aprobado_por.nombre_completo} ({j.aprobado_por.rol.codigo})" if j.aprobado_por else "—")
    return [
        Bloque("titulo", "Anexo — Justificación Técnica de compatibilidad", nivel=2, anexo=True),
        Bloque("parrafo", "El oficio de solicitud mencionó marcas o modelos. Este anexo documenta el motivo técnico y su "
                          "traducción a requisitos funcionales neutrales; NO forma parte de los requisitos exigibles, que "
                          "son exclusivamente las características neutrales del cuerpo del documento.", anexo=True),
        Bloque("parrafo", f"Motivo ({j.get_categoria_motivo_display() or 'sin categoría'}): {j.motivo_tecnico}", anexo=True),
        Bloque("tabla", encabezados=["Mención del oficio", "Requisito funcional neutral"], anexo=True,
               filas=[[r.get("marca", ""), r.get("requisito_funcional", "")] for r in j.requisitos_neutrales or []]),
        Bloque("parrafo", f"Aprobada por {aprobador} el {_fecha(j.fecha_aprobacion)} · versión {j.version} · sello en "
                          f"bitácora {sello.hash_actual if sello else '—'}", anexo=True),
    ]


def _bloque_firmas(firmas: list[Firma], hash_verificacion: str, expediente_id: int) -> list[Bloque]:
    return [
        Bloque("titulo", "Firmas", nivel=2),
        Bloque("tabla", encabezados=["Etapa", "Nombre", "Rol", "Fecha", "Registro en bitácora (SHA-256)"],
               filas=[[f.etapa, f.nombre, f.rol, f.fecha, f.hash] for f in firmas]),
        Bloque("parrafo", f"Hash de verificación (BitacoraGobernanza): {hash_verificacion}"),
        Bloque("parrafo", f"Verificable en /api/expedientes/{expediente_id}/bitacora. Documento generado por el "
                          "sistema a partir de datos aprobados; cualquier alteración invalida el hash."),
    ]


def _bloques_dictamen(oferta: EvaluacionOferta) -> dict[str, list[Bloque]]:
    filas = [[str(i), it.get("requisito", ""), it.get("especificacion_minima", ""), str(it.get("ofertado_por_proveedor") or ""),
              str(it.get("pagina_evidencia") or ""), ETIQUETA_CALIFICACION.get(it.get("calificacion_item"), "—")]
             for i, it in enumerate(oferta.matriz_evaluacion_json or [], 1)]
    return {
        "TABLA_EVALUACION": [Bloque("tabla", encabezados=["No.", "Requisito", "Especificación mínima", "Ofertado",
                                                          "Pág.", "Calificación"], filas=filas)],
        "RESULTADO_DICTAMEN": [Bloque("parrafo", f"DICTAMEN: {ETIQUETA_DICTAMEN[oferta.dictamen_binario]}")],
    }


# =========================================================================== plantilla
def plantilla_activa(tipo: TipoDocumento) -> Optional[DocumentoPrecedenteRAG]:
    tipo_rag = "plantilla_especificacion" if tipo == "especificacion" else "plantilla_dictamen"
    candidatos = []
    for d in DocumentoPrecedenteRAG.objects.filter(tipo_documento=tipo_rag, activo=True,
                                                   estado_indexacion=DocumentoPrecedenteRAG.EstadoIndexacion.INDEXADO):
        institucional = bool((d.metadatos or {}).get("plantilla_institucional"))
        extension = Path(d.nombre_archivo or "").suffix.lower()
        if not (institucional or "{{" in d.contenido_markdown) or (d.nombre_archivo and extension not in EXTENSIONES_PLANTILLA):
            continue
        candidatos.append((institucional, d.fecha_actualizacion, d))
    return max(candidatos, key=lambda c: (c[0], c[1]))[2] if candidatos else None


def _sustituir(texto: str, campos: dict[str, str], advertencias: list[str]) -> str:
    def reemplazo(m: re.Match) -> str:
        if m.group(1) in campos:
            return campos[m.group(1)]
        advertencias.append(f"Marcador sin dato: {{{{{m.group(1)}}}}}")
        return ""

    return _MARCADOR.sub(reemplazo, texto)


def _marcador_bloque(texto: str, bloques: dict[str, list[Bloque]]) -> Optional[str]:
    m = _MARCADOR.fullmatch(texto.strip())
    return m.group(1) if m and m.group(1) in bloques else None


# ------------------------------------------------------------------ Markdown → bloques
def _parsear_markdown(lineas: list[str]) -> list[Bloque]:
    bloques: list[Bloque] = []
    parrafo: list[str] = []

    def cerrar():
        if parrafo and " ".join(parrafo).strip():
            bloques.append(Bloque("parrafo", " ".join(p.strip() for p in parrafo)))
        parrafo.clear()

    i = 0
    while i < len(lineas):
        linea = lineas[i].rstrip()
        if not linea.strip():
            cerrar()
        elif m := re.match(r"^(#{1,6})\s+(.*)$", linea):
            cerrar()
            bloques.append(Bloque("titulo", m.group(2).strip(), nivel=len(m.group(1))))
        elif re.match(r"^\s*[-*•]\s+", linea):
            cerrar()
            items = []
            while i < len(lineas) and re.match(r"^\s*[-*•]\s+", lineas[i]):
                items.append(re.sub(r"^\s*[-*•]\s+", "", lineas[i]).strip())
                i += 1
            bloques.append(Bloque("lista", items=items))
            continue
        elif linea.lstrip().startswith("|"):
            cerrar()
            filas = []
            while i < len(lineas) and lineas[i].lstrip().startswith("|"):
                celdas = [c.strip() for c in lineas[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in celdas if c):
                    filas.append(celdas)
                i += 1
            if filas:
                bloques.append(Bloque("tabla", encabezados=filas[0], filas=filas[1:]))
            continue
        else:
            parrafo.append(linea)
        i += 1
    cerrar()
    return bloques


def _llenar_markdown(md: str, campos: dict[str, str], bloques: dict[str, list[Bloque]], tipo: TipoDocumento,
                     advertencias: list[str]) -> list[Bloque]:
    salida: list[Bloque] = []
    pendientes: list[str] = []
    usados: set[str] = set()
    for linea in _MARCADOR_PAGINA.sub("", md).splitlines():
        nombre = _marcador_bloque(linea, bloques)
        if nombre:
            salida += _parsear_markdown(pendientes)
            pendientes = []
            usados.add(nombre)
            if nombre != "BLOQUE_FIRMAS":  # las firmas van siempre al pie
                salida += bloques[nombre]
        else:
            pendientes.append(_sustituir(linea, campos, advertencias))
    salida += _parsear_markdown(pendientes)
    for nombre in _OBLIGATORIOS[tipo]:
        if nombre not in usados:
            salida += bloques[nombre]
    return salida + bloques["BLOQUE_FIRMAS"]


# ------------------------------------------------------------------ DOCX
def _escribir_bloque(doc, bloque: Bloque) -> list:
    """Agrega el bloque al final del documento y devuelve los elementos XML creados."""
    elementos = []
    if bloque.tipo == "titulo":
        try:
            p = doc.add_heading(bloque.texto, level=min(max(bloque.nivel, 1), 4))
        except KeyError:  # plantilla sin estilos de título
            p = doc.add_paragraph()
            p.add_run(bloque.texto).bold = True
        elementos.append(p._p)
    elif bloque.tipo == "parrafo":
        p = doc.add_paragraph()
        for i, trozo in enumerate(bloque.texto.split("**")):
            if trozo:
                p.add_run(trozo).bold = i % 2 == 1
        elementos.append(p._p)
    elif bloque.tipo == "lista":
        for item in bloque.items:
            try:
                p = doc.add_paragraph(item, style="List Bullet")
            except KeyError:
                p = doc.add_paragraph(f"• {item}")
            elementos.append(p._p)
    elif bloque.tipo == "tabla":
        tabla = doc.add_table(rows=1, cols=max(len(bloque.encabezados), 1))
        try:
            tabla.style = "Table Grid"
        except (KeyError, ValueError):
            pass
        for celda, texto in zip(tabla.rows[0].cells, bloque.encabezados):
            celda.text = ""
            celda.paragraphs[0].add_run(texto).bold = True
        for fila in bloque.filas:
            for celda, texto in zip(tabla.add_row().cells, fila):
                celda.text = texto
        elementos.append(tabla._tbl)
    return elementos


def _reemplazar_en_parrafo(parrafo, campos: dict[str, str], advertencias: list[str]) -> None:
    if "{{" not in parrafo.text or not parrafo.runs:
        return
    nuevo = _sustituir(parrafo.text, campos, advertencias)
    parrafo.runs[0].text = nuevo
    for run in parrafo.runs[1:]:
        run.text = ""


def _llenar_docx(ruta: str, campos: dict[str, str], bloques: dict[str, list[Bloque]], tipo: TipoDocumento,
                 advertencias: list[str]):
    from docx import Document

    doc = Document(ruta)
    anexo_xml: set = set()
    usados: set[str] = set()

    def insertar(despues_de, lista: list[Bloque]):
        ancla = despues_de
        for bloque in lista:
            for elemento in _escribir_bloque(doc, bloque):
                ancla.addnext(elemento)
                ancla = elemento
                if bloque.anexo:
                    anexo_xml.add(elemento)

    for parrafo in list(doc.paragraphs):
        nombre = _marcador_bloque(parrafo.text, bloques)
        if nombre:
            usados.add(nombre)
            if nombre != "BLOQUE_FIRMAS":
                insertar(parrafo._p, bloques[nombre])
            parrafo._p.getparent().remove(parrafo._p)
        else:
            _reemplazar_en_parrafo(parrafo, campos, advertencias)
    for tabla in doc.tables:
        for fila in tabla.rows:
            for celda in fila.cells:
                for parrafo in celda.paragraphs:
                    _reemplazar_en_parrafo(parrafo, campos, advertencias)
    for seccion in doc.sections:  # encabezados y pies de página institucionales
        for parte in (seccion.header, seccion.footer):
            for parrafo in parte.paragraphs:
                _reemplazar_en_parrafo(parrafo, campos, advertencias)
    finales = [b for n in _OBLIGATORIOS[tipo] if n not in usados for b in bloques[n]] + bloques["BLOQUE_FIRMAS"]
    for bloque in finales:
        for elemento in _escribir_bloque(doc, bloque):
            if bloque.anexo:
                anexo_xml.add(elemento)
    return doc, anexo_xml


def _bloques_desde_docx(doc, anexo_xml: set) -> list[Bloque]:
    """Documento ya llenado → bloques (para el PDF y para la auditoría anti-sesgo)."""
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    bloques: list[Bloque] = []
    for elemento in doc.element.body.iterchildren():
        anexo = elemento in anexo_xml
        if elemento.tag == qn("w:p"):
            p = Paragraph(elemento, doc)
            texto = p.text.strip()
            if not texto:
                continue
            estilo = (p.style.name if p.style is not None else "") or ""
            if estilo.lower().startswith(("heading", "título", "titulo", "title")):
                nivel = int(re.sub(r"\D", "", estilo) or 1)
                bloques.append(Bloque("titulo", texto, nivel=nivel, anexo=anexo))
            else:
                bloques.append(Bloque("parrafo", texto, anexo=anexo))
        elif elemento.tag == qn("w:tbl"):
            filas = [[c.text.strip() for c in fila.cells] for fila in Table(elemento, doc).rows]
            if filas:
                bloques.append(Bloque("tabla", encabezados=filas[0], filas=filas[1:], anexo=anexo))
    for seccion in doc.sections:
        for parte in (seccion.header, seccion.footer):
            for p in parte.paragraphs:
                if p.text.strip():
                    bloques.append(Bloque("parrafo", p.text.strip()))  # auditados aunque no se repitan en el PDF
    return bloques


def _docx_desde_bloques(bloques: list[Bloque]) -> bytes:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(10.5)
    for bloque in bloques:
        _escribir_bloque(doc, bloque)
    salida = io.BytesIO()
    doc.save(salida)
    return salida.getvalue()


# ------------------------------------------------------------------ PDF (PyMuPDF Story)
def _html(texto: str) -> str:
    import html

    partes = html.escape(texto).split("**")
    return "".join(f"<b>{p}</b>" if i % 2 else p for i, p in enumerate(partes))


def _pdf_desde_bloques(bloques: list[Bloque], titulo_pie: str) -> bytes:
    import pymupdf

    cuerpo = []
    for b in bloques:
        if b.tipo == "titulo":
            nivel = min(max(b.nivel, 1), 4)
            cuerpo.append(f"<h{nivel}>{_html(b.texto)}</h{nivel}>")
        elif b.tipo == "parrafo":
            cuerpo.append(f"<p>{_html(b.texto)}</p>")
        elif b.tipo == "lista":
            cuerpo.append("<ul>" + "".join(f"<li>{_html(i)}</li>" for i in b.items) + "</ul>")
        elif b.tipo == "tabla":
            cabecera = "".join(f"<th>{_html(c)}</th>" for c in b.encabezados)
            filas = "".join("<tr>" + "".join(f"<td>{_html(c)}</td>" for c in f) + "</tr>" for f in b.filas)
            cuerpo.append(f"<table><tr>{cabecera}</tr>{filas}</table>")
    css = ("* {font-family: sans-serif; font-size: 10pt;} h1 {font-size: 16pt; text-align: center;} "
           "h2 {font-size: 12.5pt; margin-top: 10pt;} h3 {font-size: 11pt;} p {margin: 4pt 0;} "
           "table {border-collapse: collapse; width: 100%; margin: 4pt 0;} "
           "th, td {border: 0.5pt solid #555; padding: 3pt; font-size: 8.5pt; vertical-align: top;} "
           "th {background-color: #dde4ee;}")
    story = pymupdf.Story(html="".join(cuerpo), user_css=css)
    salida = io.BytesIO()
    escritor = pymupdf.DocumentWriter(salida)
    pagina = pymupdf.paper_rect("letter")
    area = pagina + (54, 54, -54, -60)
    mas, numero = True, 0
    while mas:
        dispositivo = escritor.begin_page(pagina)
        mas, _ = story.place(area)
        story.draw(dispositivo)
        escritor.end_page()
        numero += 1
    escritor.close()
    # Pie de página con el expediente y la numeración.
    pdf = pymupdf.open(stream=salida.getvalue(), filetype="pdf")
    for i, hoja in enumerate(pdf, 1):
        hoja.insert_text((54, hoja.rect.height - 30), f"{titulo_pie} - página {i} de {numero}", fontsize=7.5,
                         color=(0.35, 0.35, 0.35))
    datos = pdf.tobytes(garbage=3, deflate=True)
    pdf.close()
    return datos


# =========================================================================== anti-sesgo
def _exigir_sin_marcas(bloques: list[Bloque]) -> None:
    """Regla inviolable: fuera del anexo, el documento no nombra marcas ni modelos (modo estricto)."""
    from mcp_server.herramientas import auditar_sesgo_y_marcas

    textos = [t for b in bloques if not b.anexo for t in b.textos() if t]
    resultado = auditar_sesgo_y_marcas(json.dumps({"documento": textos}, ensure_ascii=False))
    marcas = sorted({h["marca"] for h in resultado["hallazgos"] if h["tipo"] == "marca"})
    if marcas:
        raise ErrorGeneracion(409, f"El documento final contiene marcas explícitas fuera del anexo ({', '.join(marcas)}): "
                                   "no se emite. Revise la plantilla institucional o la especificación.")


# =========================================================================== servicio
def generar_documento(expediente: ExpedienteCompra, *, usuario: Usuario, tipo: TipoDocumento = "especificacion",
                      oferta: Optional[EvaluacionOferta] = None, formato: Formato = "docx") -> DocumentoGenerado:
    """Llena la plantilla institucional activa con los datos aprobados y devuelve el archivo (.docx o .pdf)."""
    if formato not in ("docx", "pdf"):
        raise ErrorGeneracion(400, "formato debe ser 'docx' o 'pdf'.")
    expediente = ExpedienteCompra.objects.select_related("insumo_asignado").get(pk=expediente.pk)
    _validar_expediente(expediente)
    firmas = _firmas_especificacion(expediente)
    campos = _campos_comunes(expediente)
    bloques: dict[str, list[Bloque]] = {
        "BLOQUE_INSUMO": _bloque_insumo(expediente), "TABLA_CARACTERISTICAS": _bloque_caracteristicas(expediente),
        "SLAS": _bloque_slas(expediente), "ANEXO_JUSTIFICACION": _bloque_anexo(expediente),
    }
    if tipo == "dictamen":
        if oferta is None or oferta.expediente_id != expediente.pk:
            raise ErrorGeneracion(400, "Indique la oferta (oferta_id) del expediente cuyo dictamen desea generar.")
        if not oferta.aprobado_por_director or not oferta.hash_dictamen_final or oferta.salida_de_escape_activa:
            raise ErrorGeneracion(409, "El dictamen no está sellado y aprobado por el Director de TI.")
        aprobacion = (BitacoraGobernanza.objects.filter(expediente=expediente, agente_rol="director_ti",
                                                        evaluacion_oferta=oferta).order_by("-paso_numero").first())
        if aprobacion is None:
            raise ErrorGeneracion(409, "No consta la aprobación del dictamen por el Director de TI en la bitácora.")
        firmas.append(_firma_desde_registro(aprobacion, "Aprobación del dictamen", "directordti"))
        hash_verificacion = oferta.hash_dictamen_final
        campos |= {"nombre_proveedor": oferta.nombre_proveedor, "nit_proveedor": oferta.nit_proveedor,
                   "monto_ofertado_gtq": f"{oferta.monto_ofertado_gtq:,.2f}",
                   "dictamen": ETIQUETA_DICTAMEN[oferta.dictamen_binario]}
        bloques |= _bloques_dictamen(oferta)
    else:
        hash_verificacion = firmas[-1].hash  # registro del Visto Bueno (cubre toda la cadena anterior)
    campos["hash_verificacion"] = hash_verificacion
    bloques["BLOQUE_FIRMAS"] = _bloque_firmas(firmas, hash_verificacion, expediente.pk)

    advertencias: list[str] = []
    plantilla = plantilla_activa(tipo)
    ruta_docx = None
    if plantilla is not None and Path(plantilla.nombre_archivo or "").suffix.lower() == ".docx" and plantilla.archivo:
        try:
            ruta_docx = plantilla.archivo.path
        except (NotImplementedError, ValueError):
            ruta_docx = None
        if ruta_docx and not Path(ruta_docx).exists():
            advertencias.append("El archivo DOCX de la plantilla no está disponible: se usó su texto extraído.")
            ruta_docx = None
    info = ({"id": plantilla.pk, "titulo": plantilla.titulo, "version": plantilla.version,
             "nombre_archivo": plantilla.nombre_archivo, "origen": "docx" if ruta_docx else "markdown"}
            if plantilla else {"id": None, "titulo": "Plantilla integrada del sistema", "version": "v2",
                               "nombre_archivo": "", "origen": "predeterminada"})

    if ruta_docx:
        doc, anexo_xml = _llenar_docx(ruta_docx, campos, bloques, tipo, advertencias)
        contenido_bloques = _bloques_desde_docx(doc, anexo_xml)
        _exigir_sin_marcas(contenido_bloques)
        if formato == "docx":
            buffer = io.BytesIO()
            doc.save(buffer)
            contenido = buffer.getvalue()
    else:
        md = plantilla.contenido_markdown if plantilla else (
            PLANTILLA_ESPECIFICACION if tipo == "especificacion" else PLANTILLA_DICTAMEN)
        contenido_bloques = _llenar_markdown(md, campos, bloques, tipo, advertencias)
        _exigir_sin_marcas(contenido_bloques)
        if formato == "docx":
            contenido = _docx_desde_bloques(contenido_bloques)
    if formato == "pdf":
        contenido = _pdf_desde_bloques(contenido_bloques, f"{expediente.codigo_expediente} - verificación "
                                                          f"{hash_verificacion[:16]}...")

    hash_documento = hashlib.sha256(contenido).hexdigest()
    nombre = ("Especificacion_Tecnica" if tipo == "especificacion" else f"Dictamen_Tecnico_{oferta.pk}")
    registro = registrar_paso_bitacora(
        expediente, agente_rol=usuario.rol.codigo, fase=FASE_GENERACION, evaluacion_oferta=oferta,
        entrada_resumen={"tipo": tipo, "formato": formato, "oferta_id": oferta.pk if oferta else None},
        salida_estructurada={"accion": "generar_documento", "tipo": tipo, "formato": formato, "plantilla": info,
                             "hash_documento": hash_documento, "hash_verificacion": hash_verificacion,
                             "advertencias": advertencias},
        modelo_llm="determinista", usuario=usuario, accion="generar_documento",
    )
    return DocumentoGenerado(
        contenido=contenido, nombre_archivo=f"{nombre}_{expediente.codigo_expediente}.{formato}",
        content_type=TIPO_DOCX if formato == "docx" else "application/pdf", formato=formato, plantilla=info,
        hash_documento=hash_documento, hash_verificacion=hash_verificacion, hash_bitacora=registro.hash_actual,
        advertencias=advertencias,
    )
