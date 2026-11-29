"""Contratos Pydantic de salida estructurada de los 9 roles de agentes.

Todos los contratos heredan de :class:`SalidaAgente`, que incluye el bloque obligatorio de
**Salida de Escape** (``salida_de_escape`` / ``motivo_escape``). Un agente que encuentre un documento
ambiguo, contradictorio o incompleto DEBE activar la salida de escape en lugar de inventar datos:
los campos que no pueda sustentar con evidencia se dejan vacíos (``None``) y se explica el motivo.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

AreaTecnicaLiteral = Literal["ciberseguridad", "infraestructura_nube", "desarrollo_software", "soporte_hardware"]
AREAS_TECNICAS: tuple[str, ...] = ("ciberseguridad", "infraestructura_nube", "desarrollo_software", "soporte_hardware")
CategoriaCompraLiteral = Literal["equipo_computo", "accesorios", "software_licencias", "desarrollo_servicios"]

INSTRUCCION_ESCAPE = (
    "Si la información es ambigua, contradictoria o incompleta, NO inventes datos: deja vacíos los campos "
    "que no puedas sustentar, responde salida_de_escape=true y explica el motivo en motivo_escape."
)


class SalidaAgente(BaseModel):
    """Base de toda salida de agente: bloque obligatorio de Salida de Escape."""

    model_config = ConfigDict(extra="ignore")

    salida_de_escape: bool = Field(
        description="true si el documento es ambiguo, contradictorio o incompleto y se requiere un humano."
    )
    motivo_escape: Optional[str] = Field(
        default=None, description="Obligatorio si salida_de_escape=true: qué falta o qué es contradictorio."
    )

    @model_validator(mode="after")
    def _motivo_obligatorio(self):
        if self.salida_de_escape and not (self.motivo_escape or "").strip():
            raise ValueError("motivo_escape es obligatorio cuando salida_de_escape=true")
        return self


# ------------------------------------------------------------------ 1. AgenteOrquestador
class ClasificacionOficio(SalidaAgente):
    area_tecnica: Optional[AreaTecnicaLiteral] = Field(
        default=None, description="Una de las 4 áreas tecnológicas; null si no es posible clasificar."
    )
    bien_o_servicio: str = Field(default="", description="Descripción breve y genérica (sin marcas) de lo solicitado.")
    categoria_compra: Optional[CategoriaCompraLiteral] = Field(
        default=None,
        description="equipo_computo | accesorios | software_licencias | desarrollo_servicios. Propuesta del modelo; "
                    "prevalece la clasificación determinista cuando reconoce el vocabulario.",
    )
    cantidad: Optional[int] = Field(default=None, ge=1, description="Cantidad solicitada si el oficio la indica.")
    confianza: float = Field(default=0.0, ge=0, le=1)
    justificacion: str = ""

    @model_validator(mode="after")
    def _area_si_no_escape(self):
        if not self.salida_de_escape and self.area_tecnica is None:
            raise ValueError("area_tecnica es obligatoria cuando no hay salida de escape")
        return self


# ------------------------------------------------------------------ 1b. AgenteJustificacionTecnica (v2)
CategoriaMotivoLiteral = Literal["compatibilidad", "continuidad_operativa", "estandarizacion_seguridad", "otro"]


class RequisitoNeutral(BaseModel):
    marca: str = Field(description="Marca/modelo del oficio que se traduce (solo para el anexo).")
    requisito_funcional: str = Field(
        min_length=20, description="Característica funcional y de interoperabilidad equivalente, SIN marcas ni modelos.")


class PropuestaJustificacionTecnica(SalidaAgente):
    """Subflujo de Justificación Técnica: el oficio nombra marcas/modelos y se documenta el motivo."""

    motivo_tecnico: str = Field(
        default="", description="Motivo técnico/operativo que consta en el oficio; vacío si el oficio no lo da.")
    categoria_motivo: Optional[CategoriaMotivoLiteral] = None
    requisitos_neutrales: list[RequisitoNeutral] = Field(default_factory=list)


# ------------------------------------------------------------------ 2-5. AgentesExpertosDominio
class CaracteristicaTecnica(BaseModel):
    caracteristica: str
    especificacion_minima: str = Field(description="Valor mínimo medible y verificable, sin marcas ni modelos.")


class ExcepcionCompatibilidad(BaseModel):
    marca: str
    justificacion: str = Field(min_length=20, description="Justificación técnica escrita de la compatibilidad.")


class BorradorEspecificacion(SalidaAgente):
    titulo: str = ""
    descripcion_bien: str = Field(default="", description="Descripción genérica para buscar el código de insumo.")
    cantidad: Optional[int] = Field(default=None, ge=1)
    unidad_medida: str = "unidad"
    justificacion: str = ""
    caracteristicas: list[CaracteristicaTecnica] = Field(default_factory=list)
    garantia: str = ""
    slas: list[str] = Field(default_factory=list)
    condiciones_entrega: str = ""
    excepciones_compatibilidad: list[ExcepcionCompatibilidad] = Field(default_factory=list)
    precedentes_citados: list[str] = Field(
        default_factory=list, description="Títulos de los precedentes RAG usados como base."
    )

    @model_validator(mode="after")
    def _contenido_minimo(self):
        if not self.salida_de_escape and not self.caracteristicas:
            raise ValueError("una especificación sin salida de escape requiere al menos una característica")
        return self


# ------------------------------------------------------------------ 6. AgenteGestorInsumos
class SeleccionInsumo(SalidaAgente):
    """Salida del LLM cuando la herramienta reporta candidatos ambiguos: debe elegir entre ellos."""

    codigo_insumo: Optional[str] = None
    justificacion: str = ""


class AsignacionInsumo(SalidaAgente):
    codigo_insumo: Optional[str] = None
    nombre_insumo: str = ""
    renglon_presupuestario: str = ""
    categoria_compra: Optional[CategoriaCompraLiteral] = None
    codigo_obligatorio: bool = True
    metodo: Literal["herramienta", "desambiguacion_llm", "no_aplica", "ninguno"] = "ninguno"
    candidatos_considerados: list[str] = Field(default_factory=list)
    justificacion: str = ""


# ------------------------------------------------------------------ 7. AgenteAuditorCompras
class RevisionAuditorLLM(SalidaAgente):
    """Veredicto del modelo auditor (segundo LLM) sobre la especificación."""

    aprobado: bool
    hallazgos: list[str] = Field(
        default_factory=list, description="Marcas, modelos, plazos irrealizables o contradicciones encontradas."
    )


class ResultadoAuditoria(SalidaAgente):
    aprobado: bool
    ciclo: int = 0
    hallazgos_herramienta: list[dict] = Field(default_factory=list)
    hallazgos_modelo_auditor: list[str] = Field(default_factory=list)
    observaciones_para_reredaccion: list[str] = Field(default_factory=list)
    modelo_auditor: str = ""
    anexo_justificacion: dict = Field(
        default_factory=dict, description="requerido / existe / sellado del anexo de Justificación Técnica.")


# ------------------------------------------------------------------ 8. AgenteEvaluadorOfertas
CalificacionItem = Literal["CUMPLE", "SUPERA_VALIDO", "NO_CUMPLE"]


class ItemEvaluadoLLM(BaseModel):
    requisito: str
    especificacion_minima: str
    ofertado_por_proveedor: Optional[str] = Field(
        default=None, description="Texto literal de la oferta; null si la oferta no lo menciona."
    )
    pagina_evidencia: Optional[int] = Field(
        default=None, ge=1, description="Página exacta de la oferta donde consta lo ofertado; null si no consta."
    )
    calificacion_item: Optional[CalificacionItem] = Field(
        default=None, description="null cuando falta evidencia (activar salida de escape)."
    )
    justificacion: str = ""


class EvaluacionOfertaLLM(SalidaAgente):
    items: list[ItemEvaluadoLLM] = Field(default_factory=list)


class VerificacionCruzadaLLM(SalidaAgente):
    """Revisión del modelo auditor sobre la matriz del evaluador (validación cruzada)."""

    de_acuerdo: bool
    discrepancias: list[str] = Field(default_factory=list)


class ResultadoEvaluacion(SalidaAgente):
    items: list[ItemEvaluadoLLM] = Field(default_factory=list)
    dictamen_binario: Literal["SI_CUMPLE", "NO_CUMPLE", "PENDIENTE"] = "PENDIENTE"
    discrepancias: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _coherencia(self):
        if self.salida_de_escape:
            if self.dictamen_binario != "PENDIENTE":
                raise ValueError("con salida de escape el dictamen debe quedar PENDIENTE")
            return self
        calificaciones = {i.calificacion_item for i in self.items}
        if not self.items or None in calificaciones:
            raise ValueError("sin salida de escape todos los ítems deben estar calificados")
        esperado = "NO_CUMPLE" if "NO_CUMPLE" in calificaciones else "SI_CUMPLE"
        if self.dictamen_binario != esperado:
            raise ValueError(f"dictamen incoherente con la matriz: se esperaba {esperado}")
        return self


# ------------------------------------------------------------------ 9. AgenteRevisorFinal (Proxy DTI)
class RevisionFinalLLM(SalidaAgente):
    consistente_con_rag: bool
    resumen_ejecutivo: str = Field(default="", description="Resumen para el Director de TI (máx. 8 líneas).")
    puntos_de_atencion: list[str] = Field(default_factory=list)


class ResumenRevisorFinal(RevisionFinalLLM):
    integridad_bitacora: bool = False
    estado_flujo: Literal["PENDIENTE_REVISION_HUMANA", "ESCAPE_HUMANO"] = "PENDIENTE_REVISION_HUMANA"


class DecisionDirector(BaseModel):
    """Entrada con la que se reanuda el grafo tras la pausa de revisión humana."""

    aprobado: bool
    nombre_director: str = Field(min_length=3)
    observaciones: str = ""
