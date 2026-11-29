"""Grafo LangGraph de redacción de la Especificación Técnica.

    START → agente_orquestador ─┬─► agente_experto_<area> (4 expertos de dominio, con RAG)
                                │   ▲ (marcas en el oficio)
                                ├─► agente_justificacion_tecnica (anexo sellado + requisitos neutrales)
                                │          │
                                │          ▼
                                │   agente_gestor_insumos (buscar_codigo_insumo)
                                │          │
                                │          ▼
                                │   agente_auditor_compras (auditar_sesgo_y_marcas + 2.º LLM)
                                │      │ hallazgos y ciclo < 2 ─► vuelve al experto (re-redacción)
                                │      ▼ aprobado
                                │   agente_revisor_final (Proxy DTI) ─► pausa_revision_humana ─► END
                                └─► salida_de_escape ─► END   (desde cualquier nodo con escape)

Cada nodo: evento Kafka ``eventos-compras-ti`` + registro SHA-256 en ``BitacoraGobernanza`` + traza MLflow.
"""
from __future__ import annotations

import json
from typing import Optional

from django.db import transaction

from core.models import (
    FASE_JUSTIFICACION, CatalogoInsumo, ExpedienteCompra, JustificacionTecnica, codigo_insumo_obligatorio,
    verificar_sello_justificacion,
)

from . import prompts
from .comun import (
    EjecucionGrafo, EstadoBase, crear_nodo_escape, crear_nodo_pausa_director, crear_nodo_revisor_final,
    ejecutar, ruta_escape_o,
)
from .esquemas import (
    AREAS_TECNICAS, AsignacionInsumo, BorradorEspecificacion, ClasificacionOficio, PropuestaJustificacionTecnica,
    ResultadoAuditoria, RevisionAuditorLLM, SeleccionInsumo,
)
from .infraestructura import ContextoNodo, Dependencias, instrumentar

GRAFO = "grafo_especificacion"
MAX_CICLOS_REREDACCION = 2


class EstadoEspecificacion(EstadoBase, total=False):
    codigo_expediente: str
    unidad_requirente: str
    oficio: str
    clasificacion: dict
    area_tecnica: str
    categoria_compra: str
    marcas_oficio: list[dict]
    justificacion_tecnica: dict
    borrador: dict
    asignacion_insumo: dict
    auditoria: dict
    ciclo_reredaccion: int
    observaciones_auditoria: list[str]


def _escape(salida: dict, motivo: Optional[str], extra: dict | None = None) -> tuple[dict, dict]:
    return salida, {**(extra or {}), "salida_de_escape": True, "motivo_escape": motivo}


def _cubre(marca_canonica: str, marca_propuesta: str) -> bool:
    a, b = marca_canonica.lower(), (marca_propuesta or "").lower()
    return bool(b) and (a in b or b in a)


def _resumen_justificacion(j: JustificacionTecnica) -> dict:
    """Lo que el experto recibe del anexo: solo requisitos YA neutrales (nunca la marca)."""
    return {"requerida": True, "justificacion_id": j.pk, "estado": j.estado,
            "requisitos_compatibilidad": [r["requisito_funcional"] for r in j.requisitos_neutrales or []
                                          if r.get("requisito_funcional")]}


