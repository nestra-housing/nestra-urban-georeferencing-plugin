---
name: urban-plan-georeferencer
description: Georreferencia sola las hojas de planos urbanísticos de un municipio español (calificación, clasificación, gestión, alturas) para el backend de Nestra, todo por las tools MCP del conector y sin token: toma como hojas los documentos de planos ya subidos al backend (get_plan_sheets), lee escala y marco, descarga el parcelario del Catastro, coloca cada hoja (retícula de coordenadas impresa o encaje por teselas contra el Catastro), valida la colocación con gates independientes y envía como anclas solo las hojas aceptadas (submit_sheet_anchors). Úsala cuando pidan "georreferencia los planos de X", "ancla las hojas de un municipio", "coloca los planos en el mapa", "anclaje automático", "georeferencing", "pon en el visor los planos de calificación" o "procesa N municipios para georreferenciar".
---

# Urban Plan Georeferencer (Nestra)

Orquestas un pipeline con una sola responsabilidad: **documentos de planos de un municipio ya subidos al backend → cada hoja colocada sobre cartografía oficial → validada → anclas en el backend**. El usuario elige el municipio; las hojas son las que hay en el backend. Sustituye, donde llega, el anclaje a mano (cuatro puntos por hoja). No lee la norma zonal ni vectoriza zonas: solo dice dónde cae cada hoja. Lo que no puede colocar con garantías lo deja para una persona, con el motivo.

**Reparto del trabajo.** Los scripts calculan y nunca hablan con el backend. Con el backend hablas tú, por las tools MCP del servidor de Nestra (`search_municipalities`, `get_plan_sheets`, `submit_sheet_anchors`; llevan prefijo según la instalación: búscalas por el sufijo). Cuando un comando necesita una llamada, termina con **exit 11** y un JSON que dice qué tool, con qué argumentos y en qué fichero guardar la respuesta. Haces la llamada, guardas la respuesta y repites el comando.

`SKILL_DIR` = carpeta de este fichero. Todo se ejecuta con `python3 $SKILL_DIR/scripts/ugr.py <cmd>` (`ugr.py -h`). `WORKDIR` = `UGR_WORKDIR` si existe; si no, en Cowork pregunta una vez (en desatendido, la primera carpeta conectada) y en Claude Code CLI usa `./ugr_work`. Cada municipio vive en `RUN = WORKDIR/runs/<id>_<nombre>_<fecha>/`; `ugr.py status RUN` dice qué falta. Ficheros del RUN y códigos de salida: `references/pipeline.md`.

## Reglas de oro
1. **El agente propone, el código decide.** Escala, marco y veredicto visual los proponen los subagentes; qué hoja se acepta lo deciden los gates de `validate`. Nunca edites `validation.json`, una solución ni unas anclas a mano, ni relajes un umbral de `config/pipeline.json` para que pase una hoja.
2. **Solo se envía lo `ACCEPTED`.** `NEEDS_REVIEW` y `REJECTED` no se envían nunca: van al resumen con su motivo para que una persona las ancle. Una hoja mal puesta en el visor es peor que una hoja sin poner.
3. **Nunca se pisa un anclaje hecho por una persona.** `submit` lo salta (`SKIP_ANCHORED_BY_PERSON`) y el backend lo rechaza (`manual_anchoring_exists`). `--replace-existing` solo si el usuario lo pide de forma expresa para ese municipio.
4. **El envío se prueba antes de hacerse y se verifica después**: simulacro (`dry_run`) → envío real → comprobación de lo que devuelve el backend. Sin simulacro verificado no hay envío real.
5. **Las llamadas se pasan tal cual.** A `submit_sheet_anchors` le pasas exactamente el `args` del fichero de llamada, y cada respuesta se guarda completa y sin resumir en `save_response_to`. No reescribas de memoria coordenadas, hashes, identificadores ni URL: léelos del fichero. El backend comprueba el hash del PDF y el residuo del ajuste, y `submitted` comprueba las esquinas; un error de copia se rechaza, no se cuela.
6. **La escala del cajetín es nominal.** La escala real sale del ajuste; si se separa más de un 1,5 % de la impresa, la hoja no se acepta. No «corrijas» la escala impresa para que cuadre.
7. **Sin referencia no hay colocación.** Si no hay parcelario (País Vasco y Navarra tienen catastro foral; red bloqueada), aporta una capa oficial con `--geojson` o para: no coloques a ojo.
8. **No hay credenciales.** No pidas, busques ni uses un token del backoffice: la sesión autenticada es la del conector y solo sirve a las tools. Las URL firmadas de descarga caducan a las 24 h y `inventory` las borra de los ficheros en cuanto descarga.
9. **No se saltan bloqueos de red**: los scripts solo descargan PDF (`storage.googleapis.com`) y el parcelario (`www.catastro.hacienda.gob.es`). Si un dominio está bloqueado, dilo y para.
10. **Las hojas son los documentos de planos subidos al backend**, de los tipos que el visor dibuja: `urban_plan`, `management_plan`, `classification_plan`, `height` y `heritage` (tipo principal o etiqueta secundaria). No se eligen hojas, no se buscan planos en la web y este plugin no sube documentos: si al municipio le faltan planos, dilo y para.

