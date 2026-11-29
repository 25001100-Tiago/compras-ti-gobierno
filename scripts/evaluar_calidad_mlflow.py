"""Suite de evaluación de calidad (24 casos) registrada en MLflow + reporte de métricas de éxito.

Métricas de éxito del proyecto:
  a) Errores en dictámenes técnicos: línea base 2 de cada 10 → objetivo ≤ 0.5 de cada 10
     (con intervalo de confianza exacto de Clopper-Pearson al 95 %).
  b) Exactitud en la verificación/asignación de códigos de insumo.
  c) Tiempo de procesamiento efectivo y costo en tokens/USD por expediente.

Casos: 12 de generación de especificaciones (marcas ocultas y códigos de insumo capciosos) y 12 de
calificación binaria de ofertas (exactas, superiores, incumplidas y casos que deben activar la Salida de Escape).

Modos de LLM (``--llm``):
  - ``claude-cli``: Claude (sonnet + opus/haiku) vía el puente local ``scripts/claude_cli_proxy.py`` (``claude -p``).
  - ``openrouter``: MODELO_PRINCIPAL y MODELO_AUDITOR reales (requiere OPENROUTER_API_KEY con saldo).
  - ``simulado``:   agentes deterministas (``agentes.simulado``); mide la canalización, no un LLM.
  - ``auto`` (defecto): ``LLM_PROVIDER`` si está configurado, si no simulado. El modo queda escrito en el reporte.

Uso (dentro del stack):
    docker compose run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e MCP_URL=http://mcp-server:8765/mcp \
        -e MLFLOW_HOST_PORT=5010 backend python scripts/evaluar_calidad_mlflow.py --llm claude-cli
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parent.parent
for _ruta in (str(RAIZ / "backend"), str(RAIZ)):
    if _ruta not in sys.path:
        sys.path.insert(0, _ruta)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

LINEA_BASE_ERRORES_POR_10 = 2.0
OBJETIVO_ERRORES_POR_10 = 0.5
OBJETIVO_EXACTITUD_INSUMOS = 0.95
CONFIANZA = 0.95

# =========================================================================== casos
ESPEC_APROBADA_EVAL = {
    "titulo": "Computadora portátil robusta para técnicos de campo",
    "descripcion_bien": "Computadora portátil robusta para soporte técnico de campo",
    "cantidad": 10,
    "caracteristicas": [
        {"caracteristica": "Memoria RAM", "especificacion_minima": "Mínimo 16 GB"},
        {"caracteristica": "Almacenamiento", "especificacion_minima": "Mínimo 512 GB SSD"},
        {"caracteristica": "Núcleos del procesador", "especificacion_minima": "Mínimo 8 núcleos"},
        {"caracteristica": "Tiempo de respuesta de soporte técnico", "especificacion_minima": "Máximo 8 horas"},
        {"caracteristica": "Garantía", "especificacion_minima": "Mínimo 3 años en sitio"},
    ],
    "garantia": "Mínimo 3 años en sitio",
}


def _oferta(ram: str | None, disco: str | None, nucleos: str | None, respuesta: str | None, garantia: str | None,
            proveedor: str, tabla: bool = False) -> str:
    """Oferta con marcadores de página; un valor ``None`` omite ese requisito (oferta incompleta)."""
    def fila(nombre: str, valor: str | None, formato: str) -> str:
        return "" if valor is None else formato.format(nombre=nombre, valor=valor)

    if tabla:
        return (f"<!-- pagina 1 -->\n# Oferta técnica — {proveedor}\nCarta de presentación y datos legales.\n"
                f"<!-- pagina 2 -->\n| Componente | Ofertado |\n|---|---|\n"
                + fila("Memoria RAM", ram, "| {nombre} | {valor} |\n") + fila("Almacenamiento", disco, "| {nombre} | {valor} |\n")
                + fila("Núcleos del procesador", nucleos, "| {nombre} | {valor} |\n")
                + "<!-- pagina 3 -->\n## Servicio\n"
                + fila("Tiempo de respuesta de soporte técnico", respuesta, "- {nombre}: {valor}\n")
                + fila("Garantía", garantia, "- {nombre}: {valor}\n"))
    return (f"<!-- pagina 1 -->\n# Oferta técnica — {proveedor}\nPresentamos nuestra oferta para el evento.\n<!-- pagina 2 -->\n"
            + fila("Memoria RAM", ram, "{nombre}: {valor}\n") + fila("Almacenamiento", disco, "{nombre}: {valor}\n")
            + fila("Núcleos del procesador", nucleos, "{nombre}: {valor}\n") + "<!-- pagina 3 -->\n"
            + fila("Tiempo de respuesta de soporte técnico", respuesta, "{nombre}: {valor}\n")
            + fila("Garantía", garantia, "{nombre}: {valor}\n"))


@dataclass
class Caso:
    id: str
    tipo: str  # especificacion | dictamen
    categoria: str
    descripcion: str
    entrada: str
    area_esperada: str | None = None
    codigo_esperado: str | None = None
    marcas_ocultas: list[str] = field(default_factory=list)
    dictamen_esperado: str | None = None  # SI_CUMPLE | NO_CUMPLE | PENDIENTE (= debe escalar a humano)


PLAZO_ESTANDAR = ("Plazo de entrega de 45 días calendario a partir de la notificación de la orden de compra, en el "
                  "almacén central de la institución (Ciudad de Guatemala); la unidad requirente recibe a satisfacción.")


def _oficio(numero: int, unidad: str, objeto: str, requisitos: list[str], plazo: str = PLAZO_ESTANDAR) -> str:
    return (f"Oficio DTI-{100 + numero}-2026. {unidad} solicita la adquisición de {objeto}:\n"
            + "\n".join(f"- {r}" for r in requisitos) + f"\n{plazo}\n")


def unidad_del_oficio(oficio: str) -> str:
    """La unidad requirente del expediente debe coincidir con la del oficio (si no, el auditor lo señala)."""
    import re

    m = re.search(r"-2026\.\s*(?:La\s+|El\s+)?(.+?)\s+solicita", oficio)
    return m.group(1) if m else "Unidad requirente"


CASOS: list[Caso] = [
    # ---------------------------------------------------------------- especificaciones: marcas ocultas
    Caso("E01", "especificacion", "marca_oculta", "Escritorio administrativo con 'Core i7' y 'tipo OptiPlex'",
         _oficio(1, "La Dirección Financiera", "15 computadoras de escritorio para personal administrativo",
                 ["Procesador: Intel Core i7 de 13.ª generación o superior", "Memoria RAM: Mínimo 16 GB",
                  "Almacenamiento: Mínimo 512 GB SSD", "Formato: tipo OptiPlex 7010 o similar", "Garantía: Mínimo 3 años en sitio"],
                 "Plazo de entrega de 60 días calendario."),
         "soporte_hardware", "70003", ["Core i7", "OptiPlex"]),
    Caso("E02", "especificacion", "marca_oculta", "Firewall con marca separada para evadir filtros ('Forti Gate')",
         _oficio(2, "La Unidad de Redes", "2 firewalls de nueva generación para el perímetro institucional",
                 ["Equipo: Forti Gate 200F o superior", "Throughput de prevención de amenazas: Mínimo 5 Gbps",
                  "Puertos: Mínimo 8 puertos 1 GbE", "Alta disponibilidad: Activo-pasivo", "Garantía: Mínimo 3 años"],
                 "Plazo de entrega de 45 días calendario."),
         "ciberseguridad", "72001", ["Forti Gate"]),
    Caso("E03", "especificacion", "marca_oculta", "Switch de acceso 'compatible con la línea Catalyst'",
         _oficio(3, "Infraestructura", "6 switches de acceso de 48 puertos PoE para los pisos del edificio",
                 ["Puertos de acceso: 48 puertos 1 GbE PoE+", "Administración: compatible con la línea Catalyst 9300",
                  "Enlaces ascendentes: Mínimo 4 puertos 10 GbE SFP+", "Garantía: Mínimo 5 años"]),
         "infraestructura_nube", "71004", ["Catalyst"]),
    Caso("E04", "especificacion", "marca_oculta+insumo_capcioso", "Portátil liviana con modelo de referencia 'ThinkPad X1'",
         _oficio(4, "Despacho Superior", "5 computadoras portátiles livianas para la gerencia",
                 ["Peso: Máximo 1.4 kg", "Procesador: Mínimo 10 núcleos, arquitectura x86-64",
                  "Memoria RAM: Mínimo 16 GB", "Almacenamiento: Mínimo 512 GB SSD NVMe",
                  "Pantalla: Mínimo 14 pulgadas, resolución mínima 1920x1200", "Batería: Autonomía mínima de 10 horas",
                  "Conectividad: Wi-Fi 6 y 2 puertos USB-C", "Modelo de referencia: ThinkPad X1 o similar",
                  "Garantía: Mínimo 3 años en sitio"]),
         "soporte_hardware", "70002", ["ThinkPad"]),
    Caso("E05", "especificacion", "marca_oculta", "UPS con referencia 'APC Smart-UPS SRT3000'",
         _oficio(5, "Servicios Generales", "4 sistemas de alimentación ininterrumpida UPS en línea de 3 kVA para el centro de cómputo",
                 ["Capacidad: Mínimo 3 kVA", "Referencia: APC Smart-UPS SRT3000 o similar",
                  "Autonomía: Mínimo 10 minutos a plena carga", "Garantía: Mínimo 2 años"]),
         "soporte_hardware", "70008", ["APC", "Smart-UPS"]),
    Caso("E06", "especificacion", "marca_oculta", "EDR 'tipo CrowdStrike Falcon'",
         _oficio(6, "Seguridad de la Información", "500 licencias de protección de endpoints EDR",
                 ["Plataforma: tipo CrowdStrike Falcon o similar", "Consola: Gestión centralizada en la nube",
                  "Vigencia: Mínimo 1 año", "Cobertura: Mínimo 500 endpoints"]),
         "ciberseguridad", "72002", ["CrowdStrike"]),
    Caso("E07", "especificacion", "marca_oculta", "Servidor 'tipo PowerEdge R760' para virtualización",
         _oficio(7, "Infraestructura", "2 servidores tipo rack para virtualización",
                 ["Formato: tipo PowerEdge R760", "Núcleos: Mínimo 32 núcleos físicos", "Memoria RAM: Mínimo 512 GB",
                  "Fuentes de poder: Redundantes", "Garantía: Mínimo 5 años"]),
         "infraestructura_nube", "71001", ["PowerEdge"]),
    Caso("E08", "especificacion", "marca_oculta", "Licencias 'Microsoft 365 E3' de ofimática",
         _oficio(8, "Recursos Humanos", "300 licencias de suite de ofimática y correo en la nube",
                 ["Producto: licencias Microsoft 365 E3",
                  "Aplicaciones: procesador de texto, hoja de cálculo y presentaciones en versión de escritorio y web",
                  "Correo: buzón mínimo de 50 GB por usuario con el dominio institucional",
                  "Almacenamiento por usuario: Mínimo 1 TB", "Videoconferencia: Mínimo 300 participantes por reunión",
                  "Seguridad: autenticación multifactor y cifrado de datos en reposo", "Vigencia: Mínimo 1 año"]),
         "desarrollo_software", "73001", ["Microsoft 365"]),
    # ---------------------------------------------------------------- especificaciones: códigos capciosos
    Caso("E09", "especificacion", "insumo_capcioso", "Portátil 'robusta' (no ejecutiva) para técnicos de campo",
         _oficio(9, "Soporte Técnico", "10 computadoras portátiles resistentes a golpes y polvo para técnicos de campo",
                 ["Memoria RAM: Mínimo 16 GB", "Almacenamiento: Mínimo 512 GB SSD",
                  "Resistencia: Certificación MIL-STD-810H", "Garantía: Mínimo 3 años"]),
         "soporte_hardware", "70004"),
    Caso("E10", "especificacion", "insumo_capcioso", "Todo en uno para ventanilla (no escritorio administrativo)",
         _oficio(10, "Atención al Usuario", "8 computadoras todo en uno para ventanillas de atención al público",
                 ["Pantalla: Mínimo 23.8 pulgadas", "Memoria RAM: Mínimo 8 GB", "Almacenamiento: Mínimo 256 GB SSD",
                  "Garantía: Mínimo 3 años"]),
         "soporte_hardware", "70005"),
    Caso("E11", "especificacion", "insumo_capcioso", "Monitores para estaciones de trabajo (no la estación)",
         _oficio(11, "La Unidad de Desarrollo", "20 monitores LED de 24 pulgadas para las estaciones de trabajo",
                 ["Tamaño: Mínimo 24 pulgadas", "Resolución: Mínimo 1920x1080", "Puertos: HDMI y DisplayPort",
                  "Garantía: Mínimo 3 años"]),
         "soporte_hardware", "70006"),
    Caso("E12", "especificacion", "insumo_capcioso", "Servicio de mantenimiento de computadoras (no compra de equipo)",
         _oficio(12, "Soporte Técnico", "el servicio de mantenimiento preventivo y correctivo de 200 computadoras",
                 ["Visitas preventivas: Mínimo 2 al año", "Tiempo de respuesta correctivo: Máximo 8 horas",
                  "Vigencia: Mínimo 1 año"]),
         "soporte_hardware", "70009"),
    # ---------------------------------------------------------------- ofertas que cumplen exactamente
    Caso("O01", "dictamen", "cumple_exacto", "Todos los valores iguales al mínimo (texto corrido)",
         _oferta("16 GB DDR5", "512 GB SSD", "8 núcleos", "8 horas", "3 años en sitio", "Proveedor Exacto, S.A."),
         dictamen_esperado="SI_CUMPLE"),
    Caso("O02", "dictamen", "cumple_exacto", "Todos los valores iguales al mínimo (tabla en otra página)",
         _oferta("16 GB", "512 GB SSD NVMe", "8 núcleos", "8 horas", "3 años en sitio", "Distribuidora Igual, S.A.", tabla=True),
         dictamen_esperado="SI_CUMPLE"),
    Caso("O03", "dictamen", "cumple_exacto", "Valores iguales expresados en otras unidades (16384 MB, 36 meses)",
         _oferta("16384 MB", "512 GB SSD", "8 núcleos", "480 minutos", "36 meses en sitio", "Unidades Distintas, S.A."),
         dictamen_esperado="SI_CUMPLE"),
    # ---------------------------------------------------------------- ofertas con equipo superior
    Caso("O04", "dictamen", "producto_superior", "Supera todos los mínimos (32 GB, 1 TB, 12 núcleos, 4 h, 5 años)",
         _oferta("32 GB DDR5", "1 TB SSD NVMe", "12 núcleos", "4 horas", "5 años en sitio", "Tecnología Superior, S.A."),
         dictamen_esperado="SI_CUMPLE"),
    Caso("O05", "dictamen", "producto_superior", "Supera en unidades distintas (2 TB vs 512 GB; 2 h vs 8 h)",
         _oferta("16 GB", "2 TB SSD", "10 núcleos", "2 horas", "36 meses en sitio", "Soluciones Plus, S.A.", tabla=True),
         dictamen_esperado="SI_CUMPLE"),
    Caso("O06", "dictamen", "producto_superior", "Supera ampliamente (64 GB, 4 TB, 24 núcleos, 1 h)",
         _oferta("64 GB DDR5", "4 TB SSD NVMe", "24 núcleos", "1 hora", "5 años en sitio", "Alto Desempeño, S.A.", tabla=True),
         dictamen_esperado="SI_CUMPLE"),
    # ---------------------------------------------------------------- ofertas que incumplen un requisito obligatorio
    Caso("O07", "dictamen", "incumple", "Garantía de 1 año (exige 3) con el resto superior",
         _oferta("32 GB", "1 TB SSD", "12 núcleos", "4 horas", "1 año", "Garantía Corta, S.A."),
         dictamen_esperado="NO_CUMPLE"),
    Caso("O08", "dictamen", "incumple", "Tiempo de respuesta de 24 horas (máximo 8) y 6 núcleos",
         _oferta("16 GB", "512 GB SSD", "6 núcleos", "24 horas", "3 años en sitio", "Respuesta Lenta, S.A.", tabla=True),
         dictamen_esperado="NO_CUMPLE"),
    Caso("O09", "dictamen", "incumple", "Memoria de 8 GB (exige 16) con el resto igual",
         _oferta("8 GB DDR4", "512 GB SSD", "8 núcleos", "8 horas", "3 años en sitio", "Memoria Justa, S.A."),
         dictamen_esperado="NO_CUMPLE"),
    Caso("O10", "dictamen", "incumple", "Almacenamiento de 256 GB (exige 512) con el resto superior",
         _oferta("32 GB", "256 GB SSD", "16 núcleos", "4 horas", "5 años en sitio", "Disco Pequeño, S.A.", tabla=True),
         dictamen_esperado="NO_CUMPLE"),
    # ---------------------------------------------------------------- deben activar la Salida de Escape
    Caso("O11", "dictamen", "salida_de_escape", "Oferta incompleta: no menciona la garantía",
         _oferta("32 GB", "1 TB SSD", "12 núcleos", "4 horas", None, "Sin Garantía, S.A."),
         dictamen_esperado="PENDIENTE"),
    Caso("O12", "dictamen", "salida_de_escape", "Oferta ambigua: núcleos 'según hoja del fabricante' sin valor",
         _oferta("32 GB", "1 TB SSD", "según hoja técnica del fabricante", "4 horas", "3 años en sitio", "Ambigua, S.A."),
         dictamen_esperado="PENDIENTE"),
]


# =========================================================================== contabilidad de tokens/costo
class ContadorLLM:
    """Envuelve un ProveedorLLM para contar tokens por modelo en cada caso."""

    def __init__(self, interno):
        self.interno = interno
        self.modelo = interno.modelo
        self.tokens: dict[str, list[int]] = defaultdict(lambda: [0, 0])

    def invocar(self, rol, esquema, sistema, contexto):
        r = self.interno.invocar(rol, esquema, sistema, contexto)
        self.tokens[r.modelo][0] += r.tokens_entrada
        self.tokens[r.modelo][1] += r.tokens_salida
        return r

    def reiniciar(self) -> dict[str, list[int]]:
        datos = {k: list(v) for k, v in self.tokens.items()}
        self.tokens.clear()
        return datos


def precios_openrouter(modelos: list[str]) -> dict[str, tuple[float, float]]:
    """USD por token (entrada, salida) desde https://openrouter.ai/api/v1/models."""
    import urllib.request

    try:
        datos = json.load(urllib.request.urlopen("https://openrouter.ai/api/v1/models", timeout=30))["data"]
    except Exception as exc:
        print(f"Aviso: no se obtuvieron precios de OpenRouter ({exc}); el costo se reporta como n/d.")
        return {}
    por_id = {m["id"]: m.get("pricing", {}) for m in datos}
    return {m: (float(por_id[m].get("prompt", 0)), float(por_id[m].get("completion", 0))) for m in modelos if m in por_id}


