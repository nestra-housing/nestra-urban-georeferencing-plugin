#!/usr/bin/env python3
"""Nestra · georreferenciador de planos urbanísticos (CLI única).

  ugr.py preflight [--network]
  ugr.py init --municipality-id ID --ine 07054 --name "Santa Eulària des Riu" --workdir W
  ugr.py inventory RUN (--backend | --from-json F | --folder DIR [--match-backend]) [--only REGEX] [--limit N]
  ugr.py inspect-merge RUN
  ugr.py reference RUN [--catastro-zip Z | --geojson G] [--catastro-code C]
  ugr.py solve RUN [--only IDS] [--jobs N] [--force]
  ugr.py validate RUN
  ugr.py review-merge RUN
  ugr.py anchors RUN
  ugr.py submit RUN [--live] [--replace-existing]
  ugr.py report RUN
  ugr.py status RUN
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ugr_common as C  # noqa: E402

STAGES = ["inventory", "reference", "solve", "validate", "anchors", "submit", "report"]


def _deps() -> dict:
    out = {}
    for mod in ("numpy", "cv2"):
        try:
            out[mod] = __import__(mod).__version__
        except Exception:
            out[mod] = None
    for tool in ("pdfinfo", "pdftoppm", "pdftotext", "tesseract"):
        out[tool] = C.which(tool)
    try:
        import pyproj
        out["pyproj"] = pyproj.__version__
    except Exception:
        out["pyproj"] = None
    return out


def cmd_preflight(a) -> int:
    d = _deps()
    missing = [k for k in ("numpy", "cv2", "pdfinfo", "pdftoppm", "pdftotext") if not d[k]]
    res = {"dependencies": d, "missing_required": missing, "token_present": bool(C.load_token()), "api_base": C.api_base(),
           "notes": []}
    if not d["tesseract"]:
        res["notes"].append("sin tesseract: la escala de los cajetines sin capa de texto la leerá el subagente ugr-sheet-inspector")
    if not d["pyproj"]:
        res["notes"].append("sin pyproj: ED50 -> ETRS89 por Helmert del IGN (~1,5 m); suficiente para decidir el datum")
    if a.network:
        import ugr_reference as R
        net = {}
        for name, url in (("backend", C.api_base() + "/openapi.json"), ("catastro", R.ATOM_PROVINCE.format(p="07"))):
            try:
                net[name] = C.http_request(url, timeout=25).status
            except Exception as e:  # proxy, DNS, lista de dominios permitidos
                net[name] = f"ERROR {str(e)[:120]}"
        res["network"] = net
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return C.EXIT_INPUT if missing else C.EXIT_OK


def cmd_init(a) -> int:
    ine = str(a.ine).zfill(5)
    if not re.fullmatch(r"\d{5}", ine):
        C.die("el INE son 5 dígitos (provincia + municipio)")
    run = Path(a.workdir) / "runs" / f"{a.municipality_id or 'local'}_{C.safe_name(a.name, 40)}_{dt.date.today():%Y%m%d}"
    run.mkdir(parents=True, exist_ok=True)
    C.atomic_write_json(run / "municipality.json", {"municipality_id": a.municipality_id, "ine": ine, "name": a.name,
                                                    "created_at": C.utcnow_iso()})
    C.update_manifest(run, "init", {"municipality_id": a.municipality_id, "ine": ine})
    print(json.dumps({"run": str(run)}))
    return 0


# ----------------------------------------------------------------- inventory
def _sheet_record(run: Path, pdf_path: Path, page: int, base: dict, cfg: dict) -> dict | None:
    import cv2
    import ugr_pdf as P
    try:
        info = P.page_info(pdf_path, page)
    except Exception as e:
        return {**base, "page_number": page, "is_map": False, "skip_reason": f"pdfinfo: {e}"}
    long_mm = max(info["width_pt"], info["height_pt"]) * 25.4 / 72
    sid = base["sheet_id"] + (f"_p{page}" if info["pages"] > 1 else "")
    rec = {**base, "sheet_id": sid, "page_number": page, "page": info, "long_side_mm": round(long_mm)}
    if long_mm < cfg["inventory"]["min_long_side_mm"]:
        return {**rec, "is_map": False, "skip_reason": "página pequeña: no es un plano"}
    dpi = P.working_dpi(info, cfg["render"]["target_mm_px"], cfg["render"]["max_megapixels"])
    png = run / "render" / f"{sid}.png"
    if not png.exists():
        P.render(pdf_path, page, dpi, png)
    bgr = cv2.imread(str(png))
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    frame = P.detect_frame(gray)
    k = dpi / 72.0
    # escala: capa de texto y, si no hay, OCR de lo que queda fuera del marco (cajetín y leyenda)
    text = " ".join(w["text"] for w in P.text_words(pdf_path, page))
    scales, source = P.parse_scales(text), "text_layer"
    if not scales:
        H, W = gray.shape
        lines = []
        for x0, y0, x1, y1 in ((frame["x1"], 0, W, H), (0, frame["y1"], W, H), (0, 0, frame["x0"], H), (0, 0, W, frame["y0"])):
            if (x1 - x0) > 0.04 * W and (y1 - y0) > 0.04 * H:
                crop = P.render_crop(pdf_path, page, cfg["inventory"]["ocr_dpi"], (x0 / k, y0 / k, x1 / k, y1 / k))
                if crop is not None:
                    lines += P.ocr_lines(crop)
        scales, source = P.parse_scales(" \n ".join(lines)), "ocr"
    cands = P.rank_scales(scales, info)
    prev = run / "preview" / f"{sid}.jpg"
    prev.parent.mkdir(parents=True, exist_ok=True)
    f = 1400.0 / max(bgr.shape[:2])
    small = cv2.resize(bgr, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    cv2.rectangle(small, (int(frame["x0"] * f), int(frame["y0"] * f)), (int(frame["x1"] * f), int(frame["y1"] * f)), (0, 0, 255), 2)
    cv2.imwrite(str(prev), small, [cv2.IMWRITE_JPEG_QUALITY, 75])
    reasons = []
    if not cands:
        reasons.append("SCALE_NOT_READ")
    if frame["confidence"] < 0.6:
        reasons.append("FRAME_UNCERTAIN")
    rec.update({"is_map": True, "dpi": dpi, "frame_px": {q: int(frame[q]) for q in ("x0", "y0", "x1", "y1")},
                "frame_confidence": frame["confidence"], "frame_pt": [round(frame[q] / k, 1) for q in ("x0", "y0", "x1", "y1")],
                "scale_candidates": cands, "scale_source": source if cands else None, "scale_evidence": [s["raw"] for s in scales],
                "preview": str(prev), "needs_inspection": reasons})
    return rec


def cmd_inventory(a) -> int:
    import ugr_backend as B
    run, cfg = Path(a.run), C.load_config()
    muni = C.read_json(run / "municipality.json")
    items: list[dict] = []          # {pdf, base}
    backend_docs = None
    if a.backend or a.from_json or a.match_backend:
        if a.from_json:
            backend_docs = B.flatten_documents(C.read_json(a.from_json))
        else:
            if not muni.get("municipality_id"):
                C.die("el RUN no tiene municipality_id del backend")
            backend_docs = B.list_documents(muni["municipality_id"])
        C.atomic_write_json(run / "backend_documents.json", C.scrub_signed({"fetched_at": C.utcnow_iso(), "documents": backend_docs}))
    if a.folder:
        by_hash = {d["content_hash"]: d for d in (backend_docs or []) if d.get("content_hash")}
        for p in sorted(Path(a.folder).rglob("*.pdf")):
            sha = C.sha256_file(p)
            d = by_hash.get(sha)
            items.append({"pdf": p, "base": {"sheet_id": C.safe_name(p.stem), "filename": p.name, "source": "folder", "path": str(p),
                                             "sha256": sha, "normative_document_id": d["id"] if d else None,
                                             "doc_type": d["doc_type"] if d else None}})
    else:
        types = set(a.doc_types.split(",")) if a.doc_types else set(cfg["backend"]["sheet_doc_types"])
        for d in backend_docs or []:
            if d.get("doc_type") not in types and not (set(d.get("other_categories") or []) & types):
                continue
            dest = run / "raw" / f"{d['id']}.pdf"
            if not dest.exists():
                if not d.get("url"):
                    items.append({"pdf": None, "base": {"sheet_id": C.safe_name(Path(d["filename"]).stem), "filename": d["filename"],
                                                        "source": "backend", "normative_document_id": d["id"], "doc_type": d["doc_type"]}})
                    continue
                st = C.http_download(d["url"], dest)
                if st != 200:
                    C.log(f"no se pudo descargar {d['filename']} (HTTP {st})")
                    continue
            items.append({"pdf": dest, "base": {"sheet_id": C.safe_name(Path(d["filename"]).stem), "filename": d["filename"], "source": "backend",
                                                "path": str(dest), "sha256": C.sha256_file(dest), "normative_document_id": d["id"],
                                                "doc_type": d["doc_type"]}})
    if a.only:
        rx = re.compile(a.only, re.I)
        items = [i for i in items if rx.search(i["base"]["filename"])]
    if a.limit:
        items = items[: a.limit]
    sheets, seen = [], set()
    for it in items:
        if it["pdf"] is None:
            sheets.append({**it["base"], "is_map": False, "skip_reason": "sin URL de descarga en la respuesta del backend"})
            continue
        import ugr_pdf as P
        try:
            n = P.page_info(it["pdf"], 1)["pages"]
        except Exception as e:
            sheets.append({**it["base"], "is_map": False, "skip_reason": f"PDF ilegible: {e}"})
            continue
        for page in range(1, min(n, a.max_pages) + 1):
            rec = _sheet_record(run, it["pdf"], page, dict(it["base"]), cfg)
            while rec["sheet_id"] in seen:
                rec["sheet_id"] += "_b"
            seen.add(rec["sheet_id"])
            sheets.append(rec)
            C.log(f"{rec['sheet_id']}: {'plano' if rec.get('is_map') else 'omitido'} escalas={rec.get('scale_candidates')}")
    maps = [s for s in sheets if s.get("is_map")]
    # hojas de la misma serie (mismo prefijo y mismo papel) comparten escala: la que no se leyó se hereda
    groups: dict = {}
    for s in maps:
        key = (re.sub(r"[\d_.\-]+$", "", s["sheet_id"]), round(s["page"]["width_pt"]), round(s["page"]["height_pt"]))
        groups.setdefault(key, []).append(s)
    for grp in groups.values():
        known = {tuple(s["scale_candidates"]) for s in grp if s["scale_candidates"]}
        if len(known) == 1:
            for s in grp:
                if not s["scale_candidates"]:
                    s.update({"scale_candidates": list(next(iter(known))), "scale_source": "series_sibling",
                              "needs_inspection": [r for r in s["needs_inspection"] if r != "SCALE_NOT_READ"]})
    C.save_sheets(run, sheets)
    pend = [s for s in maps if s["needs_inspection"]]
    batches = []
    for i in range(0, len(pend), 8):
        bp = run / "batches" / "inspect" / f"b{i // 8 + 1:03d}.json"
        C.atomic_write_json(bp, {"output": str(run / "batches" / "inspect" / "verdicts" / bp.name),
                                 "sheets": [{"sheet_id": s["sheet_id"], "preview": s["preview"], "render": str(run / "render" / f"{s['sheet_id']}.png"),
                                             "page": s["page"], "dpi": s["dpi"], "frame_px": s["frame_px"], "reasons": s["needs_inspection"]}
                                            for s in pend[i:i + 8]]})
        batches.append(str(bp))
    summary = {"documents": len(items), "sheets": len(sheets), "maps": len(maps), "skipped": len(sheets) - len(maps),
               "needs_inspection": len(pend), "inspect_batches": batches,
               "without_backend_document": sum(1 for s in maps if not s.get("normative_document_id"))}
    C.update_manifest(run, "inventory", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return C.EXIT_OK if maps else C.EXIT_NOTHING


def cmd_inspect_merge(a) -> int:
    """Incorpora lo que propone ugr-sheet-inspector (escala, marco, si es un plano). El código acota."""
    run = Path(a.run)
    sheets = C.load_sheets(run)
    by_id = {s["sheet_id"]: s for s in sheets}
    applied, rejected = 0, []
    for vf in sorted((run / "batches" / "inspect" / "verdicts").glob("b*.json")):
        for v in C.read_json(vf, {}).get("verdicts", []):
            s = by_id.get(v.get("sheet_id"))
            if not s:
                rejected.append({"sheet_id": v.get("sheet_id"), "why": "hoja desconocida"})
                continue
            if v.get("is_map") is False:
                s.update({"is_map": False, "skip_reason": "inspector: " + str(v.get("reason", "no es un plano"))[:200]})
                applied += 1
                continue
            dens = [int(d) for d in v.get("scale_denominators") or [] if 100 <= int(d) <= 100000]
            if dens:
                if not v.get("scale_quote"):
                    rejected.append({"sheet_id": s["sheet_id"], "why": "escala sin cita literal"})
                else:
                    s.update({"scale_candidates": dens, "scale_source": "inspector", "scale_evidence": [str(v["scale_quote"])[:120]]})
            f = v.get("frame_px")
            if f:
                W, H = s["page"]["width_pt"] * s["dpi"] / 72, s["page"]["height_pt"] * s["dpi"] / 72
                ok = 0 <= f["x0"] < f["x1"] <= W + 2 and 0 <= f["y0"] < f["y1"] <= H + 2 and (f["x1"] - f["x0"]) * (f["y1"] - f["y0"]) >= 0.2 * W * H
                if ok:
                    s.update({"frame_px": {q: int(f[q]) for q in ("x0", "y0", "x1", "y1")}, "frame_confidence": 0.8, "frame_source": "inspector"})
                else:
                    rejected.append({"sheet_id": s["sheet_id"], "why": "marco fuera de la página o menor del 20 %"})
            if v.get("category"):
                s["category_hint"] = str(v["category"])[:40]
            s["needs_inspection"] = [r for r in s["needs_inspection"] if not ((r == "SCALE_NOT_READ" and s.get("scale_candidates")) or
                                                                              (r == "FRAME_UNCERTAIN" and s.get("frame_source") == "inspector"))]
            applied += 1
    C.save_sheets(run, sheets)
    out = {"applied": applied, "rejected": rejected}
    C.update_manifest(run, "inspect", out)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


# ----------------------------------------------------------------- reference
def cmd_reference(a) -> int:
    import ugr_reference as R
    run = Path(a.run)
    muni = C.read_json(run / "municipality.json")
    rdir = run / "reference"
    meta: dict = {}
    if a.geojson:
        ref = R.load_geojson(Path(a.geojson), a.zone)
        meta = {"provider": "geojson", "file": str(a.geojson)}
    else:
        z = a.catastro_zip
        if not z:
            d = R.download_catastro(muni["ine"], muni["name"], rdir, a.catastro_code)
            if d["status"] != "OK":
                C.update_manifest(run, "reference", d, gate=("reference", False))
                print(json.dumps(d, ensure_ascii=False, indent=2))
                return C.EXIT_INPUT
            z, meta = d["zip"], d
        ref = R.load_inspire_zip(Path(z))
        meta = {"provider": "catastro_inspire", "zip": str(z), **{k: v for k, v in meta.items() if k.startswith("catastro") or k == "matched_by"}}
    ref.save(rdir / "reference.npz")
    meta.update({"polygons": len(ref), "urban": int(ref.urban.sum()), "zone": ref.zone, "crs": f"EPSG:{25800 + ref.zone}",
                 "bbox": [round(v, 1) for v in ref.bbox]})
    C.atomic_write_json(rdir / "reference.json", meta)
    C.update_manifest(run, "reference", meta, gate=("reference", len(ref) > 0))
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    return 0 if len(ref) else C.EXIT_INPUT


# ----------------------------------------------------------------- solve
_REF = None


def _solve_one(args) -> dict:
    run, sheet = args
    global _REF
    import ugr_reference as R
    import ugr_solve as S
    if _REF is None:
        _REF = R.Reference.load(Path(run) / "reference" / "reference.npz")
    run = Path(run)
    try:
        sol = S.solve_sheet(sheet, _REF, C.load_config(), run / "render" / f"{sheet['sheet_id']}.png",
                            run / "control" / f"{sheet['sheet_id']}.jpg")
    except Exception as e:  # una hoja rota no para el municipio
        sol = {"sheet_id": sheet["sheet_id"], "status": "ERROR", "error": f"{type(e).__name__}: {e}", "tried": []}
    C.atomic_write_json(run / "solutions" / f"{sheet['sheet_id']}.json", sol)
    return {"sheet_id": sheet["sheet_id"], "status": sol["status"], "method": sol.get("method")}


def cmd_solve(a) -> int:
    run = Path(a.run)
    C.require(run / "reference" / "reference.npz", "la referencia (ejecuta `ugr.py reference`)")
    sheets = [s for s in C.load_sheets(run) if s.get("is_map")]
    if a.only:
        ids = set(a.only.split(","))
        sheets = [s for s in sheets if s["sheet_id"] in ids]
    todo = [s for s in sheets if a.force or not (run / "solutions" / f"{s['sheet_id']}.json").exists()]
    results = []
    if a.jobs > 1 and len(todo) > 1:
        import multiprocessing as mp
        with mp.Pool(a.jobs) as pool:
            for r in pool.imap_unordered(_solve_one, [(str(run), s) for s in todo]):
                C.log(f"{r['sheet_id']}: {r['status']} {r['method'] or ''}")
                results.append(r)
    else:
        for s in todo:
            r = _solve_one((str(run), s))
            C.log(f"{r['sheet_id']}: {r['status']} {r['method'] or ''}")
            results.append(r)
    counts: dict = {}
    for s in sheets:
        st = (C.read_json(run / "solutions" / f"{s['sheet_id']}.json") or {}).get("status", "PENDING")
        counts[st] = counts.get(st, 0) + 1
    out = {"sheets": len(sheets), "solved_now": len(results), "by_status": counts}
    C.update_manifest(run, "solve", out)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


# ----------------------------------------------------------------- validate
def cmd_validate(a) -> int:
    import ugr_validate as V
    run, cfg = Path(a.run), C.load_config()
    sheets = [s for s in C.load_sheets(run) if s.get("is_map")]
    verdicts, placed = [], []
    for s in sheets:
        sol = C.read_json(run / "solutions" / f"{s['sheet_id']}.json")
        if sol is None:
            continue
        v = V.evaluate(sol, s, cfg["gates"])
        verdicts.append(v)
        if v["status"] == "ACCEPTED":
            placed.append((s["sheet_id"], V.footprint(sol, s)))
    by_id = {v["sheet_id"]: v for v in verdicts}
    # una retícula «geodésica» en una serie cuyas hermanas tienen retícula de papel es sospechosa
    lat: dict = {}
    for s in sheets:
        sol = C.read_json(run / "solutions" / f"{s['sheet_id']}.json") or {}
        if sol.get("lattice"):
            lat.setdefault((round(s["page"]["width_pt"]), round(s["page"]["height_pt"])), []).append((s["sheet_id"], sol["lattice"]["verdict"], sol.get("method")))
    for grp in lat.values():
        paper = sum(1 for _, v, _ in grp if v == "PAPER_GRID")
        for sid, v, method in grp:
            if v == "GEODETIC" and method == "grid_lattice" and paper >= 2 and sid in by_id and by_id[sid]["status"] == "ACCEPTED":
                by_id[sid]["status"] = "NEEDS_REVIEW"
                by_id[sid]["reasons"].append({"code": "GRID_SUSPECT_PAPER", "detail": f"{paper} hojas del mismo formato tienen retícula de papel"})
    placed = [(sid, c) for sid, c in placed if by_id[sid]["status"] == "ACCEPTED"]
    for sa, sb, iou in V.duplicate_footprints(placed, cfg["gates"]["duplicate_footprint_iou"]):
        for sid, other in ((sa, sb), (sb, sa)):  # dos hojas distintas no pueden ocupar el mismo sitio
            by_id[sid]["status"] = "NEEDS_REVIEW"
            by_id[sid]["reasons"].append({"code": "DUPLICATE_FOOTPRINT", "detail": f"cae en el mismo sitio que {other} (solape {iou:.0%})"})
    acc = [v for v in verdicts if v["status"] == "ACCEPTED"]
    batches = []
    for i in range(0, len(acc), 6):
        bp = run / "batches" / "review" / f"b{i // 6 + 1:03d}.json"
        C.atomic_write_json(bp, {"output": str(run / "batches" / "review" / "verdicts" / bp.name),
                                 "sheets": [{"sheet_id": v["sheet_id"], "control": str(run / "control" / f"{v['sheet_id']}.jpg"),
                                             "preview": str(run / "preview" / f"{v['sheet_id']}.jpg"), "checks": v["checks"]} for v in acc[i:i + 6]]})
        batches.append(str(bp))
    counts = {k: sum(1 for v in verdicts if v["status"] == k) for k in ("ACCEPTED", "NEEDS_REVIEW", "REJECTED")}
    C.atomic_write_json(run / "validation.json", {"validated_at": C.utcnow_iso(), "counts": counts, "sheets": verdicts})
    out = {**counts, "review_batches": batches}
    C.update_manifest(run, "validate", out, gate=("validation", counts["ACCEPTED"] > 0))
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return C.EXIT_OK if counts["ACCEPTED"] else C.EXIT_GATE


def cmd_review_merge(a) -> int:
    """Veto visual de ugr-control-reviewer: solo puede bajar ACCEPTED a NEEDS_REVIEW, nunca subir."""
    run = Path(a.run)
    val = C.read_json(run / "validation.json")
    by_id = {v["sheet_id"]: v for v in val["sheets"]}
    vetoed, seen = [], set()
    for vf in sorted((run / "batches" / "review" / "verdicts").glob("b*.json")):
        for v in C.read_json(vf, {}).get("verdicts", []):
            s = by_id.get(v.get("sheet_id"))
            if not s:
                continue
            seen.add(s["sheet_id"])
            if v.get("verdict") != "CONSISTENT" and s["status"] == "ACCEPTED":
                s["status"] = "NEEDS_REVIEW"
                s["reasons"].append({"code": "VISUAL_VETO", "detail": str(v.get("observation", ""))[:300]})
                vetoed.append(s["sheet_id"])
            s["visual_review"] = {"verdict": v.get("verdict"), "observation": str(v.get("observation", ""))[:300]}
    pending = [sid for sid, v in by_id.items() if v["status"] == "ACCEPTED" and sid not in seen]
    val["counts"] = {k: sum(1 for v in val["sheets"] if v["status"] == k) for k in ("ACCEPTED", "NEEDS_REVIEW", "REJECTED")}
    C.atomic_write_json(run / "validation.json", val)
    out = {"vetoed": vetoed, "accepted_without_visual_review": pending, **val["counts"]}
    C.update_manifest(run, "review", out, gate=("visual_review", not pending))
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


# ----------------------------------------------------------------- anchors + submit
def cmd_anchors(a) -> int:
    import ugr_validate as V
    run, cfg = Path(a.run), C.load_config()
    g = cfg["gates"]
    val = C.read_json(run / "validation.json")
    C.require(run / "validation.json", "validation.json")
    sheets = {s["sheet_id"]: s for s in C.load_sheets(run)}
    out = []
    for v in val["sheets"]:
        if v["status"] != "ACCEPTED":
            continue
        s = sheets[v["sheet_id"]]
        sol = C.read_json(run / "solutions" / f"{s['sheet_id']}.json")
        p = V.build_anchors(sol, s, g)
        p.update({"normative_document_id": s.get("normative_document_id"), "page": s["page_number"], "method": sol["method"],
                  "doc_type": s.get("doc_type")})
        limit = g["backend_tolerance_paper_mm"] * g["backend_safety"]
        worst = p["backend_fit"]["affine_max_paper_mm"] if p["use_affine"] else p["backend_fit"]["three_param_max_paper_mm"]
        p["within_backend_tolerance"] = bool(worst <= limit)
        C.atomic_write_json(run / "anchors" / f"{s['sheet_id']}.json", p)
        out.append({"sheet_id": s["sheet_id"], "use_affine": p["use_affine"], "three_param_mm": round(p["backend_fit"]["three_param_max_paper_mm"], 3),
                    "has_backend_document": bool(p["normative_document_id"]), "within_backend_tolerance": p["within_backend_tolerance"]})
    C.update_manifest(run, "anchors", {"payloads": len(out)})
    print(json.dumps({"payloads": len(out), "sheets": out}, ensure_ascii=False, indent=2))
    return C.EXIT_OK if out else C.EXIT_NOTHING


def _corner_gap_m(ours: list, theirs: list) -> float:
    import numpy as np
    import ugr_geo as geo
    o, t = np.array(ours, float), np.array(theirs, float)
    z = geo.utm_zone_for(float(o[:, 0].mean()), float(o[:, 1].mean()))
    eo, no = geo.geo_to_utm(o[:, 0], o[:, 1], z)
    et, nt = geo.geo_to_utm(t[:, 0], t[:, 1], z)
    return float(np.hypot(eo - et, no - nt).max())


def cmd_submit(a) -> int:
    import ugr_backend as B
    run, cfg = Path(a.run), C.load_config()
    muni = C.read_json(run / "municipality.json")
    mid = muni.get("municipality_id")
    if not mid:
        C.die("RUN local sin municipality_id: no se puede enviar")
    payloads = [C.read_json(p) for p in sorted((run / "anchors").glob("*.json"))]
    if not payloads:
        C.die("no hay anclas (ejecuta validate y anchors)", C.EXIT_NOTHING)
    val = {v["sheet_id"]: v for v in C.read_json(run / "validation.json")["sheets"]}
    grid = B.grid_distribution(mid)
    prev = {r["sheet_id"]: r for r in (C.read_json(run / "submit.json", {}) or {}).get("results", [])}
    results, tol = [], cfg["backend"]["verify_tolerance_m"]
    for p in payloads:
        sid, doc = p["sheet_id"], p.get("normative_document_id")
        r = {"sheet_id": sid, "normative_document_id": doc, "page": p["page"]}
        if val.get(sid, {}).get("status") != "ACCEPTED":
            r["action"] = "SKIP_NOT_ACCEPTED"
        elif not doc:
            r["action"] = "SKIP_NO_BACKEND_DOCUMENT"
        elif not p["within_backend_tolerance"]:
            r["action"] = "SKIP_BACKEND_TOLERANCE"
        else:
            cell = (grid or {}).get("cells", {}).get(doc)
            in_grid = bool(cell) and str((grid or {}).get("status", "")).upper() == "CONFIRMED" and p["page"] == 1
            r["route"] = "anchored_grid" if in_grid else "georeferenced_page"
            ours_before = prev.get(sid, {}).get("action") == "SUBMITTED"
            if in_grid:
                existing = cell.get("anchor_points") or []
                r["existing"] = {"anchors": len(existing), "tier": cell.get("confidence_tier")}
                human = bool(existing) and not ours_before
                if p["use_affine"]:
                    r["action"] = "SKIP_GRID_NEEDS_ROTATION"   # la rejilla ajusta sin giro
            else:
                st = B.page_state(mid, doc, p["page"])
                existing = (st or {}).get("anchors") or []
                r["existing"] = {"anchors": len(existing)}
                human = bool(existing) and not all(str(x.get("label") or "").startswith("auto:") for x in existing)
                if st and st.get("corners"):
                    r["existing"]["corner_gap_m"] = round(_corner_gap_m(p["corners_lonlat"], st["corners"]), 2)
            if "action" not in r:
                if human and not a.replace_existing:
                    r["action"] = "SKIP_ANCHORED_BY_PERSON"   # nunca se pisa un anclaje hecho a mano
                elif not a.live:
                    r["action"] = "WOULD_SUBMIT"
                else:
                    resp = B.submit_grid(mid, doc, p) if in_grid else B.submit_page(mid, doc, p["page"], p)
                    r["http"] = resp.status
                    if resp.status in (200, 201):
                        body = C.scrub_signed(resp.json())
                        r["action"] = "SUBMITTED"
                        r["response"] = {k: body.get(k) for k in ("transform", "confidence_tier", "implied_scale_denominator", "corners", "propagation") if k in body}
                        if not in_grid and body.get("corners"):
                            gap = _corner_gap_m(p["corners_lonlat"], body["corners"])
                            r["verify"] = {"corner_gap_m": round(gap, 2), "ok": gap <= tol}
                    else:
                        r["action"] = "FAILED"
                        r["error"] = resp.body[:400].decode("utf-8", "replace")
        results.append(r)
        C.event(run, "submit", **{k: r.get(k) for k in ("sheet_id", "action", "route", "http")})
    counts: dict = {}
    for r in results:
        counts[r["action"]] = counts.get(r["action"], 0) + 1
    C.atomic_write_json(run / "submit.json", {"at": C.utcnow_iso(), "live": bool(a.live), "counts": counts, "results": results})
    bad = [r for r in results if r["action"] == "FAILED" or (r.get("verify") and not r["verify"]["ok"])]
    C.update_manifest(run, "submit", {"live": bool(a.live), "counts": counts}, gate=("persistence", not bad) if a.live else None)
    print(json.dumps({"live": bool(a.live), "counts": counts, "problems": [r["sheet_id"] for r in bad]}, ensure_ascii=False, indent=2))
    return C.EXIT_PERSIST if bad else C.EXIT_OK


# ----------------------------------------------------------------- report / status
def cmd_report(a) -> int:
    run = Path(a.run)
    muni = C.read_json(run / "municipality.json")
    sheets = C.load_sheets(run)
    val = C.read_json(run / "validation.json", {"sheets": [], "counts": {}})
    sub = C.read_json(run / "submit.json", {"results": [], "counts": {}, "live": False})
    sols = {s["sheet_id"]: C.read_json(run / "solutions" / f"{s['sheet_id']}.json") for s in sheets if s.get("is_map")}
    rows = []
    subm = {r["sheet_id"]: r for r in sub["results"]}
    for v in val["sheets"]:
        sol = sols.get(v["sheet_id"]) or {}
        rows.append({"sheet_id": v["sheet_id"], "status": v["status"], "method": sol.get("method"),
                     "scale": round(sol["implied_denominator"]) if sol.get("implied_denominator") else None,
                     "residual_mm": v["checks"].get("residual_max_paper_mm"), "reasons": [r["code"] for r in v["reasons"]],
                     "backend": subm.get(v["sheet_id"], {}).get("action")})
    summary = {"municipality": muni, "generated_at": C.utcnow_iso(), "sheets_total": len(sheets), "maps": len(sols),
               "validation": val.get("counts"), "submit": {"live": sub.get("live"), "counts": sub.get("counts")}, "sheets": rows}
    C.atomic_write_json(run / "summary.json", summary)
    md = [f"# Georreferenciación · {muni['name']} ({muni['ine']})", "",
          f"- Planos: {len(sols)} de {len(sheets)} páginas · aceptados {val.get('counts', {}).get('ACCEPTED', 0)} · "
          f"a revisar {val.get('counts', {}).get('NEEDS_REVIEW', 0)} · rechazados {val.get('counts', {}).get('REJECTED', 0)}",
          f"- Backend ({'envío real' if sub.get('live') else 'sin envío real'}): {json.dumps(sub.get('counts') or {}, ensure_ascii=False)}", "",
          "| Hoja | Estado | Método | Escala ajustada | Residuo (mm papel) | Motivos | Backend |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        res = f"{r['residual_mm']:.2f}" if isinstance(r["residual_mm"], (int, float)) else "–"
        md.append(f"| {r['sheet_id']} | {r['status']} | {r['method'] or '–'} | {('1:' + str(r['scale'])) if r['scale'] else '–'} | {res} | "
                  f"{', '.join(r['reasons']) or '–'} | {r['backend'] or '–'} |")
    C.atomic_write_text(run / "summary.md", "\n".join(md) + "\n")
    C.update_manifest(run, "report", {"rows": len(rows)})
    print(json.dumps({"summary": str(run / "summary.md"), "validation": val.get("counts"), "submit": sub.get("counts")}, ensure_ascii=False, indent=2))
    return 0


def cmd_status(a) -> int:
    m = C.load_manifest(a.run)
    done = [s for s in STAGES if s in m.get("stages", {})]
    nxt = next((s for s in STAGES if s not in done), None)
    print(json.dumps({"run": str(a.run), "done": done, "next": nxt, "gates": m.get("gates", {}),
                      "stages": {k: {kk: vv for kk, vv in v.items() if kk != "sheets"} for k, v in m.get("stages", {}).items()}},
                     ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="ugr.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preflight"); p.add_argument("--network", action="store_true"); p.set_defaults(fn=cmd_preflight)
    p = sub.add_parser("init"); p.add_argument("--municipality-id", type=int); p.add_argument("--ine", required=True)
    p.add_argument("--name", required=True); p.add_argument("--workdir", default=os.environ.get("UGR_WORKDIR", "./ugr_work")); p.set_defaults(fn=cmd_init)
    p = sub.add_parser("inventory"); p.add_argument("run"); p.add_argument("--backend", action="store_true"); p.add_argument("--from-json")
    p.add_argument("--folder"); p.add_argument("--match-backend", action="store_true"); p.add_argument("--doc-types"); p.add_argument("--only")
    p.add_argument("--limit", type=int); p.add_argument("--max-pages", type=int, default=40); p.set_defaults(fn=cmd_inventory)
    p = sub.add_parser("inspect-merge"); p.add_argument("run"); p.set_defaults(fn=cmd_inspect_merge)
    p = sub.add_parser("reference"); p.add_argument("run"); p.add_argument("--catastro-zip"); p.add_argument("--geojson")
    p.add_argument("--catastro-code"); p.add_argument("--zone", type=int); p.set_defaults(fn=cmd_reference)
    p = sub.add_parser("solve"); p.add_argument("run"); p.add_argument("--only"); p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--force", action="store_true"); p.set_defaults(fn=cmd_solve)
    p = sub.add_parser("validate"); p.add_argument("run"); p.set_defaults(fn=cmd_validate)
    p = sub.add_parser("review-merge"); p.add_argument("run"); p.set_defaults(fn=cmd_review_merge)
    p = sub.add_parser("anchors"); p.add_argument("run"); p.set_defaults(fn=cmd_anchors)
    p = sub.add_parser("submit"); p.add_argument("run"); p.add_argument("--live", action="store_true")
    p.add_argument("--replace-existing", action="store_true"); p.set_defaults(fn=cmd_submit)
    p = sub.add_parser("report"); p.add_argument("run"); p.set_defaults(fn=cmd_report)
    p = sub.add_parser("status"); p.add_argument("run"); p.set_defaults(fn=cmd_status)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
