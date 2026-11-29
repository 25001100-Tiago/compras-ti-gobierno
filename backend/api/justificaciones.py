"""Subflujo de Justificación Técnica de marcas (v2 · Bloque B). Permiso ``justificaciones.gestionar``
(roles ``analista_ti`` y ``directordti``).

- ``GET  /expedientes/{id}/justificacion-tecnica``          anexo vigente, estado y verificación de su sello
- ``PUT  /expedientes/{id}/justificacion-tecnica``          documentar/editar motivo y requisitos neutrales
- ``POST /expedientes/{id}/justificacion-tecnica/aprobar``  aprobar (requisito previo de la firma técnica)

Reglas:
- La marca vive SOLO en este anexo. ``requisitos_neutrales[].requisito_funcional`` no puede nombrar marcas ni
  modelos: es el texto que pasa a la especificación y al dictamen.
- Solo se edita/aprueba antes de la firma técnica (después, el anexo forma parte de lo firmado).
- Segregación de funciones: quien documentó la última versión no la aprueba.
- Cada edición y aprobación se sella en ``BitacoraGobernanza`` (fase ``justificacion_tecnica``) con el
  contenido completo y su ``hash_contenido``, además del usuario, rol y acción.
"""
from __future__ import annotations

from typing import Any, Optional

from django.db import transaction
from django.utils import timezone
from ninja import Router, Schema
from ninja.errors import HttpError

from core.models import (
    BitacoraGobernanza, ExpedienteCompra, JustificacionTecnica, registro_sello_justificacion, sellar_justificacion,
    verificar_sello_justificacion,
)
from core.rbac import ROL_DIRECTOR, auth_jwt, exigir_permiso

router = Router(tags=["justificación técnica"], auth=auth_jwt)

PERMISO = "justificaciones.gestionar"
# La justificación forma parte de lo que se firma: después de la firma técnica no se modifica.
_ESTADOS_EDITABLES = {
    ExpedienteCompra.Estado.EN_PROCESO_AGENTES, ExpedienteCompra.Estado.PENDIENTE_REVISION_DIRECTOR,
    ExpedienteCompra.Estado.ESCAPE_HUMANO, ExpedienteCompra.Estado.OBSERVADO_POR_DIRECTOR,
    ExpedienteCompra.Estado.EN_REVISION,
}


class RequisitoNeutralIn(Schema):
    marca: str
    requisito_funcional: str


class JustificacionIn(Schema):
    motivo_tecnico: str
    categoria_motivo: str
    requisitos_neutrales: list[RequisitoNeutralIn]


class AprobacionIn(Schema):
    observaciones: str = ""


def _usuario(u) -> Optional[dict[str, Any]]:
    return {"id": u.pk, "username": u.username, "nombre_completo": u.nombre_completo} if u else None


def _out(j: JustificacionTecnica) -> dict[str, Any]:
    sello = registro_sello_justificacion(j)
    e = j.expediente
    return {
        "id": j.pk, "expediente_id": e.pk, "codigo_expediente": e.codigo_expediente,
        "estado_expediente": e.estado, "editable": e.estado in _ESTADOS_EDITABLES,
        "estado": j.estado, "estado_display": j.get_estado_display(),
        "marcas_detectadas": j.marcas_detectadas, "motivo_tecnico": j.motivo_tecnico,
        "categoria_motivo": j.categoria_motivo, "requisitos_neutrales": j.requisitos_neutrales,
        "propuesta_por_agente": j.propuesta_por_agente, "version": j.version,
        "actualizado_por": _usuario(j.actualizado_por), "aprobado_por": _usuario(j.aprobado_por),
        "fecha_aprobacion": j.fecha_aprobacion, "hash_contenido": j.hash_contenido(),
        "sello": {"hash_bitacora": sello.hash_actual if sello else None,
                  "paso_numero": sello.paso_numero if sello else None,
                  "accion": (sello.salida_estructurada or {}).get("accion") if sello else None,
                  "verificado": verificar_sello_justificacion(j)},
        "integridad_bitacora": BitacoraGobernanza.verificar_integridad_expediente(e.pk),
    }


def _justificacion(request, expediente_id: int, bloquear: bool = False) -> JustificacionTecnica:
    from api.endpoints import _expediente_visible

    _expediente_visible(request, expediente_id)
    # Con bloqueo no se usa select_related: PostgreSQL no admite FOR UPDATE sobre el lado nulo de un OUTER JOIN.
    qs = (JustificacionTecnica.objects.select_for_update() if bloquear
          else JustificacionTecnica.objects.select_related("expediente", "actualizado_por", "aprobado_por"))
    try:
        return qs.get(expediente_id=expediente_id)
    except JustificacionTecnica.DoesNotExist as exc:
        raise HttpError(404, "El expediente no tiene Justificación Técnica: el oficio no menciona marcas ni "
                             "modelos.") from exc


def _exigir_editable(j: JustificacionTecnica) -> None:
    if j.expediente.estado not in _ESTADOS_EDITABLES:
        raise HttpError(409, f"El expediente está en '{j.expediente.get_estado_display()}': la Justificación "
                             "Técnica solo se modifica o aprueba antes de la firma técnica.")