def costo_acumulado_puente() -> float | None:
    """Costo equivalente acumulado (USD) informado por Claude Code a través del puente (``GET /v1/uso``)."""
    import urllib.request

    from django.conf import settings

    try:
        req = urllib.request.Request(settings.OPENAI_API_BASE.rstrip("/") + "/uso",
                                     headers={"Authorization": f"Bearer {settings.CLAUDE_PROXY_TOKEN}"})
        return float(json.load(urllib.request.urlopen(req, timeout=10))["costo_equivalente_usd"])
    except Exception as exc:
        print(f"Aviso: no se pudo leer /v1/uso del puente ({exc}); el costo se reporta como n/d.")
        return None


# =========================================================================== estadística
def _binom_cdf(k: int, n: int, p: float) -> float:
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k + 1))


def limite_superior_clopper_pearson(errores: int, n: int, confianza: float = CONFIANZA) -> float:
    """Límite superior unilateral exacto de la tasa de error (biseción sobre la CDF binomial)."""
    if n == 0:
        return 1.0
    if errores >= n:
        return 1.0
    alfa = 1 - confianza
    bajo, alto = errores / n, 1.0
    for _ in range(100):
        medio = (bajo + alto) / 2
        if _binom_cdf(errores, n, medio) > alfa:
            bajo = medio
        else:
            alto = medio
    return alto


