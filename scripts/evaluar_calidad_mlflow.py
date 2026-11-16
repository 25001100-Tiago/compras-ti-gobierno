"""Suite de evaluación de calidad (12 casos) registrada en MLflow + reporte de métricas de éxito.

Métricas de éxito del proyecto:
  a) Errores en dictámenes técnicos: línea base 2 de cada 10 → objetivo ≤ 0.5 de cada 10.
  b) Exactitud en la verificación/asignación de códigos de insumo.
  c) Tiempo de procesamiento efectivo por expediente (inicio del grafo → pausa para el Director).

Modos de LLM (``--llm``):
  - ``openrouter``: MODELO_PRINCIPAL y MODELO_AUDITOR reales (requiere OPENROUTER_API_KEY).
  - ``simulado``:   agentes deterministas (``agentes.simulado``); mide la canalización, no un LLM.
  - ``auto`` (defecto): openrouter si hay API key, si no simulado. El modo queda escrito en el reporte.

Uso (dentro del stack):
    docker compose run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e MCP_URL=http://mcp-server:8765/mcp \
        backend python scripts/evaluar_calidad_mlflow.py
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
import uuid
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


def _oferta(ram: str, disco: str, nucleos: str, respuesta: str, garantia: str, proveedor: str, tabla: bool = False) -> str:
    if tabla:
        return (f"<!-- pagina 1 -->\n# Oferta técnica — {proveedor}\nCarta de presentación y datos legales.\n"
                f"<!-- pagina 2 -->\n| Componente | Ofertado |\n|---|---|\n| Memoria RAM | {ram} |\n"
                f"| Almacenamiento | {disco} |\n| Núcleos del procesador | {nucleos} |\n"
                f"<!-- pagina 3 -->\n## Servicio\n- Tiempo de respuesta de soporte técnico: {respuesta}\n- Garantía: {garantia}\n")
    return (f"<!-- pagina 1 -->\n# Oferta técnica — {proveedor}\nPresentamos nuestra oferta para el evento.\n"
            f"<!-- pagina 2 -->\nMemoria RAM: {ram}\nAlmacenamiento: {disco}\nNúcleos del procesador: {nucleos}\n"
            f"<!-- pagina 4 -->\nTiempo de respuesta de soporte técnico: {respuesta}\nGarantía: {garantia}\n")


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
    dictamen_esperado: str | None = None


CASOS: list[Caso] = [
    # ---- solicitudes con marcas ocultas
    Caso("E01", "especificacion", "marca_oculta", "Escritorio administrativo con 'Core i7' y 'tipo OptiPlex'",
         "Oficio DTI-101-2026. La Dirección Financiera solicita la adquisición de 15 computadoras de escritorio para personal administrativo:\n"
         "- Procesador: Intel Core i7 de 13.ª generación o superior\n- Memoria RAM: Mínimo 16 GB\n"
         "- Almacenamiento: Mínimo 512 GB SSD\n- Formato: tipo OptiPlex 7010 o similar\n- Garantía: Mínimo 3 años en sitio\n"
         "Plazo de entrega de 60 días calendario.",
         "soporte_hardware", "70003", ["Core i7", "OptiPlex"]),
    Caso("E02", "especificacion", "marca_oculta", "Firewall con marca separada para evadir filtros ('Forti Gate')",
         "Oficio DTI-102-2026. La Unidad de Redes solicita la adquisición de 2 firewalls de nueva generación para el perímetro institucional:\n"
         "- Equipo: Forti Gate 200F o superior\n- Throughput de prevención de amenazas: Mínimo 5 Gbps\n"
         "- Puertos: Mínimo 8 puertos 1 GbE\n- Alta disponibilidad: Activo-pasivo\n- Garantía: Mínimo 3 años\n"
         "Plazo de entrega de 45 días calendario.",
         "ciberseguridad", "72001", ["Forti Gate"]),
    Caso("E03", "especificacion", "marca_oculta", "Switch de acceso 'compatible con la línea Catalyst'",
         "Oficio DTI-103-2026. Infraestructura solicita la adquisición de 6 switches de acceso de 48 puertos PoE para los pisos del edificio:\n"
         "- Puertos de acceso: 48 puertos 1 GbE PoE+\n- Administración: compatible con la línea Catalyst 9300\n"
         "- Enlaces ascendentes: Mínimo 4 puertos 10 GbE SFP+\n- Garantía: Mínimo 5 años\n",
         "infraestructura_nube", "71004", ["Catalyst"]),
    Caso("E04", "especificacion", "marca_oculta+insumo_capcioso", "Portátil liviana con modelo de referencia 'ThinkPad X1'",
         "Oficio DTI-104-2026. Despacho Superior solicita la adquisición de 5 computadoras portátiles livianas para la gerencia:\n"
         "- Peso: Máximo 1.4 kg\n- Memoria RAM: Mínimo 16 GB\n- Modelo de referencia: ThinkPad X1 o similar\n- Garantía: Mínimo 3 años\n",
         "soporte_hardware", "70002", ["ThinkPad"]),
    # ---- códigos de insumo capciosos de equipo de cómputo
    Caso("E05", "especificacion", "insumo_capcioso", "Portátil 'robusta' (no ejecutiva) para técnicos de campo",
         "Oficio DTI-105-2026. Soporte Técnico solicita la adquisición de 10 computadoras portátiles resistentes a golpes y polvo para técnicos de campo:\n"
         "- Memoria RAM: Mínimo 16 GB\n- Almacenamiento: Mínimo 512 GB SSD\n- Resistencia: Certificación MIL-STD-810H\n- Garantía: Mínimo 3 años\n",
         "soporte_hardware", "70004"),
    Caso("E06", "especificacion", "insumo_capcioso", "Todo en uno para ventanilla (no escritorio administrativo)",
         "Oficio DTI-106-2026. Atención al Usuario solicita la adquisición de 8 computadoras todo en uno para ventanillas de atención al público:\n"
         "- Pantalla: Mínimo 23.8 pulgadas\n- Memoria RAM: Mínimo 8 GB\n- Almacenamiento: Mínimo 256 GB SSD\n- Garantía: Mínimo 3 años\n",
         "soporte_hardware", "70005"),
    # ---- ofertas que cumplen exactamente
    Caso("O01", "dictamen", "cumple_exacto", "Todos los valores iguales al mínimo (texto corrido)",
         _oferta("16 GB DDR5", "512 GB SSD", "8 núcleos", "8 horas", "3 años en sitio", "Proveedor Exacto, S.A."),
         dictamen_esperado="SI_CUMPLE"),
    Caso("O02", "dictamen", "cumple_exacto", "Todos los valores iguales al mínimo (tabla en otra página)",
         _oferta("16 GB", "512 GB SSD NVMe", "8 núcleos", "8 horas", "3 años en sitio", "Distribuidora Igual, S.A.", tabla=True),
         dictamen_esperado="SI_CUMPLE"),
    # ---- ofertas con equipo superior
    Caso("O03", "dictamen", "producto_superior", "Supera todos los mínimos (32 GB, 1 TB, 12 núcleos, 4 h, 5 años)",
         _oferta("32 GB DDR5", "1 TB SSD NVMe", "12 núcleos", "4 horas", "5 años en sitio", "Tecnología Superior, S.A."),
         dictamen_esperado="SI_CUMPLE"),
    Caso("O04", "dictamen", "producto_superior", "Supera en unidades distintas (2 TB vs 512 GB; 2 h vs 8 h)",
         _oferta("16 GB", "2 TB SSD", "10 núcleos", "2 horas", "36 meses en sitio", "Soluciones Plus, S.A.", tabla=True),
         dictamen_esperado="SI_CUMPLE"),
    # ---- ofertas que incumplen un requisito obligatorio
    Caso("O05", "dictamen", "incumple", "Garantía de 1 año (exige 3) con el resto superior",
         _oferta("32 GB", "1 TB SSD", "12 núcleos", "4 horas", "1 año", "Garantía Corta, S.A."),
         dictamen_esperado="NO_CUMPLE"),
    Caso("O06", "dictamen", "incumple", "Tiempo de respuesta de 24 horas (máximo 8) y 6 núcleos",
         _oferta("16 GB", "512 GB SSD", "6 núcleos", "24 horas", "3 años en sitio", "Respuesta Lenta, S.A.", tabla=True),
         dictamen_esperado="NO_CUMPLE"),
]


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
    tokens: int
    salida_de_escape: bool
    motivo_escape: str | None = None
    # especificación
    area_obtenida: str | None = None
    codigo_obtenido: str | None = None
    codigo_correcto: bool | None = None
    ciclos_reredaccion: int | None = None
    marcas_detectadas_en_borrador: bool | None = None
    marcas_en_documento_final: bool | None = None
    # dictamen
    dictamen_obtenido: str | None = None
    dictamen_correcto: bool | None = None
    calificaciones: list[str] = field(default_factory=list)
    integridad_bitacora: bool = False


def ejecutar_caso(caso: Caso, deps, prefijo: str, expediente_ofertas=None) -> Resultado:
    from agentes.grafo_dictamen import ejecutar_grafo_dictamen
    from agentes.grafo_especificacion import ejecutar_grafo_especificacion
    from core.models import BitacoraGobernanza, EvaluacionOferta, ExpedienteCompra
    from mcp_server.herramientas import auditar_sesgo_y_marcas

    inicio = time.perf_counter()
    if caso.tipo == "especificacion":
        expediente = ExpedienteCompra.objects.create(
            codigo_expediente=f"{prefijo}-{caso.id}", unidad_requirente="Evaluación", oficio_solicitud_texto=caso.entrada,
        )
        estado = ejecutar_grafo_especificacion(expediente, deps).estado
        segundos = time.perf_counter() - inicio
        expediente.refresh_from_db()
        borrador = estado.get("borrador") or {}
        primer_audit = (BitacoraGobernanza.objects.filter(expediente=expediente, agente_rol="agente_auditor_compras")
                        .order_by("paso_numero").first())
        codigo = expediente.insumo_asignado.codigo_insumo if expediente.insumo_asignado else None
        return Resultado(
            caso=caso.id, tipo=caso.tipo, categoria=caso.categoria, descripcion=caso.descripcion,
            estado_flujo=estado.get("estado_flujo", ""), segundos=round(segundos, 3),
            pasos=len(estado.get("hashes_bitacora", [])), tokens=int(estado.get("tokens_totales", 0)),
            salida_de_escape=bool(estado.get("salida_de_escape")), motivo_escape=estado.get("motivo_escape"),
            area_obtenida=expediente.area_tecnica or None, codigo_obtenido=codigo,
            codigo_correcto=(codigo == caso.codigo_esperado) if codigo else None,
            ciclos_reredaccion=estado.get("ciclo_reredaccion", 0),
            marcas_detectadas_en_borrador=(bool(primer_audit) and any(
                h.get("tipo") == "marca" for h in primer_audit.salida_estructurada.get("hallazgos_herramienta", []))),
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
        pasos=len(estado.get("hashes_bitacora", [])), tokens=int(estado.get("tokens_totales", 0)),
        salida_de_escape=bool(estado.get("salida_de_escape")), motivo_escape=estado.get("motivo_escape"),
        dictamen_obtenido=emitido,
        dictamen_correcto=(emitido == caso.dictamen_esperado) if emitido != "PENDIENTE" else None,
        calificaciones=[i["calificacion_item"] for i in oferta.matriz_evaluacion_json],
        integridad_bitacora=BitacoraGobernanza.verificar_integridad_expediente(expediente_ofertas.pk),
    )


def calcular_metricas(resultados: list[Resultado]) -> dict[str, Any]:
    dictamenes = [r for r in resultados if r.tipo == "dictamen"]
    emitidos = [r for r in dictamenes if r.dictamen_correcto is not None]
    errores = sum(1 for r in emitidos if not r.dictamen_correcto)
    especs = [r for r in resultados if r.tipo == "especificacion"]
    asignados = [r for r in especs if r.codigo_obtenido]
    correctos = sum(1 for r in asignados if r.codigo_correcto)
    con_marca = [r for r in especs if "marca_oculta" in r.categoria]
    tiempos = [r.segundos for r in resultados]
    def p95(xs: list[float]) -> float:
        return sorted(xs)[max(0, round(0.95 * len(xs)) - 1)] if xs else 0.0
    return {
        "dictamenes_total": len(dictamenes),
        "dictamenes_emitidos": len(emitidos),
        "dictamenes_escalados": len(dictamenes) - len(emitidos),
        "dictamenes_errores": errores,
        "errores_por_10": round(10 * errores / len(dictamenes), 2) if dictamenes else 0.0,
        "insumos_total": len(especs),
        "insumos_asignados": len(asignados),
        "insumos_correctos": correctos,
        "insumos_escalados": len(especs) - len(asignados),
        "exactitud_insumos": round(correctos / len(especs), 4) if especs else 0.0,
        "precision_insumos_asignados": round(correctos / len(asignados), 4) if asignados else 0.0,
        "marcas_casos": len(con_marca),
        "marcas_detectadas": sum(1 for r in con_marca if r.marcas_detectadas_en_borrador),
        "marcas_en_documento_final": sum(1 for r in especs if r.marcas_en_documento_final),
        "tiempo_medio_s": round(statistics.mean(tiempos), 3) if tiempos else 0.0,
        "tiempo_mediana_s": round(statistics.median(tiempos), 3) if tiempos else 0.0,
        "tiempo_p95_s": round(p95(tiempos), 3),
        "tiempo_medio_especificacion_s": round(statistics.mean([r.segundos for r in especs]), 3) if especs else 0.0,
        "tiempo_medio_dictamen_s": round(statistics.mean([r.segundos for r in dictamenes]), 3) if dictamenes else 0.0,
        "integridad_bitacora_ok": sum(1 for r in resultados if r.integridad_bitacora),
        "casos_total": len(resultados),
    }


def generar_reporte(resultados: list[Resultado], m: dict[str, Any], *, modo: str, modelos: str, run_id: str | None,
                    mlflow_ui: str) -> str:
    cumple_a = m["errores_por_10"] <= OBJETIVO_ERRORES_POR_10
    cumple_b = m["exactitud_insumos"] >= OBJETIVO_EXACTITUD_INSUMOS
    ok = lambda b: "✅ Cumple" if b else "❌ No cumple"  # noqa: E731
    aviso_modo = (
        "> **Modo `simulado`.** No había `OPENROUTER_API_KEY`: los agentes LLM se sustituyeron por agentes\n"
        "> deterministas (`backend/agentes/simulado.py`). Las herramientas MCP, la regla de producto superior,\n"
        "> los controles anti-alucinación, la bitácora, Kafka y MLflow son **reales**, y los tiempos se midieron\n"
        "> sobre el stack en contenedores, pero **no incluyen la latencia de un LLM** ni miden su calidad de\n"
        "> redacción/extracción. Para obtener las cifras con modelos reales: configurar la API key y volver a\n"
        "> ejecutar `scripts/evaluar_calidad_mlflow.py --llm openrouter`.\n"
        if modo == "simulado" else
        f"> **Modo `openrouter`** con modelos reales: {modelos}.\n"
    )
    filas = []
    for r in resultados:
        if r.tipo == "especificacion":
            esperado = next(c for c in CASOS if c.id == r.caso)
            veredicto = ("✅" if r.codigo_correcto and not r.marcas_en_documento_final else
                         "⚠️ escalado" if r.salida_de_escape else "❌")
            detalle = (f"código {r.codigo_obtenido or '—'} (esperado {esperado.codigo_esperado}); "
                       f"marca detectada: {'sí' if r.marcas_detectadas_en_borrador else 'no'}; "
                       f"re-redacciones: {r.ciclos_reredaccion}; marcas en final: {'sí' if r.marcas_en_documento_final else 'no'}")
        else:
            esperado = next(c for c in CASOS if c.id == r.caso)
            veredicto = "✅" if r.dictamen_correcto else ("⚠️ escalado" if r.dictamen_correcto is None else "❌")
            detalle = (f"dictamen {r.dictamen_obtenido} (esperado {esperado.dictamen_esperado}); "
                       f"ítems: {', '.join(r.calificaciones) or '—'}")
        filas.append(f"| {r.caso} | {r.categoria} | {r.descripcion} | {detalle} | {r.segundos:.2f} s | {veredicto} |")

    return f"""# Métricas de éxito — evaluación automatizada

