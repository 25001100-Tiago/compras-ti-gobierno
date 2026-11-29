#!/usr/bin/env python3
"""Autoinspección end-to-end del stack en contenedores (solo biblioteca estándar; se ejecuta en el host).

Comprueba:
  1. Que los servicios del docker-compose estén *healthy* (db, kafka, mlflow, mcp-server, backend,
     agent-worker y frontend).
  2. Flujo de Especificación: carga de un oficio PDF por la API → evento Kafka → agent-worker → grafo
     multiagente → SSE → firma del Director → descarga del .docx oficial.
  3. Flujo de Dictamen: carga de una oferta PDF → grafo de evaluación → dictamen sellado → firma → .docx.
  4. Que los eventos de avance estén en Kafka (`eventos-compras-ti`) y las trazas en MLflow.
  5. v2: plantilla institucional subida a la base RAG (indexada) → documento final .docx y .pdf con firmas.

Si el agent-worker no tiene OPENROUTER_API_KEY, los grafos se ejecutan dentro del contenedor del
agent-worker con `manage.py ejecutar_flujo_agentes --llm simulado` (agentes deterministas; todo lo demás real).

Uso:
    docker compose up -d --build
    python3 scripts/auditoria_e2e.py [--salida docs/evidencia/auditoria_e2e.txt]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SERVICIOS = ["db", "kafka", "mlflow", "mcp-server", "backend", "agent-worker", "frontend"]
PLACEHOLDERS = {"", "tu_api_key_aqui"}

OFICIO = [
    "Oficio DTI-AUD-2026 - Direccion de Tecnologias de la Informacion",
    "La Unidad de Soporte Tecnico solicita la adquisicion de 10 computadoras portatiles resistentes",
    "a golpes y polvo para tecnicos de campo:",
    "- Memoria RAM: Minimo 16 GB",
    "- Almacenamiento: Minimo 512 GB SSD",
    "- Nucleos del procesador: Minimo 8 nucleos",
    "- Garantia: Minimo 3 anos en sitio",
    "Plazo de entrega de 60 dias calendario.",
]
OFERTA = [
    ["Oferta tecnica - Proveedor Auditoria, S.A.", "Carta de presentacion."],
    ["Memoria RAM: 32 GB DDR5", "Almacenamiento: 1 TB SSD NVMe"],
    ["Nucleos del procesador: 12 nucleos", "Garantia: 5 anos en sitio"],
]


# =========================================================================== utilidades
class Auditoria:
    def __init__(self) -> None:
        self.lineas: list[str] = []
        self.fallos = 0

    def log(self, texto: str = "") -> None:
        print(texto, flush=True)
        self.lineas.append(texto)

    def check(self, ok: bool, descripcion: str, detalle: str = "") -> bool:
        self.fallos += 0 if ok else 1
        self.log(f"  {'✅' if ok else '❌'} {descripcion}{f' — {detalle}' if detalle else ''}")
        return ok


def leer_env() -> dict[str, str]:
    env: dict[str, str] = {}
    ruta = RAIZ / ".env"
    if ruta.exists():
        for linea in ruta.read_text(encoding="utf-8").splitlines():
            if "=" in linea and not linea.lstrip().startswith("#"):
                k, v = linea.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def compose(*args: str, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "compose", *args], cwd=RAIZ, capture_output=True, text=True, timeout=timeout)


# Tokens JWT por rol (v2): la API exige Authorization: Bearer. Por defecto se actúa como analista_ti.
TOKENS: dict[str, str] = {}
PASSWORD_DEV = "Pruebas.ComprasTI.2026"  # core.rbac: contraseña de desarrollo de los usuarios de prueba (DEBUG)


def http(metodo: str, url: str, cuerpo: bytes | None = None, cabeceras: dict | None = None, timeout: float = 30,
         rol: str = "analista_ti"):
    cabeceras = dict(cabeceras or {})
    if rol in TOKENS:
        cabeceras.setdefault("Authorization", f"Bearer {TOKENS[rol]}")
    req = urllib.request.Request(url, data=cuerpo, method=metodo, headers=cabeceras)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def http_json(metodo: str, url: str, **kw):
    estado, _, cuerpo = http(metodo, url, **kw)
    return estado, json.loads(cuerpo or b"null")


def pdf_simple(paginas: list[list[str]]) -> bytes:
    """PDF mínimo válido (Helvetica, una línea por renglón) sin dependencias externas."""
    def esc(t: str) -> str:
        return t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    n = len(paginas)
    objetos = [b"<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(n))}] /Count {n} >>".encode(),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    for i, lineas in enumerate(paginas):
        contenido = ("BT /F1 11 Tf 16 TL 72 740 Td " + " ".join(f"({esc(l)}) Tj T*" for l in lineas) + " ET").encode("cp1252")
        objetos.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> "
                       f"/Contents {5 + 2 * i} 0 R >>".encode())
        objetos.append(f"<< /Length {len(contenido)} >>\nstream\n".encode() + contenido + b"\nendstream")
    salida, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objetos, 1):
        offsets.append(len(salida))
        salida += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(salida)
    salida += f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n".encode()
    salida += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    salida += f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return salida


def multipart(campos: dict[str, str], archivo: tuple[str, bytes, str]) -> tuple[bytes, str]:
    limite = uuid.uuid4().hex
    partes = [f'--{limite}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in campos.items()]
    nombre, datos, tipo = archivo
    partes.append(f'--{limite}\r\nContent-Disposition: form-data; name="archivo"; filename="{nombre}"\r\n'
                  f"Content-Type: {tipo}\r\n\r\n".encode() + datos + b"\r\n")
    return b"".join(partes) + f"--{limite}--\r\n".encode(), f"multipart/form-data; boundary={limite}"


def esperar(condicion, timeout: float, intervalo: float = 2.0):
    limite = time.monotonic() + timeout
    while True:
        valor = condicion()
        if valor or time.monotonic() > limite:
            return valor
        time.sleep(intervalo)


# =========================================================================== etapas
def iniciar_sesiones(a: Auditoria, api: str, env: dict[str, str]) -> bool:
    """Login JWT de los usuarios de prueba que intervienen en los flujos (analista_ti y directordti)."""
    password = env.get("USUARIOS_PRUEBA_PASSWORD") or PASSWORD_DEV
    ok = True
    for rol in ("analista_ti", "directordti", "admin"):
        estado, r = http_json("POST", f"{api}/auth/login", cuerpo=json.dumps({"username": rol, "password": password}).encode(),
                              cabeceras={"Content-Type": "application/json"}, rol="")
        if a.check(estado == 200 and bool((r or {}).get("access_token")), f"Login JWT del usuario de prueba '{rol}'", f"HTTP {estado}"):
            TOKENS[rol] = r["access_token"]
        else:
            ok = False
    return ok


def etapa_servicios(a: Auditoria, timeout: int) -> None:
    a.log("\n## 1. Servicios del docker-compose")

    def estados() -> dict[str, str]:
        r = compose("ps", "--format", "json")
        filas = [json.loads(l) for l in r.stdout.splitlines() if l.strip().startswith("{")]
        if len(filas) == 1 and isinstance(filas[0], list):
            filas = filas[0]
        return {f["Service"]: (f.get("Health") or f.get("State", "")) for f in filas}

    actuales = esperar(lambda: (e := estados()) and all(e.get(s) == "healthy" for s in SERVICIOS) and e, timeout, 5) or estados()
    for servicio in SERVICIOS:
        a.check(actuales.get(servicio) == "healthy", f"{servicio}", actuales.get(servicio, "no encontrado"))


def ejecutar_grafo(a: Auditoria, con_llm_real: bool, api: str, tipo: str, ident: int, listo) -> bool:
    if con_llm_real:
        a.log(f"  … esperando que el agent-worker ejecute el grafo con OpenRouter ({tipo} {ident})")
        return bool(esperar(listo, 600, 5))
    r = compose("exec", "-T", "agent-worker", "python", "backend/manage.py", "ejecutar_flujo_agentes",
                f"--{tipo}", str(ident), "--llm", "simulado")
    resumen = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-400:]
    a.log(f"  · agent-worker (modo simulado): {resumen}")
    return r.returncode == 0 and bool(listo())


def flujo_especificacion(a: Auditoria, api: str, token: str, con_llm_real: bool) -> tuple[int | None, str | None]:
    a.log("\n## 2. Flujo de Especificación Técnica")
    cuerpo, tipo = multipart({"unidad_requirente": "Unidad de Soporte Técnico"}, ("oficio.pdf", pdf_simple([OFICIO]), "application/pdf"))
    estado, r = http_json("POST", f"{api}/expedientes", cuerpo=cuerpo, cabeceras={"Content-Type": tipo})
    if not a.check(estado == 202 and r.get("evento_publicado"), "POST /api/expedientes (PDF) → 202 y evento en Kafka", str(r)[:200]):
        return None, None
    eid, codigo = r["expediente_id"], r["codigo_expediente"]
    a.check("<!-- pagina 1 -->" in http_json("GET", f"{api}/expedientes/{eid}")[1]["oficio_solicitud_texto"],
            "Texto del PDF extraído con marcador de página")
    recibido = esperar(lambda: any(p["agente_rol"] == "orquestador" for p in http_json("GET", f"{api}/expedientes/{eid}/bitacora")[1]["pasos"]), 60)
    a.check(bool(recibido), "agent-worker consumió EXPEDIENTE_RECIBIDO de Kafka (paso 'orquestador' en bitácora)")

    listo = lambda: http_json("GET", f"{api}/expedientes/{eid}")[1]["estado"] in {"PENDIENTE_REVISION_DIRECTOR", "ESCAPE_HUMANO"}  # noqa: E731
    a.check(ejecutar_grafo(a, con_llm_real, api, "expediente", eid, listo), "Grafo de especificación ejecutado de principio a fin")
    _, d = http_json("GET", f"{api}/expedientes/{eid}")
    a.check(d["estado"] == "PENDIENTE_REVISION_DIRECTOR", "Expediente en PENDIENTE_REVISION_DIRECTOR", d["estado"])
    a.check(bool(d["insumo"]), "Código de insumo asignado", (d["insumo"] or {}).get("codigo_insumo", "—"))
    _, b = http_json("GET", f"{api}/expedientes/{eid}/bitacora")
    a.check(b["integridad_bitacora"], f"Bitácora íntegra ({len(b['pasos'])} pasos encadenados SHA-256)")

    _, _, sse = http("GET", f"{api}/expedientes/{eid}/stream?max_segundos=2", timeout=20)
    eventos_paso = sse.decode().count("event: paso")
    a.check(eventos_paso == len(b["pasos"]), "SSE /stream transmite un evento por paso", f"{eventos_paso} eventos")

    cab = {"Content-Type": "application/json", "X-Director-Token": token}
    sin_clave, _ = http_json("POST", f"{api}/expedientes/{eid}/revision-director",
                             cuerpo=json.dumps({"accion": "aprobar_y_firmar", "nombre_director": "Auditoría"}).encode(),
                             cabeceras={"Content-Type": "application/json"}, rol="directordti")
    a.check(sin_clave == 403, "Firma sin clave del Director rechazada", f"HTTP {sin_clave}")
    # v2: secuencia obligatoria firma técnica (analista_ti) → Vo.Bo. (directordti).
    estado, f = http_json("POST", f"{api}/expedientes/{eid}/firmar")
    a.check(estado == 200 and f.get("estado") == "pendiente_visto_bueno", "Analista de TI firma técnicamente", f"HTTP {estado}")
    estado, f = http_json("POST", f"{api}/expedientes/{eid}/revision-director",
                          cuerpo=json.dumps({"accion": "aprobar_y_firmar", "nombre_director": "Director(a) de TI (auditoría)"}).encode(),
                          cabeceras=cab, rol="directordti")
    a.check(estado == 200 and f.get("estado") == "aprobado", "Director da el Vo.Bo. y firma", f"HTTP {estado}")
    estado, cabeceras, docx = http("GET", f"{api}/expedientes/{eid}/especificacion.docx")
    a.check(estado == 200 and docx[:2] == b"PK" and "wordprocessingml" in cabeceras.get("Content-Type", ""),
            "Descarga del .docx oficial de la especificación", f"{len(docx)} bytes")
    return eid, codigo


def flujo_dictamen(a: Auditoria, api: str, token: str, con_llm_real: bool, eid: int) -> str | None:
    a.log("\n## 3. Flujo de Dictamen Técnico")
    cuerpo, tipo = multipart({"expediente_id": str(eid), "nombre_proveedor": "Proveedor Auditoría, S.A.",
                              "nit_proveedor": "9876543-2", "monto_ofertado_gtq": "125000.00"},
                             ("oferta.pdf", pdf_simple(OFERTA), "application/pdf"))
    estado, r = http_json("POST", f"{api}/ofertas", cuerpo=cuerpo, cabeceras={"Content-Type": tipo})
    if not a.check(estado == 202 and r.get("evento_publicado"), "POST /api/ofertas (PDF de 3 páginas) → 202 y evento en Kafka", str(r)[:200]):
        return None
    oid = r["oferta_id"]

    def oferta():
        return next(o for o in http_json("GET", f"{api}/expedientes/{eid}")[1]["ofertas"] if o["id"] == oid)

    listo = lambda: oferta()["dictamen_binario"] != "PENDIENTE" or oferta()["salida_de_escape_activa"]  # noqa: E731
    a.check(ejecutar_grafo(a, con_llm_real, api, "oferta", oid, listo), "Grafo de dictamen ejecutado de principio a fin")
    o = oferta()
    a.check(o["dictamen_binario"] == "SI_CUMPLE", "Oferta superior calificada SÍ CUMPLE",
            f"{o['dictamen_binario']}; ítems {[i['calificacion_item'] for i in o['matriz_evaluacion']]}; "
            f"páginas {[i['pagina_evidencia'] for i in o['matriz_evaluacion']]}")
    a.check(len(o["hash_dictamen_final"]) == 64, "Dictamen sellado en la bitácora")
    estado, f = http_json("POST", f"{api}/expedientes/{eid}/revision-director",
                          cuerpo=json.dumps({"accion": "aprobar_y_firmar", "nombre_director": "Director(a) de TI (auditoría)",
                                             "oferta_id": oid}).encode(),
                          cabeceras={"Content-Type": "application/json", "X-Director-Token": token}, rol="directordti")
    a.check(estado == 200, "Director aprueba el dictamen", f"HTTP {estado}")
    estado, _, docx = http("GET", f"{api}/ofertas/{oid}/dictamen.docx")
    a.check(estado == 200 and docx[:2] == b"PK", "Descarga del .docx oficial del dictamen", f"{len(docx)} bytes")
    _, b = http_json("GET", f"{api}/expedientes/{eid}/bitacora")
    a.check(b["integridad_bitacora"], f"Bitácora íntegra tras ambos flujos ({len(b['pasos'])} pasos)")
    return str(oid)


PLANTILLA_MD = """# FORMATO INSTITUCIONAL (auditoría e2e)
Expediente {{codigo_expediente}} — {{titulo}}

