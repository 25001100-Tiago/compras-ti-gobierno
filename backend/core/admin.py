from django.contrib import admin

from .models import (
    BitacoraGobernanza,
    CatalogoInsumo,
    DocumentoPrecedenteRAG,
    EvaluacionOferta,
    ExpedienteCompra,
    FragmentoDocumentoRAG,
    JustificacionTecnica,
    Rol,
    Usuario,
)


@admin.register(Rol)
class RolAdmin(admin.ModelAdmin):
    list_display = ("codigo", "nombre", "es_sistema")
    readonly_fields = ("es_sistema",)


@admin.register(Usuario)
class UsuarioAdmin(admin.ModelAdmin):
    """Las contraseñas se gestionan por la API (``PUT /api/usuarios/{id}``); aquí no se muestran."""

    list_display = ("username", "nombre_completo", "rol", "activo", "ultimo_acceso")
    list_filter = ("rol", "activo")
    search_fields = ("username", "nombre_completo", "email")
    exclude = ("password",)
    readonly_fields = ("ultimo_acceso",)


@admin.register(CatalogoInsumo)
class CatalogoInsumoAdmin(admin.ModelAdmin):
    list_display = ("codigo_insumo", "nombre", "renglon_presupuestario", "area_tecnica", "categoria_compra", "activo")
    list_filter = ("area_tecnica", "categoria_compra", "activo", "renglon_presupuestario")
    search_fields = ("codigo_insumo", "nombre", "descripcion_tecnica")
    exclude = ("embedding",)


@admin.register(DocumentoPrecedenteRAG)
class DocumentoPrecedenteRAGAdmin(admin.ModelAdmin):
    """Solo consulta: el ABC con indexación de vectores se hace por ``/api/rag/documentos``."""

    list_display = ("titulo", "tipo_documento", "area_tecnica", "version", "estado_indexacion", "activo")
    list_filter = ("tipo_documento", "area_tecnica", "estado_indexacion", "activo")
    search_fields = ("titulo", "contenido_markdown")
    exclude = ("embedding",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(FragmentoDocumentoRAG)
class FragmentoDocumentoRAGAdmin(admin.ModelAdmin):
    list_display = ("documento", "numero", "pagina")
    list_filter = ("documento__tipo_documento",)
    exclude = ("embedding",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(JustificacionTecnica)
class JustificacionTecnicaAdmin(admin.ModelAdmin):
    """Solo consulta: el anexo se edita y aprueba por la API para quedar sellado en la bitácora."""

    list_display = ("expediente", "estado", "categoria_motivo", "version", "aprobado_por", "fecha_aprobacion")
    list_filter = ("estado", "categoria_motivo")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class EvaluacionOfertaInline(admin.TabularInline):
    model = EvaluacionOferta
    extra = 0
    fields = ("nombre_proveedor", "nit_proveedor", "monto_ofertado_gtq", "dictamen_binario", "aprobado_por_director")
    readonly_fields = ("dictamen_binario",)


@admin.register(ExpedienteCompra)
class ExpedienteCompraAdmin(admin.ModelAdmin):
    list_display = (
        "codigo_expediente", "unidad_requirente", "area_tecnica", "estado",
        "salida_de_escape_activa", "aprobado_por_director",
    )
    list_filter = ("estado", "area_tecnica", "salida_de_escape_activa", "aprobado_por_director")
    search_fields = ("codigo_expediente", "unidad_requirente")
    inlines = [EvaluacionOfertaInline]
    readonly_fields = ("hash_firma_director", "fecha_firma_director")


@admin.register(EvaluacionOferta)
class EvaluacionOfertaAdmin(admin.ModelAdmin):
    list_display = ("expediente", "nombre_proveedor", "nit_proveedor", "monto_ofertado_gtq", "dictamen_binario")
    list_filter = ("dictamen_binario", "salida_de_escape_activa", "aprobado_por_director")
    search_fields = ("nombre_proveedor", "nit_proveedor", "expediente__codigo_expediente")
    readonly_fields = ("dictamen_binario", "hash_dictamen_final")


@admin.register(BitacoraGobernanza)
class BitacoraGobernanzaAdmin(admin.ModelAdmin):
    """Vista de solo lectura: la bitácora es append-only."""

    list_display = ("expediente", "paso_numero", "agente_rol", "fase", "modelo_llm", "hash_corto", "creado_en")
    list_filter = ("agente_rol", "fase", "modelo_llm")
    search_fields = ("expediente__codigo_expediente", "hash_actual")

    @admin.display(description="hash")
    def hash_corto(self, obj: BitacoraGobernanza) -> str:
        return obj.hash_actual[:16]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
