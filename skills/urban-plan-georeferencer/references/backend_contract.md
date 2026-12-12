# Contrato con el backend de Nestra

Base: `NESTRA_API_BASE_URL` o `backend.base_url_default`. Token: Bearer de Firebase en `NESTRA_TOKEN` o en un fichero 0600 (`NESTRA_TOKEN_FILE`, por defecto `~/.config/nestra/token`); caduca en ~1 h. Nunca en el RUN ni en comandos.

| Paso | Método y ruta |
|---|---|
| Documentos | `GET /api/municipalities/{id}/normatives` → colecciones con `documents[]` (`id`, `filename`, `doc_type`, `content_hash`, URL firmada) |
| Rejilla de planos | `GET /api/municipalities/{id}/urban-plan-grid-distribution` → `status`, `grid_cells[]` (`normative_document_id`, `anchor_points`, `confidence_tier`, `map_frame`) |
| Anclar hoja de rejilla | `PUT /api/municipalities/{id}/urban-plan-grid-distribution/urban-plan-documents/{doc}/anchor-points` · `{points[≥4]{pixel_x, pixel_y, lat, lon}, map_frame{x_min,y_min,x_max,y_max}, is_map_frame_base}` |
| Página anclada sola | `GET /api/municipalities/{id}/georeferenced-pages/{doc}?page=N` → `anchors[]` (con `label`), `corners`, `transform` |
| Anclar página sola | `PUT /api/municipalities/{id}/georeferenced-pages/{doc}/anchor-points?page=N` · `{points[≥4]{pixel_x, pixel_y, lat, lon, label}, map_frame, map_scale_denominator, use_affine}` |

Por MCP (`nestra`): `search_municipalities(q)` para el id y el INE; `get_municipality_normative(municipality_id)` como alternativa para listar documentos (`inventory --from-json`). No hay todavía tools MCP para anclar: el envío va por REST.

## Lo que hay que saber
- **Espacio de píxeles**: `pixel_x`, `pixel_y` y `map_frame` son **puntos PDF enteros de la página tal como se ve** (giro aplicado), origen arriba a la izquierda. El plugin genera las anclas ya en enteros.
- **Ajuste**: el backend ajusta por mínimos cuadrados en el UTM que deduce de la longitud media (Canarias 28; resto 29–31). Por defecto 3 parámetros (`E = E0 + s·x`, `N = N0 − s·y`), sin giro; `use_affine` (solo en páginas) ajusta 6. En páginas rechaza con 422 si el residuo en papel supera 5 mm. El plugin simula ese mismo ajuste antes de enviar.
- **Dos rutas**: si el documento es una celda de una rejilla **confirmada**, va por la ruta de rejilla (y dispara la propagación a las vecinas); si no, por la de página. La rejilla no admite giro: una hoja que lo necesita no se envía por ahí (`SKIP_GRID_NEEDS_ROTATION`).
- **`PUT` reemplaza** el ajuste anterior. Por eso `submit` lee antes el estado: si hay anclas que no son del plugin, no envía (`SKIP_ANCHORED_BY_PERSON`). En páginas reconoce las suyas por la etiqueta `auto:<método>:<n>`; en la rejilla no hay etiqueta, así que solo considera suyas las hojas que este mismo RUN envió.
- **Verificación**: en páginas se comparan las esquinas del marco que devuelve el backend con las calculadas (≤ 1 m). En la rejilla se guarda el `confidence_tier` devuelto.
- La imagen de la hoja la renderiza el backend en segundo plano tras el anclaje; el visor la recibe por `GET /api/municipalities/{id}/plan-layers`.

## Lo que el backend aún no distingue (pendiente de pedir)
1. **Procedencia del anclaje**: no hay un campo que diga si un anclaje es automático o de una persona, ni un estado «propuesto / confirmado». Hoy el plugin lo marca con `label` (solo páginas). Con ese campo, las hojas `NEEDS_REVIEW` podrían enviarse como propuestas para que un operador las confirme en dos clics en vez de anclarlas desde cero.
2. **Cola de trabajo**: no hay un `claim_next_municipality_georeferencing` como el del descargador de normativa; el municipio lo elige quien lanza la skill. Para todo el territorio hará falta la cola (con lease) y el reporte.
3. **Giro en la rejilla**: `use_affine` solo existe en la ruta de página.
