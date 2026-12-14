# Pipeline, RUN y códigos de salida

```
RUN/
  municipality.json        id del backend, INE, nombre
  run_manifest.json        etapas hechas y gates (lo lee `status`)
  events.jsonl             un evento por envío
  mcp/plan_sheets/pNNNNN.json        respuestas de get_plan_sheets (sin URL firmadas tras descargar)
  mcp/submit/dry|live/cNNN.call.json     llamada a submit_sheet_anchors: {tool, args}
  mcp/submit/dry|live/cNNN.response.json respuesta guardada por el agente
  raw/<document_id>.pdf    PDF descargados, con el sha256 comprobado
  sheets.json              inventario: una entrada por página-plano
  render/<hoja>.png        render de trabajo (0,25 mm de papel por píxel)
  preview/<hoja>.jpg       hoja reducida con el marco detectado en rojo
  batches/inspect/         lotes para ugr-sheet-inspector (+ verdicts/)
  reference/               ZIP del Catastro, reference.npz, reference.json
  solutions/<hoja>.json    método, transformación, puntos de control, métricas
  control/<hoja>.jpg       hoja colocada (rojo) sobre la referencia (azul)
  validation.json          estado y motivos por hoja
  batches/review/          lotes para ugr-control-reviewer (+ verdicts/)
  anchors/<hoja>.json      anclas, simulación del ajuste del backend y esquinas esperadas
  submit.json              plan de envío, llamadas y resultado verificado (simulacro y real)
  summary.md / summary.json
```

| Comando | Hace | Exit |
|---|---|---|
| `preflight [--network]` | dependencias, red de descargas y tools MCP necesarias | 2 falta algo imprescindible |
| `init` | crea el RUN | 2 INE inválido |
| `inventory` | pide el listado por MCP, descarga, y saca hojas, marco, escala y previews | 11 falta una página del listado · 10 sin planos |
| `inspect-merge` | incorpora lo que propone el inspector (acotado) | 0 |
| `reference` | parcelario en UTM ETRS89 | 2 sin referencia |
| `solve` | coloca cada hoja | 0 |
| `validate` | gates | 3 ninguna aceptada |
| `review-merge` | aplica vetos visuales | 0 |
| `anchors` | anclas y simulación del backend | 10 nada que anclar |
| `submit [--live]` | decide qué hojas van y escribe las llamadas (simulacro o real) | 10 nada que enviar · 3 `--live` sin simulacro verificado |
| `submitted` | comprueba las respuestas guardadas | 11 falta una respuesta · 3 nada superó el simulacro · 4 rechazo o esquinas que no cuadran en el envío real |
| `report`, `status` | resumen / qué falta | 0 |

Campos de una hoja en `sheets.json`: `sheet_id`, `filename`, `source` (`backend`; `folder` solo en pruebas), `normative_document_id`, `doc_type`, `categories` (tipo principal y etiquetas), `backend_route` y `placements` (lo que dice `get_plan_sheets`), `page_number`, `page` (ancho, alto en puntos, giro), `dpi`, `frame_px`, `frame_pt`, `frame_confidence`, `scale_candidates`, `scale_source` (`text_layer`, `ocr`, `series_sibling`, `inspector`), `needs_inspection`, y opcional `search_window` (UTM x0,y0,x1,y1) para acotar la búsqueda.

Espacio de coordenadas: todo se mide sobre la página **tal como se ve** (giro del PDF aplicado). Punto PDF = píxel × 72 / dpi. Es el mismo espacio de las anclas del backend.

**Exit 11 (`NEED_MCP_CALL`)**: el comando necesita una llamada que solo puede hacer el agente. El JSON trae `tool`, `args` (o `call_file`) y `save_response_to`. Se hace la llamada, se guarda la respuesta completa y se repite el comando.

Variables: `UGR_WORKDIR`, `UGR_USER_AGENT`, `HTTPS_PROXY`, `SSL_CERT_FILE`. No hay variables de credenciales.
