# Pipeline, RUN y códigos de salida

```
RUN/
  municipality.json        id del backend, INE, nombre
  run_manifest.json        etapas hechas y gates (lo lee `status`)
  events.jsonl             un evento por envío
  backend_documents.json   documentos del backend (sin URL firmadas)
  raw/<document_id>.pdf    PDF descargados del backend
  sheets.json              inventario: una entrada por página-plano
  render/<hoja>.png        render de trabajo (0,25 mm de papel por píxel)
  preview/<hoja>.jpg       hoja reducida con el marco detectado en rojo
  batches/inspect/         lotes para ugr-sheet-inspector (+ verdicts/)
  reference/               ZIP del Catastro, reference.npz, reference.json
  solutions/<hoja>.json    método, transformación, puntos de control, métricas
  control/<hoja>.jpg       hoja colocada (rojo) sobre la referencia (azul)
  validation.json          estado y motivos por hoja
  batches/review/          lotes para ugr-control-reviewer (+ verdicts/)
  anchors/<hoja>.json      cuerpo del envío y simulación del ajuste del backend
  submit.json              resultado del simulacro o del envío real
  summary.md / summary.json
```

| Comando | Hace | Exit |
|---|---|---|
| `preflight [--network]` | dependencias, token, red | 2 falta algo imprescindible |
| `init` | crea el RUN | 2 INE inválido |
| `inventory` | hojas, marco, escala, previews | 10 sin planos |
| `inspect-merge` | incorpora lo que propone el inspector (acotado) | 0 |
| `reference` | parcelario en UTM ETRS89 | 2 sin referencia |
| `solve` | coloca cada hoja | 0 |
| `validate` | gates | 3 ninguna aceptada |
| `review-merge` | aplica vetos visuales | 0 |
| `anchors` | anclas y simulación del backend | 10 nada que anclar |
| `submit [--live]` | simulacro / envío y verificación | 4 fallo o no persistido · 5 token |
| `report`, `status` | resumen / qué falta | 0 |

Campos de una hoja en `sheets.json`: `sheet_id`, `filename`, `source` (`backend`/`folder`), `normative_document_id`, `doc_type`, `page_number`, `page` (ancho, alto en puntos, giro), `dpi`, `frame_px`, `frame_pt`, `frame_confidence`, `scale_candidates`, `scale_source` (`text_layer`, `ocr`, `series_sibling`, `inspector`), `needs_inspection`, y opcional `search_window` (UTM x0,y0,x1,y1) para acotar la búsqueda.

Espacio de coordenadas: todo se mide sobre la página **tal como se ve** (giro del PDF aplicado). Punto PDF = píxel × 72 / dpi. Es el mismo espacio de las anclas del backend.

Variables: `UGR_WORKDIR`, `NESTRA_API_BASE_URL`, `NESTRA_TOKEN` / `NESTRA_TOKEN_FILE`, `UGR_USER_AGENT`, `HTTPS_PROXY`, `SSL_CERT_FILE`.
