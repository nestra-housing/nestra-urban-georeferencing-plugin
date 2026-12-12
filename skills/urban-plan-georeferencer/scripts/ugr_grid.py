#!/usr/bin/env python3
"""Retícula de coordenadas impresa en la hoja (cruces «+» cada N metros).

La retícula es lo más fiable que trae un plano: su paso da la escala REAL de la hoja
(la del cajetín es nominal: el papel se reescala al imprimir), su orientación da el
giro, y sus nudos caen en coordenadas redondas. Solo queda por saber qué nudo es cuál
(lo resuelven las coordenadas rotuladas o el encaje contra la referencia).
"""
from __future__ import annotations

import cv2
import numpy as np

ROUND_INTERVALS_M = (10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 2500, 5000)


def find_crosses(ink: np.ndarray, mm_px: float, arm_mm: tuple = (1.2, 12.0)) -> np.ndarray:
    """Centros (x, y) de las cruces: un trazo horizontal corto y uno vertical corto, de
    longitud parecida, que se cortan por su mitad."""
    lo, hi = max(4, int(arm_mm[0] / mm_px)), int(arm_mm[1] / mm_px)
    b = (ink > 0).astype(np.uint8)

    def segments(horizontal: bool):
        k = (lo, 1) if horizontal else (1, lo)
        seg = cv2.morphologyEx(b, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, k))
        n, _, stats, cent = cv2.connectedComponentsWithStats(seg, connectivity=8)
        length = stats[1:, cv2.CC_STAT_WIDTH if horizontal else cv2.CC_STAT_HEIGHT]
        thick = stats[1:, cv2.CC_STAT_HEIGHT if horizontal else cv2.CC_STAT_WIDTH]
        ok = (length >= lo) & (length <= hi) & (thick <= max(3, lo // 2))
        return cent[1:][ok], length[ok]

    (ch, lh), (cv_, lv) = segments(True), segments(False)
    if not len(ch) or not len(cv_):
        return np.zeros((0, 2))
    out = []
    order = np.argsort(cv_[:, 0])
    vx = cv_[order, 0]
    for (x, y), L in zip(ch, lh):
        i0, i1 = np.searchsorted(vx, x - 2.5), np.searchsorted(vx, x + 2.5)
        for j in order[i0:i1]:
            if abs(cv_[j, 1] - y) <= 2.5 and abs(lv[j] - L) <= 0.35 * max(lv[j], L) + 2:
                out.append(((x + cv_[j, 0]) / 2, (y + cv_[j, 1]) / 2))
                break
    return np.array(out, float).reshape(-1, 2)


def _phase_cluster(v: np.ndarray, s: float, tol: float):
    """Fase dominante de v módulo s (media circular del grupo más poblado) y sus miembros."""
    ph = np.mod(v, s)
    bins = max(8, int(s / tol))
    hist = np.bincount((ph / s * bins).astype(int) % bins, minlength=bins)
    hist = hist + np.roll(hist, 1) + np.roll(hist, -1)
    c = (np.argmax(hist) + 0.5) * s / bins
    d = np.abs(((ph - c + s / 2) % s) - s / 2)
    m = d <= 1.5 * tol
    if m.sum():
        ang = np.angle(np.exp(2j * np.pi * ph[m] / s).mean())
        c = (ang % (2 * np.pi)) * s / (2 * np.pi)
        d = np.abs(((ph - c + s / 2) % s) - s / 2)
        m = d <= tol
    return c, m


def fit_lattice(pts: np.ndarray, frame: dict, mm_px: float, min_spacing_mm: float = 20.0, tol_px: float = 2.5) -> dict | None:
    """Ajusta una retícula cuadrada a los centros de cruz. Devuelve paso (px y mm de papel),
    giro, origen, nudos encontrados (píxel e índices i,j), ocupación y residuo; None si no hay."""
    x0, y0, x1, y1 = frame["x0"], frame["y0"], frame["x1"], frame["y1"]
    pts = pts[(pts[:, 0] > x0) & (pts[:, 0] < x1) & (pts[:, 1] > y0) & (pts[:, 1] < y1)]
    if len(pts) < 6:
        return None
    # candidatos a paso: distancias entre cruces de la misma fila o columna
    d = []
    for a, b in ((0, 1), (1, 0)):
        o = np.argsort(pts[:, b])
        p = pts[o]
        for i in range(len(p)):
            j = i + 1
            while j < len(p) and p[j, b] - p[i, b] <= tol_px:
                d.append(abs(p[j, a] - p[i, a]))
                j += 1
    d = np.array(d)
    smin = min_spacing_mm / mm_px
    d = d[d >= smin]
    if len(d) < 4:
        return None
    hist = np.bincount(np.round(d).astype(int))
    hist = np.convolve(hist, np.ones(5), "same")
    cands = [int(c) for c in np.argsort(hist)[::-1][:12] if hist[c] >= 3]
    best = None
    for s0 in cands:
        cx, mx = _phase_cluster(pts[:, 0], s0, tol_px)
        cy, my = _phase_cluster(pts[:, 1], s0, tol_px)
        m = mx & my
        if m.sum() < 6:
            continue
        nodes_x = int((x1 - x0) // s0) + 1
        nodes_y = int((y1 - y0) // s0) + 1
        occ = m.sum() / max(1, nodes_x * nodes_y)
        score = m.sum() * min(1.0, occ)
        if best is None or score > best[0]:
            best = (score, s0, cx, cy, m)
    if best is None:
        return None
    _, s, cx, cy, m = best
    P = pts[m]
    A = None
    for _ in range(3):  # índices enteros y ajuste lineal (paso, giro pequeño y origen)
        i = np.round((P[:, 0] - cx) / s)
        j = np.round((P[:, 1] - cy) / s)
        n = len(P)
        G = np.zeros((2 * n, 4))
        G[0::2] = np.c_[i, -j, np.ones(n), np.zeros(n)]
        G[1::2] = np.c_[j, i, np.zeros(n), np.ones(n)]
        a, b, ox, oy = np.linalg.lstsq(G, P.reshape(-1), rcond=None)[0]
        pred = np.c_[ox + i * a - j * b, oy + i * b + j * a]
        res = np.hypot(*(P - pred).T)
        s, cx, cy = float(np.hypot(a, b)), ox, oy
        A = (a, b, ox, oy)
        allp = pts
        ii, jj = np.round((allp[:, 0] - ox) / s), np.round((allp[:, 1] - oy) / s)
        pr = np.c_[ox + ii * a - jj * b, oy + ii * b + jj * a]
        keep = np.hypot(*(allp - pr).T) <= tol_px
        P = allp[keep]
    a, b, ox, oy = A
    i = np.round((P[:, 0] - ox) / s).astype(int)
    j = np.round((P[:, 1] - oy) / s).astype(int)
    _, uniq = np.unique(np.c_[i, j], axis=0, return_index=True)
    P, i, j = P[uniq], i[uniq], j[uniq]
    pred = np.c_[ox + i * a - j * b, oy + i * b + j * a]
    res = np.hypot(*(P - pred).T)
    cols, rows = len(np.unique(i)), len(np.unique(j))
    expected = (int((x1 - x0) // s) + 1) * (int((y1 - y0) // s) + 1)
    return {"spacing_px": s, "spacing_mm": s * mm_px, "rotation_deg": float(np.degrees(np.arctan2(b, a))),
            "origin_px": [float(ox), float(oy)], "a": float(a), "b": float(b),
            "nodes_px": P.tolist(), "nodes_ij": np.c_[i, j].tolist(), "n_nodes": int(len(P)),
            "cols": int(cols), "rows": int(rows), "occupancy": float(len(P) / max(1, expected)),
            "rms_px": float(np.sqrt((res ** 2).mean())) if len(res) else 0.0,
            "span_frac": [float((P[:, 0].max() - P[:, 0].min()) / (x1 - x0)), float((P[:, 1].max() - P[:, 1].min()) / (y1 - y0))]}


def interval_hypotheses(spacing_mm: float, denominators: list[int], tolerance: float = 0.08) -> list[dict]:
    """Qué intervalo redondo (m) representa el paso de la retícula para cada escala candidata.
    Devuelve la escala REAL implicada: denominador = intervalo / paso en papel."""
    out = []
    for den in denominators:
        raw = spacing_mm * den / 1000.0
        iv = min(ROUND_INTERVALS_M, key=lambda r: abs(np.log(raw / r)))
        true_den = iv * 1000.0 / spacing_mm
        dev = true_den / den - 1
        if abs(dev) <= tolerance:
            out.append({"interval_m": iv, "nominal_denominator": den, "true_denominator": true_den, "scale_deviation": dev})
    return out


def lattice_similarity(lat: dict, interval_m: float) -> np.ndarray:
    """Semejanza píxel -> metros locales de la retícula (nudo (0,0) en el origen, norte arriba):
    E' = (a·x + b·y + c) , N' = (b·x − a·y + f), en metros, salvo la traslación al nudo real."""
    a, b, ox, oy = lat["a"], lat["b"], *lat["origin_px"]
    k = interval_m / (a * a + b * b)
    A = np.array([[a * k, b * k, 0.0], [b * k, -a * k, 0.0]])
    A[:, 2] = -(A[:, :2] @ np.array([ox, oy]))
    return A
