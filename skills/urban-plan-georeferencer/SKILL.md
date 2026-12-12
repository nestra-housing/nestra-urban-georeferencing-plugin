---
name: urban-plan-georeferencer
description: Georreferencia sola las hojas de planos urbanísticos de un municipio español (calificación, clasificación, gestión, alturas) para el backend de Nestra: inventaría las hojas (documentos del backend o una carpeta de PDF), lee escala y marco, descarga el parcelario del Catastro, coloca cada hoja (retícula de coordenadas impresa o encaje por teselas contra el Catastro), valida la colocación con gates independientes y envía como anclas solo las hojas aceptadas. Úsala cuando pidan "georreferencia los planos de X", "ancla las hojas de un municipio", "coloca los planos en el mapa", "anclaje automático", "georeferencing", "pon en el visor los planos de calificación" o "procesa N municipios para georreferenciar".
---

# Urban Plan Georeferencer (Nestra)

Orquestas un pipeline con una sola responsabilidad: **hojas de planos de un municipio → cada hoja colocada sobre cartografía oficial → validada → anclas en el backend**. Sustituye, donde llega, el anclaje a mano (cuatro puntos por hoja). No lee la norma zonal ni vectoriza zonas: solo dice dónde cae cada hoja. Lo que no puede colocar con garantías lo deja para una persona, con el motivo.

`SKILL_DIR` = carpeta de este fichero. Todo se ejecuta con `python3 $SKILL_DIR/scripts/ugr.py <cmd>` (`ugr.py -h`). `WORKDIR` = `UGR_WORKDIR` si existe; si no, en Cowork pregunta una vez (en desatendido, la primera carpeta conectada) y en Claude Code CLI usa `./ugr_work`. Cada municipio vive en `RUN = WORKDIR/runs/<id>_<nombre>_<fecha>/`; `ugr.py status RUN` dice qué falta. Ficheros del RUN y códigos de salida: `references/pipeline.md`.

## Reglas de oro
1. **El agente propone, el código decide.** Escala, marco y veredicto visual los proponen los subagentes; qué hoja se acepta lo deciden los gates de `validate`. Nunca edites `validation.json`, una solución ni unas anclas a mano, ni relajes un umbral de `config/pipeline.json` para que pase una hoja.
2. **Solo se envía lo `ACCEPTED`.** `NEEDS_REVIEW` y `REJECTED` no se envían nunca: van al resumen con su motivo para que una persona las ancle. Una hoja mal puesta en el visor es peor que una hoja sin poner.
3. **Nunca se pisa un anclaje hecho por una persona.** `submit` lo comprueba hoja a hoja y lo salta (`SKIP_ANCHORED_BY_PERSON`). `--replace-existing` solo si el usuario lo pide de forma expresa para ese municipio.
4. **El envío se prueba antes de hacerse y se verifica después**: `submit` (simulacro) → `submit --live` → comprobación de esquinas contra lo que devuelve el backend (exit 4 si no cuadra).
5. **La escala del cajetín es nominal.** La escala real sale del ajuste; si se separa más de un 1,5 % de la impresa, la hoja no se acepta. No «corrijas» la escala impresa para que cuadre.
6. **Sin referencia no hay colocación.** Si no hay parcelario (País Vasco y Navarra tienen catastro foral; red bloqueada), aporta una capa oficial con `--geojson` o para: no coloques a ojo.
7. **Credenciales fuera del plugin y de los resúmenes**: `NESTRA_TOKEN` en el entorno o en un fichero 0600 fuera de las carpetas conectadas (`NESTRA_TOKEN_FILE`, por defecto `~/.config/nestra/token`). Las URL firmadas del backend no se guardan.
8. **No se saltan bloqueos de red**: si el backend o el Catastro no responden por la lista de dominios permitidos, dilo y para.

