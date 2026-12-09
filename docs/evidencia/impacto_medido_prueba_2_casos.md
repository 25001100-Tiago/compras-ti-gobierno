# Impacto medido: comparación de modelos sobre oficios representativos

- Corrida `BM-12091720-092F` · 2026-12-09 17:21 · **2 de 12 casos** por modelo (PRUEBA PARCIAL con `--limite`; no es el resultado final).
- Cada caso recorre el grafo real de Especificación Técnica; el modelo evaluado redacta (principal) y el otro modelo del par audita (validación cruzada con dos modelos distintos).
- Costo: tokens reales de ambos modelos × precios vigentes de la API de OpenRouter.
- MLflow: experimento `compras-ti-benchmark`, corrida `bca6c667150c4e24a84859b7be6eb053` (http://localhost:5010).

## Tabla comparativa

| Modelo principal | Casos | Resultado correcto | Salidas de Escape | Fallos técnicos LLM | Marcas en documento final | Bitácora íntegra | Tiempo prom. (s) | Tokens prom. | Costo prom. (USD) | Costo total (USD) |
|---|---|---|---|---|---|---|---|---|---|---|
| `deepseek/deepseek-chat` | 2 | 2/2 (100 %) | 0 | 0 | 0 | 2/2 | 19.8 | 7,026 | $0.0026 | $0.0052 |
| `openai/gpt-4o-mini` | 2 | 0/2 (0 %) | 2 | 1 | 0 | 2/2 | 6.4 | 2,311 | $0.0005 | $0.0011 |

«Resultado correcto»: el caso fuera de alcance/incompleto activó la Salida de Escape, o el borrador se emitió sin marcas y con el código de insumo esperado (en software y servicios el código es opcional).

## Detalle por caso

| Caso | Categoría | Modelo principal | Estado | Código (esperado → obtenido) | Escape | Seg. | Tokens | Costo (USD) | Correcto |
|---|---|---|---|---|---|---|---|---|---|
| B01 | hardware | `deepseek/deepseek-chat` | PENDIENTE_REVISION_HUMANA | 70003 → 70003 | no | 16.2 | 6,190 | $0.0023 | ✓ |
| B02 | software_con_marca | `deepseek/deepseek-chat` | PENDIENTE_REVISION_HUMANA | 73001 → 73001 | no | 23.3 | 7,861 | $0.0029 | ✓ |
| B01 | hardware | `openai/gpt-4o-mini` | ESCAPE_HUMANO | 70003 → 70003 | sí | 11.0 | 4,622 | $0.0011 | ✗ |
| B02 | software_con_marca | `openai/gpt-4o-mini` | ESCAPE_HUMANO | 73001 → — | sí | 1.9 | 0 | $0.0000 | ✗ |

### Motivos de Salida de Escape

- **B01** (`openai/gpt-4o-mini`): Inconsistencia con precedentes aprobados: Revisar las especificaciones del procesador y memoria RAM en comparación con el precedente ET-2025-014.; Evaluar la justificación de la adquisición en relación a las características técnicas propuestas.
- **B02** (`openai/gpt-4o-mini`): [agente_orquestador] El modelo openai/gpt-4o-mini devolvió una salida que no cumple el contrato ClasificacionOficio: 1 validation error for ClasificacionOficio
area_tecnica
  Input should be 'ciberseguridad', 'infraestructura_nube', 'desarrollo_software' or 'soporte_hardware' [type=literal_error, in
