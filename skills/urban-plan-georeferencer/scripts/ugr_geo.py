#!/usr/bin/env python3
"""Geodesia y ajustes del georreferenciador (numpy; sin pyproj).

- UTM <-> geográficas por la serie de Krüger (error < 1 mm dentro del huso).
- ED50 -> ETRS89 por Helmert de 7 parámetros (IGN/EPSG 1631-1633, ~1,5 m). Si pyproj
  está instalado se usa en su lugar (rejilla NTv2 cuando la tiene).
- Ajustes píxel -> UTM: afín, semejanza y el de 3 parámetros del backend (sin giro).
"""
from __future__ import annotations

import math
import numpy as np

GRS80 = (6378137.0, 1 / 298.257222101)   # ETRS89 / WGS84 a efectos prácticos
INTL24 = (6378388.0, 1 / 297.0)          # ED50
K0 = 0.9996
PT_MM = 25.4 / 72.0                      # milímetros de papel por punto PDF

# ED50 -> ETRS89, rotación de marco de coordenadas (EPSG:9607): tx,ty,tz (m), rx,ry,rz ("), s (ppm)
HELMERT_ED50 = {
    "baleares": (-181.4609, -90.2931, -187.1902, -0.1435, -0.4922, 0.3935, 17.57),      # EPSG:1631
    "noroeste": (-178.383, -83.172, -221.293, -0.5401, 0.5319, 0.1263, 21.2),           # EPSG:1632
    "peninsula": (-131.032, -100.251, -163.354, 1.2438, 0.0195, 1.1436, 9.39),          # EPSG:1633
}


def _series(n: float):
    n2, n3, n4 = n * n, n ** 3, n ** 4
    A = (1 + n2 / 4 + n4 / 64) / (1 + n)
    alpha = (n / 2 - 2 * n2 / 3 + 5 * n3 / 16 + 41 * n4 / 180, 13 * n2 / 48 - 3 * n3 / 5 + 557 * n4 / 1440,
             61 * n3 / 240 - 103 * n4 / 140, 49561 * n4 / 161280)
    beta = (n / 2 - 2 * n2 / 3 + 37 * n3 / 96 - n4 / 360, n2 / 48 + n3 / 15 - 437 * n4 / 1440,
            17 * n3 / 480 - 37 * n4 / 840, 4397 * n4 / 161280)
    delta = (2 * n - 2 * n2 / 3 - 2 * n3 + 116 * n4 / 45, 7 * n2 / 3 - 8 * n3 / 5 - 227 * n4 / 45,
             56 * n3 / 15 - 136 * n4 / 35, 4279 * n4 / 630)
    return A, alpha, beta, delta


def geo_to_utm(lon, lat, zone: int, ellipsoid=GRS80):
    """Geográficas (grados) -> UTM del huso `zone` (hemisferio norte). Acepta arrays."""
    a, f = ellipsoid
    n = f / (2 - f)
    A, alpha, _, _ = _series(n)
    lon, lat = np.asarray(lon, float), np.asarray(lat, float)
    phi, lam = np.radians(lat), np.radians(lon - (zone * 6 - 183))
    c = 2 * math.sqrt(n) / (1 + n)
    t = np.sinh(np.arctanh(np.sin(phi)) - c * np.arctanh(c * np.sin(phi)))
    xi, eta = np.arctan2(t, np.cos(lam)), np.arctanh(np.sin(lam) / np.sqrt(1 + t * t))
    E, N = eta.copy(), xi.copy()
    for j, al in enumerate(alpha, 1):
        E = E + al * np.cos(2 * j * xi) * np.sinh(2 * j * eta)
        N = N + al * np.sin(2 * j * xi) * np.cosh(2 * j * eta)
    return 500000.0 + K0 * a * A * E, K0 * a * A * N


