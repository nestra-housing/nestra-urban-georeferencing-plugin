#!/usr/bin/env python3
"""Backend de Nestra, siempre por MCP.

Los scripts no hablan con el backend ni manejan credenciales: la sesión autenticada es la
del conector, y solo el agente puede usarla. El reparto es:

  - el agente llama a la tool y guarda la respuesta TAL CUAL en el fichero que se le indica;
  - los scripts preparan los argumentos de cada llamada y comprueban cada respuesta.

Tools (servidor MCP `nestra`):
  get_plan_sheets(municipality_id, categories?, limit?, offset?)
      hojas de planos subidas, con URL firmada de descarga, hash, ruta y anclajes que ya tienen
  submit_sheet_anchors(municipality_id, sheets[1..10], dry_run?, replace_manual?)
      guarda las anclas; el backend elige la ruta (rejilla, alturas o página suelta)
"""
from __future__ import annotations

from pathlib import Path

from ugr_common import read_json, unwrap_mcp

TOOL_LIST = "get_plan_sheets"
TOOL_SUBMIT = "submit_sheet_anchors"
MAX_SHEETS_PER_CALL = 10          # límites del contrato del backend (core/schemas/sheet_anchoring.py)
MIN_POINTS, MAX_POINTS = 4, 12
PAGE_SIZE = 25


def pages_dir(run: Path | str) -> Path:
    return Path(run) / "mcp" / "plan_sheets"


def load_plan_sheets(run: Path | str) -> dict:
    """Junta las respuestas de get_plan_sheets guardadas en RUN/mcp/plan_sheets/*.json."""
    sheets: dict[str, dict] = {}
    covered: list[tuple[int, int]] = []
    total = distribution = municipality_id = None
    bad = []
    for f in sorted(pages_dir(run).glob("*.json")):
        try:
            raw = unwrap_mcp(read_json(f))
        except ValueError:
            bad.append(f.name)
            continue
        if not isinstance(raw, dict) or not isinstance(raw.get("sheets"), list) or "total" not in raw:
            bad.append(f.name)
            continue
        total, distribution = int(raw["total"]), raw.get("distribution")
        municipality_id = raw.get("municipality_id", municipality_id)
        off = int(raw.get("offset", 0))
        covered.append((off, off + len(raw["sheets"])))
        for s in raw["sheets"]:
            if isinstance(s, dict) and s.get("normative_document_id"):
                sheets[str(s["normative_document_id"])] = s
    return {"sheets": list(sheets.values()), "total": total, "distribution": distribution,
            "municipality_id": municipality_id, "covered": sorted(covered), "unreadable": bad}


def next_offset(state: dict) -> int | None:
    """Primer desplazamiento que falta por leer; None cuando el listado está completo."""
    if state["total"] is None:
        return 0
    pos = 0
    for a, b in state["covered"]:
        if a > pos:
            break
        pos = max(pos, b)
    return None if pos >= state["total"] else pos


def list_call(run: Path | str, municipality_id: int, offset: int, categories: list[str] | None = None) -> dict:
    args: dict = {"municipality_id": int(municipality_id), "limit": PAGE_SIZE, "offset": int(offset)}
    if categories:
        args["categories"] = sorted(categories)
    return {"tool": TOOL_LIST, "args": args, "save_response_to": str(pages_dir(run) / f"p{offset:05d}.json")}


def sheet_categories(sheet: dict) -> list[str]:
    return [c for c in [sheet.get("doc_type"), *(sheet.get("other_categories") or [])] if c]


def placement_for(sheet: dict, page: int) -> dict | None:
    return next((p for p in (sheet.get("placements") or []) if int(p.get("page", 0)) == int(page)), None)


def sheet_args(payload: dict, content_hash: str) -> dict:
    """Una hoja tal como la espera submit_sheet_anchors (sin nada que no esté en su contrato)."""
    points = [{k: p[k] for k in ("pixel_x", "pixel_y", "lat", "lon")} for p in payload["points"]]
    if not MIN_POINTS <= len(points) <= MAX_POINTS:
        raise ValueError(f"{payload['sheet_id']}: {len(points)} anclas (el backend admite de {MIN_POINTS} a {MAX_POINTS})")
    if len(content_hash or "") != 64:
        raise ValueError(f"{payload['sheet_id']}: falta el sha256 del PDF")
    out = {"normative_document_id": payload["normative_document_id"], "page": int(payload["page"]), "content_hash": content_hash,
           "points": points, "map_frame": payload["map_frame"], "use_affine": bool(payload["use_affine"]),
           "method": str(payload["method"])[:64]}
    if payload.get("map_scale_denominator"):
        out["map_scale_denominator"] = int(payload["map_scale_denominator"])
    return out


def submit_calls(run: Path | str, municipality_id: int, sheets: list[dict], dry_run: bool, replace_manual: bool) -> list[dict]:
    """Parte las hojas en llamadas de 10 y dice dónde guardar cada respuesta."""
    base = Path(run) / "mcp" / "submit" / ("dry" if dry_run else "live")
    calls = []
    for i in range(0, len(sheets), MAX_SHEETS_PER_CALL):
        n = i // MAX_SHEETS_PER_CALL + 1
        calls.append({"tool": TOOL_SUBMIT,
                      "args": {"municipality_id": int(municipality_id), "sheets": sheets[i:i + MAX_SHEETS_PER_CALL],
                               "dry_run": bool(dry_run), "replace_manual": bool(replace_manual)},
                      "call_file": str(base / f"c{n:03d}.call.json"), "save_response_to": str(base / f"c{n:03d}.response.json")})
    return calls


def read_submit_response(path: Path | str) -> list[dict] | None:
    """Resultados por hoja de una respuesta guardada; None si aún no está o no tiene la forma esperada."""
    p = Path(path)
    if not p.exists():
        return None
    try:
        raw = unwrap_mcp(read_json(p))
    except ValueError:
        return None
    return raw["sheets"] if isinstance(raw, dict) and isinstance(raw.get("sheets"), list) else None
