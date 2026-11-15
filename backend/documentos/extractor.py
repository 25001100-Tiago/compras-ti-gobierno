"""Extracción de contenido de oficios de requerimiento y ofertas de proveedores (PDF / Word).

Motor principal: **docling** (preserva estructura y tablas). Si docling no está instalado o falla,
se usa el *fallback* determinista **PyMuPDF** (PDF) / **python-docx** (Word).

En todos los casos:
- Las tablas técnicas se devuelven intactas en formato **Markdown**.
- Cada sección conserva su **número de página** (base 1) para que los dictámenes citen
  ``pagina_evidencia``.
"""
from __future__ import annotations

import logging
import re
import statistics
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

logger = logging.getLogger(__name__)

TipoSeccion = Literal["encabezado", "texto", "tabla"]
Motor = Literal["auto", "docling", "pymupdf", "python-docx"]

EXTENSIONES_PDF = {".pdf"}
EXTENSIONES_WORD = {".docx"}


@dataclass
class SeccionExtraida:
    pagina: int
    tipo: TipoSeccion
    contenido: str


@dataclass
class DocumentoExtraido:
    ruta: str
    motor: str
    total_paginas: int
    secciones: list[SeccionExtraida] = field(default_factory=list)
    advertencias: list[str] = field(default_factory=list)

    @property
    def tablas(self) -> list[SeccionExtraida]:
        return [s for s in self.secciones if s.tipo == "tabla"]

    def markdown(self) -> str:
        """Markdown completo con marcadores ``<!-- pagina N -->`` en cada cambio de página."""
        partes: list[str] = []
        pagina_actual = None
        for s in self.secciones:
            if s.pagina != pagina_actual:
                partes.append(f"<!-- pagina {s.pagina} -->")
                pagina_actual = s.pagina
            partes.append(s.contenido)
        return "\n\n".join(partes).strip() + "\n"

    def paginas_con(self, texto: str) -> list[int]:
        """Páginas donde aparece ``texto`` (sin distinguir mayúsculas) — útil para ``pagina_evidencia``."""
        objetivo = texto.lower()
        return sorted({s.pagina for s in self.secciones if objetivo in s.contenido.lower()})

    def a_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- utilidades Markdown
def _celda_md(valor: object) -> str:
    texto = "" if valor is None else str(valor)
    return re.sub(r"\s+", " ", texto).replace("|", "\\|").strip()


def filas_a_markdown(filas: list[list[object]]) -> str:
    filas = [f for f in filas if any(_celda_md(c) for c in f)]
    if not filas:
        return ""
    ancho = max(len(f) for f in filas)
    normalizadas = [[_celda_md(c) for c in f] + [""] * (ancho - len(f)) for f in filas]
    encabezado, *cuerpo = normalizadas
    lineas = ["| " + " | ".join(encabezado) + " |", "|" + "---|" * ancho]
    lineas += ["| " + " | ".join(f) + " |" for f in cuerpo]
    return "\n".join(lineas)


# --------------------------------------------------------------------------- docling
def docling_disponible() -> bool:
    try:
        import docling  # noqa: F401
    except ImportError:
        return False
    return True


def _extraer_docling(ruta: Path) -> DocumentoExtraido:
    from docling.datamodel.document import TableItem  # type: ignore[import-not-found]
    from docling.document_converter import DocumentConverter  # type: ignore[import-not-found]

    resultado = DocumentConverter().convert(str(ruta))
    doc = resultado.document
    secciones: list[SeccionExtraida] = []
    for item, _nivel in doc.iterate_items():
        prov = getattr(item, "prov", None) or []
        pagina = prov[0].page_no if prov else (secciones[-1].pagina if secciones else 1)
        if isinstance(item, TableItem):
            md = item.export_to_markdown(doc=doc)
            if md.strip():
                secciones.append(SeccionExtraida(pagina, "tabla", md.strip()))
            continue
        texto = (getattr(item, "text", "") or "").strip()
        if not texto:
            continue
        etiqueta = str(getattr(item, "label", "")).lower()
        if "header" in etiqueta or "title" in etiqueta:
            secciones.append(SeccionExtraida(pagina, "encabezado", f"## {texto}"))
        else:
            secciones.append(SeccionExtraida(pagina, "texto", texto))
    total = len(doc.pages) if getattr(doc, "pages", None) else max((s.pagina for s in secciones), default=1)
    return DocumentoExtraido(str(ruta), "docling", total, secciones)


# --------------------------------------------------------------------------- PyMuPDF
def _dentro(bbox_bloque, bbox_tabla, margen: float = 2.0) -> bool:
    x0, y0, x1, y1 = bbox_bloque
    tx0, ty0, tx1, ty1 = bbox_tabla
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return tx0 - margen <= cx <= tx1 + margen and ty0 - margen <= cy <= ty1 + margen


