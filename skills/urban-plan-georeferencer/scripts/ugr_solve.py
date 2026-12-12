#!/usr/bin/env python3
"""Escalera de métodos para colocar UNA hoja y dejar su solución con puntos de control.

  1. retícula geodésica impresa (cruces en coordenadas redondas): escala y giro exactos;
     la referencia solo decide qué nudo es cuál, y el propio redondeo valida el encaje;
  2. encaje contra la referencia (Catastro u otra capa): búsqueda de posición, escala y
     giro, y ajuste por teselas (puntos de control reales, con residuos).

Una retícula que no cae en coordenadas redondas es de papel (rejilla de la lámina) y no
se usa. La solución lleva siempre las métricas con las que `validate` decide.
"""
from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np

import ugr_geo as geo
import ugr_grid as grid
import ugr_match as match
import ugr_pdf as pdf


def nominal_A(m_per_px: float, rot_deg: float, frame: dict) -> np.ndarray:
    """Semejanza píxel -> metros locales con el centro del marco en (0, 0)."""
    a, b = m_per_px * math.cos(math.radians(rot_deg)), m_per_px * math.sin(math.radians(rot_deg))
    A = np.array([[a, b, 0.0], [b, -a, 0.0]])
    c = np.array([(frame["x0"] + frame["x1"]) / 2.0, (frame["y0"] + frame["y1"]) / 2.0])
    A[:, 2] = -(A[:, :2] @ c)
    return A


def _levels(coarse: float, fine: float) -> list[float]:
    out = [coarse]
    while out[-1] / 2.5 > fine * 1.2:
        out.append(out[-1] / 2.5)
    if out[-1] > fine * 1.01:
        out.append(fine)
    return out


def _window(ref, sheet: dict, cfg: dict) -> tuple:
    if sheet.get("search_window"):
        return tuple(sheet["search_window"])
    m = cfg["search"]["margin_m"]
    b = ref.bbox
    return (b[0] - m, b[1] - m, b[2] + m, b[3] + m)


def _coarse_res(window: tuple, den: float, cfg: dict) -> float:
    area = (window[2] - window[0]) * (window[3] - window[1])
    return max(den * cfg["search"]["coarse_mm_px"] / 1000.0, math.sqrt(area / (cfg["search"]["max_ref_megapixels"] * 1e6)))


def _tile_fit(mt: match.Matcher, A: np.ndarray, den: float, cfg: dict) -> dict | None:
    """Ajuste por teselas: cada tesela se encaja sola y da un punto de control; una semejanza
    robusta (RANSAC) sobre ellos corrige escala, giro y posición. Dos pasadas."""
    t = cfg["tiles"]
    fine = den * t["fine_mm_px"] / 1000.0
    thr_m = den * t["inlier_mm"] / 1000.0
    pts, inl = [], None
    for k, (nx, ny, rad_mm) in enumerate(t["passes"]):
        need = t["min_inliers_first"] if k == 0 else t["min_inliers"]
        pts = mt.tiles(A, fine, nx, ny, den * rad_mm / 1000.0, prior=t["center_prior"])
        good = [p for p in pts if p["score"] >= t["min_score"]]
        if len(good) < need:
            return None
        P = np.array([p["px"] for p in good])
        U = np.array([p["utm"] for p in good])
        A2, inl = geo.ransac(geo.fit_similarity, P, U, thr_m, min_n=3)
        if A2 is None or inl.sum() < need:
            return None
        A, pts = A2, good
    P = np.array([p["px"] for p in pts])
    U = np.array([p["utm"] for p in pts])
    res = geo.residuals(A, P, U)
    for p, r, i in zip(pts, res, inl):
        p["residual_m"], p["inlier"] = float(r), bool(i)
    return {"A": A, "points": pts, "inliers": int(inl.sum()), "n": len(pts)}


