"""Catálogos gestionables (v2).

- ``/api/insumos``: ABC de códigos de insumo (``admin`` y ``analista_ti``, permiso ``insumos.gestionar``).
  La baja es lógica (``activo=False``): el código deja de ofrecerse en búsquedas y sugerencias, pero los
  expedientes que ya lo usan conservan la referencia.
- ``/api/insumos/sugerencias?q=…&categoria=…``: top 5 para el menú interactivo de selección.
- ``/api/documentos-rag``: ABC de precedentes RAG (``admin``, permiso ``rag.gestionar``).

Cada alta o cambio de texto recalcula el embedding usado por la búsqueda híbrida.
"""
from __future__ import annotations

from typing import Literal, Optional

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from ninja import Router, Schema
from ninja.errors import HttpError

from core.embeddings import generar_embedding
from core.models import CatalogoInsumo, CategoriaCompra, DocumentoPrecedenteRAG, codigo_insumo_obligatorio
from core.rbac import auth_jwt, exigir_permiso

router = Router(tags=["catálogos"], auth=auth_jwt)

AreaLiteral = Literal["ciberseguridad", "infraestructura_nube", "desarrollo_software", "soporte_hardware"]
CategoriaLiteral = Literal["equipo_computo", "accesorios", "software_licencias", "desarrollo_servicios"]


# =========================================================================== insumos
class InsumoOut(Schema):
    id: int
    codigo_insumo: str
    nombre: str
    renglon_presupuestario: str
    area_tecnica: str
    categoria_compra: str
    codigo_obligatorio: bool
    descripcion_tecnica: str
    atributos_obligatorios: dict
    activo: bool


class InsumoIn(Schema):
    codigo_insumo: str
    nombre: str
    renglon_presupuestario: str
    area_tecnica: AreaLiteral
    categoria_compra: CategoriaLiteral
    descripcion_tecnica: str
    atributos_obligatorios: dict = {}
    activo: bool = True


class InsumoUpdateIn(Schema):
    codigo_insumo: Optional[str] = None
    nombre: Optional[str] = None
    renglon_presupuestario: Optional[str] = None
    area_tecnica: Optional[AreaLiteral] = None
    categoria_compra: Optional[CategoriaLiteral] = None
    descripcion_tecnica: Optional[str] = None
    atributos_obligatorios: Optional[dict] = None
    activo: Optional[bool] = None


def _insumo_out(i: CatalogoInsumo) -> dict:
    return {"id": i.pk, "codigo_insumo": i.codigo_insumo, "nombre": i.nombre,
            "renglon_presupuestario": i.renglon_presupuestario, "area_tecnica": i.area_tecnica,
            "categoria_compra": i.categoria_compra, "codigo_obligatorio": codigo_insumo_obligatorio(i.categoria_compra),
            "descripcion_tecnica": i.descripcion_tecnica, "atributos_obligatorios": i.atributos_obligatorios or {},
            "activo": i.activo}


def _validar_texto_insumo(insumo: CatalogoInsumo) -> None:
    if not insumo.codigo_insumo.strip() or len(insumo.codigo_insumo) > 32:
        raise HttpError(400, "codigo_insumo es obligatorio (máx. 32 caracteres).")
    if len(insumo.nombre.strip()) < 3 or len(insumo.descripcion_tecnica.strip()) < 10:
        raise HttpError(400, "Indique nombre (mín. 3) y descripción técnica (mín. 10 caracteres).")
    if not insumo.renglon_presupuestario.strip() or len(insumo.renglon_presupuestario) > 8:
        raise HttpError(400, "renglon_presupuestario es obligatorio (máx. 8 caracteres).")


def _guardar_insumo(insumo: CatalogoInsumo) -> None:
    _validar_texto_insumo(insumo)
    insumo.embedding = generar_embedding(f"{insumo.nombre}. {insumo.descripcion_tecnica}")
    try:
        with transaction.atomic():
            insumo.save()
    except IntegrityError as exc:
        raise HttpError(409, f"Ya existe el código de insumo '{insumo.codigo_insumo}'.") from exc


@router.get("/insumos", response=list[InsumoOut])
def listar_insumos(request, q: str = "", categoria: str = "", area_tecnica: str = "", incluir_bajas: bool = False):
    """Lista el catálogo (solo activos salvo ``incluir_bajas=true``)."""
    exigir_permiso(request, "insumos.gestionar")
    qs = CatalogoInsumo.objects.all()
    if categoria:
        qs = qs.filter(categoria_compra=categoria)
    if area_tecnica:
        qs = qs.filter(area_tecnica=area_tecnica)
    if not incluir_bajas:
        qs = qs.filter(activo=True)
    if q.strip():
        from django.db.models import Q

        qs = qs.filter(Q(codigo_insumo__icontains=q) | Q(nombre__icontains=q) | Q(descripcion_tecnica__icontains=q))
    return [_insumo_out(i) for i in qs.order_by("codigo_insumo")]


@router.get("/insumos/sugerencias")
def sugerencias_insumos(request, q: str, categoria: str = "", area_tecnica: str = "", limite: int = 5):
    """Top 5 de códigos sugeridos (descripción + puntaje de coincidencia híbrido 0–1) para el menú interactivo."""
    from mcp_server.herramientas import sugerir_codigos_insumo

    exigir_permiso(request, "insumos.gestionar")
    resultado = sugerir_codigos_insumo(q, categoria_compra=categoria, area_tecnica=area_tecnica,
                                       limite=max(1, min(limite, 5)))
    if resultado.get("error"):
        raise HttpError(400, resultado["error"])
    categoria_valida = categoria if categoria in CategoriaCompra.values else None
    return {**resultado, "codigo_obligatorio": codigo_insumo_obligatorio(categoria_valida) if categoria_valida else None}