{{BLOQUE_INSUMO}}

{{TABLA_CARACTERISTICAS}}

{{BLOQUE_FIRMAS}}
"""


def etapa_v2(a: Auditoria, api: str, eid: int) -> None:
    """v2: ABC RAG con indexación + documento final desde la plantilla institucional (Bloques B y C)."""
    a.log("\n## 6. v2 — Base de conocimiento RAG y documento final desde plantilla")
    titulo = f"Plantilla e2e {uuid.uuid4().hex[:6]}"
    cuerpo, tipo = multipart({"titulo": titulo, "tipo_documento": "plantilla_especificacion", "version": "e2e",
                              "metadatos": json.dumps({"plantilla_institucional": True})},
                             ("plantilla.md", PLANTILLA_MD.encode(), "text/markdown"))
    estado, doc = http_json("POST", f"{api}/rag/documentos", cuerpo=cuerpo, cabeceras={"Content-Type": tipo}, rol="admin")
    if not a.check(estado == 201 and doc.get("estado_indexacion") == "indexado" and doc.get("total_fragmentos", 0) > 0,
                   "Admin sube la plantilla institucional (.md) y queda indexada en la base vectorial",
                   f"HTTP {estado}; {doc.get('total_fragmentos') if isinstance(doc, dict) else doc} fragmento(s)"):
        return
    try:
        for formato, firma in (("docx", b"PK"), ("pdf", b"%PDF")):
            estado, cab, contenido = http("POST", f"{api}/expedientes/{eid}/generar-documento",
                                          cuerpo=json.dumps({"formato": formato}).encode(),
                                          cabeceras={"Content-Type": "application/json"})
            a.check(estado == 200 and contenido[:len(firma)] == firma and cab.get("X-Plantilla-Id") == str(doc["id"])
                    and len(cab.get("X-Hash-Verificacion", "")) == 64,
                    f"Documento final .{formato} generado desde la plantilla cargada (firmas + hash de verificación)",
                    f"HTTP {estado}; {len(contenido)} bytes; plantilla {cab.get('X-Plantilla-Origen')}")
        estado, _ = http_json("POST", f"{api}/expedientes/{eid}/generar-documento", cuerpo=b"{}",
                              cabeceras={"Content-Type": "application/json"}, rol="directordti")
        a.check(estado == 403, "directordti no genera plantillas (permiso plantillas.generar)", f"HTTP {estado}")
    finally:
        estado, _, _ = http("DELETE", f"{api}/rag/documentos/{doc['id']}?definitivo=true", rol="admin")
        a.check(estado == 204, "Plantilla de auditoría eliminada y vectores purgados", f"HTTP {estado}")
    _, b = http_json("GET", f"{api}/expedientes/{eid}/bitacora")
    generados = [p for p in b["pasos"] if p["fase"] == "generacion_documento"]
    a.check(b["integridad_bitacora"] and len(generados) == 2, "Generaciones registradas en la bitácora íntegra",
            f"{len(generados)} registro(s)")


def modelos_esperados(env: dict[str, str]) -> tuple[str, str]:
    """(principal, auditor) efectivos según LLM_PROVIDER (misma lógica que backend/config/settings.py)."""
    if env.get("LLM_PROVIDER", "openrouter").lower() == "claude-cli":
        return env.get("CLAUDE_MODELO_PRINCIPAL", "sonnet"), env.get("CLAUDE_MODELO_AUDITOR", "opus")
    return env.get("MODELO_PRINCIPAL", "anthropic/claude-sonnet-5.5"), env.get("MODELO_AUDITOR", "openai/gpt-4o-mini")


def etapa_modelos(a: Auditoria, api: str, eid: int, con_llm_real: bool, env: dict[str, str]) -> None:
    a.log("\n## 4. Modelos registrados en BitacoraGobernanza")
    _, b = http_json("GET", f"{api}/expedientes/{eid}/bitacora")
    agentes = [p for p in b["pasos"] if p["agente_rol"].startswith("agente_") and p["modelo_llm"] != "determinista"]
    modelos = sorted({m.strip() for p in agentes for m in p["modelo_llm"].split(",")})
    tokens = sum(p["tokens_entrada"] + p["tokens_salida"] for p in agentes)
    a.log(f"  · modelos: {modelos} · tokens: {tokens} · latencia total agentes: {sum(p['latencia_ms'] for p in agentes)} ms")
    for p in agentes:
        a.log(f"    #{p['paso_numero']:>2} {p['agente_rol']:32} {p['modelo_llm']:38} {p['tokens_entrada']}+{p['tokens_salida']} tok "
              f"{p['latencia_ms'] / 1000:.1f}s {p['hash_actual'][:16]}…")
    if con_llm_real:
        # Alias de .env (p. ej. "sonnet") frente al id real devuelto por el proveedor ("claude-sonnet-5-5").
        esperados = [e.split("/")[-1] for e in modelos_esperados(env)]
        a.check(not any(m.startswith(("simulado/", "mock/")) for m in modelos), "Ningún paso registrado con modelo simulado")
        a.check(all(any(e in m for m in modelos) for e in esperados),
                "Bitácora registra los modelos reales configurados (principal y auditor)", f"esperados {esperados}")
        a.check(all(p["tokens_entrada"] > 0 for p in agentes), "Tokens reales registrados en cada paso con LLM")
    else:
        a.check(all(m.startswith("simulado/") for m in modelos), "Pasos del modo simulado identificados como 'simulado/...'")
    a.check(b["integridad_bitacora"], "Integridad SHA-256 intacta")


def etapa_observabilidad(a: Auditoria, codigo: str) -> None:
    a.log("\n## 5. Kafka y MLflow")
    r = compose("exec", "-T", "kafka", "/opt/kafka/bin/kafka-console-consumer.sh", "--bootstrap-server", "localhost:9092",
                "--topic", "eventos-compras-ti", "--from-beginning", "--timeout-ms", "10000", timeout=120)
    eventos = [json.loads(l) for l in r.stdout.splitlines() if l.startswith("{") and codigo in l]
    roles = sorted({e["agente_rol"] for e in eventos})
    a.check(len(eventos) >= 5, f"Eventos de avance en Kafka 'eventos-compras-ti' para {codigo}", f"{len(eventos)} eventos; roles {roles}")

    script = (
        "import json, mlflow\n"
        "mlflow.set_tracking_uri('http://mlflow:5000')\n"
        "exp = mlflow.get_experiment_by_name('compras-ti-agentes')\n"
        f"runs = mlflow.search_runs([exp.experiment_id], filter_string=\"tags.codigo_expediente = '{codigo}'\", output_format='list')\n"
        "salida = []\n"
        "for run in runs:\n"
        "    trazas = mlflow.search_traces(locations=[exp.experiment_id], run_id=run.info.run_id, return_type='list')\n"
        "    spans = sorted({s.name.split(':')[0] for t in trazas for s in t.data.spans if s.name.startswith('agente')})\n"
        "    salida.append({'run': run.info.run_name, 'estado': run.info.status, 'trazas': len(trazas), 'agentes': spans})\n"
        "print(json.dumps(salida))\n"
    )
    r = compose("exec", "-T", "backend", "python", "-c", script, timeout=180)
    try:
        corridas = json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        corridas = []
        a.log(f"  · salida MLflow: {r.stderr[-400:]}")
    for c in corridas:
        a.log(f"  · MLflow run {c['run']} ({c['estado']}): {c['trazas']} traza(s); spans de agentes {c['agentes']}")
    grafos = {c["run"].split("-")[0] for c in corridas if c["trazas"] > 0}
    a.check({"grafo_especificacion", "grafo_dictamen"} <= grafos,
            "Trazas de ambos grafos registradas en MLflow (experimento compras-ti-agentes)", f"{sorted(grafos)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--salida", help="archivo donde guardar el informe")
    parser.add_argument("--timeout-servicios", type=int, default=300)
    parser.add_argument("--llm", choices=["auto", "openrouter", "claude-cli", "simulado"], default="auto",
                        help="claude-cli/openrouter: el agent-worker ejecuta los grafos con el LLM real de LLM_PROVIDER")
    args = parser.parse_args()

    env = leer_env()
    api = f"http://localhost:{env.get('BACKEND_HOST_PORT', '8000')}/api"
    token = env.get("DIRECTOR_TOKEN", "")
    proveedor = env.get("LLM_PROVIDER", "openrouter").lower()
    if proveedor == "claude-cli":
        llm_listo = bool(env.get("CLAUDE_PROXY_TOKEN"))
    else:
        llm_listo = env.get("OPENROUTER_API_KEY", "") not in PLACEHOLDERS
    con_llm_real = args.llm in {"openrouter", "claude-cli"} or (args.llm == "auto" and llm_listo)
    principal, auditor = modelos_esperados(env)
    a = Auditoria()
    a.log(f"# Auditoría e2e — {time.strftime('%Y-%m-%dT%H:%M:%S%z')}")
    a.log(f"API {api} · LLM: {f'{proveedor} ({principal} + {auditor}; agent-worker automático)' if con_llm_real else 'simulado'}")
    if not token:
        a.check(False, "DIRECTOR_TOKEN configurado en .env")
        return 1
    if args.llm in {"openrouter", "claude-cli"} and args.llm != proveedor:
        a.check(False, f"--llm {args.llm} requiere LLM_PROVIDER={args.llm} en .env (el agent-worker usa LLM_PROVIDER={proveedor})")
        return 1
    if con_llm_real and not llm_listo:
        a.check(False, f"Credenciales de {proveedor} configuradas en .env")
        return 1
    if con_llm_real and proveedor == "claude-cli":
        try:
            estado, salud = http_json("GET", env.get("CLAUDE_PROXY_URL_HOST", "http://localhost:8085") + "/health", timeout=10)
        except OSError as exc:
            estado, salud = 0, exc
        if not a.check(estado == 200, "Puente claude-cli activo (python scripts/claude_cli_proxy.py)", str(salud)[:120]):
            return 1
    auto_ejecutar = os.environ.get("AGENTES_AUTO_EJECUTAR", env.get("AGENTES_AUTO_EJECUTAR", "1"))
    if not con_llm_real and llm_listo and auto_ejecutar != "0":
        a.check(False, "--llm simulado requiere AGENTES_AUTO_EJECUTAR=0 cuando hay un LLM real configurado "
                       "(si no, el agent-worker también ejecutaría el grafo con el LLM real)")
        return 1

    etapa_servicios(a, args.timeout_servicios)
    if not iniciar_sesiones(a, api, env):
        return 1
    eid, codigo = flujo_especificacion(a, api, token, con_llm_real)
    if eid:
        flujo_dictamen(a, api, token, con_llm_real, eid)
        etapa_modelos(a, api, eid, con_llm_real, env)
        etapa_observabilidad(a, codigo)
        etapa_v2(a, api, eid)
    a.log(f"\n## Resultado: {'✅ AUDITORÍA APROBADA' if a.fallos == 0 else f'❌ {a.fallos} comprobación(es) fallida(s)'}")
    if args.salida:
        Path(args.salida).write_text("\n".join(a.lineas) + "\n", encoding="utf-8")
    return 0 if a.fallos == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