def _holdout(points: list[dict], den: float) -> dict | None:
    """Validación cruzada: se ajusta con media hoja (damero) y se mide en la otra media."""
    inl = [p for p in points if p.get("inlier")]
    a = [p for p in inl if (p["tile"][0] + p["tile"][1]) % 2 == 0]
    b = [p for p in inl if (p["tile"][0] + p["tile"][1]) % 2 == 1]
    if len(a) < 3 or len(b) < 3:
        return None
    worst = 0.0
    for fit, test in ((a, b), (b, a)):
        A = geo.fit_similarity([p["px"] for p in fit], [p["utm"] for p in fit])
        worst = max(worst, float(geo.residuals(A, [p["px"] for p in test], [p["utm"] for p in test]).max()))
    return {"max_m": worst, "max_paper_mm": worst / den * 1000.0, "fit_n": len(a), "test_n": len(b)}


def _spread(points: list[dict], frame: dict) -> list[float]:
    P = np.array([p["px"] for p in points if p.get("inlier", True)])
    if len(P) < 2:
        return [0.0, 0.0]
    return [float((P[:, 0].max() - P[:, 0].min()) / (frame["x1"] - frame["x0"])),
            float((P[:, 1].max() - P[:, 1].min()) / (frame["y1"] - frame["y0"]))]


def solve_lattice(mt, lat: dict, denominators: list[int], window: tuple, zone: int, cfg: dict) -> dict:
    """Método 1. Devuelve {'status': 'OK', ...} o por qué no vale la retícula."""
    hyps, seen = [], set()
    for h in grid.interval_hypotheses(lat["spacing_mm"], denominators, cfg["lattice"]["scale_tolerance"]):
        if h["interval_m"] not in seen:
            seen.add(h["interval_m"])
            hyps.append(h)
    if not hyps:
        return {"status": "NO_ROUND_INTERVAL", "spacing_mm": lat["spacing_mm"]}
    tried, best = [], None
    for h in hyps:
        den, I = h["true_denominator"], float(h["interval_m"])
        A = grid.lattice_similarity(lat, I)
        cands = mt.locate(A, window, _levels(_coarse_res(window, den, cfg), den * cfg["tiles"]["fine_mm_px"] / 1000.0),
                          cfg["search"]["top_k"])
        if not cands:
            continue
        c = cands[0]
        ratio = c["score"] / cands[1]["score"] if len(cands) > 1 and cands[1]["score"] > 0 else None
        # ¿caen los nudos en coordenadas redondas? (en ETRS89 o en ED50)
        e2 = geo.ed50_utm_to_etrs89_utm(c["tE"], c["tN"], zone)
        shifts = {"ETRS89": (0.0, 0.0), "ED50": (float(e2[0]) - c["tE"], float(e2[1]) - c["tN"])}
        tol = min(I / 8.0, max(cfg["lattice"]["snap_min_m"], den * cfg["lattice"]["snap_paper_mm"] / 1000.0))
        snaps = {}
        for datum, (sE, sN) in shifts.items():
            rE = (c["tE"] - sE + I / 2) % I - I / 2
            rN = (c["tN"] - sN + I / 2) % I - I / 2
            snaps[datum] = {"residual_m": [rE, rN], "norm_m": math.hypot(rE, rN), "shift_m": [sE, sN]}
        datum = min(snaps, key=lambda d: snaps[d]["norm_m"])
        rec = {"interval_m": I, "denominator": den, "score": c["score"], "ratio": ratio, "snaps": snaps,
               "datum": datum, "snap_ok": snaps[datum]["norm_m"] <= tol, "snap_tol_m": tol, "tE": c["tE"], "tN": c["tN"]}
        tried.append(rec)
        if rec["snap_ok"] and (best is None or rec["score"] > best["score"]):
            best = rec
    if best is None:
        return {"status": "PAPER_GRID", "tried": tried}
    I, den, datum = best["interval_m"], best["denominator"], best["datum"]
    sE, sN = best["snaps"][datum]["shift_m"]
    E0, N0 = round((best["tE"] - sE) / I) * I, round((best["tN"] - sN) / I) * I   # nudo (0,0), en el datum del plano
    ij = np.array(lat["nodes_ij"], float)
    Ud = np.c_[E0 + ij[:, 0] * I, N0 - ij[:, 1] * I]
    if datum == "ED50":
        e, n = geo.ed50_utm_to_etrs89_utm(Ud[:, 0], Ud[:, 1], zone)
        U = np.c_[e, n]
    else:
        U = Ud
    P = np.array(lat["nodes_px"], float)
    A = geo.fit_similarity(P, U)
    res = geo.residuals(A, P, U)
    points = [{"kind": "grid_node", "px": p.tolist(), "utm": u.tolist(), "map_coords": d.tolist(), "residual_m": float(x), "inlier": True}
              for p, u, d, x in zip(P, U, Ud, res)]
    return {"status": "OK", "method": "grid_lattice", "A": A, "points": points, "denominator": den, "datum": datum,
            "interval_m": I, "match": best, "tried": tried}


