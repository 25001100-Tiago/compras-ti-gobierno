#!/usr/bin/env python3
"""Puente local compatible con la API de OpenAI que delega en Claude Code (``claude -p``).

Permite que los agentes (LangChain ``ChatOpenAI``) usen la sesión autenticada de Claude Code del usuario
sin API key: cada ``POST /v1/chat/completions`` se traduce a una invocación no interactiva de
``claude -p --output-format json`` y la respuesta se devuelve en formato OpenAI (incluido ``usage``).

Características:
- Mensajes ``system`` → ``--system-prompt`` (reemplaza el prompt por defecto de Claude Code; sin herramientas,
  sin MCP, sin comandos, sin persistir sesión). El resto de mensajes se envía por stdin.
- ``response_format`` ``json_schema`` → ``--json-schema`` (salida estructurada validada por Claude Code);
  ``json_object`` → se extrae el primer objeto JSON de la respuesta.
- Selección de modelo por el campo ``model`` (``sonnet``, ``opus``, ``haiku``, ``claude-cli/opus`` o un id
  ``claude-…``) o por la cabecera ``X-Claude-Model`` (tiene prioridad).
- Autenticación obligatoria: ``Authorization: Bearer <CLAUDE_PROXY_TOKEN>`` (el puerto queda expuesto a Docker).
- ``GET /v1/uso``: contabilidad acumulada (tokens y costo equivalente informado por Claude Code) para la evaluación.
- No registra el contenido de los prompts (las ofertas son confidenciales): solo modelo, tokens y latencia.

Uso:
    python scripts/claude_cli_proxy.py                 # 0.0.0.0:8085, token desde CLAUDE_PROXY_TOKEN o .env
    python scripts/claude_cli_proxy.py --puerto 8085 --concurrencia 2
"""
from __future__ import annotations

import argparse
import hmac
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

# A nivel de módulo: con `from __future__ import annotations` FastAPI resuelve las anotaciones en los globales.
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

RAIZ = Path(__file__).resolve().parent.parent
logger = logging.getLogger("claude_cli_proxy")

ALIAS = {"sonnet", "opus", "haiku"}
_JSON_BLOQUE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


class ErrorClaude(RuntimeError):
    def __init__(self, mensaje: str, estado: int = 502):
        super().__init__(mensaje)
        self.estado = estado


# =========================================================================== configuración
def leer_env_archivo(ruta: Path = RAIZ / ".env") -> dict[str, str]:
    datos: dict[str, str] = {}
    if ruta.exists():
        for linea in ruta.read_text(encoding="utf-8").splitlines():
            if "=" in linea and not linea.lstrip().startswith("#"):
                k, v = linea.split("=", 1)
                datos[k.strip()] = v.strip()
    return datos


def comando_claude() -> list[str]:
    """``CLAUDE_BIN`` (admite argumentos, p. ej. un doble de pruebas) o ``claude`` del PATH."""
    if os.environ.get("CLAUDE_BIN"):
        return shlex.split(os.environ["CLAUDE_BIN"])
    ruta = shutil.which("claude")
    if not ruta:
        raise ErrorClaude("No se encontró el ejecutable 'claude' en el PATH (defina CLAUDE_BIN).", 500)
    return [ruta]


def resolver_modelo(campo_model: str | None, cabecera: str | None) -> str:
    modelo = (cabecera or campo_model or "sonnet").strip()
    modelo = modelo.removeprefix("claude-cli/").removeprefix("anthropic/")
    if modelo in ALIAS or re.fullmatch(r"claude-[a-z0-9.-]+", modelo):
        return modelo
    raise ErrorClaude(f"Modelo no admitido por el puente: '{modelo}'. Use sonnet, opus, haiku o un id claude-…", 400)


# =========================================================================== traducción OpenAI → claude -p
def _texto(contenido: Any) -> str:
    if isinstance(contenido, str):
        return contenido
    if isinstance(contenido, list):  # [{"type": "text", "text": ...}, ...]
        return "\n".join(p.get("text", "") for p in contenido if isinstance(p, dict))
    return "" if contenido is None else str(contenido)


