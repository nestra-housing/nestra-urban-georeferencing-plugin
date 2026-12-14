# nestra-urban-georeferencing (plugin)

Coloca **solas** en el mapa las hojas de planos urbanísticos que un municipio tiene subidas en el backend de Nestra y las deja ancladas. Hace lo que hoy hace una persona marcando cuatro puntos por hoja, pero solo donde puede demostrar que la hoja está bien puesta; lo demás lo devuelve con el motivo.

```
 NESTRA BACKEND ──(1) MCP get_plan_sheets: hojas subidas y su estado ──▶ GEORREFERENCIADOR
 CATASTRO (INSPIRE) ──(2) parcelario del municipio ──────────────────────▶   │ (3) marco y escala de cada hoja
                                                                             │ (4) colocación: retícula impresa o
                                                                             │     encaje por teselas contra el parcelario
                                                                             │ (5) gates + revisión visual
 NESTRA BACKEND ◀──(6) MCP submit_sheet_anchors: simulacro, envío y verificación ──┘
```

| Componente | Qué es |
|---|---|
| `skills/urban-plan-georeferencer/` | La skill orquestadora (`SKILL.md`), CLI `scripts/ugr.py`, configuración, esquemas, referencias y tests |
| `agents/ugr-sheet-inspector.md` | Lee por visión la escala y el marco cuando el código no puede |
| `agents/ugr-control-reviewer.md` | Mira la imagen de control de cada hoja aceptada y veta las que no coinciden |
| `.mcp.json` | Servidor MCP `nestra` (HTTP): `search_municipalities`, `get_plan_sheets`, `submit_sheet_anchors` |
| `docs/ARCHITECTURE.md` | Por qué existe, decisiones, resultados medidos, límites y siguiente |
| `CHANGELOG.md` | Qué cambia en cada versión |
| `build_plugin.sh` | Empaqueta el repo en `dist/nestra-urban-georeferencing-<versión>.plugin` |

## Uso
- «Georreferencia los planos de Santa Eulària des Riu» → un municipio, de principio a fin. Tú eliges el municipio; las hojas son los documentos de planos que tiene subidos en el backend (`urban_plan`, `management_plan`, `classification_plan`, `height`, `heritage`). Si no tiene ninguno, hay que subirlos antes: el plugin no sube documentos.
- «Continúa el RUN …» → reanuda.

A mano:
```bash
U="python3 skills/urban-plan-georeferencer/scripts/ugr.py"
$U preflight --network
$U init --municipality-id 3556 --ine 07054 --name "Santa Eulària des Riu" --workdir ./ugr_work
$U inventory RUN                    # exit 11: pide una página de get_plan_sheets; se guarda y se repite
$U reference RUN                    # Catastro INSPIRE; o --catastro-zip Z / --geojson G
$U solve RUN --jobs 3
$U validate RUN                     # + ugr-control-reviewer y review-merge
$U anchors RUN
$U submit RUN                       # escribe las llamadas del simulacro (las hace el agente por MCP)
$U submitted RUN                    # comprueba las respuestas;  después: submit --live y submitted
$U report RUN
```

## Requisitos
Python ≥ 3.9 con `numpy` y `opencv-python-headless`; `poppler-utils` (`pdfinfo`, `pdftoppm`, `pdftotext`). Opcionales: `tesseract` (escala de cajetines sin texto) y `pyproj`. Red, solo para descargas: `storage.googleapis.com` (PDF por URL firmada) y `www.catastro.hacienda.gob.es`. No hay token: con el backend habla Claude por el conector MCP de Nestra, que tiene que exponer `get_plan_sheets` y `submit_sheet_anchors`.

## Instalación
- Claude Code CLI: `claude plugin marketplace add <carpeta de este repo>` y `claude plugin install nestra-urban-georeferencing@nestra`.
- Cowork: instalar el fichero `.plugin` que genera `./build_plugin.sh`.

## Versionado y release
El repo es el plugin: lo que se versiona es el código, no el `.plugin` (un zip derivado, ignorado por git).
1. Sube la versión en `.claude-plugin/plugin.json` **y** en `.claude-plugin/marketplace.json` (semver; tienen que coincidir).
2. Añade la entrada `## [X.Y.Z] - fecha` en `CHANGELOG.md`.
3. Commit, tag `vX.Y.Z` y push (con `--tags`).
4. `./build_plugin.sh` → `dist/nestra-urban-georeferencing-X.Y.Z.plugin`; adjúntalo a la release del tag en GitHub.

`build_plugin.sh` no empaqueta si las dos versiones no coinciden o falta la entrada del changelog, y avisa si hay cambios sin commit o no existe el tag.

## Pruebas
```bash
python3 -m unittest discover -s skills/urban-plan-georeferencer/tests -v
```
Sin red ni datos externos: proyección contra valores de referencia, lectura de escalas, retícula, Catastro (ATOM y GeoJSON), contrato del backend y una hoja sintética que tiene que volver a su sitio con menos de 1 m de error.

## Estado (v0.3.0)
Probado con 11 hojas reales de Santa Eulària des Riu: 8 aceptadas (residuo ≤ 2,1 mm de papel), 1 a revisar, 2 rechazadas. Esas pruebas fueron en local con PDF del prototipo. La lectura y el envío por MCP están probados con respuestas simuladas; falta ejecutarlos contra el backend real.