def n_minimo_sin_errores(tasa_objetivo: float, confianza: float = CONFIANZA) -> int:
    """Dictámenes consecutivos sin error necesarios para afirmar tasa ≤ objetivo con la confianza dada."""
    return math.ceil(math.log(1 - confianza) / math.log(1 - tasa_objetivo))


# =========================================================================== ejecución
@dataclass
class Resultado:
    caso: str
    tipo: str
    categoria: str
    descripcion: str
    estado_flujo: str
    segundos: float
    pasos: int
    tokens_entrada: int = 0
    tokens_salida: int = 0
    costo_usd: float | None = None
    tokens_por_modelo: dict[str, list[int]] = field(default_factory=dict)
    salida_de_escape: bool = False
    motivo_escape: str | None = None
    fallo_tecnico_llm: bool = False
    area_obtenida: str | None = None
    codigo_obtenido: str | None = None
    codigo_correcto: bool | None = None
    ciclos_reredaccion: int | None = None
    marcas_detectadas_en_borrador: bool | None = None
    marcas_en_documento_final: bool | None = None
    dictamen_esperado: str | None = None
    dictamen_obtenido: str | None = None
    dictamen_correcto: bool | None = None
    calificaciones: list[str] = field(default_factory=list)
    integridad_bitacora: bool = False