def ensamblar_prompt(mensajes: list[dict[str, Any]]) -> tuple[str, str]:
    """Devuelve (system_prompt, prompt_usuario). Varias vueltas se serializan como transcripción."""
    sistema = "\n\n".join(_texto(m.get("content")) for m in mensajes if m.get("role") in {"system", "developer"})
    conversacion = [m for m in mensajes if m.get("role") not in {"system", "developer"}]
    if not conversacion:
        raise ErrorClaude("La petición no contiene mensajes de usuario.", 400)
    if len(conversacion) == 1:
        return sistema, _texto(conversacion[0].get("content"))
    etiquetas = {"user": "Usuario", "assistant": "Asistente", "tool": "Herramienta"}
    lineas = [f"{etiquetas.get(m.get('role'), m.get('role'))}: {_texto(m.get('content'))}" for m in conversacion]
    return sistema, "\n\n".join(lineas) + "\n\nResponde al último mensaje del Usuario."


def esquema_solicitado(response_format: dict[str, Any] | None) -> tuple[str, dict | None]:
    """('json_schema', schema) | ('json_object', None) | ('texto', None)."""
    if not response_format:
        return "texto", None
    tipo = response_format.get("type")
    if tipo == "json_schema":
        definicion = response_format.get("json_schema") or {}
        return "json_schema", definicion.get("schema") or definicion
    if tipo == "json_object":
        return "json_object", None
    return "texto", None


def construir_comando(modelo: str, sistema: str, esquema: dict | None) -> list[str]:
    cmd = comando_claude() + [
        "-p", "--output-format", "json", "--model", modelo,
        "--tools", "", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
    ]
    if sistema:
        cmd += ["--system-prompt", sistema]
    if esquema is not None:
        cmd += ["--json-schema", json.dumps(esquema, ensure_ascii=False)]
    return cmd


def extraer_json(texto: str) -> dict:
    m = _JSON_BLOQUE.search(texto)
    candidato = m.group(1) if m else texto[texto.find("{"): texto.rfind("}") + 1]
    try:
        return json.loads(candidato)
    except json.JSONDecodeError as exc:
        raise ErrorClaude(f"Claude no devolvió un objeto JSON válido: {exc}") from exc


def a_respuesta_openai(salida: dict[str, Any], *, modo: str, modelo_pedido: str) -> dict[str, Any]:
    """Convierte el JSON de ``claude -p --output-format json`` al formato ``chat.completion``."""
    if salida.get("is_error") or salida.get("subtype") not in (None, "success"):
        raise ErrorClaude(f"Claude Code devolvió un error: {str(salida.get('result'))[:500]}")
    if modo == "json_schema":
        estructurado = salida.get("structured_output")
        if estructurado is None:
            estructurado = extraer_json(str(salida.get("result", "")))
        contenido = json.dumps(estructurado, ensure_ascii=False)
    elif modo == "json_object":
        contenido = json.dumps(extraer_json(str(salida.get("result", ""))), ensure_ascii=False)
    else:
        contenido = str(salida.get("result", ""))
    uso = salida.get("usage") or {}
    entrada = int(uso.get("input_tokens", 0)) + int(uso.get("cache_creation_input_tokens", 0)) + int(uso.get("cache_read_input_tokens", 0))
    salida_tokens = int(uso.get("output_tokens", 0))
    modelos_usados = list((salida.get("modelUsage") or {}).keys())
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:24]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": modelos_usados[0] if modelos_usados else modelo_pedido,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": contenido}, "finish_reason": "stop"}],
        "usage": {
            "prompt_tokens": entrada, "completion_tokens": salida_tokens, "total_tokens": entrada + salida_tokens,
            "prompt_tokens_details": {"cached_tokens": int(uso.get("cache_read_input_tokens", 0))},
        },
        "x_claude_code": {"costo_equivalente_usd": salida.get("total_cost_usd"), "duracion_ms": salida.get("duration_ms"),
                          "turnos": salida.get("num_turns")},
    }


class Contabilidad:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.datos = {"solicitudes": 0, "errores": 0, "prompt_tokens": 0, "completion_tokens": 0,
                      "costo_equivalente_usd": 0.0, "por_modelo": {}}

    def registrar(self, respuesta: dict | None, error: bool = False) -> None:
        with self._lock:
            self.datos["solicitudes"] += 1
            if error or respuesta is None:
                self.datos["errores"] += 1
                return
            uso = respuesta["usage"]
            self.datos["prompt_tokens"] += uso["prompt_tokens"]
            self.datos["completion_tokens"] += uso["completion_tokens"]
            self.datos["costo_equivalente_usd"] += float(respuesta["x_claude_code"].get("costo_equivalente_usd") or 0)
            m = self.datos["por_modelo"].setdefault(respuesta["model"], {"solicitudes": 0, "prompt_tokens": 0, "completion_tokens": 0})
            m["solicitudes"] += 1
            m["prompt_tokens"] += uso["prompt_tokens"]
            m["completion_tokens"] += uso["completion_tokens"]

    def instantanea(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self.datos))