## Modos
- **Un municipio** (por defecto): etapas 0–8.
- **Lote** («georreferencia estos N municipios»): repite 1–8 por municipio; un municipio sin hojas aceptadas no para el lote. Para ante 401/403 (exit 5: token caducado). Máximo recomendado: 3 municipios por conversación; mantén el contexto ligero leyendo los resúmenes JSON de los comandos, no los ficheros grandes.
- **Carpeta local** («georreferencia los PDF de esta carpeta»): `inventory --folder DIR`. Con `--match-backend` cada PDF se casa con su documento del backend por sha256 y se puede enviar; sin eso, el RUN es local: se coloca y se valida, no se envía.
- **Reanudar** («continúa el RUN X»): `ugr.py status RUN` y sigue desde la primera etapa sin hacer. `solve` no repite hojas resueltas salvo `--force`.
- **Desatendido**: no preguntes; lo dudoso queda `NEEDS_REVIEW`. El envío se hace igual (simulacro → `--live`): solo viajan las `ACCEPTED` y nunca con `--replace-existing`.

Crea una lista de tareas con las etapas antes de empezar.

## Etapa 0 — Preflight
`ugr.py preflight --network`. Imprescindibles: `numpy`, `opencv` (cv2), `pdfinfo`, `pdftoppm`, `pdftotext`. Opcionales: `tesseract` (lee la escala de cajetines sin capa de texto; sin él la lee `ugr-sheet-inspector`) y `pyproj` (ED50 más exacto). Si falta algo imprescindible, dilo y para. Si `network` da error para el backend o el Catastro, regla 8.

## Etapa 1 — Municipio
Necesitas el `id` del backend, el INE (5 dígitos) y el nombre: `search_municipalities(q=<nombre>)` del MCP `nestra` (lleva prefijo según la instalación: búscala por el sufijo). Si hay varios resultados, no elijas por orden: pregunta o usa el INE.
`ugr.py init --municipality-id <id> --ine <INE> --name "<nombre>" --workdir WORKDIR` → `RUN`. En carpeta local sin backend, omite `--municipality-id`.

## Etapa 2 — Inventario de hojas
- Backend: `ugr.py inventory RUN --backend` (documentos de tipo plano: `backend.sheet_doc_types`; cambia con `--doc-types`). Si el token no está pero el MCP sí, guarda la respuesta de `get_municipality_normative(municipality_id)` en un fichero y usa `--from-json F`.
- Carpeta: `ugr.py inventory RUN --folder DIR [--match-backend]`.
Por cada página grande (lado ≥ 400 mm) renderiza la hoja, detecta el **marco del mapa** (sin cajetín ni leyenda), lee la **escala** (capa de texto → OCR del cajetín → hermanas de la misma serie) y deja un `preview` con el marco en rojo. Exit 10 = no hay planos.
Si el resumen trae `inspect_batches`, lanza un **`ugr-sheet-inspector`** por batch (en paralelo) y después `ugr.py inspect-merge RUN`. Lo que el inspector no lea queda sin escala: la hoja se intentará con las escalas habituales y no podrá salir `ACCEPTED`.

## Etapa 3 — Referencia
`ugr.py reference RUN` descarga el parcelario INSPIRE del Catastro del municipio (ATOM provincial) y lo deja en UTM ETRS89.
- `AMBIGUOUS`: el código catastral no siempre es el INE (Las Palmas: INE 35016, Catastro 35017). Mira `candidates`, elige por nombre y repite con `--catastro-code`. Si no está claro, pregunta.
- `NO_DGC` (Álava, Bizkaia, Gipuzkoa, Navarra) o red bloqueada: `--catastro-zip Z` (ZIP ya descargado) o `--geojson G` (cualquier capa oficial de polígonos: parcelas, manzanas, calificación de un visor). Sin referencia, para.

## Etapa 4 — Colocación
`ugr.py solve RUN [--jobs 3]`. Por hoja prueba, en orden (detalle en `references/methods.md`):
1. **Retícula geodésica impresa**: cruces en coordenadas redondas (ETRS89 o ED50). Da escala y giro exactos; el Catastro solo decide qué nudo es cuál, y el redondeo valida. Una retícula que no cae en coordenadas redondas es de papel y se descarta.
2. **Encaje contra la referencia**: posición, escala (±6 %) y giro (±1,5°) por correlación en pirámide, y ajuste por teselas (cada tesela se encaja sola y es un punto de control).
Deja `solutions/<hoja>.json` (transformación, puntos de control, métricas) y `control/<hoja>.jpg`. ~10 s por hoja. `UNSOLVED` es un resultado válido: esa hoja es para una persona.

