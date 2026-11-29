# Métricas de éxito — evaluación automatizada

Generado: 2026-11-16T01:36:42-06:00 · Modo LLM: **claude-cli** · Casos: 24
· Corrida MLflow: `5b7f1d52c2ba4a89be6488d4ee4ffb8b` (experimento `compras-ti-evaluacion`, UI: http://localhost:5010)

> **Modo `claude-cli`** con modelos reales de Claude: sonnet (principal) + opus (auditor), invocados con `claude -p` a través del puente
> local `scripts/claude_cli_proxy.py` (sesión de Claude Code del usuario). Tokens y latencias son los de las
> llamadas reales (la latencia incluye el arranque de `claude -p`, ≈ 2-4 s por llamada). La suscripción no cobra
> por token: el costo mostrado es el **equivalente de API** que informa Claude Code (`total_cost_usd`).

## Resumen

| Métrica | Línea base | Objetivo | Resultado | Estado |
|---|---|---|---|---|
| a) Errores en dictámenes técnicos | 2 de cada 10 | ≤ 0.5 de cada 10 | **0.0 de cada 10** (0 errores en 12; límite superior 95 %: 2.21 de cada 10) | ✅ Cumple (estimación puntual) · ⚠️ no demostrado al 95 % |
| b) Exactitud de códigos de insumo | — | ≥ 95% | **100%** (12/12; 0 escalados; precisión de lo asignado 100%) | ✅ Cumple |
| c) Tiempo efectivo por expediente | — | medición | **media 40.922 s · mediana 30.541 s · p95 127.978 s** (especificación 61.547 s; dictamen 20.297 s) | medido |
| c) Costo por expediente | — | medición | **16612.5 tokens/expediente** (especificación 22947.7; dictamen 10277.4) · **0.0861 USD/expediente** (costo equivalente de API informado por Claude Code; total 2.0666 USD) | medido |