def utm_to_geo(E, N, zone: int, ellipsoid=GRS80):
    """UTM del huso `zone` (norte) -> (lon, lat) en grados. Acepta arrays."""
    a, f = ellipsoid
    n = f / (2 - f)
    A, _, beta, delta = _series(n)
    xi, eta = np.asarray(N, float) / (K0 * a * A), (np.asarray(E, float) - 500000.0) / (K0 * a * A)
    xi1, eta1 = xi.copy(), eta.copy()
    for j, b in enumerate(beta, 1):
        xi1 = xi1 - b * np.sin(2 * j * xi) * np.cosh(2 * j * eta)
        eta1 = eta1 - b * np.cos(2 * j * xi) * np.sinh(2 * j * eta)
    chi = np.arcsin(np.sin(xi1) / np.cosh(eta1))
    phi = chi.copy()
    for j, d in enumerate(delta, 1):
        phi = phi + d * np.sin(2 * j * chi)
    lam = np.arctan2(np.sinh(eta1), np.cos(xi1))
    return np.degrees(lam) + (zone * 6 - 183), np.degrees(phi)


def _geo_to_ecef(lon, lat, ellipsoid):
    a, f = ellipsoid
    e2 = f * (2 - f)
    phi, lam = np.radians(lat), np.radians(lon)
    v = a / np.sqrt(1 - e2 * np.sin(phi) ** 2)
    return v * np.cos(phi) * np.cos(lam), v * np.cos(phi) * np.sin(lam), v * (1 - e2) * np.sin(phi)


def _ecef_to_geo(X, Y, Z, ellipsoid):
    a, f = ellipsoid
    e2 = f * (2 - f)
    lam, p = np.arctan2(Y, X), np.hypot(X, Y)
    phi = np.arctan2(Z, p * (1 - e2))
    for _ in range(6):
        v = a / np.sqrt(1 - e2 * np.sin(phi) ** 2)
        phi = np.arctan2(Z + e2 * v * np.sin(phi), p)
    return np.degrees(lam), np.degrees(phi)


def ed50_region(lon: float, lat: float) -> str:
    if lon > 1.0 and lat < 40.2:
        return "baleares"
    if lon < -4.5 and lat > 41.5:
        return "noroeste"
    return "peninsula"


def ed50_to_etrs89_geo(lon, lat):
    """ED50 geográficas -> ETRS89 geográficas (Helmert regional del IGN, ~1,5 m)."""
    tx, ty, tz, rx, ry, rz, s = HELMERT_ED50[ed50_region(float(np.mean(lon)), float(np.mean(lat)))]
    rx, ry, rz = (math.radians(v / 3600) for v in (rx, ry, rz))
    m = 1 + s * 1e-6
    X, Y, Z = _geo_to_ecef(lon, lat, INTL24)
    X2 = tx + m * (X + rz * Y - ry * Z)
    Y2 = ty + m * (-rz * X + Y + rx * Z)
    Z2 = tz + m * (ry * X - rx * Y + Z)
    return _ecef_to_geo(X2, Y2, Z2, GRS80)


def ed50_utm_to_etrs89_utm(E, N, zone: int):
    """UTM ED50 (EPSG:230xx) -> UTM ETRS89 (EPSG:258xx) del mismo huso."""
    try:  # pyproj, si está, es más exacto (rejilla oficial)
        from pyproj import Transformer
        t = Transformer.from_crs(23000 + zone, 25800 + zone, always_xy=True)
        return t.transform(E, N)
    except Exception:
        lon, lat = utm_to_geo(E, N, zone, INTL24)
        lon2, lat2 = ed50_to_etrs89_geo(lon, lat)
        return geo_to_utm(lon2, lat2, zone, GRS80)


def utm_zone_for(lon: float, lat: float) -> int:
    """Huso UTM con el mismo criterio que el backend (`resolve_crs`): Canarias -> 28."""
    if lat < 30.0 and lon < -12.0:
        return 28
    return int(math.floor((lon + 180) / 6)) + 1