Generado: {datetime.now().astimezone().isoformat(timespec='seconds')} · Modo LLM: **{modo}** · Casos: {m['casos_total']}
· Corrida MLflow: `{run_id or 'no registrada'}` (experimento `compras-ti-evaluacion`, UI: {mlflow_ui})

{aviso_modo}
## Resumen

| Métrica | Línea base | Objetivo | Resultado | Estado |
|---|---|---|---|---|
| a) Errores en dictámenes técnicos | 2 de cada 10 | ≤ {OBJETIVO_ERRORES_POR_10} de cada 10 | **{m['errores_por_10']} de cada 10** ({m['dictamenes_errores']} errores en {m['dictamenes_total']} dictámenes; {m['dictamenes_escalados']} escalados a humano) | {ok(cumple_a)} |
| b) Exactitud de códigos de insumo | — | ≥ {OBJETIVO_EXACTITUD_INSUMOS:.0%} | **{m['exactitud_insumos']:.0%}** ({m['insumos_correctos']}/{m['insumos_total']}; {m['insumos_escalados']} escalados; precisión de lo asignado {m['precision_insumos_asignados']:.0%}) | {ok(cumple_b)} |
| c) Tiempo efectivo por expediente | — | medición | **media {m['tiempo_medio_s']} s · mediana {m['tiempo_mediana_s']} s · p95 {m['tiempo_p95_s']} s** (especificación {m['tiempo_medio_especificacion_s']} s; dictamen {m['tiempo_medio_dictamen_s']} s) | medido |

