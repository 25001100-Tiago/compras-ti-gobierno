"""API REST (Django Ninja)."""
from __future__ import annotations

from django.db import connection
from ninja import NinjaAPI, Schema

from .models import CatalogoInsumo, DocumentoPrecedenteRAG

api = NinjaAPI(
    title="Compras TI Gobierno",
    version="0.1.0",
    description="Especificaciones técnicas y dictámenes de evaluación de ofertas con gobernanza.",
)


class HealthOut(Schema):
    status: str
    base_datos: str
    insumos: int
    precedentes: int
    precedentes_especificacion: int
    precedentes_dictamen: int


@api.get("/health", response=HealthOut, tags=["sistema"])
def health(request):
    return {
        "status": "ok",
        "base_datos": connection.vendor,
        "insumos": CatalogoInsumo.objects.count(),
        "precedentes": DocumentoPrecedenteRAG.objects.count(),
        "precedentes_especificacion": DocumentoPrecedenteRAG.objects.filter(
            tipo_documento="plantilla_especificacion").count(),
        "precedentes_dictamen": DocumentoPrecedenteRAG.objects.filter(tipo_documento="plantilla_dictamen").count(),
    }
