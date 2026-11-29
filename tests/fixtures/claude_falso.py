"""Doble de pruebas de `claude -p --output-format json` (sin red ni suscripción).

Lee el prompt por stdin y responde con el JSON de resultado de Claude Code. Si recibe ``--json-schema``
devuelve ``structured_output`` con el contenido de la variable ``CLAUDE_FALSO_RESPUESTA`` (JSON). Registra
los argumentos recibidos en ``CLAUDE_FALSO_REGISTRO`` (si está definida) para que las pruebas los inspeccionen.
"""
import json
import os
import sys

args = sys.argv[1:]
prompt = sys.stdin.read()
modelo = args[args.index("--model") + 1] if "--model" in args else "sonnet"
if os.environ.get("CLAUDE_FALSO_REGISTRO"):
    with open(os.environ["CLAUDE_FALSO_REGISTRO"], "a", encoding="utf-8") as f:
        f.write(json.dumps({"args": args, "prompt": prompt}, ensure_ascii=False) + "\n")
if os.environ.get("CLAUDE_FALSO_ERROR"):
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": os.environ["CLAUDE_FALSO_ERROR"]}))
    sys.exit(1)
estructurado = json.loads(os.environ.get("CLAUDE_FALSO_RESPUESTA", '{"ok": true}')) if "--json-schema" in args else None
print(json.dumps({
    "type": "result", "subtype": "success", "is_error": False,
    "result": json.dumps(estructurado) if estructurado is not None else "respuesta de texto",
    "structured_output": estructurado,
    "usage": {"input_tokens": 3, "cache_creation_input_tokens": 1200, "cache_read_input_tokens": 100, "output_tokens": 42},
    "modelUsage": {f"claude-{modelo}-falso": {}},
    "total_cost_usd": 0.0125, "duration_ms": 1500, "num_turns": 1,
}))
