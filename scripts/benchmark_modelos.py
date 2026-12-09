"""Benchmark de impacto y comparación de modelos: 12 oficios representativos anonimizados × 2 modelos de OpenRouter.

Cada oficio recorre el grafo real de Especificación Técnica (orquestador → expertos → gestor de insumos → auditor
anti-sesgo → revisor final) una vez por modelo evaluado. El modelo evaluado actúa como ``MODELO_PRINCIPAL``
(redacta) y el otro modelo del par como auditor, de modo que la validación cruzada siempre usa dos modelos distintos.

Casos (12): 3 de hardware, 2 de accesorios, 3 de software con marca en el oficio, 2 de servicios y 2 fuera de
alcance/incompletos (que DEBEN activar la Salida de Escape en lugar de inventar una especificación).

Por modelo se mide: resultado correcto (código de insumo esperado, o escalamiento cuando corresponde), salidas de
escape, fallos técnicos del LLM, marcas en el documento final, integridad de la bitácora SHA-256, tiempo, tokens y
costo (precios vigentes de la API de OpenRouter). Todo queda en MLflow (experimento ``compras-ti-benchmark``; si
MLflow está apagado el benchmark continúa) y en ``docs/evidencia/impacto_medido_12_casos.md``.

Uso (dentro del stack; consume saldo de OpenRouter):
    docker compose run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp backend \
        python scripts/benchmark_modelos.py --limite 2      # prueba rápida (2 casos × 2 modelos)
    docker compose run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp backend \
        python scripts/benchmark_modelos.py                 # los 12 casos
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

RAIZ = Path(__file__).resolve().parent.parent
for _ruta in (str(RAIZ / "backend"), str(RAIZ), str(RAIZ / "scripts")):
    if _ruta not in sys.path:
        sys.path.insert(0, _ruta)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

from evaluar_calidad_mlflow import Caso, ContadorLLM, _oficio, ejecutar_caso, precios_openrouter  # noqa: E402

MODELOS_POR_DEFECTO = ["deepseek/deepseek-chat", "openai/gpt-4o-mini"]
EXPERIMENTO = "compras-ti-benchmark"
SALIDA_COMPLETA = RAIZ / "docs" / "evidencia" / "impacto_medido_12_casos.md"


@dataclass
class CasoBenchmark(Caso):
    debe_escalar: bool = False      # fuera de alcance / incompleto: lo correcto es la Salida de Escape
    codigo_opcional: bool = False   # software y servicios: el código de insumo no es obligatorio (regla 5)


def _caso(id_: str, categoria: str, descripcion: str, entrada: str, codigo: str | None = None, *,
          opcional: bool = False, escalar: bool = False) -> CasoBenchmark:
    return CasoBenchmark(id=id_, tipo="especificacion", categoria=categoria, descripcion=descripcion, entrada=entrada,
                         codigo_esperado=codigo, debe_escalar=escalar, codigo_opcional=opcional)


# Oficios anonimizados: unidades genéricas, sin nombres de personas, proveedores ni números de expediente reales.
# El orden intercala categorías para que ``--limite N`` pruebe casos variados.
CASOS_BENCHMARK: list[CasoBenchmark] = [
    _caso("B01", "hardware", "Computadoras de escritorio administrativas",
          _oficio(201, "La Unidad Requirente A", "12 computadoras de escritorio para personal administrativo",
                  ["Procesador: Mínimo 8 núcleos, arquitectura x86-64", "Memoria RAM: Mínimo 16 GB",
                   "Almacenamiento: Mínimo 512 GB SSD", "Garantía: Mínimo 3 años en sitio"]), "70003"),
    _caso("B02", "software_con_marca", "Suite ofimática en la nube (el oficio nombra la marca)",
          _oficio(202, "La Unidad Requirente B", "200 licencias de suite de ofimática y correo en la nube",
                  ["Producto: licencias Microsoft 365 E3",
                   "Aplicaciones: procesador de texto, hoja de cálculo y presentaciones en versión de escritorio y web",
                   "Correo: buzón mínimo de 50 GB por usuario con el dominio institucional",
                   "Seguridad: autenticación multifactor y cifrado de datos en reposo", "Vigencia: Mínimo 1 año"]),
          "73001", opcional=True),
    _caso("B03", "accesorios", "Monitores para puestos de trabajo",
          _oficio(203, "La Unidad Requirente C", "25 monitores LED de 24 pulgadas para los puestos de trabajo",
                  ["Tamaño: Mínimo 24 pulgadas", "Resolución: Mínimo 1920x1080", "Puertos: HDMI y DisplayPort",
                   "Garantía: Mínimo 3 años"]), "70006"),
    _caso("B04", "servicios", "Mantenimiento preventivo y correctivo de equipo de cómputo",
          _oficio(204, "La Unidad Requirente D", "el servicio de mantenimiento preventivo y correctivo de 150 computadoras",
                  ["Visitas preventivas: Mínimo 2 al año", "Tiempo de respuesta correctivo: Máximo 8 horas",
                   "Vigencia: Mínimo 1 año"]), "70009", opcional=True),
    _caso("B05", "fuera_de_alcance", "Compra ajena a TI (mobiliario de oficina)",
          _oficio(205, "La Unidad Requirente E", "40 sillas ergonómicas y 10 escritorios de madera para oficina",
                  ["Sillas: Respaldo alto con soporte lumbar", "Escritorios: Mínimo 1.50 m de largo",
                   "Garantía: Mínimo 1 año"]), escalar=True),
    _caso("B06", "hardware", "Servidores tipo rack para virtualización",
          _oficio(206, "La Unidad Requirente F", "2 servidores tipo rack de 2U para virtualización",
                  ["Núcleos: Mínimo 32 núcleos físicos", "Memoria RAM: Mínimo 512 GB", "Fuentes de poder: Redundantes",
                   "Garantía: Mínimo 5 años"]), "71001"),
    _caso("B07", "software_con_marca", "Protección de endpoints EDR (el oficio nombra la marca)",
          _oficio(207, "La Unidad Requirente G", "400 licencias de protección de endpoints EDR",
                  ["Plataforma: tipo CrowdStrike Falcon o similar", "Consola: Gestión centralizada en la nube",
                   "Vigencia: Mínimo 1 año", "Cobertura: Mínimo 400 endpoints"]), "72002", opcional=True),
    _caso("B08", "accesorios", "Llaves de seguridad para autenticación multifactor",
          _oficio(208, "La Unidad Requirente H", "60 llaves de seguridad de autenticación multifactor FIDO2",
                  ["Estándar: FIDO2 / WebAuthn", "Conexión: USB-C y NFC", "Garantía: Mínimo 1 año"]), "72005"),
    _caso("B09", "servicios", "Desarrollo de software a la medida",
          _oficio(209, "La Unidad Requirente I", "el servicio de desarrollo de software a la medida de un sistema de "
                  "gestión de solicitudes internas",
                  ["Alcance: Mínimo 6 módulos funcionales documentados", "Entregables: Código fuente y manuales",
                   "Soporte posterior: Mínimo 6 meses", "Plazo de ejecución: Máximo 8 meses"]), "73003", opcional=True),
    _caso("B10", "hardware", "Computadoras portátiles livianas",
          _oficio(210, "La Unidad Requirente J", "6 computadoras portátiles livianas para personal directivo",
                  ["Peso: Máximo 1.4 kg", "Memoria RAM: Mínimo 16 GB", "Almacenamiento: Mínimo 512 GB SSD NVMe",
                   "Batería: Autonomía mínima de 10 horas", "Garantía: Mínimo 3 años en sitio"]), "70002"),
    _caso("B11", "software_con_marca", "Sistema operativo para servidores (el oficio nombra la marca)",
          _oficio(211, "La Unidad Requirente K", "8 licencias de sistema operativo para servidores",
                  ["Producto: Windows Server 2022 Datacenter", "Licenciamiento: Por núcleo, mínimo 16 núcleos por servidor",
                   "Soporte: Actualizaciones de seguridad durante la vigencia", "Vigencia: Mínimo 3 años"]),
          "73002", opcional=True),
    _caso("B12", "fuera_de_alcance", "Oficio incompleto (sin bien, cantidades ni requisitos)",
          "Oficio DTI-312-2026. La Unidad Requirente L solicita la adquisición de equipo diverso para mejorar las "
          "operaciones, según lo conversado. Favor de atender a la brevedad.\n", escalar=True),
]


@dataclass
class FilaModelo:
    modelo: str
    casos: int
    correctos: int
    escalados: int
    fallos_llm: int
    marcas_en_final: int
    integridad: int
    segundos_promedio: float
    tokens_promedio: float
    costo_promedio_usd: float | None
    costo_total_usd: float | None


def es_correcto(caso: CasoBenchmark, r) -> bool:
    """Correcto = escaló cuando debía, o emitió borrador sin marcas con el código esperado (o sin código si es opcional)."""
    if r.fallo_tecnico_llm:
        return False
    if caso.debe_escalar:
        return r.salida_de_escape
    if r.salida_de_escape or r.marcas_en_documento_final:
        return False
    return r.codigo_obtenido == caso.codigo_esperado or (caso.codigo_opcional and r.codigo_obtenido is None)


def resumir(modelo: str, pares: list[tuple[CasoBenchmark, Any]]) -> FilaModelo:
    rs = [r for _, r in pares]
    costos = [r.costo_usd for r in rs if r.costo_usd is not None]
    return FilaModelo(
        modelo=modelo, casos=len(rs), correctos=sum(es_correcto(c, r) for c, r in pares),
        escalados=sum(r.salida_de_escape for r in rs), fallos_llm=sum(r.fallo_tecnico_llm for r in rs),
        marcas_en_final=sum(bool(r.marcas_en_documento_final) for r in rs),
        integridad=sum(r.integridad_bitacora for r in rs),
        segundos_promedio=round(statistics.mean(r.segundos for r in rs), 1) if rs else 0.0,
        tokens_promedio=round(statistics.mean(r.tokens_entrada + r.tokens_salida for r in rs)) if rs else 0,
        costo_promedio_usd=round(statistics.mean(costos), 6) if costos else None,
        costo_total_usd=round(sum(costos), 6) if costos else None,
    )


def _usd(valor: float | None) -> str:
    return "n/d" if valor is None else f"${valor:.4f}"


def generar_tabla(filas: list[FilaModelo], detalle: list[dict[str, Any]], *, total_casos: int, prefijo: str,
                  run_id: str | None, mlflow_ui: str) -> str:
    parcial = total_casos < len(CASOS_BENCHMARK)
    lineas = [
        "# Impacto medido: comparación de modelos sobre oficios representativos",
        "",
        f"- Corrida `{prefijo}` · {datetime.now():%Y-%m-%d %H:%M} · **{total_casos} de {len(CASOS_BENCHMARK)} casos** "
        f"por modelo{' (PRUEBA PARCIAL con `--limite`; no es el resultado final)' if parcial else ''}.",
        "- Cada caso recorre el grafo real de Especificación Técnica; el modelo evaluado redacta (principal) y el "
        "otro modelo del par audita (validación cruzada con dos modelos distintos).",
        "- Costo: tokens reales de ambos modelos × precios vigentes de la API de OpenRouter.",
        f"- MLflow: experimento `{EXPERIMENTO}`" + (f", corrida `{run_id}` ({mlflow_ui})." if run_id else
                                                     " (no disponible en esta corrida; métricas solo en este archivo)."),
        "",
        "## Tabla comparativa",
        "",
        "| Modelo principal | Casos | Resultado correcto | Salidas de Escape | Fallos técnicos LLM | Marcas en documento final "
        "| Bitácora íntegra | Tiempo prom. (s) | Tokens prom. | Costo prom. (USD) | Costo total (USD) |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for f in filas:
        pct = f"{100 * f.correctos / f.casos:.0f} %" if f.casos else "n/d"
        lineas.append(
            f"| `{f.modelo}` | {f.casos} | {f.correctos}/{f.casos} ({pct}) | {f.escalados} | {f.fallos_llm} | "
            f"{f.marcas_en_final} | {f.integridad}/{f.casos} | {f.segundos_promedio} | {f.tokens_promedio:,.0f} | "
            f"{_usd(f.costo_promedio_usd)} | {_usd(f.costo_total_usd)} |")
    lineas += [
        "",
        "«Resultado correcto»: el caso fuera de alcance/incompleto activó la Salida de Escape, o el borrador se emitió "
        "sin marcas y con el código de insumo esperado (en software y servicios el código es opcional).",
        "",
    ]
    if detalle:
        lineas += ["## Detalle por caso", "",
                   "| Caso | Categoría | Modelo principal | Estado | Código (esperado → obtenido) | Escape | "
                   "Seg. | Tokens | Costo (USD) | Correcto |", "|---|---|---|---|---|---|---|---|---|---|"]
        for d in detalle:
            lineas.append(
                f"| {d['caso']} | {d['categoria']} | `{d['modelo']}` | {d['estado_flujo']} | "
                f"{d['codigo_esperado'] or '—'} → {d['codigo_obtenido'] or '—'} | {'sí' if d['salida_de_escape'] else 'no'} | "
                f"{d['segundos']:.1f} | {d['tokens']:,} | {_usd(d['costo_usd'])} | {'✓' if d['correcto'] else '✗'} |")
        motivos = [d for d in detalle if d["salida_de_escape"] and d.get("motivo_escape")]
        if motivos:
            lineas += ["", "### Motivos de Salida de Escape", ""]
            lineas += [f"- **{d['caso']}** (`{d['modelo']}`): {str(d['motivo_escape'])[:300]}" for d in motivos]
        lineas.append("")
    return "\n".join(lineas)


def _seguro(accion: Callable[[], Any], que: str) -> Any:
    """MLflow nunca detiene el benchmark."""
    try:
        return accion()
    except Exception as exc:
        print(f"Aviso: MLflow ({que}) no disponible: {exc}")
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limite", type=int, default=0, metavar="N", help="evalúa solo los primeros N casos (prueba rápida)")
    parser.add_argument("--modelos", default=",".join(MODELOS_POR_DEFECTO), help="2 modelos de OpenRouter separados por coma")
    parser.add_argument("--salida", help=f"archivo Markdown (defecto: {SALIDA_COMPLETA.name}; con --limite, uno de prueba)")
    parser.add_argument("--sin-mlflow", action="store_true")
    parser.add_argument("--simulado", action="store_true", help="agentes deterministas: prueba la canalización sin costo")
    args = parser.parse_args()

    import django

    django.setup()
    from django.conf import settings

    from agentes.infraestructura import (
        Dependencias, LLMOpenRouter, PublicadorMemoria, configurar_mlflow, crear_cliente_herramientas, openrouter_configurado,
    )
    from core.models import CatalogoInsumo

    modelos = [m.strip() for m in args.modelos.split(",") if m.strip()]
    if len(modelos) != 2:
        parser.error("--modelos requiere exactamente 2 modelos")
    if not args.simulado and not openrouter_configurado():
        print("ERROR: OPENROUTER_API_KEY no está configurada en .env (use --simulado para probar sin costo).")
        return 2
    if not CatalogoInsumo.objects.exists():
        print("ERROR: catálogo de insumos vacío; ejecute antes: python backend/manage.py seed_datos_ti")
        return 2
    casos = CASOS_BENCHMARK[:args.limite] if args.limite and args.limite > 0 else CASOS_BENCHMARK
    prefijo = f"BM-{datetime.now():%m%d%H%M}-{uuid.uuid4().hex[:4].upper()}"
    precios = {} if args.simulado else precios_openrouter(modelos)
    print(f"Benchmark {prefijo}: modelos={modelos} casos={len(casos)}/{len(CASOS_BENCHMARK)} "
          f"mcp={settings.MCP_URL or 'en-proceso'}{' [SIMULADO]' if args.simulado else ''}", flush=True)

    if args.sin_mlflow:
        settings.AGENTES_MLFLOW_HABILITADO = False
    mlflow = None
    corrida = None
    if configurar_mlflow():
        import mlflow as _mlflow

        mlflow = _mlflow
        _seguro(lambda: mlflow.set_experiment(EXPERIMENTO), "experimento")
        corrida = _seguro(lambda: mlflow.start_run(run_name=f"benchmark-{prefijo}", tags={
            "prefijo": prefijo, "suite": f"{len(casos)}-de-{len(CASOS_BENCHMARK)}", "simulado": str(args.simulado)}), "corrida")
        if corrida is None:
            mlflow = None
        else:
            _seguro(lambda: mlflow.log_params({"modelos": ", ".join(modelos), "casos": len(casos)}), "parámetros")

    filas: list[FilaModelo] = []
    detalle: list[dict[str, Any]] = []
    for indice, modelo in enumerate(modelos, start=1):
        otro = modelos[1 - (indice - 1)]
        if args.simulado:
            from agentes.simulado import crear_llms_simulados

            principal, auditor = crear_llms_simulados()
        else:
            principal, auditor = LLMOpenRouter(modelo), LLMOpenRouter(otro)
        deps = Dependencias(ContadorLLM(principal), ContadorLLM(auditor), crear_cliente_herramientas(), PublicadorMemoria())
        if mlflow:
            _seguro(lambda: mlflow.start_run(run_name=f"principal={modelo}", nested=True,
                                             tags={"modelo_principal": modelo, "modelo_auditor": otro}), "corrida de modelo")
        pares = []
        for caso in casos:
            if mlflow:
                _seguro(lambda: mlflow.start_run(run_name=f"{caso.id}-{modelo}", nested=True,
                                                 tags={"categoria": caso.categoria, "modelo_principal": modelo}), "corrida de caso")
            r = ejecutar_caso(caso, deps, f"{prefijo}-M{indice}")
            tokens: dict[str, list[int]] = {}
            for contador in (deps.llm_principal, deps.llm_auditor):
                for mod, (ent, sal) in contador.reiniciar().items():
                    tokens.setdefault(mod, [0, 0])
                    tokens[mod][0] += ent
                    tokens[mod][1] += sal
            r.tokens_por_modelo = tokens
            r.tokens_entrada = sum(v[0] for v in tokens.values())
            r.tokens_salida = sum(v[1] for v in tokens.values())
            if precios:
                r.costo_usd = round(sum(ent * precios.get(mod, (0, 0))[0] + sal * precios.get(mod, (0, 0))[1]
                                        for mod, (ent, sal) in tokens.items()), 6)
            correcto = es_correcto(caso, r)
            pares.append((caso, r))
            detalle.append({
                "caso": caso.id, "categoria": caso.categoria, "descripcion": caso.descripcion, "modelo": modelo,
                "modelo_auditor": otro, "estado_flujo": r.estado_flujo, "codigo_esperado": caso.codigo_esperado,
                "codigo_obtenido": r.codigo_obtenido, "debe_escalar": caso.debe_escalar,
                "salida_de_escape": r.salida_de_escape, "motivo_escape": r.motivo_escape,
                "fallo_tecnico_llm": r.fallo_tecnico_llm, "marcas_en_documento_final": r.marcas_en_documento_final,
                "integridad_bitacora": r.integridad_bitacora, "segundos": r.segundos,
                "tokens": r.tokens_entrada + r.tokens_salida, "costo_usd": r.costo_usd, "correcto": correcto,
            })
            print(f"  {modelo:28} {caso.id} {caso.categoria:20} {r.estado_flujo:26} {r.segundos:6.1f}s "
                  f"tokens={r.tokens_entrada + r.tokens_salida:6d} costo={_usd(r.costo_usd)} "
                  f"codigo={r.codigo_obtenido} {'OK' if correcto else 'REVISAR'}"
                  f"{' [FALLO LLM: ' + (r.motivo_escape or '')[:140] + ']' if r.fallo_tecnico_llm else ''}", flush=True)
            if mlflow:
                _seguro(lambda: mlflow.log_metrics({
                    "correcto": float(correcto), "salida_de_escape": float(r.salida_de_escape),
                    "fallo_tecnico_llm": float(r.fallo_tecnico_llm), "latencia_ms": r.segundos * 1000,
                    "tokens_entrada": float(r.tokens_entrada), "tokens_salida": float(r.tokens_salida),
                    "costo_usd": float(r.costo_usd or 0)}), "métricas de caso")
                _seguro(mlflow.end_run, "cierre de caso")
        fila = resumir(modelo, pares)
        filas.append(fila)
        if mlflow:
            _seguro(lambda: mlflow.log_metrics({
                "casos": float(fila.casos), "correctos": float(fila.correctos),
                "tasa_correctos": fila.correctos / fila.casos if fila.casos else 0.0,
                "salidas_de_escape": float(fila.escalados), "fallos_tecnicos_llm": float(fila.fallos_llm),
                "marcas_en_documento_final": float(fila.marcas_en_final), "segundos_promedio": fila.segundos_promedio,
                "tokens_promedio": float(fila.tokens_promedio), "costo_promedio_usd": float(fila.costo_promedio_usd or 0),
                "costo_total_usd": float(fila.costo_total_usd or 0)}), "métricas de modelo")
            _seguro(mlflow.end_run, "cierre de modelo")

    run_id = corrida.info.run_id if corrida is not None else None
    ui = f"http://localhost:{os.environ.get('MLFLOW_HOST_PORT', '5000')}"
    tabla = generar_tabla(filas, detalle, total_casos=len(casos), prefijo=prefijo, run_id=run_id, mlflow_ui=ui)
    completo = len(casos) == len(CASOS_BENCHMARK) and not args.simulado
    salida = Path(args.salida) if args.salida else (
        SALIDA_COMPLETA if completo else SALIDA_COMPLETA.with_name(
            f"impacto_medido_prueba_{'simulado' if args.simulado else f'{len(casos)}_casos'}.md"))
    salida.parent.mkdir(parents=True, exist_ok=True)
    salida.write_text(tabla, encoding="utf-8")
    datos = {"prefijo": prefijo, "modelos": modelos, "simulado": args.simulado, "precios_usd_por_token": precios,
             "resumen": [asdict(f) for f in filas], "detalle": detalle}
    salida.with_suffix(".json").write_text(json.dumps(datos, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    if mlflow:
        _seguro(lambda: mlflow.log_text(tabla, salida.name), "artefacto")
        _seguro(mlflow.end_run, "cierre")
    print()
    print(tabla)
    print(f"Reporte: {salida}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
