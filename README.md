# nestra-urban-georeferencing (plugin)

Coloca **solas** en el mapa las hojas de planos urbanísticos de un municipio y las deja ancladas en el backend de Nestra. Hace lo que hoy hace una persona marcando cuatro puntos por hoja, pero solo donde puede demostrar que la hoja está bien puesta; lo demás lo devuelve con el motivo.

```
 NESTRA BACKEND ──(1) documentos de planos del municipio (REST / MCP) ──▶ GEORREFERENCIADOR
 CATASTRO (INSPIRE) ──(2) parcelario del municipio ──────────────────────▶   │ (3) marco y escala de cada hoja
                                                                             │ (4) colocación: retícula impresa o
                                                                             │     encaje por teselas contra el parcelario
                                                                             │ (5) gates + revisión visual
 NESTRA BACKEND ◀──(6) anclas de las hojas aceptadas + verificación ─────────┘
```

| Componente | Qué es |
|---|---|
| `skills/urban-plan-georeferencer/` | La skill orquestadora (`SKILL.md`), CLI `scripts/ugr.py`, configuración, esquemas, referencias y tests |
| `agents/ugr-sheet-inspector.md` | Lee por visión la escala y el marco cuando el código no puede |
| `agents/ugr-control-reviewer.md` | Mira la imagen de control de cada hoja aceptada y veta las que no coinciden |
| `.mcp.json` | Servidor MCP `nestra` (HTTP): `search_municipalities`, `get_municipality_normative` |
| `docs/ARCHITECTURE.md` | Por qué existe, decisiones, resultados medidos, límites y siguiente |

## Uso
- «Georreferencia los planos de Santa Eulària des Riu» → un municipio, de principio a fin.
- «Georreferencia los PDF de esta carpeta» → modo local (con `--match-backend` se casan con el backend por sha256 y se envían).
- «Continúa el RUN …» → reanuda.

A mano:
```bash
U="python3 skills/urban-plan-georeferencer/scripts/ugr.py"
$U preflight --network
$U init --municipality-id 3556 --ine 07054 --name "Santa Eulària des Riu" --workdir ./ugr_work
$U inventory RUN --backend          # o --folder DIR [--match-backend]
$U reference RUN                    # Catastro INSPIRE; o --catastro-zip Z / --geojson G
$U solve RUN --jobs 3
$U validate RUN                     # + ugr-control-reviewer y review-merge
$U anchors RUN
$U submit RUN                       # simulacro;  --live para enviar
$U report RUN
```

## Requisitos
Python ≥ 3.9 con `numpy` y `opencv-python-headless`; `poppler-utils` (`pdfinfo`, `pdftoppm`, `pdftotext`). Opcionales: `tesseract` (escala de cajetines sin texto) y `pyproj`. Red hacia el backend (`*.run.app`) y `www.catastro.hacienda.gob.es`. Token del backoffice en `NESTRA_TOKEN` o en `~/.config/nestra/token` (0600), nunca en el repositorio.

## Instalación
- Claude Code CLI: `claude plugin marketplace add <carpeta de este repo>` y `claude plugin install nestra-urban-georeferencing@nestra`.
- Cowork: instalar el fichero `.plugin` (zip de este repo).

## Pruebas
```bash
python3 -m unittest discover -s skills/urban-plan-georeferencer/tests -v
```
Sin red ni datos externos: proyección contra valores de referencia, lectura de escalas, retícula, Catastro (ATOM y GeoJSON), contrato del backend y una hoja sintética que tiene que volver a su sitio con menos de 1 m de error.

## Estado (v0.1.0)
Probado con 11 hojas reales de Santa Eulària des Riu: 8 aceptadas (residuo ≤ 2,1 mm de papel), 1 a revisar, 2 rechazadas. El envío real al backend aún no se ha ejecutado. Detalle y límites en `docs/ARCHITECTURE.md`.
