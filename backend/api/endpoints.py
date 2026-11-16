"""API REST de expedientes (Django Ninja): carga de documentos, monitoreo en vivo (SSE), bitácora y
gobernanza humana del Director de TI con descarga del .docx oficial.

Rutas (prefijo ``/api``):

- ``POST /expedientes``                              oficio (PDF/DOCX/TXT o texto) → evento Kafka del flujo de Especificación
- ``POST /ofertas``                                  oferta de proveedor sobre especificación aprobada → flujo de Dictamen
- ``GET  /expedientes`` · ``GET /expedientes/{id}``  consulta (``?bandeja=true`` = pendientes del Director)
- ``GET  /expedientes/{id}/bitacora``                bitácora con hashes SHA-256 e integridad
- ``GET  /expedientes/{id}/stream``                  Server-Sent Events: paso de cada agente en vivo
- ``POST /expedientes/{id}/revision-director``       aprobar y firmar / solicitar corrección (cabecera X-Director-Token)
- ``GET  /expedientes/{id}/especificacion.docx``     Word oficial (solo firmado)
- ``GET  /ofertas/{id}/dictamen.docx``               Word oficial del dictamen (solo aprobado)
"""
from __future__ import annotations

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
from core.models import BitacoraGobernanza, EvaluacionOferta, ExpedienteCompra, registrar_paso_bitacora

logger = logging.getLogger(__name__)
router = Router(tags=["expedientes"])

EXTENSIONES = {".pdf", ".docx", ".txt", ".md"}
TIPO_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# Fases del monitor (frontend): 1 Inicio/Clasificación · 2 Expertos · 3 Cumplimiento normativo · 4 Documento final
_FASE_3 = {"agente_gestor_insumos", "agente_auditor_compras", "agente_evaluador_ofertas", "agente_revisor_final"}


def fase_ui(agente_rol: str) -> int:
    if agente_rol in {"orquestador", "agente_orquestador"}:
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