def solve_reference(mt, frame: dict, denominators: list[int], window: tuple, mm_px: float, cfg: dict) -> dict:
    """Método 2. Posición, escala y giro por correlación, y ajuste por teselas."""
    s = cfg["search"]
    cands = []
    for den in denominators[: s["max_denominators"]]:
        rc = _coarse_res(window, den, cfg)
        for f in s["scale_factors"]:
            for rot in s["rotations_deg"]:
                A = nominal_A(den * f * mm_px / 1000.0, rot, frame)
                for c in mt.coarse(A, window, rc, top_k=2):
                    cands.append({**c, "den": den, "factor": f, "rot": rot})
    if not cands:
        return {"status": "NO_CANDIDATES"}
    cands.sort(key=lambda c: -c["score"])
    picked: list[dict] = []
    for c in cands:  # posiciones distintas, la mejor hipótesis de cada una
        if all(math.hypot(c["tE"] - p["tE"], c["tN"] - p["tN"]) > 3 * c["res"] for p in picked):
            picked.append(c)
        if len(picked) >= s["top_k"]:
            break
    results = []
    for c in picked:
        den = c["den"]
        # en cada posición, la escala y el giro se vuelven a decidir a media resolución y con paso fino
        mid, fine, hyps = den * s["mid_mm_px"] / 1000.0, den * cfg["tiles"]["fine_mm_px"] / 1000.0, []
        for f in s["fine_scale_factors"]:
            for rot in s["fine_rotations_deg"]:
                A = nominal_A(den * f * mm_px / 1000.0, rot, frame)
                r = mt.refine(A, c["tE"], c["tN"], mid, radius_m=3.0 * c["res"])
                if r is not None:
                    hyps.append({**r, "factor": f, "rot": rot})
        hyps.sort(key=lambda h: -h["score"])
        hyp = cur = None
        for h in hyps[:3]:  # las tres mejores se deciden a resolución fina
            A = nominal_A(den * h["factor"] * mm_px / 1000.0, h["rot"], frame)
            r = mt.refine(A, h["tE"], h["tN"], fine, radius_m=3.0 * mid)
            if r is not None and (cur is None or r["score"] > cur["score"]):
                hyp, cur = h, r
        if hyp is None:
            continue
        A = nominal_A(den * hyp["factor"] * mm_px / 1000.0, hyp["rot"], frame)
        A_utm = A.copy()
        A_utm[:, 2] += (cur["tE"], cur["tN"])
        fit = _tile_fit(mt, A_utm, den, cfg)
        results.append({"cand": {"score": c["score"], "den": den, "factor": hyp["factor"], "rot": hyp["rot"], "mid_score": hyp["score"]},
                        "fine_score": cur["score"], "fit": fit, "inliers": fit["inliers"] if fit else 0})
    results.sort(key=lambda r: (-r["inliers"], -r["fine_score"]))
    summary = [{"coarse": r["cand"], "fine_score": r["fine_score"], "inliers": r["inliers"]} for r in results]
    if not results or results[0]["fit"] is None:
        return {"status": "NO_TILE_FIT", "candidates": summary}
    best = results[0]
    # ¿hay OTRA posición que también encaje? (la misma alcanzada desde otro candidato no cuenta)
    centre = np.array([(frame["x0"] + frame["x1"]) / 2.0, (frame["y0"] + frame["y1"]) / 2.0])
    here = geo.apply(best["fit"]["A"], centre)[0]
    far = best["cand"]["den"] * 20.0 / 1000.0
    runner = max([r["inliers"] for r in results[1:] if r["fit"] is not None
                  and np.hypot(*(geo.apply(r["fit"]["A"], centre)[0] - here)) > far] or [0])
    pts = [{"kind": "tile", **p} for p in best["fit"]["points"]]
    return {"status": "OK", "method": "reference_match", "A": best["fit"]["A"], "points": pts, "denominator": best["cand"]["den"],
            "datum": "ETRS89", "match": {"score": best["fine_score"], "coarse": best["cand"], "runner_up_inliers": runner},
            "candidates": summary}