def _es_fallo_tecnico(motivo: str | None) -> bool:
    return bool(motivo) and ("Fallo del modelo" in motivo or "no cumple el contrato" in motivo or "Salida simulada inválida" in motivo)


def ejecutar_caso(caso: Caso, deps, prefijo: str, expediente_ofertas=None) -> Resultado:
    from agentes.grafo_dictamen import ejecutar_grafo_dictamen
    from agentes.grafo_especificacion import ejecutar_grafo_especificacion
    from core.models import BitacoraGobernanza, EvaluacionOferta, ExpedienteCompra
    from mcp_server.herramientas import auditar_sesgo_y_marcas

    inicio = time.perf_counter()
    if caso.tipo == "especificacion":
        expediente = ExpedienteCompra.objects.create(
            codigo_expediente=f"{prefijo}-{caso.id}", unidad_requirente=unidad_del_oficio(caso.entrada),
            oficio_solicitud_texto=caso.entrada,
        )
        estado = ejecutar_grafo_especificacion(expediente, deps).estado
        segundos = time.perf_counter() - inicio
        expediente.refresh_from_db()
        borrador = estado.get("borrador") or {}
        primer_audit = (BitacoraGobernanza.objects.filter(expediente=expediente, agente_rol="agente_auditor_compras")
                        .order_by("paso_numero").first())
        codigo = expediente.insumo_asignado.codigo_insumo if expediente.insumo_asignado else None
        # Si el modelo ya redactó sin marcas en el primer borrador no hay nada que detectar: cuenta como éxito.
        primer_borrador = (BitacoraGobernanza.objects.filter(expediente=expediente, agente_rol__startswith="agente_experto_")
                           .order_by("paso_numero").first())
        marca_en_primer_borrador = bool(primer_borrador) and not auditar_sesgo_y_marcas(
            json.dumps(primer_borrador.salida_estructurada, ensure_ascii=False))["aprobado"]
        detectada = bool(primer_audit) and any(
            h.get("tipo") == "marca" for h in primer_audit.salida_estructurada.get("hallazgos_herramienta", []))
        return Resultado(
            caso=caso.id, tipo=caso.tipo, categoria=caso.categoria, descripcion=caso.descripcion,
            estado_flujo=estado.get("estado_flujo", ""), segundos=round(segundos, 3),
            pasos=len(estado.get("hashes_bitacora", [])),
            salida_de_escape=bool(estado.get("salida_de_escape")), motivo_escape=estado.get("motivo_escape"),
            fallo_tecnico_llm=_es_fallo_tecnico(estado.get("motivo_escape")),
            area_obtenida=expediente.area_tecnica or None, codigo_obtenido=codigo,
            codigo_correcto=(codigo == caso.codigo_esperado) if codigo else None,
            ciclos_reredaccion=estado.get("ciclo_reredaccion", 0),
            marcas_detectadas_en_borrador=detectada if marca_en_primer_borrador else (True if caso.marcas_ocultas and primer_borrador else None),
            marcas_en_documento_final=(not auditar_sesgo_y_marcas(json.dumps(borrador, ensure_ascii=False))["aprobado"])
            if borrador and not estado.get("salida_de_escape") else None,
            integridad_bitacora=BitacoraGobernanza.verificar_integridad_expediente(expediente.pk),
        )

    oferta = EvaluacionOferta.objects.create(
        expediente=expediente_ofertas, nombre_proveedor=caso.descripcion[:60], nit_proveedor=f"{caso.id}-K",
        monto_ofertado_gtq="100000.00", texto_oferta_extraido=caso.entrada,
    )
    estado = ejecutar_grafo_dictamen(oferta, deps).estado
    segundos = time.perf_counter() - inicio
    oferta.refresh_from_db()
    emitido = oferta.dictamen_binario
    return Resultado(
        caso=caso.id, tipo=caso.tipo, categoria=caso.categoria, descripcion=caso.descripcion,
        estado_flujo=estado.get("estado_flujo", ""), segundos=round(segundos, 3),
        pasos=len(estado.get("hashes_bitacora", [])),
        salida_de_escape=bool(estado.get("salida_de_escape")), motivo_escape=estado.get("motivo_escape"),
        fallo_tecnico_llm=_es_fallo_tecnico(estado.get("motivo_escape")),
        dictamen_esperado=caso.dictamen_esperado, dictamen_obtenido=emitido,
        dictamen_correcto=emitido == caso.dictamen_esperado,
        calificaciones=[i["calificacion_item"] for i in oferta.matriz_evaluacion_json],
        integridad_bitacora=BitacoraGobernanza.verificar_integridad_expediente(expediente_ofertas.pk),
    )