## Modos
- **Un municipio** (por defecto): etapas 0–8.
- **Lote** («georreferencia estos N municipios»): repite 1–8 por municipio; un municipio sin hojas aceptadas no para el lote. Máximo recomendado: 3 municipios por conversación; mantén el contexto ligero leyendo los resúmenes JSON de los comandos, no los ficheros grandes.
- **Reanudar** («continúa el RUN X»): `ugr.py status RUN` y sigue desde la primera etapa sin hacer. `solve` no repite hojas resueltas salvo `--force`.
- **Desatendido**: no preguntes; lo dudoso queda `NEEDS_REVIEW`. El envío se hace igual (simulacro → real): solo viajan las `ACCEPTED` y nunca con `--replace-existing`.
- **Pruebas en local** (desarrollo; no es el uso normal): `inventory --folder DIR` coloca y valida PDF de una carpeta sin tocar el backend. Solo puede enviarse un PDF que sea, byte a byte, un documento ya subido (se casa por sha256 si antes se leyó `get_plan_sheets`).

Crea una lista de tareas con las etapas antes de empezar.

## Etapa 0 — Preflight
1. `ugr.py preflight --network`. Imprescindibles: `numpy`, `opencv` (cv2), `pdfinfo`, `pdftoppm`, `pdftotext`. Opcionales: `tesseract` (lee la escala de cajetines sin capa de texto; sin él la lee `ugr-sheet-inspector`) y `pyproj` (ED50 más exacto). Si falta algo imprescindible, o `network` da error, dilo y para.
2. Comprueba que tienes las tres tools de `mcp_tools_required`. Si falta `get_plan_sheets` o `submit_sheet_anchors`, el conector no está actualizado o no está conectado: dilo y para. No hay vía alternativa por REST.

## Etapa 1 — Municipio
El municipio lo elige el usuario: no hay cola y nunca escoges tú el siguiente. Necesitas el `id` del backend, el INE (5 dígitos) y el nombre: `search_municipalities(q=<nombre>)`. Si hay varios resultados, no elijas por orden: pregunta o usa el INE.
`ugr.py init --municipality-id <id> --ine <INE> --name "<nombre>" --workdir WORKDIR` → `RUN`.

## Etapa 2 — Inventario de hojas
`ugr.py inventory RUN`. Mientras termine con exit 11 (`NEED_MCP_CALL`): llama a `next_call.tool` con `next_call.args`, guarda la respuesta completa en `next_call.save_response_to` y repite. El listado va paginado de 25 en 25; `read` y `total` dicen cuánto falta. Si el usuario pide solo un tipo («solo los de clasificación»), añade `--doc-types classification_plan` en todas las repeticiones.

Con el listado completo, `inventory` descarga cada PDF por su URL firmada, comprueba que su sha256 es el `content_hash` del backend y trabaja página a página: por cada página grande (lado ≥ 400 mm) renderiza la hoja, detecta el **marco del mapa** (sin cajetín ni leyenda), lee la **escala** (capa de texto → OCR del cajetín → hermanas de la misma serie) y deja un `preview` con el marco en rojo. De cada hoja guarda además lo que dice el backend: su ruta de anclaje (`backend_route`) y los anclajes que ya tiene (`placements`).

- `download_problems` no vacío: una URL caducó o se copió mal. Repite las llamadas de `refetch_calls`, guarda las respuestas y lanza `inventory` otra vez.
- Exit 10 con `NO_PLAN_DOCUMENTS_IN_BACKEND`: el municipio no tiene planos de esos tipos. Dilo y para (regla 10); no los subas ni los recategorices tú.
- `inspect_batches`: lanza un **`ugr-sheet-inspector`** por batch (en paralelo) y después `ugr.py inspect-merge RUN`. Lo que el inspector no lea queda sin escala: la hoja se intentará con las escalas habituales y no podrá salir `ACCEPTED`.

## Etapa 3 — Referencia
`ugr.py reference RUN` descarga el parcelario INSPIRE del Catastro del municipio (ATOM provincial) y lo deja en UTM ETRS89.
- `AMBIGUOUS`: el código catastral no siempre es el INE (Las Palmas: INE 35016, Catastro 35017). Mira `candidates`, elige por nombre y repite con `--catastro-code`. Si no está claro, pregunta.
- `NO_DGC` (Álava, Bizkaia, Gipuzkoa, Navarra) o red bloqueada: `--catastro-zip Z` (ZIP ya descargado) o `--geojson G` (cualquier capa oficial de polígonos). Sin referencia, para.

## Etapa 4 — Colocación
`ugr.py solve RUN [--jobs 3]`. Por hoja prueba, en orden (detalle en `references/methods.md`):
1. **Retícula geodésica impresa**: cruces en coordenadas redondas (ETRS89 o ED50). Da escala y giro exactos; el Catastro solo decide qué nudo es cuál, y el redondeo valida. Una retícula que no cae en coordenadas redondas es de papel y se descarta.
2. **Encaje contra la referencia**: posición, escala (±6 %) y giro (±1,5°) por correlación en pirámide, y ajuste por teselas (cada tesela se encaja sola y es un punto de control).
Deja `solutions/<hoja>.json` y `control/<hoja>.jpg`. ~10 s por hoja. `UNSOLVED` es un resultado válido: esa hoja es para una persona.

