from django.contrib import admin
from django.urls import path

from api.endpoints import router as router_expedientes
from core.api import api

admin.site.site_header = "Compras TI — Auditoría de Gobernanza"
admin.site.site_title = "Compras TI"

api.add_router("/", router_expedientes)

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", api.urls),
]