# ----------------------------------------------------------------- ajustes
def apply(A, pts):
    """Aplica una afín 2x3 (píxel -> UTM) a puntos Nx2."""
    pts = np.asarray(pts, float).reshape(-1, 2)
    A = np.asarray(A, float)
    return pts @ A[:, :2].T + A[:, 2]


def fit_affine(P, U):
    P, U = np.asarray(P, float), np.asarray(U, float)
    G = np.c_[P, np.ones(len(P))]
    sol, *_ = np.linalg.lstsq(G, U, rcond=None)
    return sol.T  # 2x3


def fit_similarity(P, U):
    """Semejanza con eje y de imagen hacia abajo: E = a·x + b·y + c ; N = b·x − a·y + f."""
    P, U = np.asarray(P, float), np.asarray(U, float)
    n = len(P)
    G = np.zeros((2 * n, 4))
    G[0::2] = np.c_[P[:, 0], P[:, 1], np.ones(n), np.zeros(n)]
    G[1::2] = np.c_[-P[:, 1], P[:, 0], np.zeros(n), np.ones(n)]
    a, b, c, f = np.linalg.lstsq(G, U.reshape(-1), rcond=None)[0]
    return np.array([[a, b, c], [b, -a, f]])


def fit_backend3(P, U):
    """El ajuste de 3 parámetros del backend: E = E0 + s·x ; N = N0 − s·y (sin giro)."""
    P, U = np.asarray(P, float), np.asarray(U, float)
    n = len(P)
    G = np.zeros((2 * n, 3))
    G[0::2] = np.c_[P[:, 0], np.ones(n), np.zeros(n)]
    G[1::2] = np.c_[-P[:, 1], np.zeros(n), np.ones(n)]
    s, e0, n0 = np.linalg.lstsq(G, U.reshape(-1), rcond=None)[0]
    return np.array([[s, 0.0, e0], [0.0, -s, n0]])


def residuals(A, P, U):
    return np.hypot(*(apply(A, P) - np.asarray(U, float)).T)


def decompose(A) -> dict:
    """Escala (m/unidad), giro (grados, + = antihorario sobre el mapa) y anisotropía de una afín píxel -> UTM."""
    A = np.asarray(A, float)
    sx, sy = math.hypot(A[0, 0], A[1, 0]), math.hypot(A[0, 1], A[1, 1])
    rot = math.degrees(math.atan2(A[1, 0], A[0, 0]))
    ang_y = math.degrees(math.atan2(-A[0, 1], -A[1, 1]))  # dirección de −y de imagen respecto al norte
    return {"scale": (sx + sy) / 2, "scale_x": sx, "scale_y": sy, "rotation_deg": rot,
            "anisotropy": abs(sx / sy - 1) if sy else float("inf"), "shear_deg": abs(((ang_y + rot + 180) % 360) - 180)}


def ransac(fit, P, U, thresh: float, min_n: int, iters: int = 400, seed: int = 7):
    """RANSAC genérico sobre correspondencias píxel -> UTM. Devuelve (A, inliers bool) o (None, None)."""
    P, U = np.asarray(P, float), np.asarray(U, float)
    n = len(P)
    if n < min_n:
        return None, None
    rng, best = np.random.default_rng(seed), None
    for _ in range(iters):
        idx = rng.choice(n, min_n, replace=False)
        try:
            A = fit(P[idx], U[idx])
        except np.linalg.LinAlgError:
            continue
        inl = residuals(A, P, U) < thresh
        if best is None or inl.sum() > best.sum():
            best = inl
    if best is None or best.sum() < min_n:
        return None, None
    A = fit(P[best], U[best])
    best = residuals(A, P, U) < thresh
    return fit(P[best], U[best]), best


def paper_mm(residual_m: float, m_per_pt: float) -> float:
    """Residuo en metros -> milímetros sobre el papel a la escala ajustada (misma vara que el backend)."""
    return residual_m / m_per_pt * PT_MM
