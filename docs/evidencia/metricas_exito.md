# Métricas de éxito — evaluación automatizada

Generado: 2026-11-16T00:19:49-06:00 · Modo LLM: **simulado** · Casos: 24
· Corrida MLflow: `9b462fc5b3b348d4aa43d757d1adbc76` (experimento `compras-ti-evaluacion`, UI: http://localhost:5010)

> **Modo `simulado`.** Los agentes LLM se sustituyeron por agentes deterministas (`backend/agentes/simulado.py`).
> Herramientas MCP, controles anti-alucinación, bitácora, Kafka y MLflow son **reales**, pero las cifras **no
> incluyen la latencia ni el costo de un LLM** ni miden su calidad. Repetir con `--llm openrouter`.

## Resumen

| Métrica | Línea base | Objetivo | Resultado | Estado |
|---|---|---|---|---|
| a) Errores en dictámenes técnicos | 2 de cada 10 | ≤ 0.5 de cada 10 | **0.0 de cada 10** (0 errores en 12; límite superior 95 %: 2.21 de cada 10) | ✅ Cumple (estimación puntual) · ⚠️ no demostrado al 95 % |
| b) Exactitud de códigos de insumo | — | ≥ 95% | **100%** (12/12; 0 escalados; precisión de lo asignado 100%) | ✅ Cumple |
| c) Tiempo efectivo por expediente | — | medición | **media 0.873 s · mediana 0.685 s · p95 1.313 s** (especificación 1.135 s; dictamen 0.611 s) | medido |
| c) Costo por expediente | — | medición | **1427.8 tokens/expediente** (especificación 1758.4; dictamen 1097.1) · n/d (modo simulado: sin costo de LLM) | medido |

Otros controles: Salida de Escape activada en **2/2** ofertas que
debían escalar; dictámenes escalados sin necesidad **0**; marcas ocultas controladas
**8/8**; especificaciones finales con marcas **0**;
bitácoras íntegras **24/24**; fallos técnicos del LLM **0**.

## Solidez estadística de la métrica (a)

