"""Grafo LangGraph de evaluación de ofertas y emisión del Dictamen Técnico.

    START → agente_evaluador_ofertas ─► agente_revisor_final (Proxy DTI) ─► pausa_revision_humana ─► END
                     │                          │
                     └──────────────► salida_de_escape ─► END

El AgenteEvaluadorOfertas combina tres controles para no alucinar:
1. El modelo principal extrae, renglón por renglón, lo ofertado y la página exacta.
2. Se verifica de forma determinista que lo citado conste en esa página y se recalifica con la
   herramienta MCP ``verificar_regla_producto_superior`` (SUPERA_VALIDO ⇒ cumple).
3. El modelo auditor (otro proveedor) hace la validación cruzada de la matriz.
4. v2: el dictamen sale 100 % sin marcas — lo ofertado se traduce con la Justificación Técnica del expediente
   (``neutralizar_marcas``) y ``auditar_sesgo_y_marcas`` (modo estricto) bloquea cualquier marca restante.
Cualquier evidencia faltante, cita no verificable o discrepancia activa la Salida de Escape.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Optional

from core.models import (
    EvaluacionOferta, ExpedienteCompra, JustificacionTecnica, sellar_dictamen, verificar_sello_justificacion,
)
from mcp_server.herramientas import neutralizar_marcas

from . import prompts
from .comun import (
    EjecucionGrafo, EstadoBase, crear_nodo_escape, crear_nodo_pausa_director, crear_nodo_revisor_final,
    ejecutar, ruta_escape_o,
)
from .esquemas import EvaluacionOfertaLLM, ItemEvaluadoLLM, ResultadoEvaluacion, VerificacionCruzadaLLM
from .infraestructura import ContextoNodo, Dependencias, instrumentar

GRAFO = "grafo_dictamen"
_MARCADOR_PAGINA = re.compile(r"<!--\s*pagina\s+(\d+)\s*-->", re.IGNORECASE)
_NUMERO = re.compile(r"\d+(?:[.,]\d+)?")
CUMPLIMIENTO = {"CUMPLE", "SUPERA_VALIDO"}


class EstadoDictamen(EstadoBase, total=False):
    especificacion: dict
    evaluacion: dict


def _normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", texto)


def paginas_oferta(texto: str) -> dict[int, str]:
    """Divide el texto extraído (marcadores ``<!-- pagina N -->`` del extractor) en páginas."""
    partes = _MARCADOR_PAGINA.split(texto or "")
    if len(partes) == 1:
        return {1: texto or ""}
    paginas: dict[int, str] = {}
    for i in range(1, len(partes), 2):
        numero = int(partes[i])
        paginas[numero] = paginas.get(numero, "") + partes[i + 1]
    return paginas


def evidencia_en_pagina(paginas: dict[int, str], pagina: Optional[int], ofertado: Optional[str]) -> bool:
    """True si lo citado por el agente consta en la página indicada (números y palabras clave)."""
    if not pagina or not ofertado or pagina not in paginas:
        return False
    texto_pagina = _normalizar(paginas[pagina])
    cita = _normalizar(ofertado)
    numeros = _NUMERO.findall(cita)
    if numeros:
        return all(re.search(rf"(?<![\d.,]){re.escape(n)}(?![\d])", texto_pagina) for n in numeros)
    palabras = [p for p in re.findall(r"[a-z0-9]{4,}", cita)]
    return bool(palabras) and sum(p in texto_pagina for p in palabras) / len(palabras) >= 0.6


def _clave(texto: str) -> str:
    return _normalizar(texto).strip(" .:")


def requisitos_evaluables(espec: dict) -> list[dict]:
    """Características de la especificación + la garantía (campo propio) como requisito verificable.

    Defecto encontrado con LLM reales: la garantía vivía fuera de ``caracteristicas`` y ningún ítem del
    dictamen la verificaba; el Revisor Final lo detectó y escaló. Ahora se evalúa siempre.
    """
    requisitos = [dict(c) for c in espec.get("caracteristicas") or []]
    garantia = (espec.get("garantia") or "").strip()
    if garantia and not any(_clave(c["caracteristica"]).startswith("garantia") for c in requisitos):
        requisitos.append({"caracteristica": "Garantía", "especificacion_minima": garantia})
    return requisitos


def construir_grafo_dictamen(deps: Dependencias, checkpointer=None):
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph

    @instrumentar(deps, agente_rol="agente_evaluador_ofertas", fase="evaluacion_oferta", grafo=GRAFO,
                  entrada=lambda e: {"oferta_id": e["oferta_id"],
                                     "requisitos": len(requisitos_evaluables(e.get("especificacion", {})))})
    def agente_evaluador_ofertas(estado: dict, ctx: ContextoNodo):
        oferta = EvaluacionOferta.objects.select_related("expediente").get(pk=estado["oferta_id"])
        espec = estado["especificacion"]
        caracteristicas = requisitos_evaluables(espec)

        def escape(motivo: str, items: list[ItemEvaluadoLLM], discrepancias: list[str] | None = None):
            resultado = ResultadoEvaluacion(salida_de_escape=True, motivo_escape=motivo, items=items,
                                            dictamen_binario="PENDIENTE", discrepancias=discrepancias or [])
            oferta.matriz_evaluacion_json = []
            oferta.salida_de_escape_activa, oferta.motivo_salida_escape = True, motivo
            oferta.save()
            salida = resultado.model_dump()
            return salida, {"evaluacion": salida, "salida_de_escape": True, "motivo_escape": motivo}

        if not oferta.expediente.aprobado_por_director or not caracteristicas:
            return escape("La especificación del expediente no está aprobada por el Director de TI o no tiene "
                          "características: no hay contra qué evaluar.", [])
        if not (oferta.texto_oferta_extraido or "").strip():
            return escape("La oferta no tiene texto extraído.", [])

        # 1) Modelo principal: matriz renglón por renglón con cita y página.
        llm = ctx.llm("principal", "agente_evaluador_ofertas", EvaluacionOfertaLLM, prompts.EVALUADOR_OFERTAS, {
            "especificacion_aprobada": {"titulo": espec.get("titulo"), "caracteristicas": caracteristicas},
            "proveedor": oferta.nombre_proveedor,
            "oferta_texto_con_paginas": oferta.texto_oferta_extraido,
        })
        items = list(llm.items)
        if llm.salida_de_escape:
            return escape(llm.motivo_escape or "", items)

        # 2) Controles deterministas.
        esperados = [_clave(c["caracteristica"]) for c in caracteristicas]
        if [_clave(i.requisito) for i in items] != esperados:
            return escape("La matriz no cubre exactamente los requisitos de la especificación (faltan, sobran o "
                          "cambió el orden).", items)
        faltantes = [i.requisito for i in items
                     if not i.ofertado_por_proveedor or i.pagina_evidencia is None or i.calificacion_item is None]
        if faltantes:
            return escape(f"Oferta incompleta: no consta evidencia para {', '.join(faltantes)}.", items)
        paginas = paginas_oferta(oferta.texto_oferta_extraido)
        no_verificables = [f"{i.requisito} (pág. {i.pagina_evidencia})" for i in items
                           if not evidencia_en_pagina(paginas, i.pagina_evidencia, i.ofertado_por_proveedor)]
        if no_verificables:
            return escape(f"Citas no verificables en la página indicada: {', '.join(no_verificables)}.", items)

        discrepancias: list[str] = []
        corregidos: list[ItemEvaluadoLLM] = []
        for item, carac in zip(items, caracteristicas):
            regla = ctx.herramienta("verificar_regla_producto_superior",
                                    requisito_minimo=f"{carac['caracteristica']}: {carac['especificacion_minima']}",
                                    ofertado_proveedor=item.ofertado_por_proveedor)
            calif_regla = regla.get("calificacion_item")
            if calif_regla in CUMPLIMIENTO | {"NO_CUMPLE"}:
                if (calif_regla in CUMPLIMIENTO) != (item.calificacion_item in CUMPLIMIENTO):
                    discrepancias.append(f"{item.requisito}: modelo={item.calificacion_item}, regla={calif_regla}")
                item = item.model_copy(update={
                    "calificacion_item": calif_regla,
                    "justificacion": f"{item.justificacion} [Regla de producto superior: {regla.get('justificacion')}]".strip(),
                })
            corregidos.append(item)
        if discrepancias:
            return escape("Discrepancia entre el modelo evaluador y la regla determinista de producto superior: "
                          + "; ".join(discrepancias), corregidos, discrepancias)

        # 3) Validación cruzada con el modelo auditor.
        cruzada = ctx.llm("auditor", "agente_evaluador_ofertas:validacion_cruzada", VerificacionCruzadaLLM,
                          prompts.AUDITOR_EVALUACION, {
                              "matriz": [i.model_dump() for i in corregidos],
                              "oferta_texto_con_paginas": oferta.texto_oferta_extraido,
                          })
        if cruzada.salida_de_escape or not cruzada.de_acuerdo:
            return escape("El modelo auditor no coincide con la evaluación: "
                          + ("; ".join(cruzada.discrepancias) or (cruzada.motivo_escape or "")),
                          corregidos, cruzada.discrepancias)

        # 4) Dictamen 100 % sin marcas: la cita literal de la oferta (que puede nombrar la marca ofertada) ya se
        #    verificó en su página; en el documento se traduce al requisito neutral de la Justificación Técnica y el
        #    control anti-sesgo (modo estricto) bloquea cualquier marca que siga presente.
        justificacion = JustificacionTecnica.objects.filter(expediente=oferta.expediente).first()
        if justificacion is not None and (justificacion.estado != JustificacionTecnica.Estado.APROBADA
                                          or not verificar_sello_justificacion(justificacion)):
            return escape("La Justificación Técnica de marcas del expediente no está aprobada o no coincide con su "
                          "sello en la bitácora.", corregidos)
        equivalencias = justificacion.equivalencias() if justificacion else {}
        evidencia_literal, neutralizados = [], []
        for item in corregidos:
            cambios, reemplazos = {}, []
            for campo in ("requisito", "especificacion_minima", "ofertado_por_proveedor", "justificacion"):
                neutral = neutralizar_marcas(getattr(item, campo) or "", equivalencias)
                if neutral["reemplazos"]:
                    cambios[campo] = neutral["texto"]
                    reemplazos += neutral["reemplazos"]
            if reemplazos:
                evidencia_literal.append({"requisito": item.requisito, "ofertado_literal": item.ofertado_por_proveedor,
                                          "pagina_evidencia": item.pagina_evidencia, "reemplazos": reemplazos})
            neutralizados.append(item.model_copy(update=cambios))
        auditoria = ctx.herramienta("auditar_sesgo_y_marcas", especificacion_json=json.dumps(
            {"matriz": [i.model_dump() for i in neutralizados]}, ensure_ascii=False))
        marcas_restantes = [h for h in auditoria.get("hallazgos", []) if h.get("tipo") == "marca"]
        if marcas_restantes:
            return escape("El auditor anti-sesgo bloqueó el dictamen: contiene marcas explícitas ("
                          + ", ".join(sorted({h["marca"] for h in marcas_restantes})) + ").", neutralizados)
        corregidos = neutralizados

        calificaciones = {i.calificacion_item for i in corregidos}
        resultado = ResultadoEvaluacion(
            salida_de_escape=False, items=corregidos,
            dictamen_binario="NO_CUMPLE" if "NO_CUMPLE" in calificaciones else "SI_CUMPLE",
        )
        oferta.matriz_evaluacion_json = [
            {**i.model_dump(include={"requisito", "especificacion_minima", "ofertado_por_proveedor",
                                     "pagina_evidencia", "calificacion_item", "justificacion"})}
            for i in corregidos
        ]
        oferta.salida_de_escape_activa, oferta.motivo_salida_escape = False, ""
        oferta.save()  # aplica la regla binaria del modelo
        if oferta.dictamen_binario != resultado.dictamen_binario:  # defensa en profundidad
            return escape("El dictamen calculado por el modelo de datos difiere del agente.", corregidos)
        sello = sellar_dictamen(oferta, agente_rol="agente_evaluador_ofertas",
                                modelo_llm=", ".join(dict.fromkeys(ctx.modelos)))
        salida = {**resultado.model_dump(), "hash_dictamen": sello.hash_actual,
                  "auditoria_antisesgo_dictamen": {"aprobado": True, "modo": auditoria.get("modo", "estricto"),
                                                   "marcas_neutralizadas": len(evidencia_literal)},
                  "evidencia_literal_oferta": evidencia_literal,
                  "anexo_justificacion": {"requerido": justificacion is not None,
                                          "sellado_en_bitacora": justificacion is not None}}
        return salida, {"evaluacion": salida}

    def documento(estado: dict):
        expediente = ExpedienteCompra.objects.get(pk=estado["expediente_id"])
        return expediente.area_tecnica, estado["especificacion"].get("titulo", ""), {
            "especificacion": estado["especificacion"], "evaluacion": estado.get("evaluacion"),
        }

    g = StateGraph(EstadoDictamen)
    g.add_node("agente_evaluador_ofertas", agente_evaluador_ofertas)
    g.add_node("agente_revisor_final", crear_nodo_revisor_final(deps, grafo=GRAFO, ambito="oferta", documento=documento))
    g.add_node("pausa_revision_humana", crear_nodo_pausa_director(deps, grafo=GRAFO, ambito="oferta"))
    g.add_node("salida_de_escape", crear_nodo_escape(deps, grafo=GRAFO, ambito="oferta"))
    g.add_edge(START, "agente_evaluador_ofertas")
    g.add_conditional_edges("agente_evaluador_ofertas", ruta_escape_o("agente_revisor_final"),
                            ["agente_revisor_final", "salida_de_escape"])
    g.add_conditional_edges("agente_revisor_final", ruta_escape_o("pausa_revision_humana"),
                            ["pausa_revision_humana", "salida_de_escape"])
    g.add_edge("pausa_revision_humana", END)
    g.add_edge("salida_de_escape", END)
    return g.compile(checkpointer=checkpointer if checkpointer is not None else InMemorySaver())


def ejecutar_grafo_dictamen(oferta: EvaluacionOferta, deps: Dependencias | None = None,
                            checkpointer=None) -> EjecucionGrafo:
    """Evalúa una oferta contra la especificación aprobada del expediente."""
    deps = deps or Dependencias.produccion()
    expediente = oferta.expediente
    grafo = construir_grafo_dictamen(deps, checkpointer)
    estado_inicial = {
        "expediente_id": expediente.pk, "oferta_id": oferta.pk,
        "especificacion": expediente.borrador_especificacion_json or {},
        "salida_de_escape": False, "hashes_bitacora": [], "tokens_totales": 0,
    }
    import uuid

    return ejecutar(grafo, estado_inicial, nombre=GRAFO, thread_id=f"dictamen-{oferta.pk}-{uuid.uuid4().hex[:8]}",
                    etiquetas={"codigo_expediente": expediente.codigo_expediente, "proveedor": oferta.nombre_proveedor})