@router.post("/insumos", response={201: InsumoOut})
def crear_insumo(request, datos: InsumoIn):
    exigir_permiso(request, "insumos.gestionar")
    insumo = CatalogoInsumo(**{**datos.model_dump(), "codigo_insumo": datos.codigo_insumo.strip()})
    _guardar_insumo(insumo)
    return 201, _insumo_out(insumo)


@router.get("/insumos/{insumo_id}", response=InsumoOut)
def detalle_insumo(request, insumo_id: int):
    exigir_permiso(request, "insumos.gestionar")
    return _insumo_out(get_object_or_404(CatalogoInsumo, pk=insumo_id))


@router.put("/insumos/{insumo_id}", response=InsumoOut)
def actualizar_insumo(request, insumo_id: int, datos: InsumoUpdateIn):
    exigir_permiso(request, "insumos.gestionar")
    insumo = get_object_or_404(CatalogoInsumo, pk=insumo_id)
    for campo, valor in datos.model_dump(exclude_unset=True).items():
        if valor is not None:
            setattr(insumo, campo, valor.strip() if isinstance(valor, str) else valor)
    _guardar_insumo(insumo)
    return _insumo_out(insumo)


@router.delete("/insumos/{insumo_id}", response=InsumoOut)
def baja_insumo(request, insumo_id: int):
    """Baja lógica (``activo=False``): conserva la referencia histórica de los expedientes."""
    exigir_permiso(request, "insumos.gestionar")
    insumo = get_object_or_404(CatalogoInsumo, pk=insumo_id)
    CatalogoInsumo.objects.filter(pk=insumo.pk).update(activo=False)
    insumo.activo = False
    return _insumo_out(insumo)


# =========================================================================== documentos RAG
class DocumentoRAGOut(Schema):
    id: int
    titulo: str
    tipo_documento: str
    area_tecnica: str
    contenido_markdown: str
    metadatos: dict


class DocumentoRAGIn(Schema):
    titulo: str
    tipo_documento: Literal["especificacion", "dictamen"]
    area_tecnica: AreaLiteral
    contenido_markdown: str
    metadatos: dict = {}


class DocumentoRAGUpdateIn(Schema):
    titulo: Optional[str] = None
    tipo_documento: Optional[Literal["especificacion", "dictamen"]] = None
    area_tecnica: Optional[AreaLiteral] = None
    contenido_markdown: Optional[str] = None
    metadatos: Optional[dict] = None


def _doc_out(d: DocumentoPrecedenteRAG) -> dict:
    return {"id": d.pk, "titulo": d.titulo, "tipo_documento": d.tipo_documento, "area_tecnica": d.area_tecnica,
            "contenido_markdown": d.contenido_markdown, "metadatos": d.metadatos or {}}


def _guardar_doc(doc: DocumentoPrecedenteRAG) -> None:
    if len(doc.titulo.strip()) < 5 or len(doc.contenido_markdown.strip()) < 50:
        raise HttpError(400, "Indique título (mín. 5) y contenido Markdown (mín. 50 caracteres).")
    doc.embedding = generar_embedding(f"{doc.titulo}\n{doc.contenido_markdown}")
    try:
        with transaction.atomic():
            doc.save()
    except IntegrityError as exc:
        raise HttpError(409, f"Ya existe un precedente con el título '{doc.titulo}'.") from exc


@router.get("/documentos-rag", response=list[DocumentoRAGOut])
def listar_documentos_rag(request, tipo_documento: str = "", area_tecnica: str = ""):
    exigir_permiso(request, "rag.gestionar")
    qs = DocumentoPrecedenteRAG.objects.all()
    if tipo_documento:
        qs = qs.filter(tipo_documento=tipo_documento)
    if area_tecnica:
        qs = qs.filter(area_tecnica=area_tecnica)
    return [_doc_out(d) for d in qs]


@router.post("/documentos-rag", response={201: DocumentoRAGOut})
def crear_documento_rag(request, datos: DocumentoRAGIn):
    exigir_permiso(request, "rag.gestionar")
    doc = DocumentoPrecedenteRAG(**datos.model_dump())
    _guardar_doc(doc)
    return 201, _doc_out(doc)


@router.get("/documentos-rag/{documento_id}", response=DocumentoRAGOut)
def detalle_documento_rag(request, documento_id: int):
    exigir_permiso(request, "rag.gestionar")
    return _doc_out(get_object_or_404(DocumentoPrecedenteRAG, pk=documento_id))


@router.put("/documentos-rag/{documento_id}", response=DocumentoRAGOut)
def actualizar_documento_rag(request, documento_id: int, datos: DocumentoRAGUpdateIn):
    exigir_permiso(request, "rag.gestionar")
    doc = get_object_or_404(DocumentoPrecedenteRAG, pk=documento_id)
    for campo, valor in datos.model_dump(exclude_unset=True).items():
        if valor is not None:
            setattr(doc, campo, valor)
    _guardar_doc(doc)
    return _doc_out(doc)


@router.delete("/documentos-rag/{documento_id}", response={204: None})
def eliminar_documento_rag(request, documento_id: int):
    exigir_permiso(request, "rag.gestionar")
    get_object_or_404(DocumentoPrecedenteRAG, pk=documento_id).delete()
    return 204, None