## Etapa 5 — Validación (gate)
1. `ugr.py validate RUN` aplica los gates (`references/validation.md`). Exit 3 = ninguna hoja aceptada.
2. Lanza un **`ugr-control-reviewer`** por cada `review_batches` (en paralelo): mira la imagen de control sin conocer las cifras. Después `ugr.py review-merge RUN`: su veto baja la hoja a `NEEDS_REVIEW`; no puede subir ninguna. Si `accepted_without_visual_review` no está vacío, relanza esos batches (un reintento) antes de seguir.

## Etapa 6 — Anclas
`ugr.py anchors RUN` genera, por hoja aceptada, 9 anclas (punto PDF entero ↔ lat/lon) repartidas por el marco, el marco en puntos y la escala, y simula el ajuste que hará el backend: el residuo tiene que quedar por debajo de la mitad de su tolerancia (5 mm de papel).

## Etapa 7 — Envío
La ruta la decide el backend (rejilla, alturas o página suelta); tú no la eliges.
1. **Simulacro.** `ugr.py submit RUN` decide qué hojas van (revisa los `SKIP_*`) y escribe una llamada por cada 10 hojas. Por cada entrada de `calls`: lee `call_file`, llama a `submit_sheet_anchors` con su `args` exacto y guarda la respuesta en `save_response_to`. Lanza las llamadas en paralelo.
2. `ugr.py submitted RUN`: exit 11 = falta alguna respuesta; exit 3 = ninguna hoja superó el simulacro. Mira `problems`.
3. **Envío real.** `ugr.py submit RUN --live` (solo incluye las hojas que superaron el simulacro), las llamadas igual que antes, y `ugr.py submitted RUN`. Exit 4 = alguna hoja se rechazó o no cuadra: no la des por enviada.

| Rechazo del backend | Qué hacer |
|---|---|
| `content_hash_mismatch`, `residual_too_high`, `invalid_input` | Casi siempre un argumento mal copiado. Repite esa llamada **una vez** leyendo de nuevo el `call_file`. Si se repite, a revisión. |
| `manual_anchoring_exists` | Hay un anclaje de una persona. No reintentes (regla 3). |
| `follows_grid` | Esa hoja de alturas la coloca la rejilla: no hay nada que enviar. |
| `route_has_no_rotation` | La hoja necesita giro y su ruta no lo admite: a revisión. |
| `document_not_found`, `transform_unsolvable` | No reintentes: a revisión, con el mensaje. |

En la rejilla, anclar una hoja mueve a sus vecinas (`propagated_sheets`): es lo esperado.

## Etapa 8 — Resumen
`ugr.py report RUN` → `summary.md` y `summary.json`. Informa en 4–6 líneas: municipio, hojas encontradas, aceptadas y enviadas, a revisar y rechazadas con sus motivos más frecuentes, y qué tiene que hacer una persona. En lote, una línea por municipio y un total.

## Cuando algo falla
| Situación | Qué hacer |
|---|---|
| Faltan las tools de planos en el conector | Etapa 0: dilo y para. |
| El municipio no tiene planos subidos | Regla 10: dilo y para. |
| Casi todo `UNSOLVED` o `REJECTED` | Mira dos `control/*.jpg` y el `preview`: ¿el marco es el mapa?, ¿la escala es la de la lámina? Si la serie no tiene parcelario reconocible (planos 1:10.000 sobre topográfico), es el límite del método: a revisión. |
| `SCALE_MISMATCH` en toda una serie | La lámina está reescalada respecto al cajetín: no se acepta sola. Dilo en el resumen. |
| `AMBIGUOUS_POSITION` | Tramas repetidas. Si el usuario da la zona, repite `solve --force --only <hoja>` tras añadir `search_window` (UTM x0,y0,x1,y1) a la hoja en `sheets.json`. |
| Hojas escaneadas giradas más de 1,5° | Fuera del método: a revisión. |
| Red bloqueada | Regla 9. |

## Subagentes
- `ugr-sheet-inspector`: lee escala y marco del cajetín por visión. Entrada: ruta del batch y `SKILL_DIR`. Salida: el fichero `output` del batch.
- `ugr-control-reviewer`: veto visual sobre las imágenes de control. Entrada: ruta del batch y `SKILL_DIR`. Salida: el fichero `output` del batch.
Instalados como plugin se llaman `nestra-urban-georeferencing:ugr-…`. Pásales rutas absolutas y lanza en paralelo lo que sea independiente. Los subagentes no llaman a las tools del backend.

## Referencias
`references/pipeline.md` (RUN, ficheros, códigos de salida) · `references/methods.md` (cómo se coloca una hoja y sus límites) · `references/validation.md` (gates y umbrales) · `references/backend_contract.md` (las dos tools, rutas, rechazos y procedencia).