def control_image(mt, ref, A: np.ndarray, den: float, out: Path, anchors_px=None) -> None:
    """Imagen de control: trazos de la hoja en rojo y, encima, linderos de la referencia en azul."""
    res = den * 0.5 / 1000.0
    lx0, ly0, lx1, ly1 = mt.local_bounds(A)
    m = 0.05 * (lx1 - lx0)
    win = (lx0 - m, ly0 - m, lx1 + m, ly1 + m)
    R = ref.raster(win, res, "lines")
    B = ref.raster(win, res, "blocks")
    img = np.full((*R.shape, 3), 255, np.uint8)
    img[B > 0] = (235, 240, 225)
    T, (tx0, ty1) = mt.template("ink", A, res)
    u, v = int(round((tx0 - win[0]) / res)), int(round((win[3] - ty1) / res))
    h, w = min(T.shape[0], img.shape[0] - v), min(T.shape[1], img.shape[1] - u)
    sub = img[v:v + h, u:u + w]
    sub[T[:h, :w] > 60] = (60, 60, 230)          # hoja: rojo
    img[R > 0] = (150, 70, 0)                    # referencia: azul, por encima
    if anchors_px is not None:
        for p in geo.apply(A, anchors_px):
            c = (int(round((p[0] - win[0]) / res)), int(round((win[3] - p[1]) / res)))
            cv2.drawMarker(img, c, (200, 90, 0), cv2.MARKER_CROSS, 28, 3)
    k = 1800.0 / max(img.shape[:2])
    if k < 1:
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out), img, [cv2.IMWRITE_JPEG_QUALITY, 80])