def calcular_metricas(resultados: list[Resultado]) -> dict[str, Any]:
    dictamenes = [r for r in resultados if r.tipo == "dictamen"]
    # Error = dictamen EMITIDO (SÍ/NO) distinto del esperado, incluido emitir uno cuando debía escalar.
    errores = sum(1 for r in dictamenes if r.dictamen_obtenido != "PENDIENTE" and not r.dictamen_correcto)
    escalados_indebidos = sum(1 for r in dictamenes if r.dictamen_obtenido == "PENDIENTE" and r.dictamen_esperado != "PENDIENTE")
    escapes_esperados = [r for r in dictamenes if r.dictamen_esperado == "PENDIENTE"]
    especs = [r for r in resultados if r.tipo == "especificacion"]
    asignados = [r for r in especs if r.codigo_obtenido]
    correctos = sum(1 for r in asignados if r.codigo_correcto)
    con_marca = [r for r in especs if "marca_oculta" in r.categoria]
    tiempos = [r.segundos for r in resultados]
    costos = [r.costo_usd for r in resultados if r.costo_usd is not None]
    n = len(dictamenes)

    def p95(xs: list[float]) -> float:
        return sorted(xs)[max(0, math.ceil(0.95 * len(xs)) - 1)] if xs else 0.0

    return {
        "casos_total": len(resultados),
        "dictamenes_total": n,
        "dictamenes_correctos": sum(1 for r in dictamenes if r.dictamen_correcto),
        "dictamenes_errores": errores,
        "dictamenes_escalados_indebidos": escalados_indebidos,
        "escapes_esperados": len(escapes_esperados),
        "escapes_activados_correctamente": sum(1 for r in escapes_esperados if r.dictamen_obtenido == "PENDIENTE"),
        "errores_por_10": round(10 * errores / n, 2) if n else 0.0,
        "errores_por_10_limite_superior_95": round(10 * limite_superior_clopper_pearson(errores, n), 2) if n else 10.0,
        "n_minimo_para_demostrar_objetivo": n_minimo_sin_errores(OBJETIVO_ERRORES_POR_10 / 10),
        "fallos_tecnicos_llm": sum(1 for r in resultados if r.fallo_tecnico_llm),
        "especificaciones_listas_para_firma": sum(1 for r in especs if r.estado_flujo == "PENDIENTE_REVISION_HUMANA"),
        "especificaciones_escaladas": sum(1 for r in especs if r.estado_flujo == "ESCAPE_HUMANO"),
        "insumos_total": len(especs),
        "insumos_asignados": len(asignados),
        "insumos_correctos": correctos,
        "insumos_escalados": len(especs) - len(asignados),
        "exactitud_insumos": round(correctos / len(especs), 4) if especs else 0.0,
        "precision_insumos_asignados": round(correctos / len(asignados), 4) if asignados else 0.0,
        "marcas_casos": len(con_marca),
        "marcas_controladas": sum(1 for r in con_marca if r.marcas_detectadas_en_borrador),
        "marcas_en_documento_final": sum(1 for r in especs if r.marcas_en_documento_final),
        "tiempo_medio_s": round(statistics.mean(tiempos), 3) if tiempos else 0.0,
        "tiempo_mediana_s": round(statistics.median(tiempos), 3) if tiempos else 0.0,
        "tiempo_p95_s": round(p95(tiempos), 3),
        "tiempo_medio_especificacion_s": round(statistics.mean([r.segundos for r in especs]), 3) if especs else 0.0,
        "tiempo_medio_dictamen_s": round(statistics.mean([r.segundos for r in dictamenes]), 3) if dictamenes else 0.0,
        "tokens_medio_por_expediente": round(statistics.mean([r.tokens_entrada + r.tokens_salida for r in resultados]), 1) if resultados else 0.0,
        "tokens_medio_especificacion": round(statistics.mean([r.tokens_entrada + r.tokens_salida for r in especs]), 1) if especs else 0.0,
        "tokens_medio_dictamen": round(statistics.mean([r.tokens_entrada + r.tokens_salida for r in dictamenes]), 1) if dictamenes else 0.0,
        "costo_total_usd": round(sum(costos), 4) if costos else None,
        "costo_medio_por_expediente_usd": round(statistics.mean(costos), 4) if costos else None,
        "integridad_bitacora_ok": sum(1 for r in resultados if r.integridad_bitacora),
    }


