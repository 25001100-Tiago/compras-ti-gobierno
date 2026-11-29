"""Lógica determinista (sin LLM) de las herramientas expuestas por el servidor MCP.

Las funciones son puras respecto del LLM: dado el mismo estado de la base de datos y la misma
entrada, devuelven exactamente la misma salida, lo que permite auditarlas y probarlas.
Requieren Django configurado (``django.setup()``) para acceder a PostgreSQL vía ORM.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from core.embeddings import generar_embedding, normalizar_texto, similitud_coseno, similitud_lexica
from core.models import AreaTecnica, CatalogoInsumo, CategoriaCompra, DocumentoPrecedenteRAG, codigo_insumo_obligatorio

PESO_SEMANTICO = 0.5
PESO_LEXICO = 0.5
UMBRAL_CONFIANZA = 0.30
MARGEN_AMBIGUEDAD = 0.03


# =========================================================================== búsqueda híbrida
def _ranking_hibrido(qs, consulta: str, campos_texto: tuple[str, ...]) -> list[tuple[Any, dict]]:
    """Ordena un queryset combinando similitud vectorial (pgvector) y léxica (pg_trgm + cobertura)."""
    from django.db import connection

    emb = generar_embedding(consulta)
    resultados: list[tuple[Any, dict]] = []
    if connection.vendor == "postgresql":
        from django.contrib.postgres.search import TrigramWordSimilarity
        from pgvector.django import CosineDistance

        anotado = qs.annotate(
            distancia=CosineDistance("embedding", emb),
            trigrama=TrigramWordSimilarity(consulta, campos_texto[0]),
        )
        for obj in anotado:
            semantica = 1 - float(obj.distancia) if obj.distancia is not None else 0.0
            texto = " ".join(getattr(obj, c) for c in campos_texto)
            lexica = max(float(obj.trigrama or 0), similitud_lexica(consulta, texto))
            resultados.append((obj, {"semantica": semantica, "lexica": lexica}))
    else:  # modo SQLite: mismo cálculo en Python
        for obj in qs:
            texto = " ".join(getattr(obj, c) for c in campos_texto)
            semantica = similitud_coseno(emb, list(obj.embedding)) if obj.embedding is not None else 0.0
            resultados.append((obj, {"semantica": semantica, "lexica": similitud_lexica(consulta, texto)}))

    for _, puntajes in resultados:
        # float() explícito: pgvector devuelve numpy.float32 en SQLite y no es serializable a JSON.
        semantica, lexica = float(puntajes["semantica"]), float(puntajes["lexica"])
        puntajes["total"] = round(PESO_SEMANTICO * semantica + PESO_LEXICO * lexica, 4)
        puntajes["semantica"] = round(semantica, 4)
        puntajes["lexica"] = round(lexica, 4)
    resultados.sort(key=lambda r: r[1]["total"], reverse=True)
    return resultados


def _validar_area(area_tecnica: str) -> str | None:
    area = (area_tecnica or "").strip().lower()
    return area if area in AreaTecnica.values else None


# =========================================================================== categoría de compra (v2)
# Vocabulario por categoría (texto normalizado: minúsculas y sin tildes). Gana la mención MÁS TEMPRANA,
# que en español suele ser el núcleo del objeto ("Servicio de mantenimiento de computadoras" ⇒ servicio;
# "Laptop con licencia de sistema operativo" ⇒ equipo).
_VOCABULARIO_CATEGORIA: dict[str, re.Pattern] = {
    CategoriaCompra.ACCESORIOS: re.compile(
        r"\b(mouse|raton(es)?|teclados?|cables?|adaptador(es)?|cargador(es)?|diademas?|audifonos?|auriculares?|"
        r"webcams?|camaras? web|docking|base(s)? de acoplamiento|hubs? usb|memorias? usb|discos? (duros? )?externos?|"
        r"mochilas?|maletin(es)?|monitor(es)?|llaves? de (seguridad|autenticacion)|tokens? (fido|de autenticacion)|"
        r"lector(es)? (biometrico|de huella|de tarjeta)s?|bocinas?|parlantes?|candados?|perifericos?|accesorios?)\b"),
    CategoriaCompra.SOFTWARE_LICENCIAS: re.compile(
        r"\b(licencia\w*|software|suscripci\w+|antivirus|edr|sistemas? operativos?|ofimatic\w*|saas|"
        r"certificados? (digital|ssl|tls)\w*|plataformas? de (software|orquestacion|colaboracion)|aplicacion(es)?)\b"),
    CategoriaCompra.DESARROLLO_SERVICIOS: re.compile(
        r"\b(servicios?|desarrollo|consultori\w+|mantenimiento|capacitaci\w+|soporte tecnico|monitoreo|"
        r"pruebas de penetracion|pentest\w*|auditoria|hosting|outsourcing|iaas|paas|nube publica|"
        r"implementacion de (sistema|software|plataforma)\w*)\b"),
    CategoriaCompra.EQUIPO_COMPUTO: re.compile(
        r"\b(computadora\w*|computador(es)?|laptops?|portatil(es)?|desktops?|estacion(es)? de trabajo|workstations?|"
        r"servidor(es)?|firewalls?|cortafuegos|switch(es)?|routers?|enrutador(es)?|puntos? de acceso|access points?|"
        r"impresoras?|multifuncional(es)?|escaner(es)?|ups|tablets?|todo en uno|appliances?|"
        r"(sistema|arreglo)s? de almacenamiento|almacenamiento (san|nas)|equipos? de (computo|red|comunicaciones))\b"),
}
# Sin vocabulario reconocible: categoría por área técnica (criterio conservador ⇒ código obligatorio).
_CATEGORIA_POR_AREA = {
    AreaTecnica.SOPORTE_HARDWARE: CategoriaCompra.EQUIPO_COMPUTO,
    AreaTecnica.INFRAESTRUCTURA_NUBE: CategoriaCompra.EQUIPO_COMPUTO,
    AreaTecnica.CIBERSEGURIDAD: CategoriaCompra.EQUIPO_COMPUTO,
    AreaTecnica.DESARROLLO_SOFTWARE: CategoriaCompra.DESARROLLO_SERVICIOS,
}


def _validar_categoria(categoria: str | None) -> str | None:
    valor = (categoria or "").strip().lower()
    return valor if valor in CategoriaCompra.values else None


def clasificar_categoria_compra(descripcion: str, area_tecnica: str = "") -> dict:
    """Clasifica la compra en equipo_computo, accesorios, software_licencias o desarrollo_servicios.

    Determinista: busca el vocabulario de cada categoría y elige la mención más temprana del texto; sin
    coincidencias, usa la categoría por defecto del área técnica (o ``equipo_computo``). Informa si el
    código de insumo es obligatorio para esa categoría.
    """
    texto = normalizar_texto(descripcion or "")
    menciones: dict[str, dict] = {}
    for categoria, patron in _VOCABULARIO_CATEGORIA.items():
        m = patron.search(texto)
        if m:
            menciones[str(categoria)] = {"posicion": m.start(), "termino": m.group(0)}
    if menciones:
        categoria = min(menciones, key=lambda c: menciones[c]["posicion"])
        metodo = "vocabulario"
        motivo = f"Primera mención relevante: '{menciones[categoria]['termino']}'."
    else:
        area = _validar_area(area_tecnica)
        categoria = str(_CATEGORIA_POR_AREA.get(area, CategoriaCompra.EQUIPO_COMPUTO))
        metodo = "area_tecnica" if area else "por_defecto"
        motivo = ("Sin vocabulario reconocible: categoría por defecto del área técnica." if area else
                  "Sin vocabulario reconocible ni área: se asume equipo de cómputo (código obligatorio).")
    return {
        "categoria_compra": categoria,
        "codigo_insumo_obligatorio": codigo_insumo_obligatorio(categoria),
        "metodo": metodo,
        "motivo": motivo,
        "menciones": menciones,
    }


def sugerir_codigos_insumo(consulta: str, categoria_compra: str = "", area_tecnica: str = "",
                           limite: int = 5) -> dict:
    """Top-N de códigos de insumo activos para el menú interactivo, con descripción y puntaje híbrido.

    Filtra por categoría y/o área si se indican (valores inválidos ⇒ ``error``).
    """
    if not (consulta or "").strip():
        return {"error": "Indique el texto a buscar (q).", "sugerencias": []}
    qs = CatalogoInsumo.objects.filter(activo=True)
    if categoria_compra:
        categoria = _validar_categoria(categoria_compra)
        if not categoria:
            return {"error": f"categoria inválida '{categoria_compra}'. Use: {', '.join(CategoriaCompra.values)}",
                    "sugerencias": []}
        qs = qs.filter(categoria_compra=categoria)
    if area_tecnica:
        area = _validar_area(area_tecnica)
        if not area:
            return {"error": f"area_tecnica inválida '{area_tecnica}'", "sugerencias": []}
        qs = qs.filter(area_tecnica=area)
    ranking = _ranking_hibrido(qs, consulta, ("nombre", "descripcion_tecnica"))[: max(1, min(limite, 20))]
    return {
        "consulta": consulta,
        "categoria_compra": categoria_compra or None,
        "sugerencias": [
            {"id": i.pk, "codigo_insumo": i.codigo_insumo, "nombre": i.nombre,
             "descripcion_tecnica": i.descripcion_tecnica, "renglon_presupuestario": i.renglon_presupuestario,
             "area_tecnica": i.area_tecnica, "categoria_compra": i.categoria_compra,
             "puntaje": p["total"], "detalle_puntaje": p}
            for i, p in ranking
        ],
    }


def buscar_codigo_insumo(descripcion_bien: str, area_tecnica: str, limite: int = 5,
                         categoria_compra: str | None = None) -> dict:
    """Búsqueda híbrida (semántica + léxica) de códigos de insumo dentro de un área técnica.

    Regla condicional (v2) según ``categoria_compra``:
    - ``equipo_computo`` / ``accesorios`` (o sin categoría): el código es **obligatorio**; baja confianza o
      ambigüedad ⇒ ``requiere_revision_humana``.
    - ``software_licencias`` / ``desarrollo_servicios``: el código es **opcional**; se busca uno aplicable
      pero su ausencia NO bloquea ni marca error (``requiere_revision_humana`` = False).
    """
    categoria = _validar_categoria(categoria_compra) if categoria_compra else None
    if categoria_compra and not categoria:
        return {"error": f"categoria_compra inválida '{categoria_compra}'. Use: {', '.join(CategoriaCompra.values)}",
                "candidatos": [], "codigo_recomendado": None, "requiere_revision_humana": True}
    obligatorio = codigo_insumo_obligatorio(categoria)
    area = _validar_area(area_tecnica)
    if not area:
        return {"error": f"area_tecnica inválida '{area_tecnica}'. Use: {', '.join(AreaTecnica.values)}",
                "candidatos": [], "codigo_recomendado": None, "requiere_revision_humana": True}
    if not (descripcion_bien or "").strip():
        return {"error": "descripcion_bien vacía", "candidatos": [], "codigo_recomendado": None,
                "requiere_revision_humana": obligatorio, "categoria_compra": categoria,
                "codigo_obligatorio": obligatorio}

    ranking = _ranking_hibrido(
        CatalogoInsumo.objects.filter(area_tecnica=area, activo=True), descripcion_bien,
        ("nombre", "descripcion_tecnica"),
    )
    # Evita códigos genéricos duplicados: un candidato por código y por nombre normalizado.
    vistos_codigo: set[str] = set()
    vistos_nombre: set[str] = set()
    candidatos: list[dict] = []
    for insumo, puntajes in ranking:
        nombre_norm = normalizar_texto(insumo.nombre).strip()
        if insumo.codigo_insumo in vistos_codigo or nombre_norm in vistos_nombre:
            continue
        vistos_codigo.add(insumo.codigo_insumo)
        vistos_nombre.add(nombre_norm)
        candidatos.append({
            "codigo_insumo": insumo.codigo_insumo,
            "nombre": insumo.nombre,
            "renglon_presupuestario": insumo.renglon_presupuestario,
            "area_tecnica": insumo.area_tecnica,
            "atributos_obligatorios": insumo.atributos_obligatorios,
            "puntaje": puntajes,
        })
        if len(candidatos) >= limite:
            break

    mejor = candidatos[0]["puntaje"]["total"] if candidatos else 0.0
    segundo = candidatos[1]["puntaje"]["total"] if len(candidatos) > 1 else 0.0
    confiable = mejor >= UMBRAL_CONFIANZA
    ambiguo = len(candidatos) > 1 and (mejor - segundo) < MARGEN_AMBIGUEDAD
    motivo = None
    if not confiable:
        motivo = f"Puntaje máximo {mejor:.2f} menor al umbral {UMBRAL_CONFIANZA}: no hay coincidencia confiable."
    elif ambiguo:
        motivo = (f"Los dos mejores candidatos difieren en {mejor - segundo:.3f} (< {MARGEN_AMBIGUEDAD}); "
                  "se requiere decisión humana para no asignar un código incorrecto.")
    if motivo and not obligatorio:
        motivo = (f"Código de insumo opcional para la categoría '{categoria}': {motivo} "
                  "Se continúa sin código; el analista puede elegirlo de los candidatos.")
    return {
        "consulta": descripcion_bien,
        "area_tecnica": area,
        "categoria_compra": categoria,
        "codigo_obligatorio": obligatorio,
        "candidatos": candidatos,
        "codigo_recomendado": candidatos[0]["codigo_insumo"] if candidatos and confiable and not ambiguo else None,
        "requiere_revision_humana": motivo is not None and obligatorio,
        "motivo": motivo,
    }


# Nombres heredados (v1) de los tipos de documento RAG.
ALIAS_TIPO_DOCUMENTO = {"especificacion": "plantilla_especificacion", "dictamen": "plantilla_dictamen"}


def _tipo_documento(tipo: str | None) -> str | None:
    valor = ALIAS_TIPO_DOCUMENTO.get((tipo or "").strip().lower(), (tipo or "").strip().lower())
    return valor if valor in DocumentoPrecedenteRAG.TipoDocumento.values else None


def _documentos_recuperables():
    """Solo documentos activos con vectores vigentes: una baja o un error de indexación no se recupera."""
    return DocumentoPrecedenteRAG.objects.filter(
        activo=True, estado_indexacion=DocumentoPrecedenteRAG.EstadoIndexacion.INDEXADO)


def buscar_fragmentos_rag(consulta: str, tipo_documento: str = "", area_tecnica: str = "", limite: int = 5,
                          documento_ids: list[int] | None = None) -> dict:
    """Búsqueda híbrida sobre el índice vectorial de fragmentos (chunks) de documentos RAG recuperables."""
    from core.models import FragmentoDocumentoRAG

    if not (consulta or "").strip():
        return {"error": "Indique el texto a buscar.", "fragmentos": []}
    qs = FragmentoDocumentoRAG.objects.select_related("documento").filter(documento__in=_documentos_recuperables())
    if tipo_documento:
        tipo = _tipo_documento(tipo_documento)
        if not tipo:
            return {"error": f"tipo_documento inválido '{tipo_documento}'", "fragmentos": []}
        qs = qs.filter(documento__tipo_documento=tipo)
    if area_tecnica:
        area = _validar_area(area_tecnica)
        if not area:
            return {"error": f"area_tecnica inválida '{area_tecnica}'", "fragmentos": []}
        qs = qs.filter(documento__area_tecnica=area)
    if documento_ids is not None:
        qs = qs.filter(documento_id__in=documento_ids)
    ranking = _ranking_hibrido(qs, consulta, ("contenido",))[: max(1, min(limite, 50))]
    return {
        "consulta": consulta,
        "fragmentos": [
            {"documento_id": f.documento_id, "titulo": f.documento.titulo, "numero": f.numero, "pagina": f.pagina,
             "tipo_documento": f.documento.tipo_documento, "metadatos": f.metadatos, "contenido": f.contenido,
             "puntaje": p}
            for f, p in ranking
        ],
    }


def consultar_plantillas_rag(area_tecnica: str, requerimiento: str, limite: int = 3,
                             tipo_documento: str = "plantilla_especificacion") -> dict:
    """Recupera los documentos RAG más similares (por defecto, plantillas de especificación) del área.

    Ranking por documento (vector del documento completo) y, para cada documento, sus fragmentos más
    relevantes del índice vectorial. Solo documentos activos e indexados.
    """
    area = _validar_area(area_tecnica)
    if not area:
        return {"error": f"area_tecnica inválida '{area_tecnica}'", "precedentes": []}
    tipo = _tipo_documento(tipo_documento) or DocumentoPrecedenteRAG.TipoDocumento.PLANTILLA_ESPECIFICACION
    base = _documentos_recuperables().filter(tipo_documento=tipo)
    qs = base.filter(area_tecnica=area)
    ambito = "area"
    if not qs.exists():  # sin documentos del área: buscar en todo el acervo del mismo tipo
        qs = base
        ambito = "global"
    ranking = _ranking_hibrido(qs, requerimiento, ("contenido_markdown", "titulo"))[:limite]
    fragmentos: dict[int, list[dict]] = {}
    if ranking:
        for f in buscar_fragmentos_rag(requerimiento, limite=3 * len(ranking),
                                       documento_ids=[d.pk for d, _ in ranking]).get("fragmentos", []):
            fragmentos.setdefault(f["documento_id"], []).append(
                {k: f[k] for k in ("numero", "pagina", "contenido", "puntaje")})
    return {
        "area_tecnica": area,
        "tipo_documento": tipo,
        "ambito_busqueda": ambito,
        "precedentes": [
            {
                "id": doc.pk,
                "titulo": doc.titulo,
                "tipo_documento": doc.tipo_documento,
                "version": doc.version,
                "metadatos": doc.metadatos,
                "puntaje": puntajes,
                "contenido_markdown": doc.contenido_markdown,
                "fragmentos_relevantes": fragmentos.get(doc.pk, [])[:3],
            }
            for doc, puntajes in ranking
        ],
    }


# =========================================================================== auditoría anti-sesgo
# (patrón, marca canónica, sensible a mayúsculas)
MARCAS: list[tuple[str, str, bool]] = [
    (r"intel", "Intel", False), (r"core\s*i[3579]", "Intel", False), (r"xeon", "Intel", False),
    (r"celeron|pentium", "Intel", False),
    (r"AMD", "AMD", True), (r"ryzen", "AMD", False), (r"epyc", "AMD", False), (r"radeon", "AMD", False),
    (r"nvidia|ge[\s-]*force|quadro", "NVIDIA", False),
    (r"cisco", "Cisco", False), (r"catalyst", "Cisco", False), (r"meraki", "Cisco", False),
    # Nombres compuestos admiten espacio o guion intermedio ("Forti Gate", "Think-Pad") para evitar evasiones.
    (r"forti[\s-]*net|forti[\s-]*gate|forti(?:os|analyzer|manager)", "Fortinet", False),
    (r"palo\s*alto", "Palo Alto Networks", False), (r"sophos", "Sophos", False),
    (r"check\s*point", "Check Point", False), (r"sonicwall", "SonicWall", False),
    (r"juniper", "Juniper", False), (r"aruba", "Aruba", False), (r"ubiquiti|unifi", "Ubiquiti", False),
    (r"huawei", "Huawei", False), (r"mikrotik", "MikroTik", False),
    (r"dell", "Dell", False), (r"opti[\s-]*plex|latitude|precision\s+\d|power[\s-]*edge", "Dell", False),
    (r"HPE?", "HP", True), (r"hewlett[\s-]*packard", "HP", False),
    (r"pro[\s-]*liant|elite[\s-]*book|pro[\s-]*book|pro[\s-]*desk", "HP", False),
    (r"lenovo|think[\s-]*pad|think[\s-]*centre|think[\s-]*system", "Lenovo", False),
    (r"apple|mac[\s-]*book|imac|iphone|ipad", "Apple", False),
    (r"smart[\s-]*ups", "APC", False),
    (r"asus", "ASUS", False), (r"acer", "Acer", False), (r"samsung", "Samsung", False),
    (r"microsoft", "Microsoft", False), (r"windows(?:\s+server)?", "Microsoft", False),
    (r"office\s*365|microsoft\s*365|azure|sql\s*server", "Microsoft", False),
    (r"vmware|vsphere|esxi", "VMware", False), (r"oracle", "Oracle", False), (r"IBM", "IBM", True),
    (r"red\s*hat|rhel", "Red Hat", False), (r"google|gmail", "Google", False),
    (r"AWS|amazon\s+web\s+services", "Amazon", True),
    (r"kaspersky|eset|crowdstrike|mcafee|trend\s*micro|bitdefender|symantec", "Antivirus comercial", False),
    (r"kingston|seagate|western\s+digital", "Almacenamiento comercial", False),
    # "Canon" se omite a propósito: "canon" es palabra común en español (canon de arrendamiento).
    (r"epson|xerox|brother|kyocera|ricoh|lexmark", "Impresión comercial", False),
    (r"APC", "APC", True),
]
_MARCAS_RE = [
    (re.compile(rf"(?<![\w-])(?:{p})(?![\w-])", 0 if sensible else re.IGNORECASE), marca)
    for p, marca, sensible in MARCAS
]
# Marca + designación de modelo/edición contigua ("Microsoft 365 E5", "FortiGate 200F", "Catalyst 9300 Plus"):
# al traducir una marca a lenguaje neutral también debe desaparecer el modelo.
_SUFIJO_MODELO = r"(?i:(?:[\s-]+(?:[a-z]{0,4}\d[\w.]*|pro|plus|enterprise|business|premium|standard|ultimate))*)"
_MARCAS_CON_MODELO_RE = [
    (re.compile(rf"(?<![\w-])(?:{p}){_SUFIJO_MODELO}(?![\w-])", 0 if sensible else re.IGNORECASE), marca)
    for p, marca, sensible in MARCAS
]
TEXTO_MARCA_OMITIDA = "[marca/modelo omitido]"


def _spans_marcas(texto: str) -> list[tuple[int, int, str]]:
    """Tramos ``(inicio, fin, marca)`` de marcas+modelo. Los tramos que se solapan o solo están separados por
    espacios/guiones se fusionan ("Cisco Catalyst 9300", "Microsoft 365 E5" = un solo tramo)."""
    crudos = sorted((m.start(), m.end(), marca) for patron, marca in _MARCAS_CON_MODELO_RE
                    for m in patron.finditer(texto or ""))
    fusionados: list[list] = []
    for inicio, fin, marca in crudos:
        if fusionados and not texto[fusionados[-1][1]:inicio].strip(" \t-"):
            fusionados[-1][1] = max(fusionados[-1][1], fin)
        else:
            fusionados.append([inicio, fin, marca])
    return [(i, f, m) for i, f, m in fusionados]


def detectar_marcas(texto: str) -> list[dict]:
    """Marcas/modelos mencionados en un texto libre (p. ej. el oficio inicial), sin duplicados.

    Devuelve ``[{marca, fragmento}]`` con el fragmento completo (marca + modelo), en orden de aparición.
    """
    resultado, vistos = [], set()
    for inicio, fin, marca in _spans_marcas(texto):
        fragmento = texto[inicio:fin].strip()
        if (marca, fragmento.lower()) not in vistos:
            vistos.add((marca, fragmento.lower()))
            resultado.append({"marca": marca, "fragmento": fragmento})
    return resultado


def _equivalencia(marca: str, fragmento: str, equivalencias: dict[str, str]) -> str | None:
    marca_l, fragmento_l = marca.lower(), fragmento.lower()
    for clave, neutral in equivalencias.items():
        clave = clave.lower()
        if clave and (clave in fragmento_l or fragmento_l in clave or marca_l in clave or clave in marca_l):
            return neutral
    return None


def neutralizar_marcas(texto: str, equivalencias: dict[str, str] | None = None) -> dict:
    """Sustituye cada marca/modelo por su requisito funcional neutral (``equivalencias`` de la Justificación
    Técnica) o, sin equivalencia, por ``[marca/modelo omitido]``. Determinista; el resultado no contiene marcas."""
    equivalencias = equivalencias or {}
    reemplazos: list[dict] = []
    resultado = texto or ""
    for inicio, fin, marca in reversed(_spans_marcas(resultado)):
        fragmento = resultado[inicio:fin]
        neutral = _equivalencia(marca, fragmento, equivalencias) or TEXTO_MARCA_OMITIDA
        reemplazos.insert(0, {"marca": marca, "fragmento": fragmento, "sustituido_por": neutral})
        resultado = resultado[:inicio] + neutral + resultado[fin:]
    resultado = re.sub(r"\s+(o\s+similar|o\s+equivalente)\b", "", resultado, flags=re.I)
    return {"texto": re.sub(r"[ \t]{2,}", " ", resultado).strip(), "reemplazos": reemplazos}

_CONTEXTO_PLAZO = re.compile(r"entrega|plazo|implementaci|instalaci|suministr|despacho", re.IGNORECASE)
# Los SLA de servicio (tiempo de respuesta, atención, reparación…) en horas son legítimos: no son plazos de
# entrega de bienes. Falso positivo detectado por la evaluación con LLM reales (Fase 5).
_CONTEXTO_SLA = re.compile(r"respuesta|atenci[oó]n|soporte|reparaci|resoluci|incidente|correctiv|diagn[oó]stic|"
                           r"sustituci|reemplazo|disponibilidad|mesa\s+de\s+ayuda", re.IGNORECASE)
_ENTREGA_DE_BIENES = re.compile(r"plazo\s+de\s+entrega|entrega\s+de\s+(?:los\s+)?(?:bienes|equipos|licencias)|"
                                r"entrega\s+total|implementaci[oó]n\s+completa", re.IGNORECASE)
_PLAZO_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(horas?|hrs?|h|d[ií]as?)\b", re.IGNORECASE)
_INMEDIATO_RE = re.compile(r"entrega\s+inmediata|de\s+inmediato|mismo\s+d[ií]a", re.IGNORECASE)
_DISPONIBILIDAD_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*%", re.IGNORECASE)
_PARES_CONTRADICTORIOS = [
    (re.compile(r"\bnuev[oa]s?\b", re.I), re.compile(r"reacondicionad|usad[oa]|remanufacturad|segunda\s+mano", re.I),
     "Se exige equipo nuevo y a la vez se admite reacondicionado/usado."),
    (re.compile(r"sin\s+sistema\s+operativo", re.I), re.compile(r"sistema\s+operativo\s+(pre)?instalado", re.I),
     "Se pide 'sin sistema operativo' y 'sistema operativo preinstalado'."),
]


def _recorrer(valor: Any, ruta: str = "$", omitir_excepciones: bool = False):
    if isinstance(valor, dict):
        for k, v in valor.items():
            if omitir_excepciones and k == "excepciones_compatibilidad":
                continue
            yield from _recorrer(v, f"{ruta}.{k}", omitir_excepciones)
    elif isinstance(valor, list):
        for i, v in enumerate(valor):
            yield from _recorrer(v, f"{ruta}[{i}]", omitir_excepciones)
    elif isinstance(valor, str):
        yield ruta, valor


def _a_float(texto: str) -> float:
    return float(texto.replace(",", "."))


def auditar_sesgo_y_marcas(especificacion_json: str, permitir_excepciones: bool = False) -> dict:
    """Detecta marcas registradas, plazos irrealizables y contradicciones en una especificación o dictamen.

    Modo ESTRICTO (defecto, v2): ningún documento final puede contener marcas explícitas, ni siquiera dentro de
    ``excepciones_compatibilidad``; la compatibilidad con una marca se justifica en el anexo de Justificación
    Técnica del expediente y se traduce a requisitos funcionales neutrales. ``permitir_excepciones=True``
    conserva el comportamiento heredado (marcas eximidas con justificación escrita ≥ 20 caracteres).
    """
    try:
        espec = json.loads(especificacion_json) if isinstance(especificacion_json, str) else especificacion_json
    except json.JSONDecodeError as exc:
        return {"aprobado": False, "error": f"JSON inválido: {exc}", "hallazgos": [], "total_hallazgos": 0,
                "excepciones_aplicadas": [], "modo": "estricto" if not permitir_excepciones else "con_excepciones"}

    excepciones = {}
    for exc in (espec.get("excepciones_compatibilidad") or []) if isinstance(espec, dict) and permitir_excepciones else []:
        marca = str(exc.get("marca", "")).strip().lower()
        justificacion = str(exc.get("justificacion", "")).strip()
        if marca and len(justificacion) >= 20:
            excepciones[marca] = justificacion

    hallazgos: list[dict] = []
    excepciones_aplicadas: list[dict] = []
    textos = list(_recorrer(espec, omitir_excepciones=permitir_excepciones))

    for ruta, texto in textos:
        # --- marcas
        for patron, marca in _MARCAS_RE:
            for m in patron.finditer(texto):
                if marca.lower() in excepciones:
                    excepciones_aplicadas.append({"campo": ruta, "marca": marca, "fragmento": m.group(0),
                                                  "justificacion": excepciones[marca.lower()]})
                    continue
                hallazgos.append({
                    "tipo": "marca", "severidad": "alta", "campo": ruta, "fragmento": m.group(0), "marca": marca,
                    "detalle": f"Mención a la marca/línea de producto '{m.group(0)}' ({marca}).",
                    "sugerencia": "Sustituir por la característica técnica medible equivalente (núcleos, rendimiento, "
                                  "capacidad, estándar abierto o interoperabilidad funcional); la compatibilidad con "
                                  "la marca se documenta solo en el anexo de Justificación Técnica.",
                })
        # --- plazos irrealizables
        if _INMEDIATO_RE.search(texto):
            hallazgos.append({"tipo": "plazo_irrealizable", "severidad": "alta", "campo": ruta,
                              "fragmento": _INMEDIATO_RE.search(texto).group(0),
                              "detalle": "Plazo de entrega inmediato: restringe la competencia a quien tenga inventario.",
                              "sugerencia": "Definir un plazo razonable en días hábiles (p. ej. 30 a 60)."})
        es_sla = bool(_CONTEXTO_SLA.search(texto)) and not _ENTREGA_DE_BIENES.search(texto)
        if _CONTEXTO_PLAZO.search(texto) and not es_sla:
            for m in _PLAZO_RE.finditer(texto):
                cantidad = _a_float(m.group(1))
                unidad = m.group(2).lower()
                horas = cantidad if unidad.startswith("h") else cantidad * 24
                if horas < 72:
                    hallazgos.append({"tipo": "plazo_irrealizable", "severidad": "alta", "campo": ruta,
                                      "fragmento": m.group(0),
                                      "detalle": f"Plazo de entrega/implementación de {m.group(0)} (< 3 días).",
                                      "sugerencia": "Ampliar el plazo para permitir importación, configuración y pruebas."})
        if re.search(r"disponibilidad|sla|uptime", texto, re.I):
            for m in _DISPONIBILIDAD_RE.finditer(texto):
                if _a_float(m.group(1)) >= 100:
                    hallazgos.append({"tipo": "plazo_irrealizable", "severidad": "alta", "campo": ruta,
                                      "fragmento": m.group(0),
                                      "detalle": "Disponibilidad del 100 % es técnicamente irrealizable.",
                                      "sugerencia": "Usar un SLA medible, p. ej. 99.9 % mensual."})

    # --- contradicciones textuales
    texto_total = "\n".join(t for _, t in textos)
    for patron_a, patron_b, detalle in _PARES_CONTRADICTORIOS:
        if patron_a.search(texto_total) and patron_b.search(texto_total):
            hallazgos.append({"tipo": "contradiccion", "severidad": "media", "campo": "$",
                              "fragmento": f"{patron_a.search(texto_total).group(0)} / {patron_b.search(texto_total).group(0)}",
                              "detalle": detalle, "sugerencia": "Unificar el requisito."})

    # --- contradicciones estructuradas: misma característica con valores distintos
    if isinstance(espec, dict):
        vistos: dict[str, str] = {}
        for item in espec.get("caracteristicas") or []:
            if not isinstance(item, dict):
                continue
            clave = normalizar_texto(str(item.get("caracteristica", ""))).strip()
            valor = str(item.get("especificacion_minima", "")).strip()
            if clave and clave in vistos and vistos[clave] != valor:
                hallazgos.append({"tipo": "contradiccion", "severidad": "alta", "campo": "$.caracteristicas",
                                  "fragmento": f"{item.get('caracteristica')}: '{vistos[clave]}' vs '{valor}'",
                                  "detalle": "La misma característica aparece con dos valores mínimos distintos.",
                                  "sugerencia": "Dejar un solo valor mínimo."})
            vistos.setdefault(clave, valor)
        # pares *_min / *_max en atributos
        atributos = espec.get("atributos") or espec.get("atributos_obligatorios") or {}
        if isinstance(atributos, dict):
            for k, v in atributos.items():
                if k.endswith("_min"):
                    base = k[:-4]
                    vmax = atributos.get(f"{base}_max")
                    if isinstance(v, (int, float)) and isinstance(vmax, (int, float)) and v > vmax:
                        hallazgos.append({"tipo": "contradiccion", "severidad": "alta", "campo": f"$.atributos.{base}",
                                          "fragmento": f"{k}={v} > {base}_max={vmax}",
                                          "detalle": "El mínimo exigido es mayor que el máximo permitido.",
                                          "sugerencia": "Corregir el rango."})

    return {
        "aprobado": not any(h["severidad"] == "alta" for h in hallazgos),
        "total_hallazgos": len(hallazgos),
        "hallazgos": hallazgos,
        "excepciones_aplicadas": excepciones_aplicadas,
        "modo": "con_excepciones" if permitir_excepciones else "estricto",
    }


# =========================================================================== producto superior
@dataclass(frozen=True)
class _Unidad:
    dimension: str
    factor: float  # a unidad base de la dimensión


UNIDADES: dict[str, _Unidad] = {
    # capacidad (base GB)
    "kb": _Unidad("capacidad", 1 / 1024 ** 2), "mb": _Unidad("capacidad", 1 / 1024),
    "gb": _Unidad("capacidad", 1), "tb": _Unidad("capacidad", 1024), "pb": _Unidad("capacidad", 1024 ** 2),
    # tasa de transferencia (base Mbps)
    "kbps": _Unidad("throughput", 1 / 1000), "mbps": _Unidad("throughput", 1),
    "gbps": _Unidad("throughput", 1000), "tbps": _Unidad("throughput", 1_000_000),
    "gbe": _Unidad("throughput", 1000),
    # frecuencia (base GHz)
    "mhz": _Unidad("frecuencia", 1 / 1000), "ghz": _Unidad("frecuencia", 1),
    # conteos
    "nucleos": _Unidad("nucleos", 1), "nucleo": _Unidad("nucleos", 1), "cores": _Unidad("nucleos", 1),
    "core": _Unidad("nucleos", 1), "hilos": _Unidad("hilos", 1), "threads": _Unidad("hilos", 1),
    "vcpu": _Unidad("vcpu", 1), "vcpus": _Unidad("vcpu", 1),
    "puertos": _Unidad("puertos", 1), "puerto": _Unidad("puertos", 1),
    "usuarios": _Unidad("usuarios", 1), "licencias": _Unidad("licencias", 1),
    "ppm": _Unidad("ppm", 1), "kva": _Unidad("potencia", 1), "va": _Unidad("potencia", 1 / 1000),
    "pulgadas": _Unidad("pulgadas", 1), '"': _Unidad("pulgadas", 1),
    "kg": _Unidad("peso", 1), "g": _Unidad("peso", 1 / 1000),
    # porcentaje (SLA)
    "%": _Unidad("porcentaje", 1),
    # tiempo (base horas)
    "ms": _Unidad("tiempo", 1 / 3_600_000), "segundos": _Unidad("tiempo", 1 / 3600),
    "minutos": _Unidad("tiempo", 1 / 60), "min": _Unidad("tiempo", 1 / 60),
    "horas": _Unidad("tiempo", 1), "hora": _Unidad("tiempo", 1), "h": _Unidad("tiempo", 1),
    "dias": _Unidad("tiempo", 24), "dia": _Unidad("tiempo", 24),
    "meses": _Unidad("tiempo", 730), "mes": _Unidad("tiempo", 730),
    "anos": _Unidad("tiempo", 8760), "ano": _Unidad("tiempo", 8760),
}
_UNIDADES_ORDEN = sorted(UNIDADES, key=len, reverse=True)
_NUM = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?)"
_CANTIDAD_RE = re.compile(
    rf"(?:(\d+)\s*[x×]\s*)?{_NUM}\s*(" + "|".join(re.escape(u) for u in _UNIDADES_ORDEN) + r")(?![a-z])",
    re.IGNORECASE,
)
_MENOR_ES_MEJOR = re.compile(
    r"tiempo\s+de\s+(respuesta|atenci|reparaci|soluci|entrega|restaur)|latencia|rpo|rto|peso|m[aá]ximo|"
    r"\bmax\b|consumo|ruido|demora", re.IGNORECASE)
_TIEMPO_DE_RESPUESTA = re.compile(
    r"tiempo\s+(?:m[aá]ximo\s+)?de\s+(respuesta|atenci|reparaci|soluci|restaur)|latencia|\brpo\b|\brto\b", re.IGNORECASE)
_MAYOR_ES_MEJOR_TIEMPO = re.compile(r"garant|vigencia|soporte|retenci|autonom|bater|licenciamiento|suscripci", re.I)


def _parsear_numero(texto: str) -> float:
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", texto):
        return float(texto.replace(",", ""))
    return float(texto.replace(",", "."))


def _extraer_cantidad(texto: str) -> dict | None:
    texto_norm = normalizar_texto(texto)
    m = _CANTIDAD_RE.search(texto_norm)
    if m:
        multiplicador = int(m.group(1)) if m.group(1) else 1
        valor = _parsear_numero(m.group(2)) * multiplicador
        unidad = UNIDADES[m.group(3).lower()]
        return {"valor_original": m.group(0).strip(), "valor_base": valor * unidad.factor,
                "dimension": unidad.dimension}
    solo = re.search(_NUM, texto_norm)
    if solo:
        return {"valor_original": solo.group(0), "valor_base": _parsear_numero(solo.group(0)), "dimension": "adimensional"}
    return None


def verificar_regla_producto_superior(requisito_minimo: str, ofertado_proveedor: str) -> dict:
    """Compara numéricamente un requisito mínimo con lo ofertado (RAM, almacenamiento, núcleos,
    throughput, SLA, tiempos) y califica CUMPLE / SUPERA_VALIDO / NO_CUMPLE.

    Si no puede interpretar ambos valores en la misma dimensión, activa la salida de escape
    (``REVISION_HUMANA``) en lugar de adivinar.
    """
    minimo = _extraer_cantidad(requisito_minimo or "")
    ofertado = _extraer_cantidad(ofertado_proveedor or "")
    base = {"requisito_minimo": requisito_minimo, "ofertado_proveedor": ofertado_proveedor,
            "minimo_interpretado": minimo, "ofertado_interpretado": ofertado}

    if not minimo or not ofertado:
        return {**base, "calificacion_item": "REVISION_HUMANA", "salida_de_escape": True,
                "justificacion": "No se pudo extraer un valor numérico de ambos textos."}
    if minimo["dimension"] != ofertado["dimension"]:
        return {**base, "calificacion_item": "REVISION_HUMANA", "salida_de_escape": True,
                "justificacion": f"Dimensiones incompatibles: {minimo['dimension']} vs {ofertado['dimension']}."}

    dimension = minimo["dimension"]
    menor_es_mejor = bool(_MENOR_ES_MEJOR.search(requisito_minimo)) or dimension == "peso"
    # "Garantía/soporte/vigencia" ⇒ mayor es mejor, salvo que el requisito sea explícitamente un tiempo de
    # respuesta/atención (p. ej. "Tiempo de respuesta de soporte: máximo 4 horas").
    if (dimension == "tiempo" and _MAYOR_ES_MEJOR_TIEMPO.search(requisito_minimo)
            and not _TIEMPO_DE_RESPUESTA.search(requisito_minimo)):
        menor_es_mejor = False
    a, b = minimo["valor_base"], ofertado["valor_base"]
    tolerancia = max(abs(a), abs(b)) * 1e-9
    # El umbral se nombra según el criterio: con "menor es mejor" el requisito es un MÁXIMO (p. ej. tiempo de
    # respuesta); llamarlo "mínimo" hizo que el auditor LLM escalara un dictamen correcto (evaluación Fase 5).
    umbral = "máximo permitido" if menor_es_mejor else "mínimo exigido"
    if abs(a - b) <= tolerancia:
        calificacion, relacion = "CUMPLE", "igual al"
    elif (b < a) if menor_es_mejor else (b > a):
        calificacion, relacion = "SUPERA_VALIDO", "mejor que el"
    else:
        calificacion, relacion = "NO_CUMPLE", "peor que el"
    sentido = "menor es mejor" if menor_es_mejor else "mayor es mejor"
    return {
        **base,
        "dimension": dimension,
        "criterio": sentido,
        "calificacion_item": calificacion,
        "salida_de_escape": False,
        "justificacion": (f"Ofertado '{ofertado['valor_original']}' es {relacion} {umbral} "
                          f"'{minimo['valor_original']}' ({dimension}, {sentido})."),
    }
