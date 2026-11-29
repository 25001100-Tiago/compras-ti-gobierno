from django.contrib import admin
from django.urls import path

from api.administracion import router as router_administracion
from api.auth import router as router_auth
from api.catalogos import router as router_catalogos
from api.endpoints import router as router_expedientes
from api.justificaciones import router as router_justificaciones
from api.rag import router as router_rag
from core.api import api

admin.site.site_header = "Compras TI — Auditoría de Gobernanza"
admin.site.site_title = "Compras TI"

api.add_router("/auth", router_auth)
api.add_router("/", router_administracion)
api.add_router("/", router_catalogos)
api.add_router("/", router_rag)
api.add_router("/", router_justificaciones)
api.add_router("/", router_expedientes)

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", api.urls),
]