## Etapa 5 — Validación (gate)
1. `ugr.py validate RUN` aplica los gates (`references/validation.md`): escala ajustada frente a impresa, giro, número y reparto de puntos de control, residuo en mm de papel, validación cruzada (media hoja predice la otra media), comprobación contra la referencia, unicidad de la posición, hojas duplicadas en el mismo sitio. Exit 3 = ninguna hoja aceptada.
2. Lanza un **`ugr-control-reviewer`** por cada `review_batches` (en paralelo): mira la imagen de control sin conocer las cifras. Después `ugr.py review-merge RUN`: su veto baja la hoja a `NEEDS_REVIEW`; no puede subir ninguna. Si `accepted_without_visual_review` no está vacío, relanza esos batches (un reintento) antes de seguir.

## Etapa 6 — Anclas
`ugr.py anchors RUN` genera, por hoja aceptada, 9 anclas (punto PDF entero ↔ lat/lon) repartidas por el marco, el marco en puntos y la escala, y simula el ajuste del backend (3 parámetros, sin giro): el residuo tiene que quedar por debajo de la mitad de su tolerancia (5 mm de papel). Con giro apreciable la hoja va por la ruta de página con `use_affine`.

## Etapa 7 — Envío
1. `ugr.py submit RUN` (simulacro): por hoja, ruta (`anchored_grid` si el documento está en una rejilla confirmada; si no, `georeferenced_page`), qué hay ya en el backend y qué haría. Revisa `SKIP_*`: `SKIP_ANCHORED_BY_PERSON` (regla 3), `SKIP_NO_BACKEND_DOCUMENT` (PDF local sin documento), `SKIP_GRID_NEEDS_ROTATION` (la rejilla no admite giro: a revisión).
2. `ugr.py submit RUN --live`. Exit 4 = alguna hoja falló o sus esquinas no coinciden con las devueltas: no lo des por enviado; como máximo un reintento. Exit 5 = token caducado.
Rutas, espacio de píxeles y comportamiento del backend: `references/backend_contract.md`. En la rejilla, anclar una hoja dispara la propagación a sus vecinas: es lo esperado.

## Etapa 8 — Resumen
`ugr.py report RUN` → `summary.md` y `summary.json`. Informa en 4–6 líneas: municipio, hojas encontradas, aceptadas y enviadas, a revisar y rechazadas con sus motivos más frecuentes, y qué tiene que hacer una persona (anclar a mano las no aceptadas; revisar las vetadas). En lote, una línea por municipio y un total.

## Cuando algo falla
| Situación | Qué hacer |
|---|---|
| Casi todo `UNSOLVED` o `REJECTED` | Mira dos `control/*.jpg` y el `preview`: ¿el marco es el mapa?, ¿la escala es la de la lámina? Si la serie no tiene parcelario reconocible (planos 1:10.000 sobre topográfico), es el límite del método: a revisión. |
| `SCALE_MISMATCH` en toda una serie | La lámina está reescalada respecto al cajetín: no se acepta sola. Dilo en el resumen. |
| `AMBIGUOUS_POSITION` | Tramas repetidas (urbanizaciones iguales). Si el usuario da la zona, repite `solve --force --only <hoja>` tras añadir `search_window` (UTM x0,y0,x1,y1) a la hoja en `sheets.json`. |
| Hojas escaneadas giradas más de 1,5° | Fuera del método: a revisión. |
| El backend rechaza con 422 | El residuo supera su tolerancia: no reintentes; la hoja queda `FAILED` y a revisión. |
| Red bloqueada | Regla 8. |

## Subagentes
- `ugr-sheet-inspector`: lee escala y marco del cajetín por visión. Entrada: ruta del batch y `SKILL_DIR`. Salida: el fichero `output` del batch.
- `ugr-control-reviewer`: veto visual sobre las imágenes de control. Entrada: ruta del batch y `SKILL_DIR`. Salida: el fichero `output` del batch.
Instalados como plugin se llaman `nestra-urban-georeferencing:ugr-…`. Pásales rutas absolutas y lanza en paralelo lo que sea independiente.

## Referencias
`references/pipeline.md` (RUN, ficheros, códigos de salida) · `references/methods.md` (cómo se coloca una hoja y sus límites) · `references/validation.md` (gates y umbrales) · `references/backend_contract.md` (rutas, anclas, token, red).
