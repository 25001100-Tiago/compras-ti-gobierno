"""v2 · Bloque B — datos del índice vectorial RAG y permiso de justificaciones técnicas del Director.

1. PostgreSQL: índice HNSW (coseno) y GIN trigram sobre los fragmentos, para la búsqueda híbrida.
2. Tipos heredados: ``especificacion`` → ``plantilla_especificacion`` y ``dictamen`` → ``plantilla_dictamen``.
3. Indexa (fragmentos + vectores) los documentos existentes y los marca ``indexado``.
4. El rol ``directordti`` recibe ``justificaciones.gestionar`` (revisa y aprueba justificaciones de marcas).
"""
from django.db import migrations
from django.utils import timezone

ALIAS = {"especificacion": "plantilla_especificacion", "dictamen": "plantilla_dictamen"}
INDICES = [
    "CREATE INDEX IF NOT EXISTS fragmento_rag_embedding_hnsw ON core_fragmentodocumentorag "
    "USING hnsw (embedding vector_cosine_ops)",
    "CREATE INDEX IF NOT EXISTS fragmento_rag_contenido_trgm ON core_fragmentodocumentorag "
    "USING gin (contenido gin_trgm_ops)",
]
ELIMINAR = ["DROP INDEX IF EXISTS fragmento_rag_embedding_hnsw", "DROP INDEX IF EXISTS fragmento_rag_contenido_trgm"]


def migrar_documentos(apps, schema_editor):
    from core.embeddings import generar_embedding
    from core.rag import fragmentar_markdown

    Documento = apps.get_model("core", "DocumentoPrecedenteRAG")
    Fragmento = apps.get_model("core", "FragmentoDocumentoRAG")
    for doc in Documento.objects.all():
        doc.tipo_documento = ALIAS.get(doc.tipo_documento, doc.tipo_documento)
        Fragmento.objects.filter(documento=doc).delete()
        metadatos = {"documento_id": doc.pk, "tipo_documento": doc.tipo_documento, "area_tecnica": doc.area_tecnica,
                     "titulo": doc.titulo, "version": doc.version, "nombre_archivo": doc.nombre_archivo}
        Fragmento.objects.bulk_create([
            Fragmento(documento=doc, numero=f["numero"], pagina=f["pagina"], contenido=f["contenido"],
                      embedding=generar_embedding(f["contenido"]),
                      metadatos={**metadatos, "numero": f["numero"], "pagina": f["pagina"]})
            for f in fragmentar_markdown(doc.contenido_markdown)
        ])
        doc.embedding = generar_embedding(f"{doc.titulo}\n{doc.contenido_markdown}")
        doc.estado_indexacion = "indexado"
        doc.fecha_indexacion = timezone.now()
        doc.save()


def revertir_tipos(apps, schema_editor):
    Documento = apps.get_model("core", "DocumentoPrecedenteRAG")
    inverso = {v: k for k, v in ALIAS.items()}
    for doc in Documento.objects.all():
        if doc.tipo_documento in inverso:
            doc.tipo_documento = inverso[doc.tipo_documento]
            doc.save(update_fields=["tipo_documento"])


def _sql(sentencias):
    def operacion(apps, schema_editor):
        if schema_editor.connection.vendor != "postgresql":
            return
        for sql in sentencias:
            schema_editor.execute(sql)

    return operacion


def permiso_director(apps, schema_editor):
    Rol = apps.get_model("core", "Rol")
    for rol in Rol.objects.filter(codigo="directordti"):
        if "justificaciones.gestionar" not in (rol.permisos or []):
            rol.permisos = list(rol.permisos or []) + ["justificaciones.gestionar"]
            rol.save(update_fields=["permisos"])


class Migration(migrations.Migration):
    dependencies = [("core", "0006_rag_vectorial_justificacion_tecnica")]

    # Índices ANTES de insertar fragmentos: PostgreSQL no admite CREATE INDEX sobre una tabla con eventos de
    # trigger (FK diferidas) pendientes en la misma transacción.
    operations = [
        migrations.RunPython(_sql(INDICES), _sql(ELIMINAR)),
        migrations.RunPython(migrar_documentos, revertir_tipos),
        migrations.RunPython(permiso_director, migrations.RunPython.noop),
    ]