def _marcas_sin_traduccion(j: JustificacionTecnica) -> list[str]:
    propuestas = [str(r.get("marca", "")).lower() for r in j.requisitos_neutrales or []]
    return sorted({m["marca"] for m in j.marcas_detectadas or []
                   if not any(p and (m["marca"].lower() in p or p in m["marca"].lower()) for p in propuestas)})


def _agente_rol(usuario) -> str:
    return "director_ti" if usuario.rol.codigo == ROL_DIRECTOR else usuario.rol.codigo


@router.get("/expedientes/{expediente_id}/justificacion-tecnica")
def consultar_justificacion(request, expediente_id: int):
    exigir_permiso(request, PERMISO)
    return _out(_justificacion(request, expediente_id))


@router.put("/expedientes/{expediente_id}/justificacion-tecnica")
def editar_justificacion(request, expediente_id: int, datos: JustificacionIn):
    """Documenta (o corrige) el motivo técnico y la traducción neutral de cada marca. Deja la justificación
    ``documentada`` (pendiente de aprobación): cualquier aprobación anterior queda sin efecto."""
    from mcp_server.herramientas import detectar_marcas

    usuario = exigir_permiso(request, PERMISO)
    motivo = datos.motivo_tecnico.strip()
    if len(motivo) < 30:
        raise HttpError(400, "Describa el motivo técnico/operativo de compatibilidad (mín. 30 caracteres).")
    if datos.categoria_motivo not in JustificacionTecnica.CategoriaMotivo.values:
        raise HttpError(400, f"categoria_motivo inválida. Use: {', '.join(JustificacionTecnica.CategoriaMotivo.values)}.")
    requisitos = [{"marca": r.marca.strip(), "requisito_funcional": r.requisito_funcional.strip()}
                  for r in datos.requisitos_neutrales]
    if not requisitos or any(not r["marca"] or len(r["requisito_funcional"]) < 20 for r in requisitos):
        raise HttpError(400, "Indique por cada marca su requisito funcional neutral (mín. 20 caracteres).")
    con_marca = [r["requisito_funcional"] for r in requisitos if detectar_marcas(r["requisito_funcional"])]
    if con_marca:
        raise HttpError(400, "Los requisitos funcionales deben ser neutrales: no pueden nombrar marcas ni modelos "
                             f"({'; '.join(con_marca)}).")
    with transaction.atomic():
        j = _justificacion(request, expediente_id, bloquear=True)
        _exigir_editable(j)
        j.motivo_tecnico, j.categoria_motivo, j.requisitos_neutrales = motivo, datos.categoria_motivo, requisitos
        j.estado = JustificacionTecnica.Estado.DOCUMENTADA
        j.actualizado_por, j.aprobado_por, j.fecha_aprobacion = usuario, None, None
        j.version += 1
        j.save()
        sellar_justificacion(j, agente_rol=_agente_rol(usuario), accion="justificacion_editada", usuario=usuario)
    return _out(j)


@router.post("/expedientes/{expediente_id}/justificacion-tecnica/aprobar")
def aprobar_justificacion(request, expediente_id: int, datos: AprobacionIn):
    """Aprueba la Justificación Técnica (requisito previo de la firma técnica de la especificación)."""
    usuario = exigir_permiso(request, PERMISO)
    with transaction.atomic():
        j = _justificacion(request, expediente_id, bloquear=True)
        _exigir_editable(j)
        if j.estado == JustificacionTecnica.Estado.APROBADA:
            raise HttpError(409, "La Justificación Técnica ya está aprobada.")
        if j.estado == JustificacionTecnica.Estado.PENDIENTE or len(j.motivo_tecnico.strip()) < 20:
            raise HttpError(409, "Falta documentar el motivo técnico: edítela antes de aprobar.")
        faltantes = _marcas_sin_traduccion(j)
        if faltantes:
            raise HttpError(409, f"Marcas sin requisito funcional neutral: {', '.join(faltantes)}.")
        if j.actualizado_por_id == usuario.pk:
            raise HttpError(409, "Segregación de funciones: quien documentó la justificación no puede aprobarla.")
        if not verificar_sello_justificacion(j):
            raise HttpError(409, "La Justificación Técnica no coincide con su sello en la bitácora.")
        j.estado = JustificacionTecnica.Estado.APROBADA
        j.aprobado_por, j.fecha_aprobacion = usuario, timezone.now()
        j.save()
        sellar_justificacion(j, agente_rol=_agente_rol(usuario), accion="justificacion_aprobada", usuario=usuario,
                             extra={"observaciones": datos.observaciones.strip()})
    j.expediente.refresh_from_db()
    return _out(j)


def resumen_para_expediente(expediente: ExpedienteCompra) -> Optional[dict[str, Any]]:
    """Resumen del anexo para el detalle del expediente (None si el oficio no menciona marcas)."""
    j = JustificacionTecnica.objects.filter(expediente=expediente).first()
    if j is None:
        return None
    return {"id": j.pk, "estado": j.estado, "estado_display": j.get_estado_display(),
            "marcas_detectadas": [m.get("marca") for m in j.marcas_detectadas or []],
            "sellada": verificar_sello_justificacion(j),
            "url": f"/api/expedientes/{expediente.pk}/justificacion-tecnica"}
