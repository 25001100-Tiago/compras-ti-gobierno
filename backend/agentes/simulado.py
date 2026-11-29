"""Modo ``simulado``: agentes deterministas que sustituyen a los LLM cuando no hay OPENROUTER_API_KEY.

Sirve para demostraciones, la auditoría e2e y la evaluación de la *canalización* (herramientas MCP,
controles anti-alucinación, bitácora, Kafka, MLflow) sin depender de un proveedor externo. NO mide la
calidad de un LLM: en la bitácora el modelo queda registrado como ``simulado/...`` para que nunca se
confunda con un dictamen producido por un modelo real.

Comportamiento (imita errores típicos de un LLM para ejercitar los controles):
- El experto copia literalmente los requisitos del oficio en el primer borrador (incluidas marcas
  ocultas) y solo las sustituye por características genéricas al recibir observaciones del auditor.
- El evaluador extrae de la oferta, por palabras clave, el valor ofertado y la página donde consta.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

from .esquemas import AREAS_TECNICAS

MODELO_PRINCIPAL_SIMULADO = "simulado/principal-determinista"
MODELO_AUDITOR_SIMULADO = "simulado/auditor-determinista"

_PALABRAS_AREA = {
    "ciberseguridad": ["firewall", "edr", "antivirus", "soc", "certificado", "ssl", "tls", "mfa", "fido",
                       "pentest", "penetracion", "vulnerabilidad", "endpoint", "amenaza"],
    "infraestructura_nube": ["servidor", "switch", "almacenamiento", "san", "nas", "wifi", "wi-fi", "inalambrico",
                             "punto de acceso", "nube", "iaas", "respaldo", "rack", "virtualizacion", "red lan"],
    "desarrollo_software": ["desarrollo", "software", "licencia", "ofimatica", "sistema operativo", "contenedor",
                            "kubernetes", "aplicacion", "correo"],
    "soporte_hardware": ["computadora", "portatil", "laptop", "escritorio", "monitor", "impresora", "ups",
                         "estacion", "todo en uno", "mantenimiento", "teclado", "pulgadas"],
}

# Conocimiento "experto" para traducir líneas de producto a características neutrales.
_EQUIVALENCIAS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?:intel\s+)?core\s*i[3579](?:[-\s]\d{4,5}\w*)?(?:\s+de\s+\d+\s*\.?\s*[ªa]?\s*generaci[oó]n)?", re.I),
     "procesador x86-64 con al menos 8 núcleos físicos"),
    (re.compile(r"(?:tipo\s+|similar\s+a\s+)?(?:dell\s+)?opti[\s-]*plex(?:\s+\d+)?", re.I), "en formato de escritorio compacto"),
    (re.compile(r"(?:compatible\s+con\s+(?:la\s+l[ií]nea\s+)?)?(?:cisco\s+)?catalyst(?:\s+\d+)?", re.I),
     "administrable mediante estándares abiertos (SNMPv3, NETCONF)"),
    (re.compile(r"microsoft\s*365(?:\s+[ef]\d)?", re.I), "suite ofimática en la nube con correo y almacenamiento"),
    (re.compile(r"(?:lenovo\s+)?think[\s-]*pad(?:\s+\w*\d\w*)?(?:\s+o\s+similar)?", re.I), "portátil"),
    (re.compile(r"(?:fortinet\s+)?forti[\s-]*gate(?:\s+\w*\d\w*)?(?:\s+o\s+superior)?", re.I), "de nueva generación"),
    (re.compile(r"(?:tipo\s+)?(?:marca\s+)?APC\s+smart[\s-]*ups(?:\s+\w*\d\w*)?", re.I), "en línea de doble conversión"),
    (re.compile(r"(?:tipo\s+)?(?:dell\s+)?power[\s-]*edge(?:\s+\w*\d\w*)?", re.I), "en formato rack de 2U"),
    (re.compile(r"(?:tipo\s+)?(?:crowdstrike\s+)?falcon(?:\s+(?:pro|enterprise|insight))?", re.I),
     "con detección y respuesta en el endpoint (EDR) gestionada desde consola en la nube"),
]


def _norm(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()


def neutralizar(texto: str) -> str:
    """Sustituye marcas/modelos por características neutrales y elimina menciones residuales."""
    from mcp_server.herramientas import _MARCAS_RE

    for patron, reemplazo in _EQUIVALENCIAS:
        texto = patron.sub(reemplazo, texto)
    for patron, _ in _MARCAS_RE:
        texto = patron.sub("", texto)
    texto = re.sub(r"\s+(o\s+similar|o\s+equivalente)\b", "", texto, flags=re.I)
    return re.sub(r"\s{2,}", " ", texto).strip(" ,;")


def requisitos_del_oficio(oficio: str) -> list[dict[str, str]]:
    """Líneas tipo ``- Característica: valor mínimo``."""
    reqs = []
    for linea in oficio.splitlines():
        m = re.match(r"^\s*[-•*]\s*([^:]{3,80}):\s*(.+?)\s*$", linea)
        if m:
            reqs.append({"caracteristica": m.group(1).strip(), "especificacion_minima": m.group(2).strip().rstrip(".")})
    return reqs


def objeto_del_oficio(oficio: str) -> str:
    m = re.search(r"solicita(?:n)?\s+(?:la\s+(?:adquisici[oó]n|compra|contrataci[oó]n)\s+de\s+)?(.+?)(?:[.:\n]|$)", oficio, re.I)
    objeto = m.group(1) if m else oficio.splitlines()[0]
    return re.sub(r"^\s*\d+\s+", "", objeto).strip()


def _cantidad(oficio: str) -> int | None:
    m = re.search(r"solicita(?:n)?\s+(?:la\s+\w+\s+de\s+)?(\d+)\s", oficio, re.I)
    return int(m.group(1)) if m else None


def _clasificar(oficio: str) -> tuple[str | None, float]:
    # Se clasifica por lo solicitado (desde "solicita…"), no por el nombre de la unidad requirente:
    # "La Unidad de Desarrollo solicita monitores" es soporte de hardware, no desarrollo de software.
    m = re.search(r"solicita(?:n)?\b", oficio, re.I)
    texto = _norm(oficio[m.end():] if m else oficio)
    objeto = _norm(objeto_del_oficio(oficio))
    # El objeto solicitado pesa más que los requisitos ("portátil con Wi-Fi 6" sigue siendo hardware).
    puntajes = {a: sum(texto.count(p) + 3 * objeto.count(p) for p in _PALABRAS_AREA[a]) for a in AREAS_TECNICAS}
    mejor = max(puntajes, key=puntajes.get)
    total = sum(puntajes.values())
    return (mejor, puntajes[mejor] / total) if total else (None, 0.0)


# ---------------------------------------------------------------------------- justificación técnica
_MOTIVOS = [
    (re.compile(r"tenant|identidad institucional|directorio|integraci[oó]n nativa|compatib\w+|infraestructura (actual|existente)",
                re.I), "compatibilidad"),
    (re.compile(r"continuidad|sin interrupci[oó]n", re.I), "continuidad_operativa"),
    (re.compile(r"estandariza\w*|pol[ií]tica de seguridad|est[aá]ndar de seguridad", re.I), "estandarizacion_seguridad"),
]


def _justificacion_tecnica(ctx: dict[str, Any]) -> dict[str, Any]:
    """Toma del oficio la oración que motiva la compatibilidad (sin inventar) y traduce cada marca a un requisito
    funcional neutral. Sin motivo en el oficio, lo deja vacío para que lo documente el analista."""
    oraciones = re.split(r"(?<=[.;])\s+|\n", ctx["oficio"])
    motivo, categoria = "", None
    for oracion in oraciones:
        for patron, cat in _MOTIVOS:
            if patron.search(oracion):
                motivo, categoria = oracion.strip(), cat
                break
        if motivo:
            break
    tenant = bool(re.search(r"tenant|identidad institucional", ctx["oficio"], re.I))
    requisitos = []
    for m in ctx.get("marcas_detectadas") or []:
        base = neutralizar(m["fragmento"]) or "solución"
        if tenant:
            requisito = (f"{base} con integración nativa y sincronización directa con el tenant de identidad "
                         "institucional vigente")
        else:
            requisito = (f"{base} con interoperabilidad e integración nativa con la plataforma institucional vigente, "
                         "verificable mediante estándares abiertos")
        requisitos.append({"marca": m["marca"], "requisito_funcional": requisito[:1].upper() + requisito[1:]})
    return {"salida_de_escape": False, "motivo_tecnico": motivo, "categoria_motivo": categoria,
            "requisitos_neutrales": requisitos}


# ---------------------------------------------------------------------------- evaluador de ofertas
def _palabras_clave(caracteristica: str) -> list[str]:
    vacias = {"del", "de", "la", "el", "los", "las", "para", "con", "por", "minimo", "maximo", "tecnico", "tecnica"}
    return [p for p in re.findall(r"[a-z]{4,}", _norm(caracteristica)) if p not in vacias]


def _buscar_en_oferta(texto: str, caracteristica: str) -> tuple[str | None, int | None]:
    from .grafo_dictamen import paginas_oferta

    claves = _palabras_clave(caracteristica)
    for pagina, contenido in sorted(paginas_oferta(texto).items()):
        for linea in contenido.splitlines():
            ln = _norm(linea)
            if claves and all(c in ln for c in claves):
                celdas = [c.strip() for c in linea.strip().strip("|").split("|") if c.strip()]
                if len(celdas) >= 2:
                    return celdas[-1], pagina
                if ":" in linea:
                    return linea.split(":", 1)[1].strip().rstrip("."), pagina
    return None, None


def _evaluar_oferta(ctx: dict[str, Any]) -> dict[str, Any]:
    from mcp_server.herramientas import verificar_regla_producto_superior

    items, faltantes = [], []
    for c in ctx["especificacion_aprobada"]["caracteristicas"]:
        ofertado, pagina = _buscar_en_oferta(ctx["oferta_texto_con_paginas"], c["caracteristica"])
        calificacion = None
        if ofertado:
            regla = verificar_regla_producto_superior(f"{c['caracteristica']}: {c['especificacion_minima']}", ofertado)
            calificacion = regla["calificacion_item"]
            if calificacion == "REVISION_HUMANA":
                calificacion = "CUMPLE" if _norm(c["especificacion_minima"]) in _norm(ofertado) else None
        if calificacion is None:
            faltantes.append(c["caracteristica"])
        items.append({"requisito": c["caracteristica"], "especificacion_minima": c["especificacion_minima"],
                      "ofertado_por_proveedor": ofertado, "pagina_evidencia": pagina, "calificacion_item": calificacion,
                      "justificacion": "Extracción determinista (modo simulado)."})
    if faltantes:
        return {"salida_de_escape": True, "items": items,
                "motivo_escape": f"La oferta no permite verificar: {', '.join(faltantes)}."}
    return {"salida_de_escape": False, "items": items}


# ---------------------------------------------------------------------------- guiones
def guion_principal(rol: str, esquema, ctx: dict[str, Any]) -> dict[str, Any]:
    if rol == "agente_orquestador":
        area, confianza = _clasificar(ctx["oficio"])
        if area is None:
            return {"salida_de_escape": True, "motivo_escape": "El oficio no describe un bien o servicio de TI identificable."}
        return {"salida_de_escape": False, "area_tecnica": area, "confianza": round(confianza, 2),
                "bien_o_servicio": neutralizar(objeto_del_oficio(ctx["oficio"])), "cantidad": _cantidad(ctx["oficio"]),
                "justificacion": "Clasificación por vocabulario técnico (modo simulado)."}

    if rol == "agente_justificacion_tecnica":
        return _justificacion_tecnica(ctx)

    if rol.startswith("agente_experto_"):
        oficio = ctx["oficio"]
        reqs = requisitos_del_oficio(oficio)
        if not reqs:
            return {"salida_de_escape": True, "motivo_escape": "El oficio no contiene requisitos técnicos medibles."}
        corregir = bool(ctx.get("observaciones_auditoria"))
        limpiar = neutralizar if corregir else (lambda t: t)  # 1.er borrador: copia literal (fuga típica de marcas)
        caracteristicas = [{"caracteristica": limpiar(r["caracteristica"]), "especificacion_minima": limpiar(r["especificacion_minima"])}
                           for r in reqs if not _norm(r["caracteristica"]).startswith("garant")]
        caracteristicas += [{"caracteristica": "Compatibilidad e interoperabilidad", "especificacion_minima": req}
                            for req in ctx.get("requisitos_compatibilidad") or []]
        garantia = next((r["especificacion_minima"] for r in reqs if _norm(r["caracteristica"]).startswith("garant")), "")
        objeto = objeto_del_oficio(oficio)
        plazo = re.search(r"plazo\s+de\s+entrega[^.\n]*", oficio, re.I)
        return {
            "salida_de_escape": False,
            "titulo": neutralizar(objeto)[:1].upper() + neutralizar(objeto)[1:],
            "descripcion_bien": neutralizar(objeto),
            "cantidad": _cantidad(oficio),
            "caracteristicas": caracteristicas,
            "garantia": garantia or "Mínimo 1 año contra defectos de fabricación",
            "condiciones_entrega": plazo.group(0) if plazo else "Plazo de entrega de 45 días calendario",
            "precedentes_citados": [p["titulo"] for p in ctx.get("precedentes_aprobados", [])][:1],
        }

    if rol == "agente_gestor_insumos":
        descripcion = _norm(ctx["especificacion"].get("descripcion_bien", ""))
        mejor = max(ctx["candidatos"], key=lambda c: sum(p in descripcion for p in _palabras_clave(c["nombre"])))
        return {"salida_de_escape": False, "codigo_insumo": mejor["codigo_insumo"],
                "justificacion": "Mayor coincidencia de vocabulario con la especificación (modo simulado)."}

    if rol == "agente_evaluador_ofertas":
        return _evaluar_oferta(ctx)

    if rol == "agente_revisor_final":
        return {"salida_de_escape": False, "consistente_con_rag": True,
                "resumen_ejecutivo": "Documento generado en MODO SIMULADO (sin LLM). Revisar íntegramente antes de firmar.",
                "puntos_de_atencion": ["Generado sin modelo de lenguaje real: validar redacción y valores."]}
    raise ValueError(f"Rol sin comportamiento simulado: {rol}")


def guion_auditor(rol: str, esquema, ctx: dict[str, Any]) -> dict[str, Any]:
    if rol == "agente_auditor_compras":
        hallazgos = [f"{h['tipo']}: {h['fragmento']}" for h in ctx.get("hallazgos_herramienta", []) if h.get("severidad") == "alta"]
        return {"salida_de_escape": False, "aprobado": not hallazgos, "hallazgos": hallazgos}
    if rol.endswith("validacion_cruzada"):
        from .grafo_dictamen import evidencia_en_pagina, paginas_oferta

        paginas = paginas_oferta(ctx["oferta_texto_con_paginas"])
        discrepancias = [f"{i['requisito']}: cita no verificable" for i in ctx["matriz"]
                         if not evidencia_en_pagina(paginas, i["pagina_evidencia"], i["ofertado_por_proveedor"])]
        return {"salida_de_escape": False, "de_acuerdo": not discrepancias, "discrepancias": discrepancias}
    raise ValueError(f"Rol sin comportamiento simulado: {rol}")


def crear_llms_simulados():
    from .infraestructura import LLMSimulado

    return LLMSimulado(MODELO_PRINCIPAL_SIMULADO, guion_principal), LLMSimulado(MODELO_AUDITOR_SIMULADO, guion_auditor)
