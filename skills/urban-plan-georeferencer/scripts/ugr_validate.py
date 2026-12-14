#!/usr/bin/env python3
"""Gates de una solución y anclas para el backend. Aquí decide el código, no el agente.

Una hoja solo sale ACCEPTED si pasa todos los gates. Un gate blando que falla la deja en
NEEDS_REVIEW; uno duro, en REJECTED. Las anclas se generan sobre la transformación
aceptada en puntos PDF enteros (el espacio del backend) y se comprueba, con el mismo
ajuste de 3 parámetros del backend, que el residuo en papel queda dentro de su tolerancia.
"""
from __future__ import annotations

import math

import numpy as np

import ugr_geo as geo


def _fail(reasons: list, hard: list, code: str, detail: str, is_hard: bool = False) -> None:
    (hard if is_hard else reasons).append({"code": code, "detail": detail})


def evaluate(sol: dict, sheet: dict, g: dict) -> dict:
    """Aplica los gates a una solución. Devuelve estado, motivos y las cifras comprobadas."""
    soft: list = []
    hard: list = []
    if sol.get("status") != "SOLVED":
        return {"sheet_id": sheet["sheet_id"], "status": "REJECTED", "reasons": [{"code": sol.get("status", "UNSOLVED"),
                "detail": "ningún método colocó la hoja"}], "checks": {}}
    m = sol["metrics"]
    checks = {"method": sol["method"]}

    # escala: la ajustada frente a la impresa
    dev = sol["implied_denominator"] / sol["nominal_denominator"] - 1
    checks["scale_deviation"] = dev
    if sol["method"] == "reference_match":
        if abs(dev) > g["scale_dev_reject"]:
            _fail(soft, hard, "SCALE_MISMATCH", f"escala ajustada 1:{sol['implied_denominator']:.0f} frente a 1:{sol['nominal_denominator']:.0f}", True)
        elif abs(dev) > g["scale_dev_max"]:
            _fail(soft, hard, "SCALE_DEVIATION", f"escala ajustada 1:{sol['implied_denominator']:.0f} frente a 1:{sol['nominal_denominator']:.0f}")
    if sheet.get("scale_source") in (None, "default"):
        _fail(soft, hard, "SCALE_NOT_READ", "la escala no se leyó del cajetín: se probó con las habituales")

    rot = abs(sol["rotation_deg"])
    checks["rotation_deg"] = sol["rotation_deg"]
    if rot > g["rotation_reject_deg"]:
        _fail(soft, hard, "ROTATION", f"giro de {sol['rotation_deg']:.2f}°", True)
    elif rot > g["rotation_max_deg"]:
        _fail(soft, hard, "ROTATION", f"giro de {sol['rotation_deg']:.2f}°")

    if sheet.get("frame_confidence", 1.0) < g["frame_confidence_min"]:
        _fail(soft, hard, "FRAME_UNCERTAIN", "el marco del mapa no se detectó con claridad")

    checks.update({"n_inliers": m["n_inliers"], "inlier_ratio": m["inlier_ratio"], "spread": m["spread"],
                   "residual_max_paper_mm": m["residual_max_paper_mm"]})
    if m["n_inliers"] < g["min_inliers"]:
        _fail(soft, hard, "FEW_CONTROL_POINTS", f"{m['n_inliers']} puntos de control (mínimo {g['min_inliers']})", m["n_inliers"] < 4)
    if min(m["spread"]) < g["min_spread"]:
        _fail(soft, hard, "CONTROL_NOT_SPREAD", f"los puntos de control cubren {m['spread'][0]:.0%} × {m['spread'][1]:.0%} del marco")
    if m["residual_max_paper_mm"] is not None and m["residual_max_paper_mm"] > g["residual_max_paper_mm"]:
        _fail(soft, hard, "RESIDUAL", f"residuo máximo {m['residual_max_paper_mm']:.2f} mm de papel")

    rc = m["reference_check"]
    checks["reference_check"] = rc
    if rc["n_tiles"] < g["refcheck_min_tiles"]:
        _fail(soft, hard, "REFERENCE_CHECK_THIN", f"solo {rc['n_tiles']} teselas comprobables contra la referencia")
    elif rc["median_offset_paper_mm"] > g["refcheck_reject_paper_mm"]:
        _fail(soft, hard, "REFERENCE_DISAGREES", f"la hoja colocada se separa {rc['median_offset_m']:.1f} m (mediana) de la referencia", True)
    elif rc["median_offset_paper_mm"] > g["refcheck_median_paper_mm"]:
        _fail(soft, hard, "REFERENCE_OFFSET", f"la hoja colocada se separa {rc['median_offset_m']:.1f} m (mediana) de la referencia")

    if sol["method"] == "reference_match":
        if m["inlier_ratio"] < g["min_inlier_ratio"]:
            _fail(soft, hard, "LOW_INLIER_RATIO", f"solo el {m['inlier_ratio']:.0%} de las teselas es coherente")
        ho = m.get("holdout")
        checks["holdout"] = ho
        if ho is None:
            _fail(soft, hard, "NO_HOLDOUT", "no hay teselas suficientes para la validación cruzada")
        elif ho["max_paper_mm"] > g["holdout_max_paper_mm"]:
            _fail(soft, hard, "HOLDOUT", f"validación cruzada: {ho['max_paper_mm']:.2f} mm de papel")
        mt = m["match"]
        if mt["score"] < g["min_match_score"]:
            _fail(soft, hard, "WEAK_MATCH", f"correlación {mt['score']:.2f}")
        if mt["runner_up_inliers"] > g["runner_up_ratio"] * m["n_inliers"]:
            _fail(soft, hard, "AMBIGUOUS_POSITION", "otra posición del municipio encaja casi igual de bien")
    else:  # retícula geodésica
        mt = m["match"]
        checks["grid_snap_m"] = mt["snaps"][mt["datum"]]["norm_m"]
        if mt["ratio"] is not None and mt["ratio"] < g["grid_uniqueness_ratio"]:
            _fail(soft, hard, "AMBIGUOUS_POSITION", "otra posición del municipio encaja casi igual de bien")

    status = "REJECTED" if hard else ("NEEDS_REVIEW" if soft else "ACCEPTED")
    return {"sheet_id": sheet["sheet_id"], "status": status, "reasons": hard + soft, "checks": checks}


