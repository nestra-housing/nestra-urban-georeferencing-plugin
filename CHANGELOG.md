# Changelog

Formato: [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/). La versión del plugin está en `.claude-plugin/plugin.json` y tiene que coincidir con la de `.claude-plugin/marketplace.json` (lo comprueban `build_plugin.sh` y los tests). Cada versión publicada lleva su tag `vX.Y.Z`.

## [0.3.0] - 2026-12-14

Todo lo que habla con el backend pasa a ser MCP. Los scripts ya no hacen llamadas autenticadas ni manejan un token: preparan cada llamada y comprueban cada respuesta; las llamadas las hace el agente con la sesión del conector.

### Cambiado

- **Lectura por `get_plan_sheets`.** `inventory` termina con exit 11 mientras falte una página del listado y dice qué llamada hacer y dónde guardar la respuesta. Con el listado completo descarga cada PDF por su URL firmada y exige que su sha256 sea el `content_hash` del backend.
- **Envío por `submit_sheet_anchors`.** `submit` decide qué hojas van y escribe una llamada por cada 10 hojas; `submitted` (nuevo) comprueba las respuestas guardadas. Primero el simulacro (`dry_run`), después el envío real, que solo incluye las hojas que lo superaron.
- **La ruta la elige el backend.** El plugin deja de decidir entre rejilla, alturas y página, y de leer el estado de cada ruta: usa `route` y `placements` del listado.
- **Verificación por esquinas esperadas.** `anchors` guarda las esquinas que debe dejar el ajuste del backend y `submitted` las compara con las devueltas, en las tres rutas.
- `SKIP_HEIGHT_READS_GRID` pasa a `SKIP_FOLLOWS_GRID`; nuevo `SKIP_NOT_CLEARED_IN_DRY_RUN`.

### Eliminado

- Las llamadas REST, el token del backoffice (`NESTRA_TOKEN`, `NESTRA_TOKEN_FILE`, `NESTRA_API_BASE_URL`) y el exit 5.
- `inventory --backend`, `--from-json` y `--match-backend`.

### Probado

- 19 tests sin red ni datos externos, con respuestas simuladas que siguen el contrato del backend (`core/schemas/sheet_anchoring.py`).

### Sin probar

- Las dos tools contra el backend real: están en `master` del backend, pero el conector aún no las exponía al hacer este cambio.
- La descarga del Catastro en vivo y la retícula geodésica con una serie real, igual que en 0.1.0.

## [0.2.0] - 2026-12-13

Las hojas pasan a ser, siempre, los documentos de planos que el municipio tiene subidos en el backend, y cada tipo de documento se ancla por su ruta.

### Cambiado

- **Origen de las hojas.** `inventory` lee del backend sin más opciones: toma los documentos cuyo `DocumentType` (tipo principal o etiqueta secundaria) es de los que el visor dibuja como capa: `urban_plan`, `management_plan`, `classification_plan`, `height` y `heritage`. `--folder` queda solo para pruebas en local.
- **Sin planos subidos, para.** `inventory` termina con `NO_PLAN_DOCUMENTS_IN_BACKEND` y muestra qué tipos sí hay (`backend_documents_by_type`). El plugin no sube ni recategoriza documentos.
- **Sin cola.** El municipio lo elige quien lanza la skill; las hojas no se eligen. Ya no figura como pendiente de pedir al backend (decisión D9).
- `SKIP_GRID_NEEDS_ROTATION` pasa a llamarse `SKIP_ROUTE_NEEDS_ROTATION`: tampoco la ruta de alturas admite giro.

### Añadido

- **Ruta de alturas.** Un documento `height` que no es celda de la rejilla se ancla por `height-documents` (página numerada desde 0), que es de donde cuelgan sus zonas. Si ya está colocado a través de la rejilla, no se toca (`SKIP_HEIGHT_READS_GRID`). Se verifica el origen del ajuste que devuelve el backend.
- `categories` en cada hoja y en el cuerpo del envío: deciden la ruta (rejilla, alturas o página).
- `CHANGELOG.md`, `build_plugin.sh` (empaqueta en `dist/nestra-urban-georeferencing-<versión>.plugin`) y un test que exige la misma versión en `plugin.json`, `marketplace.json` y el changelog.

### Probado

- 21 tests sin red ni datos externos.

### Sin probar

- El inventario y el envío contra el backend real, en ninguna de las tres rutas (solo con el backend simulado de los tests). Las hojas reales de Santa Eulària se probaron en local con PDF del prototipo.
- La descarga del Catastro en vivo y la retícula geodésica con una serie real, igual que en 0.1.0.

## [0.1.0] - 2026-12-12

Primera versión. Coloca solas las hojas de planos urbanísticos de un municipio sobre el parcelario del Catastro, valida cada colocación y envía como anclas al backend solo las que pasan.

### Añadido

- **Skill `urban-plan-georeferencer`** y CLI `ugr.py`: `preflight`, `init`, `inventory`, `inspect-merge`, `reference`, `solve`, `validate`, `review-merge`, `anchors`, `submit`, `report`, `status`.
- **Inventario** desde el backend (`--backend`, `--from-json`) o desde una carpeta de PDF (`--folder`, con `--match-backend` por sha256). Marco del mapa por líneas largas y escala por capa de texto, OCR del cajetín o hermanas de la serie.
- **Referencia**: parcelas INSPIRE del Catastro por municipio (ATOM provincial, con el código catastral resuelto por nombre cuando no coincide con el INE) o cualquier GeoJSON oficial.
- **Colocación** en dos métodos: retícula geodésica impresa (cruces en coordenadas redondas, ETRS89 o ED50) y encaje contra la referencia con puntos de control por teselas. La retícula de papel se detecta y se descarta.
- **Validación**: gates de escala, giro, puntos de control, residuo en milímetros de papel, validación cruzada, comprobación contra la referencia, unicidad de la posición y hojas duplicadas.
- **Subagentes** `ugr-sheet-inspector` (lee escala y marco por visión) y `ugr-control-reviewer` (veto visual sobre la imagen de control).
- **Envío**: 9 anclas por hoja en puntos PDF enteros, simulación del ajuste del backend, simulacro y `--live`, ruta de rejilla o de página, y verificación de esquinas. Nunca se pisa un anclaje hecho por una persona.
- **Geodesia sin dependencias**: UTM por la serie de Krüger y ED50 → ETRS89 por el Helmert regional del IGN, comprobados contra pyproj.

### Probado

- 11 hojas de las NNSS 2011 de Santa Eulària des Riu, en local con PDF del prototipo: 8 aceptadas, 1 a revisar, 2 rechazadas (detalle en `docs/ARCHITECTURE.md`).
- 16 tests sin red ni datos externos, en dos entornos (Python 3.10 y 3.13).

### Sin probar

- El envío real al backend (solo con el backend simulado de los tests).
- La descarga del Catastro en vivo (la lectura sí, con un ZIP y un ATOM reales).
- El cálculo de coordenadas de la retícula geodésica con una serie real que la lleve.