def solve_sheet(sheet: dict, ref, cfg: dict, render_png: Path, control_jpg: Path | None = None) -> dict:
    """Coloca una hoja. `sheet` trae dpi, marco (píxeles), escalas candidatas y huso."""
    dpi = sheet["dpi"]
    mm_px = 25.4 / dpi
    bgr = cv2.imread(str(render_png))
    if bgr is None:
        return {"sheet_id": sheet["sheet_id"], "status": "NO_RENDER", "tried": []}
    feats = pdf.features(bgr, mm_px)
    frame = sheet["frame_px"]
    mt = match.Matcher(ref, feats, frame)
    out: dict = {"sheet_id": sheet["sheet_id"], "channels": mt.weights, "content": mt.content, "tried": []}
    if mt.weights["ink"] <= 0 and mt.weights["fill"] <= 0:
        out["status"] = "EMPTY_SHEET"
        return out
    dens = [int(d) for d in (sheet.get("scale_candidates") or cfg["search"]["default_denominators"])]
    window, zone = _window(ref, sheet, cfg), ref.zone

    lat = grid.fit_lattice(grid.find_crosses(feats["ink"], mm_px), frame, mm_px)
    lq = cfg["lattice"]
    sol = None
    if lat and lat["n_nodes"] >= lq["min_nodes"] and lat["occupancy"] >= lq["min_occupancy"] and lat["rms_px"] <= lq["max_rms_px"] \
            and lat["cols"] >= 3 and lat["rows"] >= 3 and abs(lat["rotation_deg"]) <= lq["max_rotation_deg"]:
        r = solve_lattice(mt, lat, dens, window, zone, cfg)
        out["lattice"] = {k: lat[k] for k in ("spacing_mm", "rotation_deg", "n_nodes", "cols", "rows", "occupancy", "rms_px")}
        out["lattice"]["verdict"] = "GEODETIC" if r["status"] == "OK" else r["status"]
        out["tried"].append({"method": "grid_lattice", "status": r["status"], "detail": r.get("tried")})
        if r["status"] == "OK":
            sol = r
    if sol is None:
        r = solve_reference(mt, frame, dens, window, mm_px, cfg)
        out["tried"].append({"method": "reference_match", "status": r["status"], "candidates": r.get("candidates")})
        if r["status"] == "OK":
            sol = r
    if sol is None:
        out["status"] = "UNSOLVED"
        return out

    A, den = np.asarray(sol["A"]), float(sol["denominator"])
    d = geo.decompose(A)
    k = dpi / 72.0                                   # píxeles por punto PDF
    A_pt = A.copy()
    A_pt[:, :2] *= k
    # comprobación contra la referencia: teselas alrededor de la colocación final
    chk = mt.tiles(A, den * cfg["tiles"]["fine_mm_px"] / 1000.0, 4, 3, den * cfg["tiles"]["check_radius_mm"] / 1000.0)
    chk = [c for c in chk if c["score"] >= cfg["tiles"]["min_score"]]
    off = np.array([math.hypot(*c["offset_m"]) for c in chk]) if chk else np.zeros(0)
    pts = sol["points"]
    inl = [p for p in pts if p.get("inlier", True)]
    res = np.array([p["residual_m"] for p in inl]) if inl else np.zeros(0)
    keep = ("kind", "tile", "px", "utm", "map_coords", "score", "residual_m", "inlier")
    out.update({
        "status": "SOLVED", "method": sol["method"], "datum_of_map": sol["datum"], "crs": f"EPSG:{25800 + zone}", "zone": zone,
        "transform_px": A.tolist(), "transform_pt": A_pt.tolist(), "m_per_pt": d["scale"] * k,
        "implied_denominator": d["scale"] * k / geo.PT_MM * 1000.0, "nominal_denominator": den,
        "rotation_deg": d["rotation_deg"], "anisotropy": d["anisotropy"],
        "control_points": [{**{kk: vv for kk, vv in p.items() if kk in keep}, "pt": [p["px"][0] / k, p["px"][1] / k]} for p in pts],
        "metrics": {
            "n_control": len(pts), "n_inliers": len(inl), "inlier_ratio": len(inl) / max(1, len(pts)),
            "spread": _spread(pts, frame),
            "residual_max_m": float(res.max()) if len(res) else None,
            "residual_rms_m": float(np.sqrt((res ** 2).mean())) if len(res) else None,
            "residual_max_paper_mm": float(res.max()) / den * 1000.0 if len(res) else None,
            "holdout": _holdout(pts, den) if sol["method"] == "reference_match" else None,
            "reference_check": {"n_tiles": len(chk), "median_offset_m": float(np.median(off)) if len(off) else None,
                                "median_offset_paper_mm": float(np.median(off)) / den * 1000.0 if len(off) else None,
                                "mean_score": float(np.mean([c["score"] for c in chk])) if chk else None},
            "match": sol.get("match"),
        },
    })
    if sol["method"] == "grid_lattice":
        out["grid"] = {"interval_m": sol["interval_m"], "datum": sol["datum"]}
    if control_jpg is not None:
        control_image(mt, ref, A, den, control_jpg)
    return out
