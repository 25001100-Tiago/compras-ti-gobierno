"""Nodos compartidos por ambos grafos: AgenteRevisorFinal (Proxy DTI), pausa de revisión humana del
Director de TI y Salida de Escape; además del estado base y la ejecución/reanudación instrumentada."""
from __future__ import annotations

import hashlib
import operator
import time
from dataclasses import dataclass
from typing import Annotated, Any, Callable, Literal, Optional, TypedDict

from django.utils import timezone

from core.models import BitacoraGobernanza, EvaluacionOferta, ExpedienteCompra

from . import prompts
from .esquemas import DecisionDirector, ResumenRevisorFinal, RevisionFinalLLM
from .infraestructura import ContextoNodo, CorridaMLflow, Dependencias, instrumentar, registrar_traza_expediente

ESTADO_PENDIENTE = "PENDIENTE_REVISION_HUMANA"
ESTADO_ESCAPE = "ESCAPE_HUMANO"


class EstadoBase(TypedDict, total=False):
    expediente_id: int
    oferta_id: Optional[int]
    salida_de_escape: bool
    motivo_escape: Optional[str]
    estado_flujo: str
    resumen_revisor: dict
    decision_director: dict
    hashes_bitacora: Annotated[list[str], operator.add]
    tokens_totales: Annotated[int, operator.add]


def ruta_escape_o(siguiente: str) -> Callable[[dict], str]:
    """Arista condicional estándar: si algún agente activó la salida de escape, se escala a humano."""

    def ruta(estado: dict) -> str:
        return "salida_de_escape" if estado.get("salida_de_escape") else siguiente

    return ruta


def _recortar(texto: str, limite: int = 2500) -> str:
    return texto if len(texto) <= limite else texto[:limite] + "\n…[recortado]"


def crear_nodo_revisor_final(
    deps: Dependencias, *, grafo: str, ambito: Literal["expediente", "oferta"],
    documento: Callable[[dict], tuple[str, str, dict]],
):
    """``documento(estado) -> (area_tecnica, requerimiento_rag, documento_dict)``."""

    @instrumentar(deps, agente_rol="agente_revisor_final", fase="revision_final", grafo=grafo,
                  entrada=lambda e: {"expediente_id": e["expediente_id"], "oferta_id": e.get("oferta_id")})
    def revisor_final(estado: dict, ctx: ContextoNodo):
        area, requerimiento, doc = documento(estado)
        rag = ctx.herramienta("consultar_plantillas_rag", area_tecnica=area, requerimiento=requerimiento)
        precedentes = [{"titulo": p["titulo"], "contenido": _recortar(p["contenido_markdown"])}
                       for p in rag.get("precedentes", [])]
        integridad = BitacoraGobernanza.verificar_integridad_expediente(estado["expediente_id"])
        revision = ctx.llm("principal", "agente_revisor_final", RevisionFinalLLM, prompts.REVISOR_FINAL, {
            "tipo_documento": "especificacion" if ambito == "expediente" else "dictamen",
            "documento": doc,
            "precedentes_aprobados": precedentes,
            "integridad_bitacora": integridad,
        })
        motivos = []
        if revision.salida_de_escape:
            motivos.append(revision.motivo_escape)
        if not revision.consistente_con_rag:
            motivos.append("Inconsistencia con precedentes aprobados: " + "; ".join(revision.puntos_de_atencion))
        if not integridad:
            motivos.append("La cadena de hashes de la bitácora no es íntegra.")
        escape = bool(motivos)
        resumen = ResumenRevisorFinal(
            **{**revision.model_dump(), "salida_de_escape": escape,
               "motivo_escape": " | ".join(m for m in motivos if m) or None},
            integridad_bitacora=integridad,
            estado_flujo=ESTADO_ESCAPE if escape else ESTADO_PENDIENTE,
        )
        if ambito == "expediente":
            ExpedienteCompra.objects.filter(pk=estado["expediente_id"]).update(
                estado=ExpedienteCompra.Estado.ESCAPE_HUMANO if escape
                else ExpedienteCompra.Estado.PENDIENTE_REVISION_DIRECTOR,
            )
        salida = resumen.model_dump()
        actualizacion = {"resumen_revisor": salida, "estado_flujo": resumen.estado_flujo}
        if escape:
            actualizacion |= {"salida_de_escape": True, "motivo_escape": resumen.motivo_escape}
        return salida, actualizacion

    return revisor_final


