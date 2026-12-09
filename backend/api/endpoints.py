"""API REST de expedientes (Django Ninja): carga de documentos, monitoreo en vivo (SSE), bitácora y
gobernanza humana del Director de TI con descarga del .docx oficial.

Rutas (prefijo ``/api``):

- ``POST /expedientes``                              oficio (PDF/DOCX/TXT o texto) → evento Kafka del flujo de Especificación
- ``POST /ofertas``                                  oferta de proveedor sobre especificación aprobada → flujo de Dictamen
- ``GET  /expedientes`` · ``GET /expedientes/{id}``  consulta (``?bandeja=true`` = pendientes del Director)
- ``GET  /expedientes/{id}/bitacora``                bitácora con hashes SHA-256 e integridad
- ``GET  /expedientes/{id}/bitacora/exportar``       exportación de la cadena SHA-256 (auditor, admin; json|txt)
- ``GET  /expedientes/{id}/stream``                  Server-Sent Events: paso de cada agente en vivo
- ``POST /expedientes/{id}/revision-director``       dictámenes y solicitudes de corrección (JWT ``directordti`` +
                                                     cabecera X-Director-Token); aprobar la especificación
                                                     equivale al Vo.Bo. y exige la firma técnica previa
- ``POST /expedientes/{id}/firmar``                  v2 · firma técnica (solo ``analista_ti``) → ``pendiente_visto_bueno``
- ``POST /expedientes/{id}/visto-bueno``             v2 · Vo.Bo. (solo ``directordti``) → ``aprobado`` / ``en_revision``
- ``PUT  /expedientes/{id}/insumo``                  v2 · el analista selecciona (o retira, si es opcional) el código
- ``GET  /expedientes/{id}/especificacion.docx``     Word oficial (solo aprobado)
- ``GET  /ofertas/{id}/dictamen.docx``               Word oficial del dictamen (solo aprobado)

Todas las rutas exigen ``Authorization: Bearer <jwt>`` (``POST /api/auth/login``). El SSE y las descargas
aceptan además ``?token=`` porque ``EventSource`` y los enlaces no pueden enviar cabeceras.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import tempfile
import time
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Optional

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from ninja import File, Form, Router, Schema
from ninja.errors import HttpError
from ninja.files import UploadedFile

from core.eventos import (
    EVENTO_EVALUAR_OFERTA, EVENTO_EXPEDIENTE_RECIBIDO, EVENTO_GENERAR_ESPECIFICACION, publicar_evento,
)
from core.models import (
    HASH_GENESIS, BitacoraGobernanza, CatalogoInsumo, EvaluacionOferta, ExpedienteCompra, Usuario, _json_canonico,
    calcular_hash_bitacora, hash_borrador_especificacion,
    motivo_justificacion_no_aprobada, motivo_sin_firma_tecnica, registrar_paso_bitacora,
)
from core.rbac import ROL_ADMIN, ROL_ANALISTA, ROL_AUDITOR, ROL_DIRECTOR, auth_jwt, auth_jwt_query, exigir_permiso, exigir_rol

logger = logging.getLogger(__name__)
router = Router(tags=["expedientes"], auth=auth_jwt)

EXTENSIONES = {".pdf", ".docx", ".txt", ".md"}
TIPO_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# Fases del monitor (frontend): 1 Inicio/Clasificación · 2 Expertos · 3 Cumplimiento normativo · 4 Documento final
_FASE_3 = {"agente_gestor_insumos", "agente_auditor_compras", "agente_evaluador_ofertas", "agente_revisor_final"}


def fase_ui(agente_rol: str) -> int:
    if agente_rol in {"orquestador", "agente_orquestador", "agente_justificacion_tecnica"}:
        return 1
    if agente_rol.startswith("agente_experto_"):
        return 2
    if agente_rol in _FASE_3:
        return 3
    return 4  # director_ti, salida_de_escape


# =========================================================================== serialización
def _paso(reg: BitacoraGobernanza) -> dict[str, Any]:
    salida = reg.salida_estructurada or {}
    return {
        "paso_numero": reg.paso_numero, "agente_rol": reg.agente_rol, "fase": reg.fase,
        "fase_ui": fase_ui(reg.agente_rol), "oferta_id": reg.evaluacion_oferta_id,
        "modelo_llm": reg.modelo_llm, "tokens_entrada": reg.tokens_entrada, "tokens_salida": reg.tokens_salida,
        "latencia_ms": reg.latencia_ms, "hash_previo": reg.hash_previo, "hash_actual": reg.hash_actual,
        "salida_de_escape": bool(salida.get("salida_de_escape")), "motivo_escape": salida.get("motivo_escape"),
        "entrada_resumen": reg.entrada_resumen, "salida_estructurada": salida, "creado_en": reg.creado_en,
    }


def _oferta(o: EvaluacionOferta) -> dict[str, Any]:
    descargable = o.aprobado_por_director and bool(o.hash_dictamen_final) and not o.salida_de_escape_activa
    return {
        "id": o.pk, "nombre_proveedor": o.nombre_proveedor, "nit_proveedor": o.nit_proveedor,
        "monto_ofertado_gtq": str(o.monto_ofertado_gtq), "dictamen_binario": o.dictamen_binario,
        "dictamen_display": o.get_dictamen_binario_display(), "matriz_evaluacion": o.matriz_evaluacion_json,
        "salida_de_escape_activa": o.salida_de_escape_activa, "motivo_salida_escape": o.motivo_salida_escape,
        "aprobado_por_director": o.aprobado_por_director, "hash_dictamen_final": o.hash_dictamen_final,
        "pendiente_director": bool(o.hash_dictamen_final) and not o.aprobado_por_director and not o.salida_de_escape_activa,
        "url_dictamen_docx": f"/api/ofertas/{o.pk}/dictamen.docx" if descargable else None,
        "creado_en": o.creado_en,
    }


def _usuario_breve(u: Optional[Usuario]) -> Optional[dict[str, Any]]:
    return {"id": u.pk, "username": u.username, "nombre_completo": u.nombre_completo} if u else None


def _expediente(e: ExpedienteCompra, completo: bool = False) -> dict[str, Any]:
    ofertas = list(e.ofertas.all())
    datos: dict[str, Any] = {
        "id": e.pk, "codigo_expediente": e.codigo_expediente, "unidad_requirente": e.unidad_requirente,
        "estado": e.estado, "estado_display": e.get_estado_display(), "area_tecnica": e.area_tecnica,
        "categoria_compra": e.categoria_compra, "codigo_insumo_obligatorio": e.codigo_insumo_obligatorio,
        "salida_de_escape_activa": e.salida_de_escape_activa, "motivo_salida_escape": e.motivo_salida_escape,
        "aprobado_por_director": e.aprobado_por_director, "fecha_firma_director": e.fecha_firma_director,
        "hash_firma_director": e.hash_firma_director, "creado_en": e.creado_en, "actualizado_en": e.actualizado_en,
        "creado_por": _usuario_breve(e.creado_por),
        "firmado_por": _usuario_breve(e.firmado_por), "fecha_firma": e.fecha_firma, "hash_firma": e.hash_firma,
        "visto_bueno_por": _usuario_breve(e.visto_bueno_por), "fecha_visto_bueno": e.fecha_visto_bueno,
        "observaciones_visto_bueno": e.observaciones_visto_bueno,
        "titulo": (e.borrador_especificacion_json or {}).get("titulo", ""),
        "ofertas_total": len(ofertas),
        "ofertas_pendientes_director": sum(1 for o in ofertas if _oferta(o)["pendiente_director"]),
        "ofertas_en_escape": sum(1 for o in ofertas if o.salida_de_escape_activa),
    }
    if completo:
        from api.justificaciones import resumen_para_expediente

        insumo = e.insumo_asignado
        datos |= {
            "justificacion_tecnica": resumen_para_expediente(e),
            "oficio_solicitud_texto": e.oficio_solicitud_texto,
            "borrador_especificacion": e.borrador_especificacion_json,
            "insumo": {"codigo_insumo": insumo.codigo_insumo, "nombre": insumo.nombre,
                       "renglon_presupuestario": insumo.renglon_presupuestario} if insumo else None,
            "auditoria_antisesgo_aprobada": e.auditoria_antisesgo_aprobada,
            "observaciones_antisesgo": e.observaciones_antisesgo,
            "ofertas": [_oferta(o) for o in ofertas],
            "integridad_bitacora": BitacoraGobernanza.verificar_integridad_expediente(e.pk),
            "url_especificacion_docx": f"/api/expedientes/{e.pk}/especificacion.docx" if e.aprobado_por_director else None,
        }
    return datos


_ESTADOS_BANDEJA = {ExpedienteCompra.Estado.PENDIENTE_REVISION_DIRECTOR, ExpedienteCompra.Estado.ESCAPE_HUMANO,
                    ExpedienteCompra.Estado.PENDIENTE_VISTO_BUENO}


def _en_bandeja(datos: dict[str, Any]) -> bool:
    return (datos["estado"] in _ESTADOS_BANDEJA
            or datos["ofertas_pendientes_director"] > 0 or datos["ofertas_en_escape"] > 0)


# =========================================================================== RBAC: visibilidad
_RELACIONADOS = ("insumo_asignado", "creado_por", "firmado_por", "visto_bueno_por")


def _expedientes_visibles(request, qs=None):
    """Todos (``expedientes.ver_todos``) o solo los creados por el usuario (``expedientes.ver_propios``)."""
    usuario = request.auth
    qs = qs if qs is not None else ExpedienteCompra.objects.all()
    if usuario.tiene_permiso("expedientes.ver_todos"):
        return qs
    if usuario.tiene_permiso("expedientes.ver_propios"):
        return qs.filter(creado_por=usuario)
    raise HttpError(403, f"El rol '{usuario.rol.codigo}' no puede consultar expedientes.")


def _expediente_visible(request, expediente_id: int, qs=None) -> ExpedienteCompra:
    # Un expediente ajeno responde 404 (no se revela su existencia).
    return get_object_or_404(_expedientes_visibles(request, qs), pk=expediente_id)


# =========================================================================== utilidades
def _texto_de_archivo(archivo: UploadedFile, extensiones: set[str] = EXTENSIONES) -> str:
    """Extrae texto Markdown con marcadores de página (PDF/DOCX) o lee texto plano / Markdown."""
    from documentos.extractor import extraer_documento

    extension = Path(archivo.name or "").suffix.lower()
    if extension not in extensiones:
        raise HttpError(400, f"Formato no admitido '{extension or archivo.name}'. Use "
                             f"{', '.join(sorted(e.lstrip('.').upper() for e in extensiones))} "
                             "(los .doc antiguos deben convertirse a .docx).")
    if archivo.size > settings.MAX_TAMANO_ARCHIVO_MB * 1024 * 1024:
        raise HttpError(413, f"El archivo supera {settings.MAX_TAMANO_ARCHIVO_MB} MB.")
    try:
        if extension in {".txt", ".md", ".markdown"}:
            return archivo.read().decode("utf-8", errors="replace")
        with tempfile.NamedTemporaryFile(suffix=extension) as tmp:
            for bloque in archivo.chunks():
                tmp.write(bloque)
            tmp.flush()
            return extraer_documento(tmp.name).markdown()
    except HttpError:
        raise
    except Exception as exc:
        logger.exception("Error al extraer %s", archivo.name)
        raise HttpError(422, f"No fue posible leer el documento: {exc}") from exc
    finally:
        archivo.seek(0)


def _publicar(evento: dict[str, Any]) -> bool:
    """Publica el comando en Kafka; si el bus falla, el expediente queda registrado y se informa al cliente."""
    try:
        publicar_evento(evento)
        return True
    except Exception:
        logger.exception("No se pudo publicar el evento %s", evento.get("tipo"))
        return False


def _verificar_director(request) -> None:
    esperado = settings.DIRECTOR_TOKEN
    if not esperado:
        raise HttpError(503, "La firma del Director no está habilitada: configure DIRECTOR_TOKEN en .env.")
    recibido = request.headers.get("X-Director-Token", "")
    if not hmac.compare_digest(recibido.encode(), esperado.encode()):
        raise HttpError(403, "Clave de firma del Director de TI inválida.")


def _docx(contenido: bytes, nombre: str) -> HttpResponse:
    respuesta = HttpResponse(contenido, content_type=TIPO_DOCX)
    respuesta["Content-Disposition"] = f'attachment; filename="{nombre}"'
    return respuesta


# =========================================================================== esquemas
class ProcesoCreadoOut(Schema):
    expediente_id: int
    oferta_id: Optional[int] = None
    codigo_expediente: str
    estado: str
    evento_publicado: bool
    caracteres_extraidos: int
    url_stream: str


class RevisionDirectorIn(Schema):
    accion: Literal["aprobar_y_firmar", "solicitar_correccion"]
    nombre_director: str
    observaciones: str = ""
    oferta_id: Optional[int] = None


class RevisionDirectorOut(Schema):
    expediente_id: int
    oferta_id: Optional[int]
    accion: str
    estado: str
    hash_bitacora: str
    hash_firma_director: str
    integridad_bitacora: bool
    evento_publicado: bool
    url_descarga: Optional[str]


# =========================================================================== 1. oficio → especificación
@router.post("/expedientes", response={202: ProcesoCreadoOut})
def crear_expediente(
    request,
    unidad_requirente: str = Form(...),
    texto_oficio: str = Form(""),
    codigo_expediente: str = Form(""),
    archivo: Optional[UploadedFile] = File(None),
):
    """Sube el oficio de solicitud (PDF/Word/texto) y dispara el flujo de Especificación Técnica en Kafka."""
    usuario = exigir_permiso(request, "expedientes.crear")
    texto = _texto_de_archivo(archivo) if archivo else texto_oficio
    if len(texto.strip()) < 20:
        raise HttpError(400, "El oficio está vacío o es demasiado corto: adjunte el documento o escriba el texto.")
    codigo = codigo_expediente.strip() or f"EXP-{timezone.now():%Y}-{uuid.uuid4().hex[:6].upper()}"
    if ExpedienteCompra.objects.filter(codigo_expediente=codigo).exists():
        raise HttpError(409, f"Ya existe el expediente {codigo}.")
    with transaction.atomic():
        expediente = ExpedienteCompra(codigo_expediente=codigo, unidad_requirente=unidad_requirente.strip(),
                                      oficio_solicitud_texto=texto, creado_por=usuario)
        if archivo:
            expediente.archivo_oficio.save(archivo.name, archivo, save=False)
        expediente.save()
    publicado = _publicar({"tipo": EVENTO_EXPEDIENTE_RECIBIDO, "expediente_id": expediente.pk})
    return 202, {"expediente_id": expediente.pk, "codigo_expediente": codigo, "estado": expediente.estado,
                 "evento_publicado": publicado, "caracteres_extraidos": len(texto),
                 "url_stream": f"/api/expedientes/{expediente.pk}/stream"}


# =========================================================================== 2. oferta → dictamen
@router.post("/ofertas", response={202: ProcesoCreadoOut})
def crear_oferta(
    request,
    expediente_id: int = Form(...),
    nombre_proveedor: str = Form(...),
    nit_proveedor: str = Form(...),
    monto_ofertado_gtq: Decimal = Form(...),
    texto_oferta: str = Form(""),
    archivo: Optional[UploadedFile] = File(None),
):
    """Sube la oferta de un proveedor sobre una especificación APROBADA y dispara el flujo de Dictamen."""
    exigir_permiso(request, "expedientes.procesar")
    expediente = _expediente_visible(request, expediente_id)
    if not expediente.aprobado_por_director:
        raise HttpError(409, "La especificación del expediente aún no está aprobada y firmada por el Director de TI.")
    texto = _texto_de_archivo(archivo) if archivo else texto_oferta
    if len(texto.strip()) < 20:
        raise HttpError(400, "La oferta está vacía: adjunte el documento del proveedor.")
    with transaction.atomic():
        oferta = EvaluacionOferta(expediente=expediente, nombre_proveedor=nombre_proveedor.strip(),
                                  nit_proveedor=nit_proveedor.strip(), monto_ofertado_gtq=monto_ofertado_gtq,
                                  texto_oferta_extraido=texto)
        if archivo:
            oferta.archivo_oferta.save(archivo.name, archivo, save=False)
        oferta.save()
    publicado = _publicar({"tipo": EVENTO_EVALUAR_OFERTA, "oferta_id": oferta.pk, "expediente_id": expediente.pk})
    return 202, {"expediente_id": expediente.pk, "oferta_id": oferta.pk, "codigo_expediente": expediente.codigo_expediente,
                 "estado": expediente.estado, "evento_publicado": publicado, "caracteres_extraidos": len(texto),
                 "url_stream": f"/api/expedientes/{expediente.pk}/stream"}


# =========================================================================== 3. consulta, bitácora y SSE
@router.get("/expedientes")
def listar_expedientes(request, bandeja: bool = False, aprobados: bool = False, limite: int = 100):
    qs = _expedientes_visibles(request, ExpedienteCompra.objects.select_related(*_RELACIONADOS)
                               .prefetch_related("ofertas"))
    if aprobados:
        qs = qs.filter(aprobado_por_director=True)
    datos = [_expediente(e) for e in qs[: max(1, min(limite, 500))]]
    return [d for d in datos if _en_bandeja(d)] if bandeja else datos


@router.get("/expedientes/{expediente_id}")
def detalle_expediente(request, expediente_id: int):
    expediente = _expediente_visible(
        request, expediente_id, ExpedienteCompra.objects.select_related(*_RELACIONADOS).prefetch_related("ofertas"),
    )
    return _expediente(expediente, completo=True)


@router.get("/expedientes/{expediente_id}/bitacora")
def bitacora_expediente(request, expediente_id: int):
    exigir_permiso(request, "bitacora.ver", "bitacora.verificar")
    _expediente_visible(request, expediente_id)
    registros = BitacoraGobernanza.objects.filter(expediente_id=expediente_id).order_by("paso_numero")
    return {"expediente_id": expediente_id,
            "integridad_bitacora": BitacoraGobernanza.verificar_integridad_expediente(expediente_id),
            "pasos": [_paso(r) for r in registros]}


@router.get("/expedientes/{expediente_id}/bitacora/exportar", tags=["auditoría"])
def exportar_bitacora(request, expediente_id: int, formato: Literal["json", "txt"] = "json"):
    """Exporta la cadena SHA-256 completa del expediente para auditoría (roles ``auditor`` y ``admin``).

    Cada registro incluye ``usuario``, ``rol``, ``accion``, ``hash_contenido`` (SHA-256 del contenido sellado),
    ``hash_anterior``, ``hash_actual`` e ``integridad_valida`` (enlace con el registro previo + hash recalculado).
    ``formato=json`` (defecto) o ``formato=txt`` (acta legible). Es una consulta: no escribe en la bitácora.
    """
    usuario = request.auth
    if usuario.rol.codigo not in (ROL_AUDITOR, ROL_ADMIN):
        raise HttpError(403, "Solo los roles 'auditor' y 'admin' pueden exportar la bitácora.")
    expediente = get_object_or_404(ExpedienteCompra, pk=expediente_id)
    registros = BitacoraGobernanza.objects.filter(expediente_id=expediente_id).select_related("usuario").order_by(
        "paso_numero", "id")
    cadena, esperado = [], HASH_GENESIS
    for r in registros:
        recalculado = calcular_hash_bitacora(r.hash_previo, r.expediente_id, r.agente_rol, r.salida_estructurada)
        cadena.append({
            "paso_numero": r.paso_numero, "fecha": r.creado_en.isoformat(),
            "agente_rol": r.agente_rol, "fase": r.fase,
            "usuario": r.usuario.username if r.usuario_id else None,
            "rol": r.rol_usuario or None,
            "accion": r.accion or r.fase,
            "modelo_llm": r.modelo_llm,
            "hash_contenido": hashlib.sha256(_json_canonico(r.salida_estructurada).encode("utf-8")).hexdigest(),
            "hash_anterior": r.hash_previo,
            "hash_actual": r.hash_actual,
            "integridad_valida": r.hash_previo == esperado and recalculado == r.hash_actual,
        })
        esperado = r.hash_actual
    datos = {
        "expediente_id": expediente.pk, "codigo_expediente": expediente.codigo_expediente,
        "estado": expediente.estado, "unidad_requirente": expediente.unidad_requirente,
        "exportado_en": timezone.now().isoformat(), "exportado_por": usuario.username,
        "rol_exportador": usuario.rol.codigo,
        "algoritmo": "SHA-256(hash_anterior + expediente_id + agente_rol + json_canonico(salida_estructurada))",
        "hash_genesis": HASH_GENESIS, "total_registros": len(cadena),
        "hash_final": cadena[-1]["hash_actual"] if cadena else HASH_GENESIS,
        "integridad_valida": BitacoraGobernanza.verificar_integridad_expediente(expediente.pk),
        "cadena": cadena,
    }
    if formato == "txt":
        lineas = [
            "BITÁCORA DE GOBERNANZA — CADENA SHA-256",
            f"Expediente: {datos['codigo_expediente']} (id {datos['expediente_id']}) · Estado: {datos['estado']}",
            f"Unidad requirente: {datos['unidad_requirente']}",
            f"Exportado: {datos['exportado_en']} por {datos['exportado_por']} ({datos['rol_exportador']})",
            f"Algoritmo: {datos['algoritmo']}",
            f"Registros: {datos['total_registros']} · Integridad de la cadena: "
            f"{'VÁLIDA' if datos['integridad_valida'] else 'ALTERADA'}",
            f"Hash final: {datos['hash_final']}", "=" * 100,
        ]
        for c in cadena:
            lineas += [
                f"Paso {c['paso_numero']} · {c['fecha']} · {c['agente_rol']} · fase {c['fase']}",
                f"  usuario: {c['usuario'] or '— (agente)'} · rol: {c['rol'] or '—'} · accion: {c['accion']}",
                f"  hash_contenido: {c['hash_contenido']}",
                f"  hash_anterior:  {c['hash_anterior']}",
                f"  hash_actual:    {c['hash_actual']}",
                f"  integridad_valida: {'SÍ' if c['integridad_valida'] else 'NO'}", "-" * 100,
            ]
        cuerpo, tipo = "\n".join(lineas) + "\n", "text/plain; charset=utf-8"
    else:
        cuerpo, tipo = json.dumps(datos, ensure_ascii=False, indent=2), "application/json; charset=utf-8"
    respuesta = HttpResponse(cuerpo, content_type=tipo)
    respuesta["Content-Disposition"] = f'attachment; filename="bitacora_{expediente.codigo_expediente}.{formato}"'
    respuesta["X-Integridad-Bitacora"] = "valida" if datos["integridad_valida"] else "alterada"
    respuesta["Access-Control-Expose-Headers"] = "Content-Disposition, X-Integridad-Bitacora"
    return respuesta


def _sse(evento: str, datos: Any, id_evento: int | None = None) -> str:
    cabecera = f"id: {id_evento}\n" if id_evento is not None else ""
    return f"{cabecera}event: {evento}\ndata: {json.dumps(datos, ensure_ascii=False, default=str)}\n\n"


def _instantanea(expediente_id: int) -> dict[str, Any]:
    e = ExpedienteCompra.objects.select_related(*_RELACIONADOS).prefetch_related("ofertas").get(pk=expediente_id)
    datos = _expediente(e)
    datos["ofertas"] = [{"id": o.pk, "dictamen_binario": o.dictamen_binario, "salida_de_escape_activa": o.salida_de_escape_activa,
                         "aprobado_por_director": o.aprobado_por_director} for o in e.ofertas.all()]
    return datos


@router.get("/expedientes/{expediente_id}/stream", auth=auth_jwt_query)
def stream_expediente(request, expediente_id: int, desde: int = 0, max_segundos: int = 600):
    """Server-Sent Events: ``paso`` por cada registro nuevo de bitácora y ``estado`` cuando cambia el expediente.

    Admite reconexión con la cabecera ``Last-Event-ID`` (número de paso). Autenticación por cabecera o
    ``?token=`` (``EventSource`` no envía cabeceras).
    """
    _expediente_visible(request, expediente_id)
    ultimo_id = request.headers.get("Last-Event-ID")
    desde = int(ultimo_id) if ultimo_id and ultimo_id.isdigit() else desde
    duracion = max(1, min(max_segundos, 1800))
    intervalo = settings.SSE_INTERVALO_SEGUNDOS

    def generar():
        ultimo, previo = desde, None
        inicio = latido = time.monotonic()
        yield "retry: 3000\n\n"
        while True:
            for reg in BitacoraGobernanza.objects.filter(expediente_id=expediente_id,
                                                         paso_numero__gt=ultimo).order_by("paso_numero"):
                ultimo = reg.paso_numero
                yield _sse("paso", _paso(reg), reg.paso_numero)
            actual = _instantanea(expediente_id)
            comparable = {k: v for k, v in actual.items() if k != "actualizado_en"}
            if comparable != previo:
                previo = comparable
                yield _sse("estado", actual)
            if time.monotonic() - inicio >= duracion:
                yield _sse("fin", {"motivo": "tiempo máximo de la conexión; el cliente puede reconectar"})
                return
            if time.monotonic() - latido >= 15:
                latido = time.monotonic()
                yield ": latido\n\n"
            time.sleep(intervalo)

    respuesta = StreamingHttpResponse(generar(), content_type="text/event-stream")
    respuesta["Cache-Control"] = "no-cache"
    respuesta["X-Accel-Buffering"] = "no"
    return respuesta


# =========================================================================== 4. gobernanza humana
def _sha256(*partes: Any) -> str:
    return hashlib.sha256("|".join(str(p) for p in partes).encode("utf-8")).hexdigest()


def _ultimo_hash(expediente: ExpedienteCompra) -> str:
    ultimo = BitacoraGobernanza.objects.filter(expediente=expediente).order_by("-paso_numero").first()
    return ultimo.hash_actual if ultimo else ""


def _exigir_integridad(expediente: ExpedienteCompra) -> None:
    if not BitacoraGobernanza.verificar_integridad_expediente(expediente.pk):
        raise HttpError(409, "La cadena de hashes de la bitácora no es íntegra: no se puede firmar.")


def _validar_especificacion_lista(expediente: ExpedienteCompra) -> None:
    """Condiciones de contenido para firmar o dar Vo.Bo. a la especificación (regla condicional de insumo)."""
    from mcp_server.herramientas import auditar_sesgo_y_marcas

    if expediente.salida_de_escape_activa or not expediente.auditoria_antisesgo_aprobada:
        raise HttpError(409, "La especificación tiene la Salida de Escape activa o no superó la auditoría anti-sesgo.")
    if expediente.codigo_insumo_obligatorio and not expediente.insumo_asignado_id:
        raise HttpError(409, f"La categoría '{expediente.categoria_compra or 'sin clasificar'}' exige código de "
                             "insumo y el expediente no tiene uno asignado.")
    if not auditar_sesgo_y_marcas(json.dumps(expediente.borrador_especificacion_json, ensure_ascii=False))["aprobado"]:
        raise HttpError(409, "La especificación contiene marcas o plazos irrealizables: no se puede firmar.")
    motivo = motivo_justificacion_no_aprobada(expediente)
    if motivo:
        raise HttpError(409, motivo)


def _aplicar_visto_bueno(expediente_id: int, usuario: Usuario, *, aprobado: bool, observaciones: str,
                         nombre_director: str, via: str) -> tuple[ExpedienteCompra, BitacoraGobernanza, dict]:
    """Vo.Bo. del Director sobre un expediente firmado técnicamente (secuencia obligatoria firma → Vo.Bo.)."""
    with transaction.atomic():
        e = get_object_or_404(ExpedienteCompra.objects.select_for_update(), pk=expediente_id)
        _exigir_integridad(e)
        if e.firmado_por_id and e.firmado_por_id == usuario.pk:
            raise HttpError(409, "Segregación de funciones: quien firma técnicamente no puede dar el Vo.Bo.")
        motivo = motivo_sin_firma_tecnica(e, exigir_borrador_vigente=aprobado)
        if motivo:
            raise HttpError(409, f"Vo.Bo. improcedente. {motivo}")
        if aprobado:
            _validar_especificacion_lista(e)

        ahora = timezone.now()
        hash_vobo = _sha256(_ultimo_hash(e), e.hash_firma, usuario.pk, usuario.username, ahora.isoformat()) if aprobado else ""
        if aprobado:
            cambios = {"estado": ExpedienteCompra.Estado.APROBADO, "visto_bueno_por": usuario,
                       "fecha_visto_bueno": ahora, "observaciones_visto_bueno": observaciones,
                       "aprobado_por_director": True, "fecha_firma_director": ahora, "hash_firma_director": hash_vobo}
        else:  # devuelto: la firma técnica queda sin efecto y el analista debe volver a firmar
            cambios = {"estado": ExpedienteCompra.Estado.EN_REVISION, "observaciones_visto_bueno": observaciones,
                       "visto_bueno_por": None, "fecha_visto_bueno": None, "aprobado_por_director": False,
                       "firmado_por": None, "fecha_firma": None, "hash_firma": ""}
        ExpedienteCompra.objects.filter(pk=e.pk).update(**cambios)
        salida = {"accion": "visto_bueno" if aprobado else "devolucion", "aprobado": aprobado,
                  "observaciones": observaciones, "nombre_director": nombre_director,
                  "hash_firma_tecnica": e.hash_firma, "firmado_por_id": e.firmado_por_id,
                  "hash_firma_director": hash_vobo, "fecha": ahora.isoformat(),
                  "estado_flujo": cambios["estado"]}
        registro = registrar_paso_bitacora(
            e, agente_rol="director_ti", fase="visto_bueno", entrada_resumen={"via": via, "aprobado": aprobado},
            salida_estructurada=salida, modelo_llm="humano", usuario=usuario,
            accion="visto_bueno_aprobado" if aprobado else "visto_bueno_devuelto",
        )
    e.refresh_from_db()
    return e, registro, salida


@router.post("/expedientes/{expediente_id}/revision-director", response=RevisionDirectorOut)
def revision_director(request, expediente_id: int, datos: RevisionDirectorIn):
    """El Director de TI aprueba dictámenes o solicita corrección (re-ejecuta el flujo con sus observaciones).

    Requiere JWT del rol ``directordti`` y la cabecera ``X-Director-Token``. Aprobar la especificación (sin
    ``oferta_id``) equivale al Vo.Bo.: exige la firma técnica previa del analista de TI.
    """
    from agentes.comun import aplicar_decision_director
    from agentes.esquemas import DecisionDirector

    usuario = exigir_permiso(request, "dictamenes.revisar")
    _verificar_director(request)
    if len(datos.nombre_director.strip()) < 3:
        raise HttpError(400, "Indique el nombre del Director de TI que firma.")
    aprobar = datos.accion == "aprobar_y_firmar"
    if not aprobar and len(datos.observaciones.strip()) < 10:
        raise HttpError(400, "Para solicitar corrección describa las observaciones (mín. 10 caracteres).")
    _expediente_visible(request, expediente_id)

    if aprobar and datos.oferta_id is None:
        expediente, registro, salida = _aplicar_visto_bueno(
            expediente_id, usuario, aprobado=True, observaciones=datos.observaciones.strip(),
            nombre_director=datos.nombre_director.strip(), via="api:revision-director")
        return {"expediente_id": expediente.pk, "oferta_id": None, "accion": datos.accion,
                "estado": expediente.estado, "hash_bitacora": registro.hash_actual,
                "hash_firma_director": salida["hash_firma_director"],
                "integridad_bitacora": BitacoraGobernanza.verificar_integridad_expediente(expediente.pk),
                "evento_publicado": True, "url_descarga": f"/api/expedientes/{expediente.pk}/especificacion.docx"}

    with transaction.atomic():
        expediente = get_object_or_404(ExpedienteCompra.objects.select_for_update(), pk=expediente_id)
        _exigir_integridad(expediente)
        oferta = None
        if datos.oferta_id is not None:
            oferta = get_object_or_404(EvaluacionOferta, pk=datos.oferta_id, expediente=expediente)
            if aprobar and (oferta.salida_de_escape_activa or oferta.dictamen_binario == "PENDIENTE"
                            or not oferta.hash_dictamen_final):
                raise HttpError(409, "El dictamen no está sellado o tiene la Salida de Escape activa: "
                                     "solo puede solicitar corrección.")
            if aprobar and oferta.aprobado_por_director:
                raise HttpError(409, "El dictamen ya fue aprobado.")

        decision = DecisionDirector(aprobado=aprobar, nombre_director=datos.nombre_director.strip(),
                                    observaciones=datos.observaciones.strip())
        salida = aplicar_decision_director(expediente_id=expediente.pk, oferta_id=oferta.pk if oferta else None,
                                           decision=decision, ultimo_hash=_ultimo_hash(expediente))
        if oferta is None:  # corrección de la especificación: firma técnica y Vo.Bo. previos quedan sin efecto
            ExpedienteCompra.objects.filter(pk=expediente.pk).update(
                firmado_por=None, fecha_firma=None, hash_firma="", visto_bueno_por=None, fecha_visto_bueno=None)
        registro = registrar_paso_bitacora(
            expediente, agente_rol="director_ti", fase="decision_director",
            entrada_resumen={"accion": datos.accion, "via": "api", "oferta_id": datos.oferta_id},
            salida_estructurada=salida, modelo_llm="humano", evaluacion_oferta=oferta,
            usuario=usuario, accion=f"revision_director:{datos.accion}",
        )

    publicado = True
    if not aprobar:  # los agentes re-redactan / re-evalúan incorporando las observaciones del Director
        evento = ({"tipo": EVENTO_EVALUAR_OFERTA, "oferta_id": oferta.pk, "expediente_id": expediente.pk} if oferta else
                  {"tipo": EVENTO_GENERAR_ESPECIFICACION, "expediente_id": expediente.pk,
                   "observaciones_director": datos.observaciones.strip()})
        publicado = _publicar(evento)

    expediente.refresh_from_db()
    url = None
    if aprobar:
        url = f"/api/ofertas/{oferta.pk}/dictamen.docx" if oferta else f"/api/expedientes/{expediente.pk}/especificacion.docx"
    return {"expediente_id": expediente.pk, "oferta_id": oferta.pk if oferta else None, "accion": datos.accion,
            "estado": salida["estado_flujo"], "hash_bitacora": registro.hash_actual,
            "hash_firma_director": salida["hash_firma_director"],
            "integridad_bitacora": BitacoraGobernanza.verificar_integridad_expediente(expediente.pk),
            "evento_publicado": publicado, "url_descarga": url}


# =========================================================================== v2 · firma técnica y Vo.Bo.
class FirmaOut(Schema):
    expediente_id: int
    estado: str
    firmado_por: str
    fecha_firma: Any
    hash_firma: str
    hash_bitacora: str
    integridad_bitacora: bool


class VistoBuenoIn(Schema):
    aprobado: bool
    observaciones: str = ""


class VistoBuenoOut(Schema):
    expediente_id: int
    aprobado: bool
    estado: str
    visto_bueno_por: Optional[str]
    fecha_visto_bueno: Any
    observaciones: str
    hash_firma_director: str
    hash_bitacora: str
    integridad_bitacora: bool
    url_descarga: Optional[str]


@router.post("/expedientes/{expediente_id}/firmar", response=FirmaOut, tags=["firma y visto bueno"])
def firmar_expediente(request, expediente_id: int):
    """Firma técnica del analista de TI (solo rol ``analista_ti``) → ``pendiente_visto_bueno``.

    Procede en 'Pendiente de revisión' (borrador listo de los agentes) o 'en_revision' (devuelto por el
    Director). Exige bitácora íntegra, auditoría anti-sesgo aprobada, sin Salida de Escape y código de
    insumo cuando la categoría lo hace obligatorio. La firma sella el hash del borrador firmado.
    """
    usuario = exigir_rol(request, ROL_ANALISTA, "expedientes.firmar")
    _expediente_visible(request, expediente_id)
    with transaction.atomic():
        e = get_object_or_404(ExpedienteCompra.objects.select_for_update(), pk=expediente_id)
        _exigir_integridad(e)
        if e.estado not in {ExpedienteCompra.Estado.PENDIENTE_REVISION_DIRECTOR, ExpedienteCompra.Estado.EN_REVISION}:
            raise HttpError(409, f"El expediente está en '{e.get_estado_display()}': la firma técnica procede en "
                                 "'Pendiente de revisión' o 'en_revision'.")
        _validar_especificacion_lista(e)
        ahora = timezone.now()
        hash_borrador = hash_borrador_especificacion(e)
        hash_firma = _sha256(_ultimo_hash(e), e.pk, usuario.pk, usuario.username, hash_borrador, ahora.isoformat())
        ExpedienteCompra.objects.filter(pk=e.pk).update(
            firmado_por=usuario, fecha_firma=ahora, hash_firma=hash_firma,
            estado=ExpedienteCompra.Estado.PENDIENTE_VISTO_BUENO,
            visto_bueno_por=None, fecha_visto_bueno=None,
        )
        registro = registrar_paso_bitacora(
            e, agente_rol="analista_ti", fase="firma_tecnica", entrada_resumen={"via": "api"},
            salida_estructurada={"accion": "firma_tecnica", "hash_firma": hash_firma, "hash_borrador": hash_borrador,
                                 "codigo_insumo": e.insumo_asignado.codigo_insumo if e.insumo_asignado_id else None,
                                 "categoria_compra": e.categoria_compra, "fecha": ahora.isoformat(),
                                 "estado_flujo": ExpedienteCompra.Estado.PENDIENTE_VISTO_BUENO},
            modelo_llm="humano", usuario=usuario, accion="firma_tecnica",
        )
    return {"expediente_id": e.pk, "estado": ExpedienteCompra.Estado.PENDIENTE_VISTO_BUENO,
            "firmado_por": usuario.username, "fecha_firma": ahora, "hash_firma": hash_firma,
            "hash_bitacora": registro.hash_actual,
            "integridad_bitacora": BitacoraGobernanza.verificar_integridad_expediente(e.pk)}


@router.post("/expedientes/{expediente_id}/visto-bueno", response=VistoBuenoOut, tags=["firma y visto bueno"])
def visto_bueno_expediente(request, expediente_id: int, datos: VistoBuenoIn):
    """Visto Bueno final del Director de TI (solo rol ``directordti``), siempre después de la firma técnica.

    ``aprobado=true`` ⇒ ``aprobado`` (habilita el .docx oficial y la carga de ofertas). ``aprobado=false`` ⇒
    ``en_revision`` con las observaciones (mín. 10 caracteres); la firma técnica queda sin efecto.
    """
    usuario = exigir_rol(request, ROL_DIRECTOR, "expedientes.visto_bueno")
    observaciones = datos.observaciones.strip()
    if not datos.aprobado and len(observaciones) < 10:
        raise HttpError(400, "Para devolver el expediente describa las observaciones (mín. 10 caracteres).")
    _expediente_visible(request, expediente_id)
    e, registro, salida = _aplicar_visto_bueno(expediente_id, usuario, aprobado=datos.aprobado,
                                               observaciones=observaciones, nombre_director=usuario.nombre_completo,
                                               via="api:visto-bueno")
    return {"expediente_id": e.pk, "aprobado": datos.aprobado, "estado": e.estado,
            "visto_bueno_por": usuario.username if datos.aprobado else None,
            "fecha_visto_bueno": e.fecha_visto_bueno, "observaciones": observaciones,
            "hash_firma_director": salida["hash_firma_director"], "hash_bitacora": registro.hash_actual,
            "integridad_bitacora": BitacoraGobernanza.verificar_integridad_expediente(e.pk),
            "url_descarga": f"/api/expedientes/{e.pk}/especificacion.docx" if datos.aprobado else None}


class SeleccionInsumoIn(Schema):
    codigo_insumo: Optional[str] = None
    justificacion: str = ""


@router.put("/expedientes/{expediente_id}/insumo", tags=["firma y visto bueno"])
def seleccionar_insumo(request, expediente_id: int, datos: SeleccionInsumoIn):
    """El analista de TI selecciona el código de insumo (p. ej. desde ``/api/insumos/sugerencias``) o lo retira
    si la categoría lo hace opcional. Solo antes de la firma técnica; queda registrado en bitácora."""
    usuario = exigir_permiso(request, "expedientes.procesar")
    _expediente_visible(request, expediente_id)
    with transaction.atomic():
        e = get_object_or_404(ExpedienteCompra.objects.select_for_update(), pk=expediente_id)
        if e.estado not in {ExpedienteCompra.Estado.PENDIENTE_REVISION_DIRECTOR, ExpedienteCompra.Estado.EN_REVISION}:
            raise HttpError(409, f"El expediente está en '{e.get_estado_display()}': el código de insumo solo se "
                                 "cambia antes de la firma técnica.")
        insumo = None
        if datos.codigo_insumo:
            insumo = CatalogoInsumo.objects.filter(codigo_insumo=datos.codigo_insumo.strip(), activo=True).first()
            if insumo is None:
                raise HttpError(404, f"El código de insumo '{datos.codigo_insumo}' no existe o está dado de baja.")
        elif e.codigo_insumo_obligatorio:
            raise HttpError(409, f"La categoría '{e.categoria_compra or 'sin clasificar'}' exige código de insumo.")
        anterior = e.insumo_asignado.codigo_insumo if e.insumo_asignado_id else None
        ExpedienteCompra.objects.filter(pk=e.pk).update(insumo_asignado=insumo)
        registro = registrar_paso_bitacora(
            e, agente_rol="analista_ti", fase="seleccion_insumo", entrada_resumen={"via": "api"},
            salida_estructurada={"accion": "seleccion_insumo", "codigo_anterior": anterior,
                                 "codigo_insumo": insumo.codigo_insumo if insumo else None,
                                 "categoria_compra": e.categoria_compra, "justificacion": datos.justificacion.strip()},
            modelo_llm="humano", usuario=usuario, accion="seleccion_insumo",
        )
    return {"expediente_id": e.pk, "codigo_insumo": insumo.codigo_insumo if insumo else None,
            "codigo_anterior": anterior, "hash_bitacora": registro.hash_actual}


# =========================================================================== v2·C · documento final desde plantilla
class GenerarDocumentoIn(Schema):
    formato: Literal["docx", "pdf"] = "docx"
    tipo: Literal["especificacion", "dictamen"] = "especificacion"
    oferta_id: Optional[int] = None


@router.post("/expedientes/{expediente_id}/generar-documento", tags=["documentos"])
def generar_documento_final(request, expediente_id: int, datos: GenerarDocumentoIn):
    """Llena la plantilla institucional activa (``/api/rag/documentos``) con los datos aprobados del expediente
    y devuelve el archivo (.docx o .pdf). Permiso ``plantillas.generar``. Requiere Firma Técnica + Vo.Bo.

    Cabeceras de respuesta: ``X-Plantilla-Id``/``X-Plantilla-Origen``, ``X-Hash-Verificacion`` (registro de
    bitácora que avala el documento), ``X-Hash-Documento`` (SHA-256 del archivo) y ``X-Hash-Bitacora`` (registro
    de la generación).
    """
    from servicios.generador_plantilla import ErrorGeneracion, generar_documento

    usuario = exigir_permiso(request, "plantillas.generar")
    expediente = _expediente_visible(request, expediente_id)
    oferta = None
    if datos.tipo == "dictamen":
        if datos.oferta_id is None:
            raise HttpError(400, "Indique oferta_id para generar el dictamen.")
        oferta = get_object_or_404(EvaluacionOferta, pk=datos.oferta_id, expediente=expediente)
    try:
        with transaction.atomic():
            documento = generar_documento(expediente, usuario=usuario, tipo=datos.tipo, oferta=oferta,
                                          formato=datos.formato)
    except ErrorGeneracion as exc:
        raise HttpError(exc.estado, str(exc)) from exc
    respuesta = HttpResponse(documento.contenido, content_type=documento.content_type)
    respuesta["Content-Disposition"] = f'attachment; filename="{documento.nombre_archivo}"'
    respuesta["X-Plantilla-Id"] = str(documento.plantilla["id"] or "")
    respuesta["X-Plantilla-Origen"] = documento.plantilla["origen"]
    respuesta["X-Hash-Verificacion"] = documento.hash_verificacion
    respuesta["X-Hash-Documento"] = documento.hash_documento
    respuesta["X-Hash-Bitacora"] = documento.hash_bitacora
    respuesta["Access-Control-Expose-Headers"] = ("Content-Disposition, X-Plantilla-Id, X-Plantilla-Origen, "
                                                  "X-Hash-Verificacion, X-Hash-Documento, X-Hash-Bitacora")
    return respuesta


# =========================================================================== descargas .docx
def _exigir_documento_sin_marcas(contenido: dict, nombre: str) -> None:
    """Defensa en profundidad (regla inviolable v2): ningún .docx oficial sale con marcas explícitas."""
    from mcp_server.herramientas import auditar_sesgo_y_marcas

    marcas = sorted({h["marca"] for h in auditar_sesgo_y_marcas(json.dumps(contenido, ensure_ascii=False))["hallazgos"]
                     if h["tipo"] == "marca"})
    if marcas:
        raise HttpError(409, f"{nombre} contiene marcas explícitas ({', '.join(marcas)}): no se emite.")



@router.get("/expedientes/{expediente_id}/especificacion.docx", auth=auth_jwt_query)
def descargar_especificacion(request, expediente_id: int):
    from documentos.exportador import EspecificacionTecnica, generar_especificacion_docx

    exigir_permiso(request, "documentos.descargar")
    e = _expediente_visible(request, expediente_id, ExpedienteCompra.objects.select_related("insumo_asignado"))
    if not e.aprobado_por_director or (e.codigo_insumo_obligatorio and not e.insumo_asignado):
        raise HttpError(409, "La especificación aún no está aprobada y firmada por el Director de TI.")
    firma = (BitacoraGobernanza.objects.filter(expediente=e, agente_rol="director_ti", evaluacion_oferta__isnull=True)
             .order_by("-paso_numero").first())
    if firma is None:
        raise HttpError(409, "No consta la firma del Director en la bitácora.")
    b = e.borrador_especificacion_json or {}
    _exigir_documento_sin_marcas(b, "La especificación")
    insumo = e.insumo_asignado
    datos = EspecificacionTecnica(
        codigo_expediente=e.codigo_expediente, titulo=b.get("titulo") or "Especificación técnica",
        unidad_requirente=e.unidad_requirente,
        codigo_insumo=insumo.codigo_insumo if insumo else "No aplica",
        nombre_insumo=insumo.nombre if insumo else f"Código de insumo opcional ({e.get_categoria_compra_display()})",
        renglon_presupuestario=insumo.renglon_presupuestario if insumo else "—",
        cantidad=b.get("cantidad") or 1, unidad_medida=b.get("unidad_medida") or "unidad",
        justificacion=b.get("justificacion", ""), caracteristicas=b.get("caracteristicas") or [],
        garantia=b.get("garantia") or "Según condiciones generales del evento.", slas=b.get("slas") or [],
        condiciones_entrega=b.get("condiciones_entrega", ""),
        excepciones_compatibilidad=b.get("excepciones_compatibilidad") or [],
        hash_bitacora=firma.hash_actual, aprobado_por_director=True,
        nombre_director=firma.salida_estructurada.get("nombre_director") or "Director(a) de TI",
        fecha=e.fecha_firma_director or timezone.now(),
    )
    with tempfile.TemporaryDirectory() as tmp:
        ruta = generar_especificacion_docx(datos, Path(tmp) / "especificacion.docx")
        return _docx(ruta.read_bytes(), f"Especificacion_Tecnica_{e.codigo_expediente}.docx")


@router.get("/ofertas/{oferta_id}/dictamen.docx", tags=["ofertas"], auth=auth_jwt_query)
def descargar_dictamen(request, oferta_id: int):
    from documentos.exportador import dictamen_desde_oferta

    exigir_permiso(request, "documentos.descargar")
    oferta = get_object_or_404(EvaluacionOferta.objects.select_related("expediente").filter(
        expediente__in=_expedientes_visibles(request)), pk=oferta_id)
    if not oferta.aprobado_por_director:
        raise HttpError(409, "El dictamen aún no está aprobado por el Director de TI.")
    _exigir_documento_sin_marcas({"matriz": oferta.matriz_evaluacion_json}, "El dictamen")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            ruta = dictamen_desde_oferta(oferta, Path(tmp) / "dictamen.docx")
            return _docx(ruta.read_bytes(), f"Dictamen_Tecnico_{oferta.expediente.codigo_expediente}_{oferta.pk}.docx")
    except ValueError as exc:
        raise HttpError(409, str(exc)) from exc
