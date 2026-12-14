# Arquitectura · nestra-urban-georeferencing

## Por qué existe
El backend coloca una hoja de plano cuando una persona marca cuatro o más puntos (píxel ↔ coordenada). Es fiable, pero no escala a 8.132 municipios. El prototipo demostró que la colocación se puede hacer sola comparando la hoja con cartografía oficial (Eivissa, Santa Eulària), pero con guiones por municipio, parámetros a mano (color del trazo, ventana, malla de hojas) y sin validación: el primer intento de Santa Eulària (52 hojas) se retiró por errores de escala y posición que su única métrica no veía.

Este plugin convierte ese trabajo en un pipeline general con tres cambios de fondo:
1. **Raster primero.** Todo parte del render de la hoja: vale igual para PDF de CAD y para escaneados, sin colores ni capas elegidos a mano.
2. **Puntos de control, no solo una transformación.** Cada tesela de la hoja se encaja por separado; el ajuste final sale de esos puntos y deja residuos reales. Es el mismo modelo del backend (anclas + residuo), así que el resultado entra por los endpoints que ya existen.
3. **Validación independiente y conservadora.** Gates por tipo de fallo, validación cruzada, comprobación de serie y un revisor visual que solo puede vetar. Lo que no pasa no se envía.

## Flujo
```
 get_plan_sheets (MCP): hojas    ─┐
 subidas, URL firmada, estado    ─┴─▶ inventory ─▶ marco + escala ──(dudas)──▶ ugr-sheet-inspector
 Catastro INSPIRE / GeoJSON oficial ─▶ reference                                      │
                                          │                                           ▼
                                          └────────▶ solve  (retícula geodésica │ encaje + teselas)
                                                        │  solutions/ + control/
                                                        ▼
                                                    validate (gates) ──▶ ugr-control-reviewer (veto)
                                                        │  solo ACCEPTED
                                                        ▼
                                                    anchors (9 anclas + simulación del ajuste del backend)
                                                        │
                                                        ▼
                 submit_sheet_anchors (MCP) ◀── submit: simulacro → envío real; submitted verifica las esquinas
                                     (la ruta la elige el backend: rejilla, alturas o página suelta)
```

## Decisiones
- **D1 · El agente propone, el código decide.** Los subagentes leen lo que el código no puede (un cajetín escaneado) y miran lo que una cifra no ve (una imagen de control). Ninguno acepta una hoja.
- **D2 · Dependencias mínimas.** numpy + OpenCV + poppler. La proyección UTM (serie de Krüger) y ED50→ETRS89 (Helmert del IGN) van dentro, comprobadas contra pyproj (1e-8 m y 3–5 cm). pyproj y tesseract son opcionales.
- **D3 · La escala impresa es una hipótesis, no un dato.** Se busca ±6 % alrededor y se compara; la retícula geodésica, cuando existe, la fija exacta.
- **D4 · Residuos en milímetros de papel.** Misma vara que el backend (ADR-0040), independiente de la escala.
- **D5 · Anclas sintéticas sobre la transformación aceptada**, en puntos PDF enteros y repartidas 3×3: el backend reconstruye la misma transformación con residuo ~0 y su propia comprobación (`residual_too_high` por encima de 5 mm de papel) sigue activa.
- **D6 · No se pisa a una persona** y el envío es idempotente: el backend guarda la procedencia (`manual` o `auto`) y solo reemplaza un anclaje manual si se le pide de forma expresa.
- **D7 · La propagación entre hojas es del backend** (rejilla, ADR-0005). El plugin ancla hojas; no reimplementa la malla.
- **D8 · Referencia enchufable**: Catastro por defecto; cualquier GeoJSON oficial donde no haya Catastro estatal o exista una capa mejor (calificación de un visor autonómico, DWG municipal exportado).
- **D9 · Sin cola, y las hojas son las del backend.** El municipio lo elige la persona que lanza la skill. Las hojas no se eligen ni se aportan: son los documentos de planos ya subidos al backend (GCS) de los tipos que el visor dibuja (`urban_plan`, `management_plan`, `classification_plan`, `height`, `heritage`). El plugin no sube documentos; la carpeta local queda solo para pruebas.
- **D10 · La ruta de anclaje la decide el backend.** `submit_sheet_anchors` reparte cada hoja a la rejilla, a alturas o a página suelta con sus propias reglas, y `get_plan_sheets` dice cuál tocaría. El plugin no replica esa lógica.
- **D11 · Todo lo del backend, por MCP.** Un script no puede usar la sesión del conector, así que los scripts no hablan con el backend ni manejan credenciales: escriben los argumentos de cada llamada en un fichero, el agente llama a la tool y guarda la respuesta, y el script la comprueba (exit 11 = falta una llamada). No hay token del backoffice ni vía REST. Que el modelo copie los números se cubre con validación: hash del PDF y residuo en el backend, y esquinas esperadas en el plugin.

## Medido
Santa Eulària des Riu (07054), 11 hojas de las NNSS 2011 contra el ZIP INSPIRE del Catastro, 12/12/2026, ~10 s por hoja en 3 procesos:

| Resultado | Hojas | Detalle |
|---|---|---|
| `ACCEPTED` | 8 | calificación 1:1.000 (CFO-03/04, CLJ-01/02/04, SEU-05/08/09): escala ajustada 1:997–1:1.002, 17–28 puntos de control, validación cruzada 1,0–2,3 mm, residuo máximo 1,0–2,1 mm de papel, ajuste del backend simulado 0,02–0,40 mm |
| `NEEDS_REVIEW` | 1 | CCO-01: pocas teselas comprobables |
| `REJECTED` | 2 | SEU-01 (escala 1:951, giro 2,1°, 8 puntos: no encaja) y 2.1 (clasificación 1:10.000 sobre topográfico: sin solución) |

Las 8 aceptadas se revisaron en la imagen de control (manzanas y linderos coinciden). No se ha contrastado con puntos medidos en campo ni con el anclaje manual del backend, y la conversación con el backend no se ha ejecutado de verdad: `get_plan_sheets` y `submit_sheet_anchors` están en `master` del backend (14/12/2026) pero el conector no las exponía todavía al adaptar el plugin, así que la lectura y el envío están probados con respuestas simuladas que siguen su contrato. Las hojas reales se probaron en local con PDF del prototipo.

## Límites conocidos
Ver `references/methods.md` («Qué no coloca»). En resumen: hojas sin parcelario reconocible, láminas reescaladas o giradas, municipios sin referencia. La retícula geodésica está implementada y probada con datos sintéticos; en Santa Eulària las cruces resultaron ser de papel (lo detecta y las descarta), así que falta probarla con una serie real que la lleve.

## Siguiente
1. Probar en 5–10 municipios de otras comunidades y ajustar umbrales con los resultados (no por municipio).
2. Ejecutar un municipio completo contra el backend real en cuanto el conector exponga las dos tools.
3. Coordenadas rotuladas en el marco (método 0): leer los rótulos UTM y usarlos como anclas directas.
4. Canal vectorial opcional (PyMuPDF): trazos por color y grosor para planos sobre topográfico.
5. Plano guía de la serie como acotación de búsqueda en tramas repetidas.