def crear_nodo_pausa_director(deps: Dependencias, *, grafo: str, ambito: Literal["expediente", "oferta"]):
    """Pausa el grafo (``langgraph.types.interrupt``) hasta que el Director de TI decida.

    Al reanudar con :class:`DecisionDirector` se registra la decisión en bitácora; si aprueba, se firma
    el expediente (especificación) o la oferta (dictamen).
    """
    from langgraph.types import interrupt

    @instrumentar(deps, agente_rol="director_ti", fase="decision_director", grafo=grafo,
                  entrada=lambda e: {"resumen_revisor": e.get("resumen_revisor", {}).get("resumen_ejecutivo", "")})
    def pausa_revision_humana(estado: dict, ctx: ContextoNodo):
        crudo = interrupt({
            "estado_flujo": ESTADO_PENDIENTE,
            "expediente_id": estado["expediente_id"],
            "oferta_id": estado.get("oferta_id"),
            "resumen_revisor": estado.get("resumen_revisor"),
            "instruccion": "Reanudar con DecisionDirector(aprobado, nombre_director, observaciones).",
        })
        decision = DecisionDirector.model_validate(crudo)
        salida = aplicar_decision_director(
            expediente_id=estado["expediente_id"],
            oferta_id=estado.get("oferta_id") if ambito == "oferta" else None,
            decision=decision,
            ultimo_hash=(estado.get("hashes_bitacora") or [""])[-1],
        )
        return salida, {"decision_director": salida, "estado_flujo": salida["estado_flujo"]}

    return pausa_revision_humana


class AprobacionSinFirmaTecnica(PermissionError):
    """Intento de aprobar una especificación sin la firma técnica previa del ``analista_ti`` (o con su
    Justificación Técnica de marcas sin aprobar). Regla de gobernanza 2: firma técnica → Vo.Bo."""


def exigir_firma_tecnica_para_aprobar(expediente_id: int) -> None:
    from core.models import motivo_justificacion_no_aprobada, motivo_sin_firma_tecnica

    expediente = ExpedienteCompra.objects.get(pk=expediente_id)
    if not BitacoraGobernanza.verificar_integridad_expediente(expediente_id):
        raise AprobacionSinFirmaTecnica("La cadena de hashes de la bitácora no es íntegra.")
    motivo = motivo_sin_firma_tecnica(expediente) or motivo_justificacion_no_aprobada(expediente)
    if motivo:
        raise AprobacionSinFirmaTecnica(motivo)


def aplicar_decision_director(*, expediente_id: int, oferta_id: Optional[int], decision: DecisionDirector,
                              ultimo_hash: str) -> dict:
    """Aplica la decisión humana del Director de TI (usada por el grafo reanudado y por la API).

    - Especificación (``oferta_id`` None): aprobar ⇒ ``APROBADO_Y_FIRMADO`` con hash de firma;
      solicitar corrección ⇒ ``OBSERVADO_POR_DIRECTOR``.
    - Dictamen (``oferta_id``): marca ``aprobado_por_director`` en la oferta.

    No escribe en bitácora: quien la invoca registra el paso ``director_ti``.

    Aprobar la especificación exige la firma técnica previa y válida del ``analista_ti`` (y, si el oficio
    nombraba marcas, la Justificación Técnica aprobada y sellada): sin ellas se lanza
    :class:`AprobacionSinFirmaTecnica` y no se modifica nada.
    """
    if oferta_id is None and decision.aprobado:
        exigir_firma_tecnica_para_aprobar(expediente_id)
    ahora = timezone.now()
    hash_firma = hashlib.sha256(
        f"{ultimo_hash}{decision.nombre_director}{ahora.isoformat()}".encode()
    ).hexdigest() if decision.aprobado else ""
    if oferta_id is None:
        if decision.aprobado:  # equivale al Vo.Bo. sobre la firma técnica existente
            cambios = {"estado": ExpedienteCompra.Estado.APROBADO, "aprobado_por_director": True,
                       "fecha_firma_director": ahora, "hash_firma_director": hash_firma,
                       "fecha_visto_bueno": ahora, "observaciones_visto_bueno": decision.observaciones}
        else:  # observado: la firma técnica y el Vo.Bo. previos quedan sin efecto
            cambios = {"estado": ExpedienteCompra.Estado.OBSERVADO_POR_DIRECTOR, "aprobado_por_director": False,
                       "fecha_firma_director": None, "hash_firma_director": "", "firmado_por": None,
                       "fecha_firma": None, "hash_firma": "", "visto_bueno_por": None, "fecha_visto_bueno": None}
        ExpedienteCompra.objects.filter(pk=expediente_id).update(**cambios)
        estado_flujo = cambios["estado"]
    else:
        EvaluacionOferta.objects.filter(pk=oferta_id).update(aprobado_por_director=decision.aprobado)
        estado_flujo = "APROBADO_Y_FIRMADO" if decision.aprobado else "OBSERVADO_POR_DIRECTOR"
    return {**decision.model_dump(), "oferta_id": oferta_id, "hash_firma_director": hash_firma,
            "fecha": ahora.isoformat(), "estado_flujo": estado_flujo}


