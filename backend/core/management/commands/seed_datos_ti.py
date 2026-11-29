"""Carga idempotente del catálogo de insumos TI y de los documentos precedentes para RAG."""
from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction

from core.datos_semilla import INSUMOS, PRECEDENTES
from core.embeddings import generar_embedding
from core.models import CatalogoInsumo, DocumentoPrecedenteRAG, Rol, Usuario
from core.rag import indexar_documento
from core.rbac import sembrar_roles_y_usuarios


class Command(BaseCommand):
    help = ("Carga (idempotente) insumos del Catálogo Nacional de Insumos de TI, precedentes RAG y los 5 roles "
            "base con un usuario de prueba por rol.")

    @transaction.atomic
    def handle(self, *args, **options):
        creados_i = actualizados_i = 0
        for datos in INSUMOS:
            texto = f"{datos['nombre']}. {datos['descripcion_tecnica']}"
            _, creado = CatalogoInsumo.objects.update_or_create(
                codigo_insumo=datos["codigo_insumo"],
                defaults={
                    "nombre": datos["nombre"],
                    "renglon_presupuestario": datos["renglon_presupuestario"],
                    "area_tecnica": datos["area_tecnica"],
                    "categoria_compra": datos["categoria_compra"],
                    "descripcion_tecnica": datos["descripcion_tecnica"],
                    "atributos_obligatorios": datos["atributos_obligatorios"],
                    "embedding": generar_embedding(texto),
                },
            )
            creados_i += int(creado)
            actualizados_i += int(not creado)

        creados_p = actualizados_p = 0
        for datos in PRECEDENTES:
            doc, creado = DocumentoPrecedenteRAG.objects.update_or_create(
                titulo=datos["titulo"],
                defaults={
                    "tipo_documento": datos["tipo_documento"],
                    "area_tecnica": datos["area_tecnica"],
                    "contenido_markdown": datos["contenido_markdown"],
                    "metadatos": datos["metadatos"],
                    "version": datos.get("version", "1.0"),
                    "activo": True,
                },
            )
            indexar_documento(doc)  # fragmentos + vectores en el índice
            creados_p += int(creado)
            actualizados_p += int(not creado)

        rbac = sembrar_roles_y_usuarios(Rol, Usuario)
        self.stdout.write(
            f"RBAC: {rbac['roles_creados']} roles y {rbac['usuarios_creados']} usuarios de prueba creados "
            f"(total {Rol.objects.count()} roles, {Usuario.objects.count()} usuarios)."
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Insumos: {creados_i} creados, {actualizados_i} actualizados "
                f"(total {CatalogoInsumo.objects.count()}). "
                f"Precedentes RAG: {creados_p} creados, {actualizados_p} actualizados "
                f"(total {DocumentoPrecedenteRAG.objects.count()})."
            )
        )
