"""Indexación de la base de conocimiento RAG (v2): fragmentación, vectorización y purga.

- :func:`fragmentar_markdown` divide el texto (con marcadores ``<!-- pagina N -->`` del extractor) en
  fragmentos de ~``TAMANO_FRAGMENTO`` caracteres que respetan párrafos, con solapamiento y número de página.
- :func:`indexar_documento` reemplaza atómicamente los vectores del documento (``FragmentoDocumentoRAG``)
  con metadatos ``documento_id``, ``tipo_documento``, … y deja ``estado_indexacion = indexado``.
- :func:`purgar_vectores` elimina todos los vectores del documento (baja) y lo marca ``purgado``.

Los embeddings son los deterministas de :mod:`core.embeddings` (384 dims, mismo índice pgvector).
"""
from __future__ import annotations

import re

from django.db import transaction
from django.utils import timezone

from .embeddings import generar_embedding
from .models import DocumentoPrecedenteRAG, FragmentoDocumentoRAG

TAMANO_FRAGMENTO = 900
SOLAPAMIENTO = 150
MINIMO_FRAGMENTO = 40
_MARCADOR_PAGINA = re.compile(r"<!--\s*pagina\s+(\d+)\s*-->", re.IGNORECASE)


def _paginas(texto: str) -> list[tuple[int | None, str]]:
    partes = _MARCADOR_PAGINA.split(texto or "")
    if len(partes) == 1:
        return [(None, texto or "")]
    paginas = [(None, partes[0])] if partes[0].strip() else []
    paginas += [(int(partes[i]), partes[i + 1]) for i in range(1, len(partes), 2)]
    return paginas


def _trozos_largos(parrafo: str) -> list[str]:
    """Un párrafo mayor que el tamaño máximo se corta por oraciones (o por longitud, en último caso)."""
    if len(parrafo) <= TAMANO_FRAGMENTO:
        return [parrafo]
    trozos, actual = [], ""
    for oracion in re.split(r"(?<=[.;:])\s+", parrafo):
        while len(oracion) > TAMANO_FRAGMENTO:
            trozos.append(oracion[:TAMANO_FRAGMENTO])
            oracion = oracion[TAMANO_FRAGMENTO - SOLAPAMIENTO:]
        if actual and len(actual) + len(oracion) + 1 > TAMANO_FRAGMENTO:
            trozos.append(actual)
            actual = ""
        actual = f"{actual} {oracion}".strip()
    if actual:
        trozos.append(actual)
    return trozos


def fragmentar_markdown(texto: str) -> list[dict]:
    """``[{numero, pagina, contenido}]``: fragmentos por página que agrupan párrafos hasta el tamaño máximo,
    repitiendo el final del fragmento anterior (solapamiento) para no perder contexto en los cortes."""
    fragmentos: list[dict] = []
    for pagina, contenido in _paginas(texto):
        parrafos = [p.strip() for p in re.split(r"\n\s*\n", contenido) if p.strip()]
        actual = ""
        for parrafo in (t for p in parrafos for t in _trozos_largos(p)):
            if actual and len(actual) + len(parrafo) + 2 > TAMANO_FRAGMENTO:
                fragmentos.append({"pagina": pagina, "contenido": actual})
                cola = actual[-SOLAPAMIENTO:]
                actual = cola[cola.find(" ") + 1:] if " " in cola else ""
            actual = f"{actual}\n\n{parrafo}".strip()
        if actual:
            fragmentos.append({"pagina": pagina, "contenido": actual})
    utiles = [f for f in fragmentos if len(f["contenido"]) >= MINIMO_FRAGMENTO] or fragmentos[:1]
    return [{"numero": i, **f} for i, f in enumerate(utiles, start=1)]


def metadatos_fragmento(documento: DocumentoPrecedenteRAG) -> dict:
    return {"documento_id": documento.pk, "tipo_documento": documento.tipo_documento,
            "area_tecnica": documento.area_tecnica, "titulo": documento.titulo, "version": documento.version,
            "nombre_archivo": documento.nombre_archivo}


def indexar_documento(documento: DocumentoPrecedenteRAG) -> int:
    """Re-indexa el documento: borra sus vectores anteriores e inserta los nuevos. Devuelve el total.

    Un documento inactivo no se indexa (sus vectores se purgan).
    """
    if not documento.activo:
        purgar_vectores(documento)
        return 0
    fragmentos = fragmentar_markdown(documento.contenido_markdown)
    if not fragmentos:
        raise ValueError("El documento no tiene texto indexable.")
    metadatos = metadatos_fragmento(documento)
    with transaction.atomic():
        FragmentoDocumentoRAG.objects.filter(documento=documento).delete()
        FragmentoDocumentoRAG.objects.bulk_create([
            FragmentoDocumentoRAG(documento=documento, numero=f["numero"], pagina=f["pagina"],
                                  contenido=f["contenido"], embedding=generar_embedding(f["contenido"]),
                                  metadatos={**metadatos, "numero": f["numero"], "pagina": f["pagina"]})
            for f in fragmentos
        ])
        documento.embedding = generar_embedding(f"{documento.titulo}\n{documento.contenido_markdown}")
        documento.estado_indexacion = DocumentoPrecedenteRAG.EstadoIndexacion.INDEXADO
        documento.fecha_indexacion = timezone.now()
        DocumentoPrecedenteRAG.objects.filter(pk=documento.pk).update(
            embedding=documento.embedding, estado_indexacion=documento.estado_indexacion,
            fecha_indexacion=documento.fecha_indexacion)
    return len(fragmentos)


def purgar_vectores(documento: DocumentoPrecedenteRAG) -> int:
    """Elimina todos los vectores del documento del índice y lo marca ``purgado``. Devuelve cuántos borró."""
    with transaction.atomic():
        borrados, _ = FragmentoDocumentoRAG.objects.filter(documento=documento).delete()
        documento.embedding = None
        documento.estado_indexacion = DocumentoPrecedenteRAG.EstadoIndexacion.PURGADO
        documento.fecha_indexacion = None
        if documento.pk:
            DocumentoPrecedenteRAG.objects.filter(pk=documento.pk).update(
                embedding=None, estado_indexacion=documento.estado_indexacion, fecha_indexacion=None)
    return borrados
