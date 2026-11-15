"""Índices para la búsqueda híbrida: HNSW (coseno) sobre embeddings y GIN trigram sobre texto.

Solo aplican en PostgreSQL; en SQLite (modo de prueba rápido) la migración no hace nada.
"""
from django.db import migrations

INDICES = [
    "CREATE INDEX IF NOT EXISTS insumo_embedding_hnsw ON core_catalogoinsumo USING hnsw (embedding vector_cosine_ops)",
    "CREATE INDEX IF NOT EXISTS precedente_embedding_hnsw ON core_documentoprecedenterag USING hnsw (embedding vector_cosine_ops)",
    "CREATE INDEX IF NOT EXISTS insumo_nombre_trgm ON core_catalogoinsumo USING gin (nombre gin_trgm_ops)",
    "CREATE INDEX IF NOT EXISTS insumo_descripcion_trgm ON core_catalogoinsumo USING gin (descripcion_tecnica gin_trgm_ops)",
    "CREATE INDEX IF NOT EXISTS precedente_contenido_trgm ON core_documentoprecedenterag USING gin (contenido_markdown gin_trgm_ops)",
]
ELIMINAR = [
    "DROP INDEX IF EXISTS insumo_embedding_hnsw",
    "DROP INDEX IF EXISTS precedente_embedding_hnsw",
    "DROP INDEX IF EXISTS insumo_nombre_trgm",
    "DROP INDEX IF EXISTS insumo_descripcion_trgm",
    "DROP INDEX IF EXISTS precedente_contenido_trgm",
]


def _ejecutar(sentencias):
    def operacion(apps, schema_editor):
        if schema_editor.connection.vendor != "postgresql":
            return
        for sql in sentencias:
            schema_editor.execute(sql)

    return operacion


class Migration(migrations.Migration):
    dependencies = [("core", "0001_initial")]

    operations = [migrations.RunPython(_ejecutar(INDICES), _ejecutar(ELIMINAR))]