def _expediente(e: ExpedienteCompra, completo: bool = False) -> dict[str, Any]:
    ofertas = list(e.ofertas.all())
    datos: dict[str, Any] = {
        "id": e.pk, "codigo_expediente": e.codigo_expediente, "unidad_requirente": e.unidad_requirente,
        "estado": e.estado, "estado_display": e.get_estado_display(), "area_tecnica": e.area_tecnica,
        "salida_de_escape_activa": e.salida_de_escape_activa, "motivo_salida_escape": e.motivo_salida_escape,
        "aprobado_por_director": e.aprobado_por_director, "fecha_firma_director": e.fecha_firma_director,
        "hash_firma_director": e.hash_firma_director, "creado_en": e.creado_en, "actualizado_en": e.actualizado_en,
        "titulo": (e.borrador_especificacion_json or {}).get("titulo", ""),
        "ofertas_total": len(ofertas),
        "ofertas_pendientes_director": sum(1 for o in ofertas if _oferta(o)["pendiente_director"]),
        "ofertas_en_escape": sum(1 for o in ofertas if o.salida_de_escape_activa),
    }
    if completo:
        insumo = e.insumo_asignado
        datos |= {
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


def _en_bandeja(datos: dict[str, Any]) -> bool:
    return (datos["estado"] in {ExpedienteCompra.Estado.PENDIENTE_REVISION_DIRECTOR, ExpedienteCompra.Estado.ESCAPE_HUMANO}
            or datos["ofertas_pendientes_director"] > 0 or datos["ofertas_en_escape"] > 0)


# =========================================================================== utilidades
def _texto_de_archivo(archivo: UploadedFile) -> str:
    """Extrae texto Markdown con marcadores de página (PDF/DOCX) o lee texto plano."""
    from documentos.extractor import extraer_documento

    extension = Path(archivo.name or "").suffix.lower()
    if extension not in EXTENSIONES:
        raise HttpError(400, f"Formato no admitido '{extension or archivo.name}'. Use PDF, DOCX o TXT "
                             "(los .doc antiguos deben convertirse a .docx).")
    if archivo.size > settings.MAX_TAMANO_ARCHIVO_MB * 1024 * 1024:
        raise HttpError(413, f"El archivo supera {settings.MAX_TAMANO_ARCHIVO_MB} MB.")
    try:
        if extension in {".txt", ".md"}:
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
    texto = _texto_de_archivo(archivo) if archivo else texto_oficio
    if len(texto.strip()) < 20:
        raise HttpError(400, "El oficio está vacío o es demasiado corto: adjunte el documento o escriba el texto.")
    codigo = codigo_expediente.strip() or f"EXP-{timezone.now():%Y}-{uuid.uuid4().hex[:6].upper()}"
    if ExpedienteCompra.objects.filter(codigo_expediente=codigo).exists():
        raise HttpError(409, f"Ya existe el expediente {codigo}.")
    with transaction.atomic():
        expediente = ExpedienteCompra(codigo_expediente=codigo, unidad_requirente=unidad_requirente.strip(),
                                      oficio_solicitud_texto=texto)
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
    expediente = get_object_or_404(ExpedienteCompra, pk=expediente_id)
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
    qs = ExpedienteCompra.objects.select_related("insumo_asignado").prefetch_related("ofertas")
    if aprobados:
        qs = qs.filter(aprobado_por_director=True)
    datos = [_expediente(e) for e in qs[: max(1, min(limite, 500))]]
    return [d for d in datos if _en_bandeja(d)] if bandeja else datos


@router.get("/expedientes/{expediente_id}")
def detalle_expediente(request, expediente_id: int):
    expediente = get_object_or_404(
        ExpedienteCompra.objects.select_related("insumo_asignado").prefetch_related("ofertas"), pk=expediente_id
    )
    return _expediente(expediente, completo=True)


@router.get("/expedientes/{expediente_id}/bitacora")
def bitacora_expediente(request, expediente_id: int):
    get_object_or_404(ExpedienteCompra, pk=expediente_id)
    registros = BitacoraGobernanza.objects.filter(expediente_id=expediente_id).order_by("paso_numero")
    return {"expediente_id": expediente_id,
            "integridad_bitacora": BitacoraGobernanza.verificar_integridad_expediente(expediente_id),
            "pasos": [_paso(r) for r in registros]}


def _sse(evento: str, datos: Any, id_evento: int | None = None) -> str:
    cabecera = f"id: {id_evento}\n" if id_evento is not None else ""
    return f"{cabecera}event: {evento}\ndata: {json.dumps(datos, ensure_ascii=False, default=str)}\n\n"


def _instantanea(expediente_id: int) -> dict[str, Any]:
    e = ExpedienteCompra.objects.prefetch_related("ofertas").get(pk=expediente_id)
    datos = _expediente(e)
    datos["ofertas"] = [{"id": o.pk, "dictamen_binario": o.dictamen_binario, "salida_de_escape_activa": o.salida_de_escape_activa,
                         "aprobado_por_director": o.aprobado_por_director} for o in e.ofertas.all()]
    return datos


@router.get("/expedientes/{expediente_id}/stream")
def stream_expediente(request, expediente_id: int, desde: int = 0, max_segundos: int = 600):
    """Server-Sent Events: ``paso`` por cada registro nuevo de bitácora y ``estado`` cuando cambia el expediente.

    Admite reconexión con la cabecera ``Last-Event-ID`` (número de paso).
    """
    get_object_or_404(ExpedienteCompra, pk=expediente_id)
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
@router.post("/expedientes/{expediente_id}/revision-director", response=RevisionDirectorOut)
def revision_director(request, expediente_id: int, datos: RevisionDirectorIn):
    """El Director de TI aprueba y firma, o solicita corrección (re-ejecuta el flujo con sus observaciones).

    Requiere la cabecera ``X-Director-Token``. Solo se firma si la bitácora es íntegra, no hay salida de
    escape y el documento está listo; la firma habilita la descarga del .docx oficial.
    """
    from agentes.comun import aplicar_decision_director
    from agentes.esquemas import DecisionDirector
    from mcp_server.herramientas import auditar_sesgo_y_marcas

    _verificar_director(request)
    if len(datos.nombre_director.strip()) < 3:
        raise HttpError(400, "Indique el nombre del Director de TI que firma.")
    aprobar = datos.accion == "aprobar_y_firmar"
    if not aprobar and len(datos.observaciones.strip()) < 10:
        raise HttpError(400, "Para solicitar corrección describa las observaciones (mín. 10 caracteres).")

    with transaction.atomic():
        expediente = get_object_or_404(ExpedienteCompra.objects.select_for_update(), pk=expediente_id)
        if not BitacoraGobernanza.verificar_integridad_expediente(expediente.pk):
            raise HttpError(409, "La cadena de hashes de la bitácora no es íntegra: no se puede firmar.")
        oferta = None
        if datos.oferta_id is not None:
            oferta = get_object_or_404(EvaluacionOferta, pk=datos.oferta_id, expediente=expediente)
            if aprobar and (oferta.salida_de_escape_activa or oferta.dictamen_binario == "PENDIENTE"
                            or not oferta.hash_dictamen_final):
                raise HttpError(409, "El dictamen no está sellado o tiene la Salida de Escape activa: "
                                     "solo puede solicitar corrección.")
            if aprobar and oferta.aprobado_por_director:
                raise HttpError(409, "El dictamen ya fue aprobado.")
        elif aprobar:
            if expediente.estado != ExpedienteCompra.Estado.PENDIENTE_REVISION_DIRECTOR:
                raise HttpError(409, f"El expediente está en '{expediente.get_estado_display()}': solo se firma "
                                     "en 'Pendiente de revisión del Director'.")
            if expediente.salida_de_escape_activa or not expediente.auditoria_antisesgo_aprobada or not expediente.insumo_asignado_id:
                raise HttpError(409, "La especificación no superó la auditoría anti-sesgo o no tiene código de insumo.")
            if not auditar_sesgo_y_marcas(json.dumps(expediente.borrador_especificacion_json, ensure_ascii=False))["aprobado"]:
                raise HttpError(409, "La especificación contiene marcas o plazos irrealizables: no se puede firmar.")

        ultimo = BitacoraGobernanza.objects.filter(expediente=expediente).order_by("-paso_numero").first()
        decision = DecisionDirector(aprobado=aprobar, nombre_director=datos.nombre_director.strip(),
                                    observaciones=datos.observaciones.strip())
        salida = aplicar_decision_director(expediente_id=expediente.pk, oferta_id=oferta.pk if oferta else None,
                                           decision=decision, ultimo_hash=ultimo.hash_actual if ultimo else "")
        registro = registrar_paso_bitacora(
            expediente, agente_rol="director_ti", fase="decision_director",
            entrada_resumen={"accion": datos.accion, "via": "api", "oferta_id": datos.oferta_id},
            salida_estructurada=salida, modelo_llm="humano", evaluacion_oferta=oferta,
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


# =========================================================================== descargas .docx
@router.get("/expedientes/{expediente_id}/especificacion.docx")
def descargar_especificacion(request, expediente_id: int):
    from documentos.exportador import EspecificacionTecnica, generar_especificacion_docx

    e = get_object_or_404(ExpedienteCompra.objects.select_related("insumo_asignado"), pk=expediente_id)
    if not e.aprobado_por_director or not e.insumo_asignado:
        raise HttpError(409, "La especificación aún no está aprobada y firmada por el Director de TI.")
    firma = (BitacoraGobernanza.objects.filter(expediente=e, agente_rol="director_ti", evaluacion_oferta__isnull=True)
             .order_by("-paso_numero").first())
    if firma is None:
        raise HttpError(409, "No consta la firma del Director en la bitácora.")
    b = e.borrador_especificacion_json or {}
    datos = EspecificacionTecnica(
        codigo_expediente=e.codigo_expediente, titulo=b.get("titulo") or "Especificación técnica",
        unidad_requirente=e.unidad_requirente, codigo_insumo=e.insumo_asignado.codigo_insumo,
        nombre_insumo=e.insumo_asignado.nombre, renglon_presupuestario=e.insumo_asignado.renglon_presupuestario,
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


@router.get("/ofertas/{oferta_id}/dictamen.docx", tags=["ofertas"])
def descargar_dictamen(request, oferta_id: int):
    from documentos.exportador import dictamen_desde_oferta

    oferta = get_object_or_404(EvaluacionOferta.objects.select_related("expediente"), pk=oferta_id)
    if not oferta.aprobado_por_director:
        raise HttpError(409, "El dictamen aún no está aprobado por el Director de TI.")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            ruta = dictamen_desde_oferta(oferta, Path(tmp) / "dictamen.docx")
            return _docx(ruta.read_bytes(), f"Dictamen_Tecnico_{oferta.expediente.codigo_expediente}_{oferta.pk}.docx")
    except ValueError as exc:
        raise HttpError(409, str(exc)) from exc