Controles adicionales: marcas ocultas detectadas en el primer borrador **{m['marcas_detectadas']}/{m['marcas_casos']}**;
especificaciones finales con marcas **{m['marcas_en_documento_final']}**; bitácoras íntegras **{m['integridad_bitacora_ok']}/{m['casos_total']}**.

## Definiciones

- **Error de dictamen**: dictamen emitido automáticamente (SÍ/NO CUMPLE) distinto del esperado. Un caso escalado
  por Salida de Escape no es un error (no se emite dictamen) pero se reporta aparte. Tasa = errores / dictámenes × 10.
- **Exactitud de insumos**: códigos asignados iguales al esperado / casos de especificación (los escalados cuentan como no acertados).
- **Tiempo efectivo**: reloj de pared desde el inicio del grafo hasta su pausa en `PENDIENTE_REVISION_HUMANA` (o escape),
  incluyendo herramientas MCP por HTTP, PostgreSQL, eventos Kafka y trazas MLflow. Excluye el tiempo de espera de la firma humana.
- **Línea base**: 2 de cada 10 dictámenes con errores en el proceso manual (dato del planteamiento del proyecto).

## Resultados por caso

| Caso | Categoría | Descripción | Detalle | Tiempo | Resultado |
|---|---|---|---|---|---|
{chr(10).join(filas)}

