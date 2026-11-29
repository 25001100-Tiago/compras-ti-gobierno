"""Migración de datos v2 (PostgreSQL y SQLite):

1. Siembra los 5 roles base y un usuario de prueba por rol (idempotente; ver ``core.rbac``).
2. Asigna ``categoria_compra`` a los insumos existentes que no la tengan.
"""
from django.db import migrations


def sembrar(apps, schema_editor):
    from core.datos_semilla import CATEGORIA_POR_AREA, CATEGORIA_POR_CODIGO
    from core.rbac import sembrar_roles_y_usuarios

    sembrar_roles_y_usuarios(apps.get_model("core", "Rol"), apps.get_model("core", "Usuario"))

    CatalogoInsumo = apps.get_model("core", "CatalogoInsumo")
    for insumo in CatalogoInsumo.objects.filter(categoria_compra=""):
        insumo.categoria_compra = (CATEGORIA_POR_CODIGO.get(insumo.codigo_insumo)
                                   or CATEGORIA_POR_AREA.get(insumo.area_tecnica, "equipo_computo"))
        insumo.save(update_fields=["categoria_compra"])


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0004_rbac_firma_vobo_categorias"),
    ]

    operations = [
        migrations.RunPython(sembrar, migrations.RunPython.noop),
    ]