def footprint(sol: dict, sheet: dict) -> np.ndarray:
    """Esquinas del marco (TL, TR, BR, BL) en UTM."""
    f = sheet["frame_px"]
    c = np.array([[f["x0"], f["y0"]], [f["x1"], f["y0"]], [f["x1"], f["y1"]], [f["x0"], f["y1"]]], float)
    return geo.apply(np.array(sol["transform_px"]), c)


def duplicate_footprints(items: list[tuple[str, np.ndarray]], min_overlap: float) -> list[tuple[str, str, float]]:
    """Pares de hojas colocadas casi en el mismo sitio (cajas que se solapan más de `min_overlap`)."""
    out = []
    boxes = [(sid, c[:, 0].min(), c[:, 1].min(), c[:, 0].max(), c[:, 1].max()) for sid, c in items]
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i], boxes[j]
            w = min(a[3], b[3]) - max(a[1], b[1])
            h = min(a[4], b[4]) - max(a[2], b[2])
            if w > 0 and h > 0:
                iou = w * h / ((a[3] - a[1]) * (a[4] - a[2]) + (b[3] - b[1]) * (b[4] - b[2]) - w * h)
                if iou > min_overlap:
                    out.append((a[0], b[0], float(iou)))
    return out


def build_anchors(sol: dict, sheet: dict, g: dict) -> dict:
    """Anclas (punto PDF entero <-> lat/lon) sobre la transformación aceptada, marco del mapa
    en puntos y la simulación del ajuste del backend."""
    k = sheet["dpi"] / 72.0
    f = sheet["frame_px"]
    page_w, page_h = sheet["page"]["width_pt"], sheet["page"]["height_pt"]
    fx0, fy0 = max(0, int(math.ceil(f["x0"] / k))), max(0, int(math.ceil(f["y0"] / k)))
    fx1, fy1 = min(int(page_w), int(math.floor(f["x1"] / k))), min(int(page_h), int(math.floor(f["y1"] / k)))
    A = np.array(sol["transform_pt"])
    zone = sol["zone"]
    pts = []
    for fy in (0.1, 0.5, 0.9):
        for fx in (0.1, 0.5, 0.9):
            pts.append((int(round(fx0 + fx * (fx1 - fx0))), int(round(fy0 + fy * (fy1 - fy0)))))
    P = np.array(pts, float)
    U = geo.apply(A, P)
    lon, lat = geo.utm_to_geo(U[:, 0], U[:, 1], zone)
    # el backend ajusta en el huso que deduce de la longitud media, con 3 parámetros (sin giro)
    bz = geo.utm_zone_for(float(lon.mean()), float(lat.mean()))
    Eb, Nb = geo.geo_to_utm(lon, lat, bz)
    Ub = np.c_[Eb, Nb]
    B3 = geo.fit_backend3(P, Ub)
    r3 = float(geo.residuals(B3, P, Ub).max())
    mm3 = geo.paper_mm(r3, abs(B3[0, 0]))
    Ba = geo.fit_affine(P, Ub)
    mma = geo.paper_mm(float(geo.residuals(Ba, P, Ub).max()), abs(B3[0, 0]))
    FC = np.array([[fx0, fy0], [fx1, fy0], [fx1, fy1], [fx0, fy1]], float)   # marco: TL, TR, BR, BL
    nominal = int(sol["nominal_denominator"])
    label = "auto:" + sol["method"]
    return {
        "sheet_id": sheet["sheet_id"],
        "points": [{"pixel_x": int(p[0]), "pixel_y": int(p[1]), "lat": round(float(la), 8), "lon": round(float(lo), 8), "label": f"{label}:{i + 1}"}
                   for i, (p, la, lo) in enumerate(zip(pts, lat, lon))],
        "map_frame": {"x_min": fx0, "y_min": fy0, "x_max": fx1, "y_max": fy1},
        "map_scale_denominator": nominal,
        "use_affine": bool(mm3 > g["affine_above_paper_mm"]),
        "backend_fit": {"crs": f"EPSG:{25800 + bz}", "three_param_max_paper_mm": float(mm3), "affine_max_paper_mm": float(mma),
                        "implied_scale_denominator": float(abs(B3[0, 0]) / geo.PT_MM * 1000.0),
                        "e0": float(B3[0, 2]), "n0": float(B3[1, 2]), "m_per_pt": float(abs(B3[0, 0]))},
        "expected_corners_lonlat": [[round(float(a), 8), round(float(b), 8)] for a, b in
                                    zip(*geo.utm_to_geo(*geo.apply(Ba if mm3 > g["affine_above_paper_mm"] else B3, FC).T, bz))],
        "corners_lonlat": [[round(float(a), 8), round(float(b), 8)] for a, b in
                           zip(*geo.utm_to_geo(*geo.apply(A, np.array([[fx0, fy0], [fx1, fy0], [fx1, fy1], [fx0, fy1]], float)).T, zone))],
    }