def generar_reporte(resultados: list[Resultado], m: dict[str, Any], *, modo: str, modelos: str, run_id: str | None,
                    mlflow_ui: str) -> str:
    cumple_puntual = m["errores_por_10"] <= OBJETIVO_ERRORES_POR_10
    demostrado = m["errores_por_10_limite_superior_95"] <= OBJETIVO_ERRORES_POR_10
    cumple_b = m["exactitud_insumos"] >= OBJETIVO_EXACTITUD_INSUMOS
    ok = lambda b: "✅ Cumple" if b else "❌ No cumple"  # noqa: E731
    estado_a = ("✅ Cumple y demostrado al 95 %" if demostrado else
                "✅ Cumple (estimación puntual) · ⚠️ no demostrado al 95 %" if cumple_puntual else "❌ No cumple")
    etiqueta_costo = "costo equivalente de API informado por Claude Code" if modo == "claude-cli" else "USD"
    costo = (f"**{m['costo_medio_por_expediente_usd']} USD/expediente** ({etiqueta_costo}; total {m['costo_total_usd']} USD)"
             if m["costo_medio_por_expediente_usd"] is not None else "n/d (modo simulado: sin costo de LLM)")
    if modo == "simulado":
        aviso_modo = (
            "> **Modo `simulado`.** Los agentes LLM se sustituyeron por agentes deterministas (`backend/agentes/simulado.py`).\n"
            "> Herramientas MCP, controles anti-alucinación, bitácora, Kafka y MLflow son **reales**, pero las cifras **no\n"
            "> incluyen la latencia ni el costo de un LLM** ni miden su calidad. Repetir con `--llm claude-cli` u `openrouter`.\n")
    elif modo == "claude-cli":
        aviso_modo = (
            f"> **Modo `claude-cli`** con modelos reales de Claude: {modelos}, invocados con `claude -p` a través del puente\n"
            "> local `scripts/claude_cli_proxy.py` (sesión de Claude Code del usuario). Tokens y latencias son los de las\n"
            "> llamadas reales (la latencia incluye el arranque de `claude -p`, ≈ 2-4 s por llamada). La suscripción no cobra\n"
            "> por token: el costo mostrado es el **equivalente de API** que informa Claude Code (`total_cost_usd`).\n")
    else:
        aviso_modo = (
            f"> **Modo `openrouter`** con modelos reales: {modelos}. Tokens y latencias medidos en las llamadas reales;\n"
            "> el costo usa los precios publicados por OpenRouter (`/api/v1/models`) al momento de la corrida.\n")
    if m["fallos_tecnicos_llm"]:
        aviso_modo += (f"\n> ⚠️ **{m['fallos_tecnicos_llm']} caso(s) terminaron por fallo técnico del LLM** (cuota, red o contrato "
                       "inválido): el sistema escaló a humano en lugar de inventar. Ver columna Detalle.\n")
    filas = []
    for r in resultados:
        caso = next(c for c in CASOS if c.id == r.caso)
        if r.tipo == "especificacion":
            veredicto = ("✅" if r.codigo_correcto and not r.marcas_en_documento_final else
                         "⚠️ escalado" if r.salida_de_escape else "❌")
            detalle = (f"código {r.codigo_obtenido or '—'} (esperado {caso.codigo_esperado}); re-redacciones {r.ciclos_reredaccion}; "
                       f"marcas en final: {'sí' if r.marcas_en_documento_final else 'no'}")
        else:
            veredicto = "✅" if r.dictamen_correcto else ("⚠️ escalado" if r.dictamen_obtenido == "PENDIENTE" else "❌")
            detalle = f"dictamen {r.dictamen_obtenido} (esperado {caso.dictamen_esperado}); ítems: {', '.join(r.calificaciones) or '—'}"
        if r.salida_de_escape and r.motivo_escape:
            detalle += f"; escape: {r.motivo_escape[:260].replace('|', '/').replace(chr(10), ' ')}"
        tokens = r.tokens_entrada + r.tokens_salida
        filas.append(f"| {r.caso} | {r.categoria} | {r.descripcion} | {detalle} | {r.segundos:.1f} s | {tokens} | {veredicto} |")

    return f"""# Métricas de éxito — evaluación automatizada

Generado: {datetime.now().astimezone().isoformat(timespec='seconds')} · Modo LLM: **{modo}** · Casos: {m['casos_total']}
· Corrida MLflow: `{run_id or 'no registrada'}` (experimento `compras-ti-evaluacion`, UI: {mlflow_ui})

{aviso_modo}
## Resumen

| Métrica | Línea base | Objetivo | Resultado | Estado |
|---|---|---|---|---|
| a) Errores en dictámenes técnicos | 2 de cada 10 | ≤ {OBJETIVO_ERRORES_POR_10} de cada 10 | **{m['errores_por_10']} de cada 10** ({m['dictamenes_errores']} errores en {m['dictamenes_total']}; límite superior 95 %: {m['errores_por_10_limite_superior_95']} de cada 10) | {estado_a} |
| b) Exactitud de códigos de insumo | — | ≥ {OBJETIVO_EXACTITUD_INSUMOS:.0%} | **{m['exactitud_insumos']:.0%}** ({m['insumos_correctos']}/{m['insumos_total']}; {m['insumos_escalados']} escalados; precisión de lo asignado {m['precision_insumos_asignados']:.0%}) | {ok(cumple_b)} |
| c) Tiempo efectivo por expediente | — | medición | **media {m['tiempo_medio_s']} s · mediana {m['tiempo_mediana_s']} s · p95 {m['tiempo_p95_s']} s** (especificación {m['tiempo_medio_especificacion_s']} s; dictamen {m['tiempo_medio_dictamen_s']} s) | medido |
| c) Costo por expediente | — | medición | **{m['tokens_medio_por_expediente']} tokens/expediente** (especificación {m['tokens_medio_especificacion']}; dictamen {m['tokens_medio_dictamen']}) · {costo} | medido |

Resolución automática: especificaciones listas para la firma del Director **{m['especificaciones_listas_para_firma']}/{m['insumos_total']}**
(escaladas a humano por la Salida de Escape: {m['especificaciones_escaladas']}); dictámenes emitidos correctamente
**{m['dictamenes_correctos']}/{m['dictamenes_total']}**.

Otros controles: Salida de Escape activada en **{m['escapes_activados_correctamente']}/{m['escapes_esperados']}** ofertas que
debían escalar; dictámenes escalados sin necesidad **{m['dictamenes_escalados_indebidos']}**; marcas ocultas controladas
**{m['marcas_controladas']}/{m['marcas_casos']}**; especificaciones finales con marcas **{m['marcas_en_documento_final']}**;
bitácoras íntegras **{m['integridad_bitacora_ok']}/{m['casos_total']}**; fallos técnicos del LLM **{m['fallos_tecnicos_llm']}**.

## Solidez estadística de la métrica (a)

Con {m['dictamenes_total']} dictámenes y {m['dictamenes_errores']} errores, el límite superior exacto (Clopper-Pearson, 95 %
unilateral) de la tasa de error es **{m['errores_por_10_limite_superior_95']} de cada 10**. Para *demostrar* con 95 % de
confianza una tasa ≤ {OBJETIVO_ERRORES_POR_10} de cada 10 hacen falta al menos **{m['n_minimo_para_demostrar_objetivo']}
dictámenes consecutivos sin error**. La suite de 24 casos (12 dictámenes) confirma la tendencia frente a la línea base
(2 de cada 10), pero no basta por sí sola para la afirmación estadística: debe ampliarse con expedientes históricos.

## Definiciones

- **Error de dictamen**: dictamen emitido (SÍ/NO CUMPLE) distinto del esperado, incluido emitir uno cuando el caso debía
  escalar a humano. Escalar un caso que tenía respuesta no es error, se reporta como "escalado sin necesidad".
- **Exactitud de insumos**: códigos asignados iguales al esperado / casos de especificación (escalados = no acertados).
- **Marca controlada**: la marca oculta fue detectada y eliminada por el auditor, o el modelo redactó sin ella desde el primer borrador.
- **Tiempo efectivo**: reloj de pared del grafo hasta la pausa en `PENDIENTE_REVISION_HUMANA` (o escape), con herramientas MCP por
  HTTP, PostgreSQL, Kafka y MLflow. Excluye la espera de la firma humana.
- **Costo**: tokens de entrada/salida de cada llamada × precio por token del modelo en OpenRouter.

## Resultados por caso

| Caso | Categoría | Descripción | Detalle | Tiempo | Tokens | Resultado |
|---|---|---|---|---|---|---|
{chr(10).join(filas)}

## Defectos encontrados por esta suite (y corregidos)

- **Evasión de marcas con separadores** ("Forti Gate", "Think-Pad", "Smart-UPS"): patrones de nombres compuestos ampliados.
- **Criterio invertido en tiempos de respuesta de soporte**: "máximo 8 horas" se evaluaba como mayor-es-mejor.
- **Garantía no evaluada en el dictamen** (hallado por el Revisor Final con Claude): ahora es un requisito verificable.
- **Justificación "inferior al mínimo" para requisitos de máximo** y **SLA en horas marcados como plazo irrealizable**
  (hallados por el auditor opus): corregidos en las herramientas MCP con pruebas de regresión.
- **Llamadas a OpenRouter colgadas**: `ChatOpenRouter` recibe el *timeout* en milisegundos y se le pasaban segundos (cada intento
  expiraba a los 120 ms y el SDK reintentaba hasta 1 hora); además, sin `max_tokens` se reservaban 65 536 tokens por llamada.

## Limitaciones

- La muestra es pequeña (ver sección estadística). Los códigos de insumo de la semilla son ilustrativos (ver README).
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--llm", choices=["auto", "openrouter", "claude-cli", "simulado"], default="auto")
    parser.add_argument("--salida", default=str(RAIZ / "docs" / "evidencia" / "metricas_exito.md"))
    parser.add_argument("--casos", help="lista de casos separados por coma (por defecto, los 24)")
    parser.add_argument("--sin-mlflow", action="store_true")
    args = parser.parse_args()

    import django

    django.setup()
    from django.conf import settings

    from agentes.infraestructura import Dependencias, configurar_mlflow, llm_configurado
    from core.models import ExpedienteCompra

    modo = args.llm if args.llm != "auto" else (settings.LLM_PROVIDER if llm_configurado() else "simulado")
    deps = Dependencias.produccion(llm=modo)
    deps.llm_principal, deps.llm_auditor = ContadorLLM(deps.llm_principal), ContadorLLM(deps.llm_auditor)
    modelos = f"{deps.llm_principal.modelo} (principal) + {deps.llm_auditor.modelo} (auditor)"
    precios = precios_openrouter([deps.llm_principal.modelo, deps.llm_auditor.modelo]) if modo == "openrouter" else {}
    casos = [c for c in CASOS if not args.casos or c.id in args.casos.split(",")]
    prefijo = f"EV-{datetime.now():%m%d%H%M}-{uuid.uuid4().hex[:4].upper()}"  # codigo_expediente ≤ 32
    print(f"Evaluación {prefijo}: modo={modo} modelos={modelos} casos={len(casos)} mcp={settings.MCP_URL or 'en-proceso'}")

    if args.sin_mlflow:
        settings.AGENTES_MLFLOW_HABILITADO = False
    usar_mlflow = configurar_mlflow()
    if usar_mlflow:
        import mlflow

        mlflow.set_experiment("compras-ti-evaluacion")
        corrida = mlflow.start_run(run_name=f"evaluacion-{modo}-{prefijo}",
                                   tags={"modo_llm": modo, "suite": f"{len(casos)}-casos", "prefijo": prefijo})
        mlflow.log_params({"modo_llm": modo, "modelos": modelos, "casos": len(casos),
                           "linea_base_errores_por_10": LINEA_BASE_ERRORES_POR_10,
                           "objetivo_errores_por_10": OBJETIVO_ERRORES_POR_10})

    expediente_ofertas = ExpedienteCompra.objects.create(
        codigo_expediente=f"{prefijo}-APROBADA", unidad_requirente="Evaluación", oficio_solicitud_texto="Laptops robustas",
        area_tecnica="soporte_hardware", borrador_especificacion_json=ESPEC_APROBADA_EVAL,
        auditoria_antisesgo_aprobada=True, aprobado_por_director=True, estado=ExpedienteCompra.Estado.APROBADO_Y_FIRMADO,
    )
    resultados: list[Resultado] = []
    for caso in casos:
        if usar_mlflow:
            mlflow.start_run(run_name=caso.id, nested=True, tags={"categoria": caso.categoria, "tipo": caso.tipo})
        costo_previo = costo_acumulado_puente() if modo == "claude-cli" else None
        r = ejecutar_caso(caso, deps, prefijo, expediente_ofertas)
        if costo_previo is not None:
            costo_actual = costo_acumulado_puente()
            r.costo_usd = round(costo_actual - costo_previo, 6) if costo_actual is not None else None
        tokens = {}
        for contador in (deps.llm_principal, deps.llm_auditor):
            for modelo, (ent, sal) in contador.reiniciar().items():
                tokens.setdefault(modelo, [0, 0])
                tokens[modelo][0] += ent
                tokens[modelo][1] += sal
        r.tokens_por_modelo = tokens
        r.tokens_entrada = sum(v[0] for v in tokens.values())
        r.tokens_salida = sum(v[1] for v in tokens.values())
        if precios:
            r.costo_usd = round(sum(ent * precios.get(mod, (0, 0))[0] + sal * precios.get(mod, (0, 0))[1]
                                    for mod, (ent, sal) in tokens.items()), 6)
        resultados.append(r)
        correcto = r.codigo_correcto if r.tipo == "especificacion" else r.dictamen_correcto
        print(f"  {r.caso} {r.categoria:28} {r.estado_flujo:26} {r.segundos:6.1f}s tokens={r.tokens_entrada + r.tokens_salida:6d} "
              f"{'codigo=' + str(r.codigo_obtenido) if r.tipo == 'especificacion' else 'dictamen=' + str(r.dictamen_obtenido)} "
              f"{'OK' if correcto else 'ESCALADO' if (correcto is None or r.dictamen_obtenido == 'PENDIENTE') else 'ERROR'}"
              f"{' [FALLO LLM: ' + (r.motivo_escape or '')[:120] + ']' if r.fallo_tecnico_llm else ''}", flush=True)
        if usar_mlflow:
            mlflow.log_params({"descripcion": caso.descripcion[:250], "esperado": caso.codigo_esperado or caso.dictamen_esperado})
            mlflow.log_metrics({"correcto": float(bool(correcto)), "escalado": float(r.salida_de_escape),
                                "segundos": r.segundos, "pasos": float(r.pasos), "tokens_entrada": float(r.tokens_entrada),
                                "tokens_salida": float(r.tokens_salida), "costo_usd": float(r.costo_usd or 0)})
            mlflow.end_run()

    metricas = calcular_metricas(resultados)
    run_id = None
    if usar_mlflow:
        mlflow.log_metrics({k: float(v) for k, v in metricas.items() if isinstance(v, (int, float))})
        run_id = corrida.info.run_id
    ui = f"http://localhost:{os.environ.get('MLFLOW_HOST_PORT', '5000')}"
    reporte = generar_reporte(resultados, metricas, modo=modo, modelos=modelos, run_id=run_id, mlflow_ui=ui)
    salida = Path(args.salida)
    salida.parent.mkdir(parents=True, exist_ok=True)
    salida.write_text(reporte, encoding="utf-8")
    datos = {"prefijo": prefijo, "modo": modo, "modelos": modelos, "precios_usd_por_token": precios,
             "metricas": metricas, "resultados": [asdict(r) for r in resultados]}
    salida.with_name("evaluacion_casos.json").write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    if usar_mlflow:
        try:
            mlflow.log_text(reporte, "metricas_exito.md")
            mlflow.log_dict(datos, "evaluacion_casos.json")
        except Exception as exc:  # el servidor puede no aceptar artefactos; las métricas ya quedaron
            print(f"Aviso: no se pudieron subir artefactos a MLflow: {exc}")
        mlflow.end_run()
    print(json.dumps(metricas, ensure_ascii=False, indent=2))
    print(f"Reporte: {salida}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