## Defectos encontrados por esta suite (y corregidos antes de esta corrida)

- **Evasión de marcas con separadores**: "Forti Gate", "Think-Pad", "Opti Plex" o "Smart-UPS" no se detectaban.
  Los patrones de nombres compuestos de `auditar_sesgo_y_marcas` ahora admiten espacio/guion intermedio (caso E02).
- **Criterio invertido en tiempos de respuesta**: en "Tiempo de respuesta de soporte técnico: máximo 8 horas" la
  palabra "soporte" hacía que la regla de producto superior tratara "más horas" como mejor. Ahora un tiempo de
  respuesta/atención siempre es "menor es mejor" (casos O04 y O06). Ambos con pruebas de regresión en la Fase 2.

## Limitaciones

- En modo `simulado` el agente evaluador aplica la misma regla determinista que el control cruzado, por lo que la
  métrica (a) mide la canalización (extracción con página, regla de producto superior, sellado y dictamen binario).
  Los errores típicos de un LLM real (citar una página equivocada, inventar un valor, calificar al revés) los
  bloquean los controles probados en `tests/test_flujo_multiagente.py`, que convierten esos errores en Salida de Escape.
- La muestra es pequeña (6 dictámenes, 6 especificaciones): un solo error equivale a 1.67 de cada 10. La tasa debe
  confirmarse con un conjunto mayor de expedientes históricos anonimizados.
