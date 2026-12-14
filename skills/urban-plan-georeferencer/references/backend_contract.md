# Contrato con el backend de Nestra (MCP)

Todo lo que habla con el backend son tools del servidor MCP de Nestra, que llama el agente con la sesión del conector. Los scripts no tienen credenciales ni hacen llamadas autenticadas: preparan los argumentos y comprueban las respuestas. No hay vía REST ni token del backoffice.

| Paso | Tool |
|---|---|
| Resolver el municipio | `search_municipalities(q)` → `id`, nombre, `code` (INE) |
| Listar las hojas y su estado | `get_plan_sheets(municipality_id, categories?, limit?, offset?)` |
| Guardar anclas | `submit_sheet_anchors(municipality_id, sheets[1..10], dry_run?, replace_manual?)` |

El contrato está en el backend: `core/schemas/sheet_anchoring.py` y `core/services/plan_layers/sheet_anchoring.py`.

## `get_plan_sheets`
Devuelve `total`, `limit`, `offset`, `distribution` (estado de la rejilla, o `null`) y `sheets`. El plugin pide de 25 en 25.

| Campo de cada hoja | Para qué lo usa el plugin |
|---|---|
| `normative_document_id`, `filename` | Identificar la hoja |
| `doc_type`, `other_categories`, `layer_categories` | Tipos del documento y capa del visor |
| `content_hash` | sha256 del fichero subido: se comprueba tras descargar y se devuelve al anclar |
| `download_url` | URL firmada (24 h), se descarga sin token; se borra del disco tras descargar |
| `route` | Dónde guardaría hoy `submit_sheet_anchors` esa hoja: `anchored_grid`, `height_document` o `georeferenced_page` |
| `placements` | Anclajes que ya tiene: `page` (desde 1), `state` (`anchored`, `propagated`, `grid_bridge`), `source` (`manual`, `auto`), `method`, `anchor_count` |

Por defecto solo trae los cinco tipos que son hojas: `urban_plan`, `management_plan`, `classification_plan`, `height` y `heritage` (tipo principal o etiqueta secundaria). El plugin no sube ni recategoriza documentos.

## `submit_sheet_anchors`
Cada hoja lleva `normative_document_id`, `page` (desde 1 en todas las rutas), `content_hash`, `points` (de 4 a 12; el plugin envía 9), `map_frame`, `map_scale_denominator`, `use_affine` y `method` (`reference_match` o `grid_lattice`).

- **Espacio de píxeles**: `pixel_x`, `pixel_y` y `map_frame` son puntos PDF enteros de la página tal como se ve (giro aplicado), origen arriba a la izquierda.
- **La ruta la elige el backend**: una celda de la rejilla del municipio va a la rejilla (y mueve a sus vecinas); otro documento con categoría `height`, a alturas; el resto, a página suelta. Solo la página suelta admite `use_affine`.
- **`dry_run`** valida, elige ruta y resuelve el ajuste sin guardar nada.
- **Una hoja rechazada no para a las demás**: hay un resultado por hoja, en orden.

Cada resultado trae `status` (`stored`, `would_store`, `refused`), `route`, `fit` (`crs`, `is_affine`, `meters_per_point`, `implied_scale_denominator`, `max_residual_meters`, `max_residual_paper_mm`), `corners` (lon/lat del marco: TL, TR, BR, BL), `previous`, y en la rejilla `confidence_tier` y `propagated_sheets`.

| Rechazo (`error.code`) | Qué significa |
|---|---|
| `document_not_found` | El documento no es de ese municipio |
| `content_hash_mismatch` | Las anclas se midieron sobre otro fichero |
| `invalid_input` | Puntos o marco fuera de la página |
| `route_has_no_rotation` | `use_affine` en rejilla o alturas |
| `transform_unsolvable` | Puntos alineados o repetidos |
| `residual_too_high` | Peor residuo por encima de 5 mm de papel: casi siempre una coordenada mal copiada |
| `follows_grid` | La altura de esa hoja la coloca la rejilla |
| `manual_anchoring_exists` | Hay un anclaje de una persona; solo se reemplaza con `replace_manual` |

Error de toda la llamada: `MUNICIPALITY_NOT_FOUND`.

## Procedencia
El backend guarda quién ancló cada hoja. Lo que envía el plugin queda como `auto`, con su `method` y la cuenta del conector; lo anclado en el backoffice es `manual`. Un `auto` reemplaza a otro `auto`; a un `manual`, solo con `replace_manual`. Por eso `submit` salta las hojas con `source: manual` salvo `--replace-existing`.

## Cómo comprueba el plugin
1. **Descarga**: el sha256 del PDF tiene que ser el `content_hash`. Si no, la hoja no se procesa.
2. **Antes de enviar**: `anchors` simula el ajuste del backend (3 parámetros en el UTM que deduce de la longitud media; afín si hace falta giro) y guarda las esquinas que deben salir.
3. **Simulacro**: `submitted` exige `would_store` y que las esquinas devueltas coincidan con las simuladas (≤ 1 m).
4. **Envío real**: solo las hojas que superaron el simulacro; `submitted` exige `stored` y las mismas esquinas.

## Sin cola
El municipio lo decide la persona que lanza la skill; las hojas son las que ese municipio tiene subidas. No hay cola ni reparto automático.

## Lo que sigue sin existir
- **Giro en la rejilla y en alturas**: una hoja que lo necesita se queda para una persona.
- **Estado «propuesto»**: las hojas `NEEDS_REVIEW` no se envían; con la procedencia ya guardada, podrían enviarse como propuestas más adelante.
