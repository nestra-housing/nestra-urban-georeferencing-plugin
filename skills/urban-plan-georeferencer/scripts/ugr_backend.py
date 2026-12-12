#!/usr/bin/env python3
"""Backend de Nestra por REST: documentos del municipio, estado del anclaje y envío de anclas.

Rutas (config/pipeline.json -> backend.routes):
  GET  /api/municipalities/{id}/normatives
  GET  /api/municipalities/{id}/urban-plan-grid-distribution
  PUT  /api/municipalities/{id}/urban-plan-grid-distribution/urban-plan-documents/{doc}/anchor-points
  GET  /api/municipalities/{id}/georeferenced-pages/{doc}?page=N
  PUT  /api/municipalities/{id}/georeferenced-pages/{doc}/anchor-points?page=N
"""
from __future__ import annotations

from typing import Any

from ugr_common import api, load_config, unwrap_mcp

URL_KEYS = ("public_gcs_path", "download_url", "signed_url", "file_url", "url")


def flatten_documents(payload: Any) -> list[dict]:
    """Documentos de la respuesta de normativas (lista de colecciones con documents[], o lista plana)."""
    payload = unwrap_mcp(payload)
    cols = payload if isinstance(payload, list) else (payload.get("normatives") or payload.get("items") or [payload])
    out = []
    for col in cols:
        docs = col.get("documents") if isinstance(col, dict) and "documents" in col else [col]
        for d in docs or []:
            if not isinstance(d, dict) or not d.get("id"):
                continue
            url = next((d[k] for k in URL_KEYS if isinstance(d.get(k), str) and d[k].startswith("http")), None)
            out.append({"id": str(d["id"]), "filename": d.get("filename") or d.get("name") or str(d["id"]),
                        "doc_type": d.get("doc_type"), "other_categories": d.get("other_categories") or [],
                        "content_hash": (d.get("content_hash") or "").lower() or None, "url": url})
    return out


def list_documents(municipality_id: int) -> list[dict]:
    r = api("GET", load_config()["backend"]["routes"]["normatives"].format(mid=municipality_id))
    if r.status != 200:
        raise RuntimeError(f"GET normatives -> HTTP {r.status}: {r.body[:200]!r}")
    return flatten_documents(r.json())


def grid_distribution(municipality_id: int) -> dict | None:
    """Rejilla de planos del municipio: estado y celdas por documento. None si no existe."""
    r = api("GET", load_config()["backend"]["routes"]["grid"].format(mid=municipality_id))
    if r.status == 404:
        return None
    if r.status != 200:
        raise RuntimeError(f"GET grid distribution -> HTTP {r.status}")
    d = r.json()
    cells = {}
    for c in (d.get("grid_cells") or []) + (d.get("anchored_cells") or []):
        cur = cells.get(str(c["normative_document_id"]))
        if cur is None or len(c.get("anchor_points") or []) > len(cur.get("anchor_points") or []):
            cells[str(c["normative_document_id"])] = c
    return {"id": d.get("id"), "status": d.get("status"), "anchoring_status": d.get("anchoring_status"), "cells": cells}


def page_state(municipality_id: int, doc_id: str, page: int) -> dict | None:
    r = api("GET", load_config()["backend"]["routes"]["page"].format(mid=municipality_id, doc=doc_id) + f"?page={page}")
    if r.status == 404:
        return None
    if r.status != 200:
        raise RuntimeError(f"GET georeferenced page -> HTTP {r.status}")
    return r.json()


def submit_page(municipality_id: int, doc_id: str, page: int, payload: dict):
    body = {"points": payload["points"], "map_frame": payload["map_frame"],
            "map_scale_denominator": payload["map_scale_denominator"], "use_affine": payload["use_affine"]}
    return api("PUT", load_config()["backend"]["routes"]["page_anchors"].format(mid=municipality_id, doc=doc_id) + f"?page={page}", body)


def submit_grid(municipality_id: int, doc_id: str, payload: dict):
    body = {"points": [{k: p[k] for k in ("pixel_x", "pixel_y", "lat", "lon")} for p in payload["points"]],
            "map_frame": payload["map_frame"], "is_map_frame_base": False}
    return api("PUT", load_config()["backend"]["routes"]["grid_anchors"].format(mid=municipality_id, doc=doc_id), body)