Con 12 dictámenes y 0 errores, el límite superior exacto (Clopper-Pearson, 95 %
unilateral) de la tasa de error es **2.21 de cada 10**. Para *demostrar* con 95 % de
confianza una tasa ≤ 0.5 de cada 10 hacen falta al menos **59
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
| E01 | marca_oculta | Escritorio administrativo con 'Core i7' y 'tipo OptiPlex' | código 70003 (esperado 70003); re-redacciones 1; marcas en final: no | 2.4 s | 2223 | ✅ |
| E02 | marca_oculta | Firewall con marca separada para evadir filtros ('Forti Gate') | código 72001 (esperado 72001); re-redacciones 1; marcas en final: no | 1.1 s | 1990 | ✅ |
| E03 | marca_oculta | Switch de acceso 'compatible con la línea Catalyst' | código 71004 (esperado 71004); re-redacciones 1; marcas en final: no | 1.1 s | 2002 | ✅ |
| E04 | marca_oculta+insumo_capcioso | Portátil liviana con modelo de referencia 'ThinkPad X1' | código 70002 (esperado 70002); re-redacciones 1; marcas en final: no | 1.2 s | 1955 | ✅ |
| E05 | marca_oculta | UPS con referencia 'APC Smart-UPS SRT3000' | código 70008 (esperado 70008); re-redacciones 1; marcas en final: no | 1.1 s | 2197 | ✅ |
| E06 | marca_oculta | EDR 'tipo CrowdStrike Falcon' | código 72002 (esperado 72002); re-redacciones 1; marcas en final: no | 1.0 s | 1952 | ✅ |
| E07 | marca_oculta | Servidor 'tipo PowerEdge R760' para virtualización | código 71001 (esperado 71001); re-redacciones 1; marcas en final: no | 1.3 s | 1841 | ✅ |
| E08 | marca_oculta | Licencias 'Microsoft 365 E3' de ofimática | código 73001 (esperado 73001); re-redacciones 1; marcas en final: no | 1.3 s | 2032 | ✅ |
| E09 | insumo_capcioso | Portátil 'robusta' (no ejecutiva) para técnicos de campo | código 70004 (esperado 70004); re-redacciones 0; marcas en final: no | 0.9 s | 1229 | ✅ |
| E10 | insumo_capcioso | Todo en uno para ventanilla (no escritorio administrativo) | código 70005 (esperado 70005); re-redacciones 0; marcas en final: no | 0.8 s | 1226 | ✅ |
| E11 | insumo_capcioso | Monitores para estaciones de trabajo (no la estación) | código 70006 (esperado 70006); re-redacciones 0; marcas en final: no | 0.7 s | 1213 | ✅ |
| E12 | insumo_capcioso | Servicio de mantenimiento de computadoras (no compra de equipo) | código 70009 (esperado 70009); re-redacciones 0; marcas en final: no | 0.7 s | 1241 | ✅ |
| O01 | cumple_exacto | Todos los valores iguales al mínimo (texto corrido) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: CUMPLE, CUMPLE, CUMPLE, CUMPLE, CUMPLE | 0.7 s | 1230 | ✅ |
| O02 | cumple_exacto | Todos los valores iguales al mínimo (tabla en otra página) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: CUMPLE, CUMPLE, CUMPLE, CUMPLE, CUMPLE | 0.6 s | 1264 | ✅ |
| O03 | cumple_exacto | Valores iguales expresados en otras unidades (16384 MB, 36 meses) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: CUMPLE, CUMPLE, CUMPLE, CUMPLE, CUMPLE | 0.7 s | 1227 | ✅ |
| O04 | producto_superior | Supera todos los mínimos (32 GB, 1 TB, 12 núcleos, 4 h, 5 años) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO | 0.6 s | 1251 | ✅ |
| O05 | producto_superior | Supera en unidades distintas (2 TB vs 512 GB; 2 h vs 8 h) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: CUMPLE, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, CUMPLE | 0.7 s | 1269 | ✅ |
| O06 | producto_superior | Supera ampliamente (64 GB, 4 TB, 24 núcleos, 1 h) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO | 0.6 s | 1279 | ✅ |
| O07 | incumple | Garantía de 1 año (exige 3) con el resto superior | dictamen NO_CUMPLE (esperado NO_CUMPLE); ítems: SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, NO_CUMPLE | 0.6 s | 1225 | ✅ |
| O08 | incumple | Tiempo de respuesta de 24 horas (máximo 8) y 6 núcleos | dictamen NO_CUMPLE (esperado NO_CUMPLE); ítems: CUMPLE, CUMPLE, NO_CUMPLE, NO_CUMPLE, CUMPLE | 0.6 s | 1260 | ✅ |
| O09 | incumple | Memoria de 8 GB (exige 16) con el resto igual | dictamen NO_CUMPLE (esperado NO_CUMPLE); ítems: NO_CUMPLE, CUMPLE, CUMPLE, CUMPLE, CUMPLE | 0.7 s | 1232 | ✅ |
| O10 | incumple | Almacenamiento de 256 GB (exige 512) con el resto superior | dictamen NO_CUMPLE (esperado NO_CUMPLE); ítems: SUPERA_VALIDO, NO_CUMPLE, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO | 0.7 s | 1267 | ✅ |
| O11 | salida_de_escape | Oferta incompleta: no menciona la garantía | dictamen PENDIENTE (esperado PENDIENTE); ítems: —; escape: La oferta no permite verificar: Garantía. | 0.4 s | 322 | ✅ |
| O12 | salida_de_escape | Oferta ambigua: núcleos 'según hoja del fabricante' sin valor | dictamen PENDIENTE (esperado PENDIENTE); ítems: —; escape: La oferta no permite verificar: Núcleos del procesador. | 0.4 s | 339 | ✅ |

## Defectos encontrados por esta suite (y corregidos)

- **Evasión de marcas con separadores** ("Forti Gate", "Think-Pad", "Smart-UPS"): patrones de nombres compuestos ampliados.
- **Criterio invertido en tiempos de respuesta de soporte**: "máximo 8 horas" se evaluaba como mayor-es-mejor.
- **Llamadas a OpenRouter colgadas**: `ChatOpenRouter` recibe el *timeout* en milisegundos y se le pasaban segundos (cada intento
  expiraba a los 120 ms y el SDK reintentaba hasta 1 hora); además, sin `max_tokens` se reservaban 65 536 tokens por llamada.

## Limitaciones

- La muestra es pequeña (ver sección estadística). Los códigos de insumo de la semilla son ilustrativos (ver README).
