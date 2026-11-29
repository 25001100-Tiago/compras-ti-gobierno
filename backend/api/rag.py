"""ABC de la base de conocimiento RAG con indexación vectorial real (v2 · Bloque B). Permiso ``rag.gestionar``.

Rutas (prefijo ``/api``):

- ``GET    /rag/documentos``                       lista (metadatos, estado de indexación, total de fragmentos)
- ``POST   /rag/documentos``                       alta: PDF, DOCX o Markdown (multipart) → extrae, fragmenta e indexa
- ``GET    /rag/documentos/{id}``                  detalle con el texto extraído
- ``GET    /rag/documentos/{id}/fragmentos``       fragmentos (vectores) del índice con sus metadatos
- ``PUT    /rag/documentos/{id}``                  cambio: reemplaza el archivo y/o metadatos y RE-INDEXA
- ``POST   /rag/documentos/{id}/reindexar``        re-indexación explícita (p. ej. tras un error)
- ``DELETE /rag/documentos/{id}``                  baja: desactiva y PURGA los vectores (``?definitivo=true`` borra)
- ``GET    /rag/buscar?q=…``                       búsqueda híbrida sobre el índice de fragmentos

Sustituye al ABC ``/api/documentos-rag`` del Bloque A (misma tabla ``DocumentoPrecedenteRAG``).
"""
from __future__ import annotations

import json
from typing import Any, Optional

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from ninja import File, Form, Router, Schema
from ninja.errors import HttpError
from ninja.files import UploadedFile

from core.embeddings import DIMENSION
from core.models import AreaTecnica, DocumentoPrecedenteRAG, FragmentoDocumentoRAG
from core.rag import indexar_documento, purgar_vectores
from core.rbac import auth_jwt, exigir_permiso

router = Router(tags=["RAG"], auth=auth_jwt)

EXTENSIONES_RAG = {".pdf", ".docx", ".md", ".markdown", ".txt"}
TIPOS = DocumentoPrecedenteRAG.TipoDocumento.values


class UsuarioBreveOut(Schema):
    id: int
    username: str
    nombre_completo: str


class DocumentoRAGOut(Schema):
    id: int
    titulo: str
    tipo_documento: str
    area_tecnica: str
    version: str
    nombre_archivo: str
    estado_indexacion: str
    activo: bool
    creado_por: Optional[UsuarioBreveOut]
    fecha_carga: Any
    fecha_actualizacion: Any
    fecha_indexacion: Any
    total_fragmentos: int
    metadatos: dict


class DocumentoRAGDetalleOut(DocumentoRAGOut):
    contenido_markdown: str


class FragmentoOut(Schema):
    numero: int
    pagina: Optional[int]
    contenido: str
    metadatos: dict
    dimension_embedding: int


def _out(d: DocumentoPrecedenteRAG, detalle: bool = False) -> dict:
    u = d.creado_por
    datos = {"id": d.pk, "titulo": d.titulo, "tipo_documento": d.tipo_documento, "area_tecnica": d.area_tecnica,
             "version": d.version, "nombre_archivo": d.nombre_archivo, "estado_indexacion": d.estado_indexacion,
             "activo": d.activo, "fecha_carga": d.fecha_carga, "fecha_actualizacion": d.fecha_actualizacion,
             "fecha_indexacion": d.fecha_indexacion, "metadatos": d.metadatos or {},
             "creado_por": {"id": u.pk, "username": u.username, "nombre_completo": u.nombre_completo} if u else None,
             "total_fragmentos": FragmentoDocumentoRAG.objects.filter(documento=d).count()}
    if detalle:
        datos["contenido_markdown"] = d.contenido_markdown
    return datos


def _validar(doc: DocumentoPrecedenteRAG) -> None:
    if len(doc.titulo.strip()) < 5:
        raise HttpError(400, "Indique un título de al menos 5 caracteres.")
    if doc.tipo_documento not in TIPOS:
        raise HttpError(400, f"tipo_documento inválido '{doc.tipo_documento}'. Use: {', '.join(TIPOS)}.")
    if doc.area_tecnica and doc.area_tecnica not in AreaTecnica.values:
        raise HttpError(400, f"area_tecnica inválida '{doc.area_tecnica}'. Use: {', '.join(AreaTecnica.values)}.")
    if not doc.version.strip() or len(doc.version) > 32:
        raise HttpError(400, "Indique la versión del documento (máx. 32 caracteres).")
    if len(doc.contenido_markdown.strip()) < 50:
        raise HttpError(400, "El documento no tiene texto suficiente para indexar (mín. 50 caracteres).")