def crear_nodo_escape(deps: Dependencias, *, grafo: str, ambito: Literal["expediente", "oferta"]):
    @instrumentar(deps, agente_rol="salida_de_escape", fase="escalamiento_humano", grafo=grafo,
                  entrada=lambda e: {"motivo_escape": e.get("motivo_escape")})
    def salida_de_escape(estado: dict, ctx: ContextoNodo):
        motivo = estado.get("motivo_escape") or "Salida de escape activada sin motivo explícito."
        if ambito == "expediente":
            ExpedienteCompra.objects.filter(pk=estado["expediente_id"]).update(
                estado=ExpedienteCompra.Estado.ESCAPE_HUMANO, salida_de_escape_activa=True,
                motivo_salida_escape=motivo,
            )
        else:
            oferta = EvaluacionOferta.objects.get(pk=estado["oferta_id"])
            oferta.salida_de_escape_activa = True
            oferta.motivo_salida_escape = motivo
            oferta.save()  # recalcula el dictamen ⇒ PENDIENTE
        salida = {"salida_de_escape": True, "motivo_escape": motivo, "estado_flujo": ESTADO_ESCAPE}
        return salida, {"estado_flujo": ESTADO_ESCAPE}

    return salida_de_escape


# ---------------------------------------------------------------------------- ejecución
@dataclass
class EjecucionGrafo:
    """Resultado de ejecutar un grafo: permite reanudarlo con la decisión del Director."""

    grafo: Any
    config: dict
    estado: dict
    nombre: str

    @property
    def pausado(self) -> bool:
        return bool(self.estado.get("__interrupt__"))

    def reanudar(self, decision: DecisionDirector | dict) -> dict:
        """Reanuda el grafo pausado con la decisión del Director.

        Aprobar una especificación (grafo sin ``oferta_id``) sin la firma técnica previa del ``analista_ti``
        lanza :class:`AprobacionSinFirmaTecnica` ANTES de reanudar: el grafo sigue pausado y no se escribe nada,
        de modo que tampoco desde código se puede saltar la secuencia firma técnica → Vo.Bo.
        """
        from langgraph.types import Command

        valor = DecisionDirector.model_validate(
            decision.model_dump() if isinstance(decision, DecisionDirector) else decision).model_dump()
        if valor["aprobado"] and self.estado.get("oferta_id") is None and self.estado.get("expediente_id"):
            exigir_firma_tecnica_para_aprobar(self.estado["expediente_id"])
        with CorridaMLflow(f"{self.nombre}-decision-director", {"grafo": self.nombre}):
            self.estado = self.grafo.invoke(Command(resume=valor), self.config)
        return self.estado


def ejecutar(grafo_compilado, estado_inicial: dict, *, nombre: str, thread_id: str,
             etiquetas: dict[str, str]) -> EjecucionGrafo:
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 40,
              "run_name": nombre, "tags": [nombre], "metadata": etiquetas}
    inicio = time.perf_counter()
    with CorridaMLflow(f"{nombre}-{etiquetas.get('codigo_expediente', '')}", {"grafo": nombre, **etiquetas}) as corrida:
        estado = grafo_compilado.invoke(estado_inicial, config)
        # Observabilidad (modelo, latencia, tokens/costo estimado, anti-sesgo): protegida, nunca rompe la solicitud.
        registrar_traza_expediente(corrida, estado_inicial, estado, int((time.perf_counter() - inicio) * 1000))
        corrida.registrar(
            {"estado_flujo": estado.get("estado_flujo"), "salida_de_escape": estado.get("salida_de_escape", False),
             "motivo_escape": estado.get("motivo_escape") or ""},
            {"tokens_totales": float(estado.get("tokens_totales", 0)),
             "pasos_bitacora": float(len(estado.get("hashes_bitacora", [])))},
        )
    return EjecucionGrafo(grafo_compilado, config, estado, nombre)
