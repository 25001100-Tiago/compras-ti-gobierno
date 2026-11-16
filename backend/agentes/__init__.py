"""Orquestación multiagente (LangGraph + OpenRouter + MCP + Kafka + MLflow).

- ``esquemas``: contratos Pydantic de salida estructurada con bloque obligatorio de Salida de Escape.
- ``grafo_especificacion``: Orquestador → Experto de dominio → Gestor de insumos → Auditor anti-sesgo
  (ciclo de re-redacción ≤ 2) → Revisor final → pausa de revisión humana.
- ``grafo_dictamen``: Evaluador de ofertas → Revisor final → pausa de revisión humana.
"""