def _metadatos(crudo: Optional[str]) -> Optional[dict]:
    if crudo is None or not crudo.strip():
        return None
    try:
        valor = json.loads(crudo)
    except json.JSONDecodeError as exc:
        raise HttpError(400, f"metadatos debe ser un objeto JSON: {exc}") from exc
    if not isinstance(valor, dict):
        raise HttpError(400, "metadatos debe ser un objeto JSON.")
    return valor


def _extraer(archivo: UploadedFile) -> str:
    from api.endpoints import _texto_de_archivo

    return _texto_de_archivo(archivo, EXTENSIONES_RAG)


def _guardar_e_indexar(doc: DocumentoPrecedenteRAG, archivo: Optional[UploadedFile]) -> None:
    """Guarda el registro (y el archivo) e indexa sus vectores en una sola transacción: si la indexación
    falla, no queda un documento a medias en el índice."""
    _validar(doc)
    try:
        with transaction.atomic():
            if archivo is not None:
                doc.archivo.save(archivo.name, archivo, save=False)
            doc.save()
            indexar_documento(doc)
    except IntegrityError as exc:
        raise HttpError(409, f"Ya existe un documento RAG con el título '{doc.titulo}'.") from exc
    except ValueError as exc:
        raise HttpError(422, f"No fue posible indexar el documento: {exc}") from exc


# =========================================================================== consulta
@router.get("/rag/documentos", response=list[DocumentoRAGOut])
def listar_documentos(request, tipo_documento: str = "", area_tecnica: str = "", activo: Optional[bool] = None,
                      estado_indexacion: str = "", q: str = ""):
    exigir_permiso(request, "rag.gestionar")
    qs = DocumentoPrecedenteRAG.objects.select_related("creado_por")
    if tipo_documento:
        qs = qs.filter(tipo_documento=tipo_documento)
    if area_tecnica:
        qs = qs.filter(area_tecnica=area_tecnica)
    if activo is not None:
        qs = qs.filter(activo=activo)
    if estado_indexacion:
        qs = qs.filter(estado_indexacion=estado_indexacion)
    if q.strip():
        qs = qs.filter(titulo__icontains=q.strip())
    return [_out(d) for d in qs]


@router.get("/rag/documentos/{documento_id}", response=DocumentoRAGDetalleOut)
def detalle_documento(request, documento_id: int):
    exigir_permiso(request, "rag.gestionar")
    return _out(get_object_or_404(DocumentoPrecedenteRAG.objects.select_related("creado_por"), pk=documento_id),
                detalle=True)


@router.get("/rag/documentos/{documento_id}/fragmentos", response=list[FragmentoOut])
def fragmentos_documento(request, documento_id: int):
    exigir_permiso(request, "rag.gestionar")
    doc = get_object_or_404(DocumentoPrecedenteRAG, pk=documento_id)
    return [{"numero": f.numero, "pagina": f.pagina, "contenido": f.contenido, "metadatos": f.metadatos,
             "dimension_embedding": len(f.embedding) if f.embedding is not None else DIMENSION}
            for f in FragmentoDocumentoRAG.objects.filter(documento=doc).order_by("numero")]


@router.get("/rag/buscar")
def buscar(request, q: str, tipo_documento: str = "", area_tecnica: str = "", limite: int = 5):
    """Búsqueda híbrida (pgvector + léxica) sobre el índice de fragmentos de documentos activos e indexados."""
    from mcp_server.herramientas import buscar_fragmentos_rag

    exigir_permiso(request, "rag.gestionar")
    resultado = buscar_fragmentos_rag(q, tipo_documento=tipo_documento, area_tecnica=area_tecnica,
                                      limite=max(1, min(limite, 20)))
    if resultado.get("error"):
        raise HttpError(400, resultado["error"])
    return resultado