def invocar_claude(cuerpo: dict[str, Any], cabecera_modelo: str | None, *, timeout: float) -> dict[str, Any]:
    modelo = resolver_modelo(cuerpo.get("model"), cabecera_modelo)
    sistema, prompt = ensamblar_prompt(cuerpo.get("messages") or [])
    modo, esquema = esquema_solicitado(cuerpo.get("response_format"))
    if modo == "json_object":
        prompt += "\n\nResponde únicamente con un objeto JSON válido, sin texto adicional."
    cmd = construir_comando(modelo, sistema, esquema)
    inicio = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="claude-proxy-") as cwd:  # sin CLAUDE.md del proyecto
        try:
            proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        except subprocess.TimeoutExpired as exc:
            raise ErrorClaude(f"claude -p excedió {timeout:.0f} s", 504) from exc
    try:
        salida = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ErrorClaude(f"Salida no JSON de claude -p (código {proc.returncode}): {(proc.stderr or proc.stdout)[:400]}") from exc
    respuesta = a_respuesta_openai(salida, modo=modo, modelo_pedido=modelo)
    logger.info("modelo=%s modo=%s tokens=%s+%s %.1fs", respuesta["model"], modo, respuesta["usage"]["prompt_tokens"],
                respuesta["usage"]["completion_tokens"], time.perf_counter() - inicio)
    return respuesta


# =========================================================================== aplicación
def crear_app(token: str, *, concurrencia: int = 2, timeout: float = 300.0) -> FastAPI:
    if not token:
        raise SystemExit("CLAUDE_PROXY_TOKEN vacío: el puente no se inicia sin autenticación.")
    app = FastAPI(title="Puente Claude Code → API OpenAI", version="1.0")
    semaforo = threading.BoundedSemaphore(concurrencia)
    contabilidad = Contabilidad()

    def autorizado(authorization: str | None) -> bool:
        recibido = (authorization or "").removeprefix("Bearer ").strip()
        return hmac.compare_digest(recibido.encode(), token.encode())

    def error(estado: int, mensaje: str, tipo: str = "proxy_error"):
        return JSONResponse(status_code=estado, content={"error": {"message": mensaje, "type": tipo}})

    @app.get("/health")
    def salud():
        return {"status": "ok", "claude": " ".join(comando_claude()), "concurrencia": concurrencia}

    @app.get("/v1/models")
    def modelos(authorization: str | None = Header(None)):
        if not autorizado(authorization):
            return error(401, "Token inválido", "authentication_error")
        return {"object": "list", "data": [{"id": a, "object": "model", "owned_by": "claude-code"} for a in sorted(ALIAS)]}

    @app.get("/v1/uso")
    def uso(authorization: str | None = Header(None)):
        if not autorizado(authorization):
            return error(401, "Token inválido", "authentication_error")
        return contabilidad.instantanea()

    @app.post("/v1/chat/completions")
    async def completar(request: Request, authorization: str | None = Header(None),
                        x_claude_model: str | None = Header(None)):
        import anyio

        if not autorizado(authorization):
            return error(401, "Token inválido", "authentication_error")
        cuerpo = await request.json()
        if cuerpo.get("stream"):
            return error(400, "El puente no admite stream=true.", "invalid_request_error")

        def tarea():
            with semaforo:
                return invocar_claude(cuerpo, x_claude_model, timeout=timeout)

        try:
            respuesta = await anyio.to_thread.run_sync(tarea)
        except ErrorClaude as exc:
            contabilidad.registrar(None, error=True)
            logger.warning("error %s: %s", exc.estado, exc)
            return error(exc.estado, str(exc))
        contabilidad.registrar(respuesta)
        return respuesta

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--puerto", type=int, default=8085)
    parser.add_argument("--concurrencia", type=int, default=int(os.environ.get("CLAUDE_PROXY_CONCURRENCIA", "2")))
    parser.add_argument("--timeout", type=float, default=float(os.environ.get("CLAUDE_PROXY_TIMEOUT", "300")))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    import uvicorn

    token = os.environ.get("CLAUDE_PROXY_TOKEN") or leer_env_archivo().get("CLAUDE_PROXY_TOKEN", "")
    app = crear_app(token, concurrencia=args.concurrencia, timeout=args.timeout)
    logger.info("Puente Claude Code en http://%s:%s/v1 (claude: %s)", args.host, args.puerto, " ".join(comando_claude()))
    uvicorn.run(app, host=args.host, port=args.puerto, log_level="warning")


if __name__ == "__main__":
    main()