def construir_grafo_especificacion(deps: Dependencias, checkpointer=None):
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph

    # ------------------------------------------------------------------ 1. Orquestador
    @instrumentar(deps, agente_rol="agente_orquestador", fase="clasificacion", grafo=GRAFO,
                  entrada=lambda e: {"codigo_expediente": e["codigo_expediente"], "oficio": e["oficio"][:500]})
    def agente_orquestador(estado: dict, ctx: ContextoNodo):
        clasif = ctx.llm("principal", "agente_orquestador", ClasificacionOficio, prompts.ORQUESTADOR,
                         {"unidad_requirente": estado["unidad_requirente"], "oficio": estado["oficio"]})
        salida = clasif.model_dump()
        if clasif.salida_de_escape:
            return _escape(salida, clasif.motivo_escape, {"clasificacion": salida})
        # Regla condicional v2: primero se clasifica la categoría de compra (determinista; la propuesta del
        # modelo solo se usa cuando el vocabulario no es concluyente).
        from mcp_server.herramientas import clasificar_categoria_compra

        determinista = clasificar_categoria_compra(clasif.bien_o_servicio or estado["oficio"], clasif.area_tecnica)
        if determinista["metodo"] == "vocabulario" or not clasif.categoria_compra:
            categoria, origen = determinista["categoria_compra"], f"determinista:{determinista['metodo']}"
        else:
            categoria, origen = clasif.categoria_compra, "modelo"
        # v2: el oficio SÍ puede nombrar marcas/modelos. No se rechaza: se activa el subflujo de Justificación
        # Técnica (detección determinista, con el modelo incluido: "Microsoft 365 E5").
        from mcp_server.herramientas import detectar_marcas

        marcas = detectar_marcas(estado["oficio"])
        salida |= {"categoria_compra": categoria, "origen_categoria": origen,
                   "categoria_propuesta_modelo": clasif.categoria_compra,
                   "codigo_insumo_obligatorio": codigo_insumo_obligatorio(categoria),
                   "marcas_en_oficio": marcas, "subflujo_justificacion_tecnica": bool(marcas)}
        ExpedienteCompra.objects.filter(pk=estado["expediente_id"]).update(
            area_tecnica=clasif.area_tecnica, categoria_compra=categoria,
            estado=ExpedienteCompra.Estado.EN_PROCESO_AGENTES,
        )
        return salida, {"clasificacion": salida, "area_tecnica": clasif.area_tecnica, "categoria_compra": categoria,
                        "marcas_oficio": marcas}

    # ------------------------------------------------------------------ 1b. Subflujo de Justificación Técnica
    @instrumentar(deps, agente_rol="agente_justificacion_tecnica", fase=FASE_JUSTIFICACION, grafo=GRAFO,
                  entrada=lambda e: {"marcas_oficio": e.get("marcas_oficio", [])})
    def agente_justificacion_tecnica(estado: dict, ctx: ContextoNodo):
        """Documenta la justificación de las marcas del oficio como ANEXO del expediente (sellado en bitácora)
        y traduce cada marca a un requisito funcional neutral para la especificación."""
        from mcp_server.herramientas import detectar_marcas

        marcas = estado.get("marcas_oficio") or []
        nombres = {m["marca"] for m in marcas}
        expediente = ExpedienteCompra.objects.get(pk=estado["expediente_id"])
        existente = JustificacionTecnica.objects.filter(expediente=expediente).first()
        if (existente and existente.estado == JustificacionTecnica.Estado.APROBADA
                and nombres <= {m["marca"] for m in existente.marcas_detectadas}):
            # Re-ejecución (p. ej. corrección del Director): la justificación aprobada sigue vigente.
            salida = {"accion": "justificacion_vigente", "anexo": "justificacion_tecnica",
                      "justificacion_tecnica": existente.contenido_sellable(),
                      "hash_contenido": existente.hash_contenido()}
            return salida, {"justificacion_tecnica": _resumen_justificacion(existente)}

        propuesta = ctx.llm("principal", "agente_justificacion_tecnica", PropuestaJustificacionTecnica,
                            prompts.JUSTIFICACION_TECNICA, {
                                "oficio": estado["oficio"], "unidad_requirente": estado["unidad_requirente"],
                                "marcas_detectadas": marcas,
                                "bien_o_servicio": estado.get("clasificacion", {}).get("bien_o_servicio"),
                            })
        if propuesta.salida_de_escape:
            return _escape(propuesta.model_dump(), propuesta.motivo_escape)
        requisitos = [r.model_dump() for r in propuesta.requisitos_neutrales]
        con_marca = [r["requisito_funcional"] for r in requisitos if detectar_marcas(r["requisito_funcional"])]
        if con_marca:  # la traducción "neutral" sigue nombrando marcas: no se puede usar en la especificación
            motivo = f"La traducción neutral propuesta para la Justificación Técnica contiene marcas: {con_marca}"
            return _escape({**propuesta.model_dump(), "salida_de_escape": True, "motivo_escape": motivo}, motivo)
        cubiertas = {m for m in nombres if any(_cubre(m, r["marca"]) for r in requisitos)}
        completa = bool(propuesta.motivo_tecnico.strip()) and cubiertas == nombres
        with transaction.atomic():
            justificacion, creada = JustificacionTecnica.objects.select_for_update().get_or_create(
                expediente=expediente)
            justificacion.marcas_detectadas = marcas
            justificacion.motivo_tecnico = propuesta.motivo_tecnico.strip()
            justificacion.categoria_motivo = propuesta.categoria_motivo or ""
            justificacion.requisitos_neutrales = requisitos
            justificacion.estado = (JustificacionTecnica.Estado.PROPUESTA if completa
                                    else JustificacionTecnica.Estado.PENDIENTE)
            justificacion.propuesta_por_agente = True
            justificacion.aprobado_por, justificacion.fecha_aprobacion = None, None
            justificacion.version = 1 if creada else justificacion.version + 1
            justificacion.save()
        salida = {"accion": "propuesta_agente", "anexo": "justificacion_tecnica",
                  "justificacion_tecnica": justificacion.contenido_sellable(),
                  "hash_contenido": justificacion.hash_contenido(),
                  "marcas_sin_traduccion": sorted(nombres - cubiertas),
                  "requiere_documentacion_humana": not completa}
        return salida, {"justificacion_tecnica": _resumen_justificacion(justificacion)}

    # ------------------------------------------------------------------ 2-5. Expertos de dominio
    def crear_experto(area: str):
        rol = f"agente_experto_{area}"

        @instrumentar(deps, agente_rol=rol, fase="redaccion_especificacion", grafo=GRAFO,
                      entrada=lambda e: {"ciclo": e.get("ciclo_reredaccion", 0),
                                         "observaciones_auditoria": e.get("observaciones_auditoria", [])})
        def experto(estado: dict, ctx: ContextoNodo):
            requerimiento = estado.get("clasificacion", {}).get("bien_o_servicio") or estado["oficio"]
            rag = ctx.herramienta("consultar_plantillas_rag", area_tecnica=area, requerimiento=requerimiento)
            precedentes = [{"titulo": p["titulo"], "contenido": p["contenido_markdown"][:3000]}
                           for p in rag.get("precedentes", [])]
            borrador = ctx.llm("principal", rol, BorradorEspecificacion, prompts.experto(area), {
                "oficio": estado["oficio"],
                "unidad_requirente": estado["unidad_requirente"],
                "clasificacion": estado.get("clasificacion"),
                "precedentes_aprobados": precedentes,
                "ciclo_reredaccion": estado.get("ciclo_reredaccion", 0),
                "borrador_anterior": estado.get("borrador"),
                "observaciones_auditoria": estado.get("observaciones_auditoria", []),
                "requisitos_compatibilidad": estado.get("justificacion_tecnica", {}).get("requisitos_compatibilidad", []),
            })
            salida = borrador.model_dump()
            if borrador.salida_de_escape:
                return _escape(salida, borrador.motivo_escape, {"borrador": salida})
            ExpedienteCompra.objects.filter(pk=estado["expediente_id"]).update(borrador_especificacion_json=salida)
            return salida, {"borrador": salida}

        experto.__name__ = rol
        return experto

    # ------------------------------------------------------------------ 6. Gestor de insumos
    @instrumentar(deps, agente_rol="agente_gestor_insumos", fase="asignacion_insumo", grafo=GRAFO,
                  entrada=lambda e: {"descripcion_bien": e.get("borrador", {}).get("descripcion_bien"),
                                     "area_tecnica": e.get("area_tecnica")})
    def agente_gestor_insumos(estado: dict, ctx: ContextoNodo):
        borrador = estado["borrador"]
        descripcion = borrador.get("descripcion_bien") or borrador.get("titulo", "")
        categoria = estado.get("categoria_compra")
        obligatorio = codigo_insumo_obligatorio(categoria)
        argumentos = {"descripcion_bien": descripcion, "area_tecnica": estado["area_tecnica"]}
        if categoria:
            argumentos["categoria_compra"] = categoria
        resultado = ctx.herramienta("buscar_codigo_insumo", **argumentos)
        candidatos = resultado.get("candidatos", [])
        codigos = [c["codigo_insumo"] for c in candidatos]
        codigo, metodo, justificacion = resultado.get("codigo_recomendado"), "herramienta", resultado.get("motivo") or ""

        from mcp_server.herramientas import UMBRAL_CONFIANZA

        ambiguo_entre_validos = bool(candidatos) and candidatos[0]["puntaje"]["total"] >= UMBRAL_CONFIANZA
        if not codigo and ambiguo_entre_validos:
            # Ambigüedad entre candidatos válidos: el LLM solo puede elegir entre ellos (nunca inventar).
            seleccion = ctx.llm("principal", "agente_gestor_insumos", SeleccionInsumo, prompts.GESTOR_INSUMOS, {
                "especificacion": borrador,
                "candidatos": [{k: c[k] for k in ("codigo_insumo", "nombre", "atributos_obligatorios")}
                               for c in candidatos[:3]],
            })
            if not seleccion.salida_de_escape and seleccion.codigo_insumo in codigos[:3]:
                codigo, metodo, justificacion = seleccion.codigo_insumo, "desambiguacion_llm", seleccion.justificacion
            else:
                justificacion = seleccion.motivo_escape or f"Código elegido fuera de los candidatos: {seleccion.codigo_insumo}"

        insumo = (CatalogoInsumo.objects.filter(codigo_insumo=codigo, area_tecnica=estado["area_tecnica"],
                                                activo=True).first() if codigo else None)
        if insumo is None and not obligatorio:
            # Software / servicios: el código es opcional ⇒ se continúa sin código y sin escalar.
            asignacion = AsignacionInsumo(
                salida_de_escape=False, categoria_compra=categoria, codigo_obligatorio=False, metodo="no_aplica",
                candidatos_considerados=codigos,
                justificacion=(f"Sin código de insumo aplicable con certeza para la categoría '{categoria}' "
                               f"(opcional). {justificacion}").strip(),
            )
            ExpedienteCompra.objects.filter(pk=estado["expediente_id"]).update(insumo_asignado=None)
            return asignacion.model_dump(), {"asignacion_insumo": asignacion.model_dump()}
        if insumo is None:
            asignacion = AsignacionInsumo(salida_de_escape=True, candidatos_considerados=codigos,
                                          categoria_compra=categoria, codigo_obligatorio=True,
                                          motivo_escape=f"No se pudo asignar un código de insumo con certeza. {justificacion}".strip())
            return _escape(asignacion.model_dump(), asignacion.motivo_escape, {"asignacion_insumo": asignacion.model_dump()})
        asignacion = AsignacionInsumo(
            salida_de_escape=False, codigo_insumo=insumo.codigo_insumo, nombre_insumo=insumo.nombre,
            renglon_presupuestario=insumo.renglon_presupuestario, metodo=metodo,
            categoria_compra=categoria, codigo_obligatorio=obligatorio,
            candidatos_considerados=codigos, justificacion=justificacion,
        )
        ExpedienteCompra.objects.filter(pk=estado["expediente_id"]).update(insumo_asignado=insumo)
        return asignacion.model_dump(), {"asignacion_insumo": asignacion.model_dump()}

    # ------------------------------------------------------------------ 7. Auditor anti-sesgo
    @instrumentar(deps, agente_rol="agente_auditor_compras", fase="auditoria_antisesgo", grafo=GRAFO,
                  entrada=lambda e: {"ciclo": e.get("ciclo_reredaccion", 0), "titulo": e.get("borrador", {}).get("titulo")})
    def agente_auditor_compras(estado: dict, ctx: ContextoNodo):
        borrador = estado["borrador"]
        ciclo = estado.get("ciclo_reredaccion", 0)
        herramienta = ctx.herramienta("auditar_sesgo_y_marcas", especificacion_json=json.dumps(borrador, ensure_ascii=False))
        revision = ctx.llm("auditor", "agente_auditor_compras", RevisionAuditorLLM, prompts.AUDITOR_COMPRAS, {
            "especificacion": borrador, "hallazgos_herramienta": herramienta.get("hallazgos", []),
        })
        aprobado = bool(herramienta.get("aprobado")) and revision.aprobado and not revision.salida_de_escape
        observaciones = [f"{h['detalle']} Sugerencia: {h['sugerencia']}" for h in herramienta.get("hallazgos", [])
                         if h.get("severidad") == "alta"] + list(revision.hallazgos)
        # Marcas en el oficio ⇒ la especificación sigue 100 % sin marcas (modo estricto de la herramienta) Y la
        # Justificación Técnica debe constar como anexo del expediente, sellada en la bitácora.
        anexo: dict = {"requerido": bool(estado.get("marcas_oficio"))}
        anexo_valido = True
        if anexo["requerido"]:
            justificacion = JustificacionTecnica.objects.filter(expediente_id=estado["expediente_id"]).first()
            anexo |= {"existe": justificacion is not None,
                      "estado": justificacion.estado if justificacion else None,
                      "sellado_en_bitacora": bool(justificacion) and verificar_sello_justificacion(justificacion)}
            anexo_valido = anexo["existe"] and anexo["sellado_en_bitacora"]
        if aprobado:
            observaciones = []
        resultado = ResultadoAuditoria(
            salida_de_escape=False, aprobado=aprobado and anexo_valido, ciclo=ciclo,
            hallazgos_herramienta=herramienta.get("hallazgos", []), hallazgos_modelo_auditor=revision.hallazgos,
            observaciones_para_reredaccion=observaciones, modelo_auditor=deps.llm_auditor.modelo,
            anexo_justificacion=anexo,
        )
        ExpedienteCompra.objects.filter(pk=estado["expediente_id"]).update(
            auditoria_antisesgo_aprobada=aprobado and anexo_valido, observaciones_antisesgo=observaciones,
        )
        actualizacion: dict = {"auditoria": resultado.model_dump(), "observaciones_auditoria": observaciones}
        if aprobado and not anexo_valido:  # no es un defecto de redacción: re-redactar no lo corrige
            motivo = ("El oficio menciona marcas/modelos y su Justificación Técnica no consta como anexo sellado "
                      "en la bitácora del expediente.")
            resultado.salida_de_escape, resultado.motivo_escape = True, motivo
            return _escape(resultado.model_dump(), motivo, {**actualizacion, "auditoria": resultado.model_dump()})
        if not aprobado:
            if revision.salida_de_escape:
                motivo = f"El modelo auditor activó la salida de escape: {revision.motivo_escape}"
            elif ciclo >= MAX_CICLOS_REREDACCION:
                motivo = (f"Persisten hallazgos de sesgo/contradicción tras {MAX_CICLOS_REREDACCION} ciclos de "
                          f"re-redacción: {'; '.join(observaciones)[:800]}")
            else:
                actualizacion["ciclo_reredaccion"] = ciclo + 1
                return resultado.model_dump(), actualizacion
            resultado.salida_de_escape, resultado.motivo_escape = True, motivo
            return _escape(resultado.model_dump(), motivo, actualizacion)
        return resultado.model_dump(), actualizacion

    def ruta_auditoria(estado: dict) -> str:
        if estado.get("salida_de_escape"):
            return "salida_de_escape"
        if estado.get("auditoria", {}).get("aprobado"):
            return "agente_revisor_final"
        return f"agente_experto_{estado['area_tecnica']}"

    def documento(estado: dict):
        borrador = estado["borrador"]
        return estado["area_tecnica"], borrador.get("titulo", ""), {
            **borrador, "codigo_insumo": estado.get("asignacion_insumo", {}).get("codigo_insumo"),
            "auditoria_antisesgo_aprobada": estado.get("auditoria", {}).get("aprobado"),
        }

    expertos = [f"agente_experto_{a}" for a in AREAS_TECNICAS]

    def ruta_orquestador(e: dict) -> str:
        if e.get("salida_de_escape"):
            return "salida_de_escape"
        return "agente_justificacion_tecnica" if e.get("marcas_oficio") else f"agente_experto_{e['area_tecnica']}"

    g = StateGraph(EstadoEspecificacion)
    g.add_node("agente_orquestador", agente_orquestador)
    g.add_node("agente_justificacion_tecnica", agente_justificacion_tecnica)
    for area in AREAS_TECNICAS:
        g.add_node(f"agente_experto_{area}", crear_experto(area))
        g.add_conditional_edges(f"agente_experto_{area}", ruta_escape_o("agente_gestor_insumos"),
                                ["agente_gestor_insumos", "salida_de_escape"])
    g.add_node("agente_gestor_insumos", agente_gestor_insumos)
    g.add_node("agente_auditor_compras", agente_auditor_compras)
    g.add_node("agente_revisor_final", crear_nodo_revisor_final(deps, grafo=GRAFO, ambito="expediente", documento=documento))
    g.add_node("pausa_revision_humana", crear_nodo_pausa_director(deps, grafo=GRAFO, ambito="expediente"))
    g.add_node("salida_de_escape", crear_nodo_escape(deps, grafo=GRAFO, ambito="expediente"))

    g.add_edge(START, "agente_orquestador")
    g.add_conditional_edges("agente_orquestador", ruta_orquestador,
                            expertos + ["agente_justificacion_tecnica", "salida_de_escape"])
    g.add_conditional_edges(
        "agente_justificacion_tecnica",
        lambda e: "salida_de_escape" if e.get("salida_de_escape") else f"agente_experto_{e['area_tecnica']}",
        expertos + ["salida_de_escape"],
    )
    g.add_conditional_edges("agente_gestor_insumos", ruta_escape_o("agente_auditor_compras"),
                            ["agente_auditor_compras", "salida_de_escape"])
    g.add_conditional_edges("agente_auditor_compras", ruta_auditoria,
                            [f"agente_experto_{a}" for a in AREAS_TECNICAS] + ["agente_revisor_final", "salida_de_escape"])
    g.add_conditional_edges("agente_revisor_final", ruta_escape_o("pausa_revision_humana"),
                            ["pausa_revision_humana", "salida_de_escape"])
    g.add_edge("pausa_revision_humana", END)
    g.add_edge("salida_de_escape", END)
    return g.compile(checkpointer=checkpointer if checkpointer is not None else InMemorySaver())