# =========================================================================== alta
@router.post("/rag/documentos", response={201: DocumentoRAGDetalleOut})
def alta_documento(
    request,
    titulo: str = Form(...),
    tipo_documento: str = Form(...),
    version: str = Form("1.0"),
    area_tecnica: str = Form(""),
    metadatos: str = Form(""),
    contenido_markdown: str = Form(""),
    archivo: Optional[UploadedFile] = File(None),
):
    """Sube un PDF, DOCX o Markdown (o el texto Markdown directo), extrae el texto, lo fragmenta y lo indexa."""
    usuario = exigir_permiso(request, "rag.gestionar")
    if archivo is None and not contenido_markdown.strip():
        raise HttpError(400, "Adjunte el archivo (PDF, DOCX o Markdown) o el contenido Markdown.")
    texto = _extraer(archivo) if archivo is not None else contenido_markdown
    doc = DocumentoPrecedenteRAG(
        titulo=titulo.strip(), tipo_documento=tipo_documento.strip(), version=version.strip() or "1.0",
        area_tecnica=area_tecnica.strip(), metadatos=_metadatos(metadatos) or {}, contenido_markdown=texto,
        nombre_archivo=archivo.name if archivo is not None else "", creado_por=usuario,
        estado_indexacion=DocumentoPrecedenteRAG.EstadoIndexacion.PENDIENTE,
    )
    _guardar_e_indexar(doc, archivo)
    return 201, _out(doc, detalle=True)


# =========================================================================== cambio
@router.put("/rag/documentos/{documento_id}", response=DocumentoRAGDetalleOut)
def cambio_documento(
    request,
    documento_id: int,
    titulo: Optional[str] = Form(None),
    tipo_documento: Optional[str] = Form(None),
    version: Optional[str] = Form(None),
    area_tecnica: Optional[str] = Form(None),
    metadatos: Optional[str] = Form(None),
    contenido_markdown: Optional[str] = Form(None),
    activo: Optional[bool] = Form(None),
    archivo: Optional[UploadedFile] = File(None),
):
    """Reemplaza el archivo (re-extrae el texto) y/o actualiza metadatos; siempre re-indexa los vectores.

    ``activo=false`` equivale a la baja (purga); ``activo=true`` reactiva y vuelve a indexar.
    """
    exigir_permiso(request, "rag.gestionar")
    with transaction.atomic():
        doc = get_object_or_404(DocumentoPrecedenteRAG.objects.select_for_update(), pk=documento_id)
        for campo, valor in {"titulo": titulo, "tipo_documento": tipo_documento, "version": version,
                             "area_tecnica": area_tecnica}.items():
            if valor is not None:
                setattr(doc, campo, valor.strip())
        nuevos_metadatos = _metadatos(metadatos)
        if nuevos_metadatos is not None:
            doc.metadatos = nuevos_metadatos
        if archivo is not None:
            if doc.archivo:
                doc.archivo.delete(save=False)
            doc.contenido_markdown = _extraer(archivo)
            doc.nombre_archivo = archivo.name
        elif contenido_markdown is not None:
            doc.contenido_markdown = contenido_markdown
        if activo is not None:
            doc.activo = activo
        _guardar_e_indexar(doc, archivo)
    doc.refresh_from_db()
    return _out(doc, detalle=True)


@router.post("/rag/documentos/{documento_id}/reindexar", response=DocumentoRAGOut)
def reindexar_documento(request, documento_id: int):
    exigir_permiso(request, "rag.gestionar")
    doc = get_object_or_404(DocumentoPrecedenteRAG, pk=documento_id)
    if not doc.activo:
        raise HttpError(409, "El documento está dado de baja: reactívelo con PUT activo=true.")
    _guardar_e_indexar(doc, None)
    doc.refresh_from_db()
    return _out(doc)


# =========================================================================== baja
@router.delete("/rag/documentos/{documento_id}", response={200: DocumentoRAGOut, 204: None})
def baja_documento(request, documento_id: int, definitivo: bool = False):
    """Baja lógica (``activo=false``) con purga de todos sus vectores del índice; el registro y su archivo se
    conservan para la trazabilidad de los expedientes que lo citaron. ``definitivo=true`` borra también el
    registro y el archivo (204)."""
    exigir_permiso(request, "rag.gestionar")
    with transaction.atomic():
        doc = get_object_or_404(DocumentoPrecedenteRAG.objects.select_for_update(), pk=documento_id)
        purgar_vectores(doc)
        if definitivo:
            if doc.archivo:
                doc.archivo.delete(save=False)
            doc.delete()
            return 204, None
        DocumentoPrecedenteRAG.objects.filter(pk=doc.pk).update(activo=False)
    doc.refresh_from_db()
    return 200, _out(doc)