def _extraer_pymupdf(ruta: Path) -> DocumentoExtraido:
    import pymupdf as fitz  # el alias "fitz" está obsoleto en PyMuPDF

    secciones: list[SeccionExtraida] = []
    advertencias: list[str] = []
    with fitz.open(str(ruta)) as pdf:
        total = pdf.page_count
        for indice, pagina in enumerate(pdf, start=1):
            elementos: list[tuple[float, SeccionExtraida]] = []
            bboxes_tablas = []
            try:
                for tabla in pagina.find_tables().tables:
                    filas = tabla.extract()
                    md = filas_a_markdown(filas)
                    if md:
                        bboxes_tablas.append(tuple(tabla.bbox))
                        elementos.append((tabla.bbox[1], SeccionExtraida(indice, "tabla", md)))
            except Exception as exc:  # pragma: no cover - depende del PDF
                advertencias.append(f"Página {indice}: detección de tablas falló ({exc}).")

            dict_pagina = pagina.get_text("dict")
            bloques = [b for b in dict_pagina["blocks"] if b.get("type") == 0]
            tamanos = [s["size"] for b in bloques for l in b["lines"] for s in l["spans"] if s["text"].strip()]
            mediana = statistics.median(tamanos) if tamanos else 0
            for bloque in bloques:
                if any(_dentro(bloque["bbox"], bt) for bt in bboxes_tablas):
                    continue
                lineas = [" ".join(s["text"] for s in l["spans"]).strip() for l in bloque["lines"]]
                texto = "\n".join(l for l in lineas if l)
                if not texto:
                    continue
                tamano_max = max((s["size"] for l in bloque["lines"] for s in l["spans"]), default=0)
                es_titulo = mediana and tamano_max >= mediana * 1.2 and len(texto) < 150
                seccion = SeccionExtraida(indice, "encabezado" if es_titulo else "texto",
                                          f"## {texto}" if es_titulo else texto)
                elementos.append((bloque["bbox"][1], seccion))
            elementos.sort(key=lambda e: e[0])
            secciones.extend(s for _, s in elementos)
            if not elementos:
                advertencias.append(f"Página {indice}: sin texto extraíble (¿escaneada? requiere OCR).")
    return DocumentoExtraido(str(ruta), "pymupdf", total, secciones, advertencias)


# --------------------------------------------------------------------------- python-docx
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _saltos_de_pagina(elemento) -> int:
    saltos = 0
    for br in elemento.iter(f"{_W}br"):
        if br.get(f"{_W}type") == "page":
            saltos += 1
    # Saltos "renderizados" que Word guarda al paginar; se usan si no hay saltos explícitos.
    renderizados = sum(1 for _ in elemento.iter(f"{_W}lastRenderedPageBreak"))
    return saltos or renderizados


def _extraer_python_docx(ruta: Path) -> DocumentoExtraido:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    documento = docx.Document(str(ruta))
    pagina = 1
    secciones: list[SeccionExtraida] = []
    for hijo in documento.element.body.iterchildren():
        if hijo.tag == f"{_W}p":
            parrafo = Paragraph(hijo, documento)
            ppr = hijo.find(f"{_W}pPr")
            if ppr is not None and ppr.find(f"{_W}pageBreakBefore") is not None and secciones:
                pagina += 1
            saltos = _saltos_de_pagina(hijo)
            texto = parrafo.text.strip()
            if texto:
                estilo = (parrafo.style.name or "").lower() if parrafo.style is not None else ""
                nivel = re.search(r"(heading|título|titulo)\s*(\d)", estilo)
                if nivel or estilo in {"title", "título", "titulo"}:
                    hashes = "#" * (int(nivel.group(2)) if nivel else 1)
                    secciones.append(SeccionExtraida(pagina, "encabezado", f"{hashes} {texto}"))
                else:
                    secciones.append(SeccionExtraida(pagina, "texto", texto))
            pagina += saltos
        elif hijo.tag == f"{_W}tbl":
            tabla = Table(hijo, documento)
            filas = [[celda.text for celda in fila.cells] for fila in tabla.rows]
            md = filas_a_markdown(filas)
            if md:
                secciones.append(SeccionExtraida(pagina, "tabla", md))
            pagina += _saltos_de_pagina(hijo)
    return DocumentoExtraido(str(ruta), "python-docx", pagina, secciones)


# --------------------------------------------------------------------------- API pública
def extraer_documento(ruta: str | Path, motor: Motor = "auto") -> DocumentoExtraido:
    """Extrae un PDF o DOCX a secciones Markdown con número de página.

    ``motor="auto"`` intenta docling y, si no está disponible o falla, usa el fallback determinista.
    """
    ruta = Path(ruta)
    if not ruta.exists():
        raise FileNotFoundError(ruta)
    extension = ruta.suffix.lower()
    if extension not in EXTENSIONES_PDF | EXTENSIONES_WORD:
        raise ValueError(f"Formato no soportado: {extension} (use PDF o DOCX)")

    advertencias: list[str] = []
    if motor in ("auto", "docling"):
        if docling_disponible():
            try:
                return _extraer_docling(ruta)
            except Exception as exc:
                if motor == "docling":
                    raise
                logger.warning("docling falló con %s: %s; usando fallback", ruta.name, exc)
                advertencias.append(f"docling falló ({exc}); se usó el extractor de respaldo.")
        elif motor == "docling":
            raise RuntimeError("docling no está instalado (ver requirements-docling.txt).")

    if extension in EXTENSIONES_PDF:
        if motor == "python-docx":
            raise ValueError("python-docx no procesa PDF")
        resultado = _extraer_pymupdf(ruta)
    else:
        if motor == "pymupdf":
            raise ValueError("PyMuPDF no procesa DOCX en este extractor")
        resultado = _extraer_python_docx(ruta)
    resultado.advertencias = advertencias + resultado.advertencias
    return resultado
