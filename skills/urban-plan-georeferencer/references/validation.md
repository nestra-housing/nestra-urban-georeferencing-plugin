# Gates de validación

Umbrales en `config/pipeline.json` → `gates`. Un gate **duro** que falla deja la hoja `REJECTED`; uno **blando**, `NEEDS_REVIEW`. Solo `ACCEPTED` genera anclas. Los residuos se miden en **milímetros sobre el papel** a la escala ajustada, la misma vara que usa el backend, para que el veredicto no dependa de la escala del plano.

| Gate | Qué mide | Blando | Duro |
|---|---|---|---|
| `SCALE_DEVIATION` / `SCALE_MISMATCH` | escala ajustada frente a la impresa (método 2) | > 1,5 % | > 3 % |
| `SCALE_NOT_READ` | la escala no se leyó de la hoja | siempre | – |
| `ROTATION` | giro del mapa | > 1° | > 3° |
| `FRAME_UNCERTAIN` | confianza del marco < 0,6 | sí | – |
| `FEW_CONTROL_POINTS` | puntos de control coherentes | < 10 | < 4 |
| `CONTROL_NOT_SPREAD` | reparto: cubren menos del 50 % del marco en un eje | sí | – |
| `LOW_INLIER_RATIO` | teselas coherentes < 60 % | sí | – |
| `RESIDUAL` | residuo máximo de los puntos de control | > 2,5 mm | – |
| `HOLDOUT` / `NO_HOLDOUT` | validación cruzada: se ajusta con media hoja (damero) y se mide en la otra media | > 3 mm o imposible | – |
| `REFERENCE_OFFSET` / `REFERENCE_DISAGREES` | con la hoja ya colocada, cuánto se separa cada tesela de la referencia (mediana) | > 1,5 mm | > 4 mm |
| `REFERENCE_CHECK_THIN` | menos de 5 teselas comprobables | sí | – |
| `WEAK_MATCH` | correlación fina < 0,30 | sí | – |
| `AMBIGUOUS_POSITION` | otra posición lejana reúne > 50 % de las teselas (o, con retícula, correlación parecida) | sí | – |
| `GRID_SUSPECT_PAPER` | retícula «geodésica» en una serie con retículas de papel | sí | – |
| `DUPLICATE_FOOTPRINT` | dos hojas aceptadas en el mismo sitio (solape > 60 %) | las dos | – |
| `VISUAL_VETO` | el revisor visual no la ve coincidir | sí | – |

Además, en `anchors`: el ajuste que hará el backend con esas anclas (3 parámetros, sin giro; afín si el giro lo exige) tiene que dejar un residuo ≤ 2,5 mm de papel (la mitad de su tolerancia de 5 mm). Si no, la hoja no se envía (`SKIP_BACKEND_TOLERANCE`).

## Por qué estos y no una sola cifra
El primer intento del prototipo en Santa Eulària (52 hojas, retiradas el 08/12/2026) se validaba con la distancia mediana de la planimetría a los linderos: salían 2–10 m «aceptables» en hojas con la escala o la posición mal, porque en un parcelario denso siempre hay un lindero cerca. Aquí cada comprobación ataca un fallo distinto: escala (frente al cajetín), deformación (validación cruzada), posición (unicidad y comprobación contra la referencia), serie (duplicados, retícula de papel), y una mirada independiente (revisor visual).

## Qué no garantiza
Que la hoja y el Catastro representen lo mismo: un plano de 2001 sobre una cartografía antigua puede diferir del parcelario actual en unos metros de forma real. El residuo aceptado (≤ 2,5 mm de papel: 2,5 m a 1:1.000) es del orden de la precisión del propio plano. No cambies los umbrales para un municipio: si una serie no pasa, es para una persona.