def ejecutar_grafo_especificacion(expediente: ExpedienteCompra, deps: Dependencias | None = None,
                                  checkpointer=None, observaciones_director: str = "") -> EjecucionGrafo:
    """Ejecuta el grafo hasta la pausa de revisión humana (o la salida de escape).

    ``observaciones_director``: correcciones solicitadas por el Director; el experto las recibe como
    observaciones obligatorias desde el primer borrador.
    """
    import uuid

    deps = deps or Dependencias.produccion()
    with transaction.atomic():
        # Un borrador nuevo deja sin efecto la firma técnica y el Vo.Bo. de versiones anteriores.
        ExpedienteCompra.objects.filter(pk=expediente.pk).update(
            estado=ExpedienteCompra.Estado.EN_PROCESO_AGENTES, salida_de_escape_activa=False, motivo_salida_escape="",
            firmado_por=None, fecha_firma=None, hash_firma="", visto_bueno_por=None, fecha_visto_bueno=None,
        )
    grafo = construir_grafo_especificacion(deps, checkpointer)
    observaciones = [f"Corrección solicitada por el Director de TI: {observaciones_director}"] if observaciones_director else []
    estado_inicial = {
        "expediente_id": expediente.pk, "codigo_expediente": expediente.codigo_expediente,
        "unidad_requirente": expediente.unidad_requirente, "oficio": expediente.oficio_solicitud_texto,
        "ciclo_reredaccion": 0, "salida_de_escape": False, "hashes_bitacora": [], "tokens_totales": 0,
        "observaciones_auditoria": observaciones,
    }
    return ejecutar(grafo, estado_inicial, nombre=GRAFO,
                    thread_id=f"especificacion-{expediente.pk}-{uuid.uuid4().hex[:8]}",
                    etiquetas={"codigo_expediente": expediente.codigo_expediente})
