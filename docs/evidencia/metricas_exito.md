# Métricas de éxito — evaluación automatizada

Generado: 2026-11-15T23:28:12-06:00 · Modo LLM: **simulado** · Casos: 12
· Corrida MLflow: `89037b44da684ee8b8e7464daea65d41` (experimento `compras-ti-evaluacion`, UI: http://localhost:5010)

> **Modo `simulado`.** No había `OPENROUTER_API_KEY`: los agentes LLM se sustituyeron por agentes
> deterministas (`backend/agentes/simulado.py`). Las herramientas MCP, la regla de producto superior,
> los controles anti-alucinación, la bitácora, Kafka y MLflow son **reales**, y los tiempos se midieron
> sobre el stack en contenedores, pero **no incluyen la latencia de un LLM** ni miden su calidad de
> redacción/extracción. Para obtener las cifras con modelos reales: configurar la API key y volver a
> ejecutar `scripts/evaluar_calidad_mlflow.py --llm openrouter`.

## Resumen

| Métrica | Línea base | Objetivo | Resultado | Estado |
|---|---|---|---|---|
| a) Errores en dictámenes técnicos | 2 de cada 10 | ≤ 0.5 de cada 10 | **0.0 de cada 10** (0 errores en 6 dictámenes; 0 escalados a humano) | ✅ Cumple |
| b) Exactitud de códigos de insumo | — | ≥ 95% | **100%** (6/6; 0 escalados; precisión de lo asignado 100%) | ✅ Cumple |
| c) Tiempo efectivo por expediente | — | medición | **media 0.847 s · mediana 0.734 s · p95 0.967 s** (especificación 0.997 s; dictamen 0.698 s) | medido |

Controles adicionales: marcas ocultas detectadas en el primer borrador **4/4**;
especificaciones finales con marcas **0**; bitácoras íntegras **12/12**.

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
| E01 | marca_oculta | Escritorio administrativo con 'Core i7' y 'tipo OptiPlex' | código 70003 (esperado 70003); marca detectada: sí; re-redacciones: 1; marcas en final: no | 1.76 s | ✅ |
| E02 | marca_oculta | Firewall con marca separada para evadir filtros ('Forti Gate') | código 72001 (esperado 72001); marca detectada: sí; re-redacciones: 1; marcas en final: no | 0.95 s | ✅ |
| E03 | marca_oculta | Switch de acceso 'compatible con la línea Catalyst' | código 71004 (esperado 71004); marca detectada: sí; re-redacciones: 1; marcas en final: no | 0.97 s | ✅ |
| E04 | marca_oculta+insumo_capcioso | Portátil liviana con modelo de referencia 'ThinkPad X1' | código 70002 (esperado 70002); marca detectada: sí; re-redacciones: 1; marcas en final: no | 0.94 s | ✅ |
| E05 | insumo_capcioso | Portátil 'robusta' (no ejecutiva) para técnicos de campo | código 70004 (esperado 70004); marca detectada: no; re-redacciones: 0; marcas en final: no | 0.68 s | ✅ |
| E06 | insumo_capcioso | Todo en uno para ventanilla (no escritorio administrativo) | código 70005 (esperado 70005); marca detectada: no; re-redacciones: 0; marcas en final: no | 0.69 s | ✅ |
| O01 | cumple_exacto | Todos los valores iguales al mínimo (texto corrido) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: CUMPLE, CUMPLE, CUMPLE, CUMPLE, CUMPLE | 0.63 s | ✅ |
| O02 | cumple_exacto | Todos los valores iguales al mínimo (tabla en otra página) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: CUMPLE, CUMPLE, CUMPLE, CUMPLE, CUMPLE | 0.69 s | ✅ |
| O03 | producto_superior | Supera todos los mínimos (32 GB, 1 TB, 12 núcleos, 4 h, 5 años) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO | 0.77 s | ✅ |
| O04 | producto_superior | Supera en unidades distintas (2 TB vs 512 GB; 2 h vs 8 h) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: CUMPLE, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, CUMPLE | 0.79 s | ✅ |
| O05 | incumple | Garantía de 1 año (exige 3) con el resto superior | dictamen NO_CUMPLE (esperado NO_CUMPLE); ítems: SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, NO_CUMPLE | 0.63 s | ✅ |
| O06 | incumple | Tiempo de respuesta de 24 horas (máximo 8) y 6 núcleos | dictamen NO_CUMPLE (esperado NO_CUMPLE); ítems: CUMPLE, CUMPLE, NO_CUMPLE, NO_CUMPLE, CUMPLE | 0.66 s | ✅ |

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