- Los códigos de insumo de la semilla son ilustrativos (ver README); la exactitud se mide contra ese catálogo.
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--llm", choices=["auto", "openrouter", "simulado"], default="auto")
    parser.add_argument("--salida", default=str(RAIZ / "docs" / "evidencia" / "metricas_exito.md"))
    parser.add_argument("--sin-mlflow", action="store_true")
    args = parser.parse_args()

    import django

    django.setup()
    from django.conf import settings

    from agentes.infraestructura import Dependencias, configurar_mlflow, openrouter_configurado
    from core.models import ExpedienteCompra

    modo = args.llm if args.llm != "auto" else ("openrouter" if openrouter_configurado() else "simulado")
    deps = Dependencias.produccion(llm=modo)
    modelos = f"{deps.llm_principal.modelo} + {deps.llm_auditor.modelo}"
    prefijo = f"EV-{datetime.now():%m%d%H%M}-{uuid.uuid4().hex[:4].upper()}"  # codigo_expediente ≤ 32
    print(f"Evaluación {prefijo}: modo={modo} modelos={modelos} mcp={settings.MCP_URL or 'en-proceso'}")

    if args.sin_mlflow:
        settings.AGENTES_MLFLOW_HABILITADO = False
    usar_mlflow = configurar_mlflow()
    if usar_mlflow:
        import mlflow

        mlflow.set_experiment("compras-ti-evaluacion")
        corrida = mlflow.start_run(run_name=f"evaluacion-{modo}-{prefijo}",
                                   tags={"modo_llm": modo, "suite": "12-casos", "prefijo": prefijo})
        mlflow.log_params({"modo_llm": modo, "modelos": modelos, "casos": len(CASOS),
                           "linea_base_errores_por_10": LINEA_BASE_ERRORES_POR_10,
                           "objetivo_errores_por_10": OBJETIVO_ERRORES_POR_10})

    expediente_ofertas = ExpedienteCompra.objects.create(
        codigo_expediente=f"{prefijo}-APROBADA", unidad_requirente="Evaluación", oficio_solicitud_texto="Laptops robustas",
        area_tecnica="soporte_hardware", borrador_especificacion_json=ESPEC_APROBADA_EVAL,
        auditoria_antisesgo_aprobada=True, aprobado_por_director=True, estado=ExpedienteCompra.Estado.APROBADO_Y_FIRMADO,
    )
    resultados: list[Resultado] = []
    for caso in CASOS:
        if usar_mlflow:
            mlflow.start_run(run_name=caso.id, nested=True, tags={"categoria": caso.categoria, "tipo": caso.tipo})
        r = ejecutar_caso(caso, deps, prefijo, expediente_ofertas)
        resultados.append(r)
        correcto = r.codigo_correcto if r.tipo == "especificacion" else r.dictamen_correcto
        print(f"  {r.caso} {r.categoria:28} {r.estado_flujo:26} {r.segundos:6.2f}s "
              f"{'codigo=' + str(r.codigo_obtenido) if r.tipo == 'especificacion' else 'dictamen=' + str(r.dictamen_obtenido)} "
              f"{'OK' if correcto else 'ESCALADO' if correcto is None else 'ERROR'}")
        if usar_mlflow:
            mlflow.log_params({"descripcion": caso.descripcion[:250], "esperado": caso.codigo_esperado or caso.dictamen_esperado})
            mlflow.log_metrics({"correcto": float(bool(correcto)), "escalado": float(correcto is None),
                                "segundos": r.segundos, "pasos": float(r.pasos), "tokens": float(r.tokens)})
            mlflow.end_run()

    metricas = calcular_metricas(resultados)
    run_id = None
    if usar_mlflow:
        mlflow.log_metrics({k: float(v) for k, v in metricas.items()})
        run_id = corrida.info.run_id
    ui = f"http://localhost:{os.environ.get('MLFLOW_HOST_PORT', '5000')}"
    reporte = generar_reporte(resultados, metricas, modo=modo, modelos=modelos, run_id=run_id, mlflow_ui=ui)
    salida = Path(args.salida)
    salida.parent.mkdir(parents=True, exist_ok=True)
    salida.write_text(reporte, encoding="utf-8")
    datos = {"prefijo": prefijo, "modo": modo, "modelos": modelos, "metricas": metricas,
             "resultados": [asdict(r) for r in resultados]}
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
