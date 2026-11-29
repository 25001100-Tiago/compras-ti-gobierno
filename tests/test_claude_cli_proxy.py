"""Puente local Claude Code → API OpenAI (scripts/claude_cli_proxy.py) con un doble de `claude -p`."""
from __future__ import annotations

import json
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

from scripts import claude_cli_proxy as proxy

FALSO = Path(__file__).parent / "fixtures" / "claude_falso.py"
TOKEN = "token-de-prueba-del-puente"


@pytest.fixture(autouse=True)
def _claude_falso(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_BIN", f"{sys.executable} {FALSO}")
    registro = tmp_path / "llamadas.jsonl"
    monkeypatch.setenv("CLAUDE_FALSO_REGISTRO", str(registro))
    return registro


def _llamadas(registro: Path) -> list[dict]:
    return [json.loads(l) for l in registro.read_text(encoding="utf-8").splitlines()] if registro.exists() else []


# =========================================================================== funciones puras
def test_resolver_modelo_prioriza_cabecera_y_normaliza():
    assert proxy.resolver_modelo("sonnet", None) == "sonnet"
    assert proxy.resolver_modelo("claude-cli/opus", None) == "opus"
    assert proxy.resolver_modelo("sonnet", "haiku") == "haiku"
    assert proxy.resolver_modelo("claude-sonnet-5-5", None) == "claude-sonnet-5-5"
    with pytest.raises(proxy.ErrorClaude) as exc:
        proxy.resolver_modelo("gpt-4o", None)
    assert exc.value.estado == 400


def test_ensamblar_prompt_separa_system_y_serializa_conversacion():
    sistema, prompt = proxy.ensamblar_prompt([{"role": "system", "content": "Eres auditor."},
                                              {"role": "user", "content": [{"type": "text", "text": "Hola"}]}])
    assert (sistema, prompt) == ("Eres auditor.", "Hola")
    _, varias = proxy.ensamblar_prompt([{"role": "user", "content": "A"}, {"role": "assistant", "content": "B"},
                                        {"role": "user", "content": "C"}])
    assert "Usuario: A" in varias and "Asistente: B" in varias and varias.endswith("Responde al último mensaje del Usuario.")
    with pytest.raises(proxy.ErrorClaude):
        proxy.ensamblar_prompt([{"role": "system", "content": "solo sistema"}])


def test_comando_desactiva_herramientas_y_pasa_esquema():
    cmd = proxy.construir_comando("opus", "Sistema", {"type": "object"})
    assert cmd[cmd.index("--model") + 1] == "opus"
    assert cmd[cmd.index("--tools") + 1] == ""
    assert {"--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"} <= set(cmd)
    assert json.loads(cmd[cmd.index("--json-schema") + 1]) == {"type": "object"}
    assert cmd[cmd.index("--output-format") + 1] == "json"


def test_respuesta_openai_mapea_salida_estructurada_y_uso():
    salida = {"subtype": "success", "is_error": False, "result": "x", "structured_output": {"area": "ciberseguridad"},
              "usage": {"input_tokens": 2, "cache_creation_input_tokens": 4000, "cache_read_input_tokens": 10, "output_tokens": 50},
              "modelUsage": {"claude-opus-5-5": {}}, "total_cost_usd": 0.02}
    r = proxy.a_respuesta_openai(salida, modo="json_schema", modelo_pedido="opus")
    assert json.loads(r["choices"][0]["message"]["content"]) == {"area": "ciberseguridad"}
    assert r["model"] == "claude-opus-5-5" and r["object"] == "chat.completion"
    assert r["usage"] == {"prompt_tokens": 4012, "completion_tokens": 50, "total_tokens": 4062,
                          "prompt_tokens_details": {"cached_tokens": 10}}
    # json_object: extrae el objeto aunque venga en un bloque de código
    r = proxy.a_respuesta_openai({"result": "Aquí va:\n```json\n{\"a\": 1}\n```"}, modo="json_object", modelo_pedido="haiku")
    assert json.loads(r["choices"][0]["message"]["content"]) == {"a": 1}
    with pytest.raises(proxy.ErrorClaude):
        proxy.a_respuesta_openai({"is_error": True, "result": "Not logged in"}, modo="texto", modelo_pedido="sonnet")


# =========================================================================== aplicación FastAPI
@pytest.fixture
def cliente():
    from fastapi.testclient import TestClient

    return TestClient(proxy.crear_app(TOKEN, concurrencia=2, timeout=30))


def _peticion(**extra):
    return {"model": "sonnet", "messages": [{"role": "system", "content": "Sistema"}, {"role": "user", "content": "Oficio"}], **extra}


def test_exige_token(cliente):
    assert cliente.post("/v1/chat/completions", json=_peticion()).status_code == 401
    assert cliente.post("/v1/chat/completions", json=_peticion(), headers={"Authorization": "Bearer otro"}).status_code == 401
    assert cliente.get("/v1/uso").status_code == 401
    assert cliente.get("/health").status_code == 200


def test_chat_completions_con_json_schema_y_modelo_por_cabecera(cliente, monkeypatch, _claude_falso):
    monkeypatch.setenv("CLAUDE_FALSO_RESPUESTA", json.dumps({"area_tecnica": "ciberseguridad"}))
    cab = {"Authorization": f"Bearer {TOKEN}", "X-Claude-Model": "haiku"}
    formato = {"type": "json_schema", "json_schema": {"name": "C", "schema": {"type": "object"}}}
    r = cliente.post("/v1/chat/completions", json=_peticion(response_format=formato), headers=cab)
    assert r.status_code == 200, r.text
    cuerpo = r.json()
    assert json.loads(cuerpo["choices"][0]["message"]["content"]) == {"area_tecnica": "ciberseguridad"}
    assert cuerpo["model"] == "claude-haiku-falso"
    assert cuerpo["usage"]["prompt_tokens"] == 1303 and cuerpo["usage"]["completion_tokens"] == 42
    (llamada,) = _llamadas(_claude_falso)
    assert llamada["prompt"] == "Oficio"
    assert llamada["args"][llamada["args"].index("--system-prompt") + 1] == "Sistema"
    uso = cliente.get("/v1/uso", headers=cab).json()
    assert uso["solicitudes"] == 1 and uso["costo_equivalente_usd"] == pytest.approx(0.0125)
    assert uso["por_modelo"]["claude-haiku-falso"]["completion_tokens"] == 42


def test_errores_de_claude_se_devuelven_como_error_openai(cliente, monkeypatch):
    monkeypatch.setenv("CLAUDE_FALSO_ERROR", "Not logged in · Please run /login")
    r = cliente.post("/v1/chat/completions", json=_peticion(), headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 502 and "Not logged in" in r.json()["error"]["message"]
    assert cliente.post("/v1/chat/completions", json=_peticion(stream=True),
                        headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 400


def test_sin_token_el_puente_no_arranca():
    with pytest.raises(SystemExit):
        proxy.crear_app("")


# =========================================================================== contrato con LangChain (agentes)
@pytest.fixture
def puente_http():
    """Puente real (uvicorn) en un puerto libre, con el doble de claude."""
    import uvicorn

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]
    servidor = uvicorn.Server(uvicorn.Config(proxy.crear_app(TOKEN), host="127.0.0.1", port=puerto, log_level="error"))
    hilo = threading.Thread(target=servidor.run, daemon=True)
    hilo.start()
    while not servidor.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{puerto}/v1"
    servidor.should_exit = True
    hilo.join(timeout=5)


def test_llm_claude_cli_obtiene_salida_estructurada_por_el_puente(puente_http, monkeypatch, settings, _claude_falso):
    from agentes.esquemas import ClasificacionOficio
    from agentes.infraestructura import LLMClaudeCLI

    respuesta = {"salida_de_escape": False, "area_tecnica": "ciberseguridad", "bien_o_servicio": "Firewall", "confianza": 0.9}
    monkeypatch.setenv("CLAUDE_FALSO_RESPUESTA", json.dumps(respuesta))
    llm = LLMClaudeCLI("opus", base_url=puente_http, token=TOKEN, timeout=30)
    r = llm.invocar("agente_auditor_compras", ClasificacionOficio, "Eres el auditor.", {"oficio": "2 firewalls"})

    assert isinstance(r.objeto, ClasificacionOficio) and r.objeto.area_tecnica == "ciberseguridad"
    assert r.modelo == "claude-opus-falso"  # la bitácora registra el id real devuelto por Claude Code
    assert (r.tokens_entrada, r.tokens_salida) == (1303, 42)
    (llamada,) = _llamadas(_claude_falso)
    args = llamada["args"]
    assert args[args.index("--model") + 1] == "opus"
    esquema = json.loads(args[args.index("--json-schema") + 1])
    assert "area_tecnica" in esquema["properties"]  # LangChain envía el esquema Pydantic como response_format
    assert "2 firewalls" in llamada["prompt"]


def test_llm_claude_cli_convierte_fallos_en_error_agente(puente_http, monkeypatch):
    from agentes.esquemas import ClasificacionOficio
    from agentes.infraestructura import ErrorAgente, LLMClaudeCLI

    monkeypatch.setenv("CLAUDE_FALSO_ERROR", "Límite de uso alcanzado")
    llm = LLMClaudeCLI("sonnet", base_url=puente_http, token=TOKEN, timeout=30, max_reintentos=0)
    with pytest.raises(ErrorAgente, match="Límite de uso alcanzado"):
        llm.invocar("agente_orquestador", ClasificacionOficio, "S", {"oficio": "x"})