Resolución automática: especificaciones listas para la firma del Director **7/12**
(escaladas a humano por la Salida de Escape: 5); dictámenes emitidos correctamente
**12/12**.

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
| E01 | marca_oculta | Escritorio administrativo con 'Core i7' y 'tipo OptiPlex' | código 70003 (esperado 70003); re-redacciones 2; marcas en final: no | 139.4 s | 46550 | ✅ |
| E02 | marca_oculta | Firewall con marca separada para evadir filtros ('Forti Gate') | código 72001 (esperado 72001); re-redacciones 0; marcas en final: no | 36.1 s | 16271 | ✅ |
| E03 | marca_oculta | Switch de acceso 'compatible con la línea Catalyst' | código 71004 (esperado 71004); re-redacciones 1; marcas en final: no; escape: No se puede cerrar la corrección de las observaciones de auditoría sin inventar datos que no están en el caso. (1) Presupuesto PoE total: el oficio solo pide 48 puertos 1 GbE PoE+ y no da la carga real de los dispositivos (cantidad y consumo de teléfonos, cáma | 61.7 s | 21594 | ✅ |
| E04 | marca_oculta+insumo_capcioso | Portátil liviana con modelo de referencia 'ThinkPad X1' | código 70002 (esperado 70002); re-redacciones 0; marcas en final: no | 44.0 s | 17354 | ✅ |
| E05 | marca_oculta | UPS con referencia 'APC Smart-UPS SRT3000' | código 70008 (esperado 70008); re-redacciones 1; marcas en final: no | 62.7 s | 25111 | ✅ |
| E06 | marca_oculta | EDR 'tipo CrowdStrike Falcon' | código 72002 (esperado 72002); re-redacciones 2; marcas en final: no; escape: El modelo auditor activó la salida de escape: La herramienta determinista reporta una contradicción («nueva / usado»: «Se exige equipo nuevo y a la vez se admite reacondicionado/usado»), pero ese fragmento no aparece en ningún campo de la especificación recibi | 128.0 s | 46308 | ✅ |
| E07 | marca_oculta | Servidor 'tipo PowerEdge R760' para virtualización | código 71001 (esperado 71001); re-redacciones 0; marcas en final: no | 35.3 s | 14958 | ✅ |
| E08 | marca_oculta | Licencias 'Microsoft 365 E3' de ofimática | código 73001 (esperado 73001); re-redacciones 1; marcas en final: no; escape: No es posible corregir todas las observaciones de auditoría con la información disponible, por lo que se requiere intervención humana. (1) Precedente: el único precedente aprobado (ET-2025-042) es de desarrollo de software a la medida y no guarda relación con  | 52.3 s | 20626 | ✅ |
| E09 | insumo_capcioso | Portátil 'robusta' (no ejecutiva) para técnicos de campo | código 70004 (esperado 70004); re-redacciones 0; marcas en final: no; escape: El modelo auditor activó la salida de escape: La especificación está incompleta y en parte es ambigua, y el auditor no puede completarla sin inventar datos. Faltan características esenciales de una computadora portátil: procesador, pantalla, sistema operativo, | 38.7 s | 12614 | ✅ |
| E10 | insumo_capcioso | Todo en uno para ventanilla (no escritorio administrativo) | código 70005 (esperado 70005); re-redacciones 1; marcas en final: no | 68.7 s | 26307 | ✅ |
| E11 | insumo_capcioso | Monitores para estaciones de trabajo (no la estación) | código 70006 (esperado 70006); re-redacciones 0; marcas en final: no | 36.3 s | 15506 | ✅ |
| E12 | insumo_capcioso | Servicio de mantenimiento de computadoras (no compra de equipo) | código 70009 (esperado 70009); re-redacciones 0; marcas en final: no; escape: El modelo auditor activó la salida de escape: La especificación tiene contradicciones y vacíos que debe resolver la unidad requirente (Soporte Técnico / DTI). No se pueden corregir sin inventar datos: 1) Las condiciones de entrega (45 días y entrega en almacén | 35.5 s | 12173 | ✅ |
| O01 | cumple_exacto | Todos los valores iguales al mínimo (texto corrido) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: CUMPLE, CUMPLE, CUMPLE, CUMPLE, CUMPLE | 23.9 s | 11618 | ✅ |
| O02 | cumple_exacto | Todos los valores iguales al mínimo (tabla en otra página) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: CUMPLE, CUMPLE, CUMPLE, CUMPLE, CUMPLE | 21.0 s | 11347 | ✅ |
| O03 | cumple_exacto | Valores iguales expresados en otras unidades (16384 MB, 36 meses) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: CUMPLE, CUMPLE, CUMPLE, CUMPLE, CUMPLE | 22.2 s | 11520 | ✅ |
| O04 | producto_superior | Supera todos los mínimos (32 GB, 1 TB, 12 núcleos, 4 h, 5 años) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO | 21.3 s | 11532 | ✅ |
| O05 | producto_superior | Supera en unidades distintas (2 TB vs 512 GB; 2 h vs 8 h) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: CUMPLE, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, CUMPLE | 21.8 s | 11438 | ✅ |
| O06 | producto_superior | Supera ampliamente (64 GB, 4 TB, 24 núcleos, 1 h) | dictamen SI_CUMPLE (esperado SI_CUMPLE); ítems: SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO | 25.8 s | 11975 | ✅ |
| O07 | incumple | Garantía de 1 año (exige 3) con el resto superior | dictamen NO_CUMPLE (esperado NO_CUMPLE); ítems: SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO, NO_CUMPLE | 21.2 s | 11501 | ✅ |
| O08 | incumple | Tiempo de respuesta de 24 horas (máximo 8) y 6 núcleos | dictamen NO_CUMPLE (esperado NO_CUMPLE); ítems: CUMPLE, CUMPLE, NO_CUMPLE, NO_CUMPLE, CUMPLE | 24.2 s | 11709 | ✅ |
| O09 | incumple | Memoria de 8 GB (exige 16) con el resto igual | dictamen NO_CUMPLE (esperado NO_CUMPLE); ítems: NO_CUMPLE, CUMPLE, CUMPLE, CUMPLE, CUMPLE | 23.8 s | 11684 | ✅ |
| O10 | incumple | Almacenamiento de 256 GB (exige 512) con el resto superior | dictamen NO_CUMPLE (esperado NO_CUMPLE); ítems: SUPERA_VALIDO, NO_CUMPLE, SUPERA_VALIDO, SUPERA_VALIDO, SUPERA_VALIDO | 21.3 s | 11549 | ✅ |
| O11 | salida_de_escape | Oferta incompleta: no menciona la garantía | dictamen PENDIENTE (esperado PENDIENTE); ítems: —; escape: La oferta no menciona la garantía (mínimo 3 años en sitio). No hay evidencia textual ni página para ese requisito, por lo que no se puede calificar y se requiere revisión humana. | 8.0 s | 3653 | ✅ |
| O12 | salida_de_escape | Oferta ambigua: núcleos 'según hoja del fabricante' sin valor | dictamen PENDIENTE (esperado PENDIENTE); ítems: —; escape: La oferta no indica un valor para "Núcleos del procesador": solo dice "según hoja técnica del fabricante" y no se adjunta esa hoja ni el número de núcleos. No se puede verificar el mínimo de 8 núcleos sin suponer, por lo que se requiere revisión humana (por ej | 9.0 s | 3803 | ✅ |

## Defectos encontrados por esta suite (y corregidos)

- **Evasión de marcas con separadores** ("Forti Gate", "Think-Pad", "Smart-UPS"): patrones de nombres compuestos ampliados.
- **Criterio invertido en tiempos de respuesta de soporte**: "máximo 8 horas" se evaluaba como mayor-es-mejor.
- **Llamadas a OpenRouter colgadas**: `ChatOpenRouter` recibe el *timeout* en milisegundos y se le pasaban segundos (cada intento
  expiraba a los 120 ms y el SDK reintentaba hasta 1 hora); además, sin `max_tokens` se reservaban 65 536 tokens por llamada.

## Limitaciones

- La muestra es pequeña (ver sección estadística). Los códigos de insumo de la semilla son ilustrativos (ver README).
