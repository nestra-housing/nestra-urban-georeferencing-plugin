#!/usr/bin/env python3
"""Lectura de una hoja: tamaño y giro de página, render, texto, escala del cajetín,
marco del mapa y capas de rasgos (tinta y zonas de color). Todo en el espacio de la
página TAL COMO SE VE (giro aplicado), que es el de las anclas del backend:
punto PDF = píxel × 72 / dpi.
"""
from __future__ import annotations

import html
import re
import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np

from ugr_common import which

ISO_LONG_MM = {"A0": 1189, "A1": 841, "A2": 594, "A3": 420, "A4": 297}
_SCALE_RE = re.compile(r"(?:\b(A[0-4])\s*[:=]?\s*)?\b1\s*[:/]\s*(\d{1,3}(?:[.,]\d{3})+|\d{3,6})(?:\s*\(\s*(A[0-4])\s*\))?", re.I)


def page_info(pdf: str | Path, page: int = 1) -> dict:
    out = subprocess.run(["pdfinfo", "-f", str(page), "-l", str(page), str(pdf)],
                         capture_output=True, text=True, errors="replace").stdout
    pages = int((re.search(r"^Pages:\s+(\d+)", out, re.M) or [0, 0])[1])
    m = re.search(r"Page\s+\d+\s+size:\s+([\d.]+)\s+x\s+([\d.]+)", out) or re.search(r"Page size:\s+([\d.]+)\s+x\s+([\d.]+)", out)
    r = re.search(r"Page\s+\d+\s+rot:\s+(\d+)", out) or re.search(r"Page rot:\s+(\d+)", out)
    if not m:
        raise ValueError(f"pdfinfo no da el tamaño de la página {page} de {pdf}")
    w, h, rot = float(m[1]), float(m[2]), int(r[1]) if r else 0
    if rot in (90, 270):
        w, h = h, w
    return {"pages": pages, "width_pt": w, "height_pt": h, "rotation": rot}


def render(pdf: str | Path, page: int, dpi: float, out_png: str | Path) -> Path:
    """Renderiza la página (giro aplicado) a PNG con pdftoppm."""
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    prefix = str(out_png.with_suffix(""))
    subprocess.run(["pdftoppm", "-r", f"{dpi:g}", "-f", str(page), "-l", str(page), "-png", "-singlefile", str(pdf), prefix],
                   check=True, capture_output=True)
    return out_png


def render_crop(pdf: str | Path, page: int, dpi: float, box_pt: tuple) -> np.ndarray | None:
    """Renderiza solo un recorte (x0, y0, x1, y1 en puntos de la página vista) a `dpi`."""
    k = dpi / 72.0
    x, y, w, h = (int(box_pt[0] * k), int(box_pt[1] * k), int((box_pt[2] - box_pt[0]) * k), int((box_pt[3] - box_pt[1]) * k))
    if w < 20 or h < 20:
        return None
    with tempfile.TemporaryDirectory() as td:
        prefix = str(Path(td) / "crop")
        r = subprocess.run(["pdftoppm", "-r", f"{dpi:g}", "-f", str(page), "-l", str(page), "-x", str(x), "-y", str(y), "-W", str(w), "-H", str(h),
                            "-gray", "-png", "-singlefile", str(pdf), prefix], capture_output=True)
        if r.returncode != 0:
            return None
        return cv2.imread(prefix + ".png", cv2.IMREAD_GRAYSCALE)


def working_dpi(info: dict, target_mm_px: float, max_megapixels: float) -> float:
    dpi = 25.4 / target_mm_px
    mp = info["width_pt"] * info["height_pt"] * (dpi / 72) ** 2 / 1e6
    return dpi if mp <= max_megapixels else dpi * (max_megapixels / mp) ** 0.5


def text_words(pdf: str | Path, page: int) -> list[dict]:
    """Palabras de la capa de texto con su caja en puntos de la página vista (pdftotext -bbox)."""
    out = subprocess.run(["pdftotext", "-bbox", "-f", str(page), "-l", str(page), str(pdf), "-"],
                         capture_output=True, text=True, errors="replace").stdout
    return [{"text": html.unescape(m[5]).strip(), "x0": float(m[1]), "y0": float(m[2]), "x1": float(m[3]), "y1": float(m[4])}
            for m in re.finditer(r'<word xMin="([\d.\-]+)" yMin="([\d.\-]+)" xMax="([\d.\-]+)" yMax="([\d.\-]+)">(.*?)</word>', out)]


def ocr_lines(img: np.ndarray, langs: str = "") -> list[str]:
    """Líneas de texto por OCR (tesseract, texto disperso). Lista vacía si no hay tesseract."""
    if not which("tesseract"):
        return []
    if not langs:
        have = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True).stdout.split()
        langs = "+".join(x for x in ("spa", "cat", "eng") if x in have) or "eng"
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "ocr.png"
        cv2.imwrite(str(p), img)
        r = subprocess.run(["tesseract", str(p), "-", "-l", langs, "--psm", "11"], capture_output=True, text=True, errors="replace")
    return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]


def parse_scales(text: str) -> list[dict]:
    """Escalas 1:N citadas en un texto, con el formato de papel si lo indica («1/1000 (A1)»)."""
    out, seen = [], set()
    for m in _SCALE_RE.finditer(text):
        den = int(re.sub(r"[.,]", "", m[2]))
        paper = (m[3] or m[1] or "").upper() or None
        if 100 <= den <= 100000 and (den, paper) not in seen:
            seen.add((den, paper))
            out.append({"denominator": den, "paper": paper, "raw": m[0].strip()})
    return out


STANDARD_DENOMINATORS = (200, 250, 500, 1000, 2000, 2500, 5000, 10000, 20000, 25000, 50000)


def rank_scales(scales: list[dict], info: dict) -> list[int]:
    """Denominadores candidatos, el más probable primero. Una escala rotulada para otro papel
    («1/2000 (A3)» en una lámina A1) se convierte a la del papel de la página: el OCR a veces
    solo lee una de las dos."""
    long_mm = max(info["width_pt"], info["height_pt"]) * 25.4 / 72
    page_iso = min(ISO_LONG_MM, key=lambda k: abs(np.log(long_mm / ISO_LONG_MM[k])))
    scored = []
    for s in scales:
        ref = ISO_LONG_MM.get(s["paper"] or "")
        if ref and s["paper"] != page_iso:
            eq = s["denominator"] * ref / ISO_LONG_MM[page_iso]
            std = min(STANDARD_DENOMINATORS, key=lambda d: abs(np.log(eq / d)))
            if abs(std / eq - 1) <= 0.03:
                scored.append((0.0, std))
            scored.append((1.0, s["denominator"]))
        else:
            scored.append((0.0 if ref else 0.5, s["denominator"]))
    ranked = []
    for _, d in sorted(scored, key=lambda t: t[0]):
        if d not in ranked:
            ranked.append(int(d))
    return ranked


def _line_positions(mask: np.ndarray, axis: int, min_frac: float) -> list[int]:
    """Posiciones de las líneas largas (horizontales si axis=1) por proyección."""
    proj = (mask > 0).sum(axis=axis)
    hits = np.flatnonzero(proj >= min_frac * mask.shape[axis])
    groups, start = [], None
    for i, v in enumerate(hits):
        if start is None:
            start = prev = v
        elif v - prev > 2:
            groups.append((start + prev) // 2)
            start = v
        prev = v
    if start is not None:
        groups.append((start + prev) // 2)
    return [int(g) for g in groups]


def detect_frame(gray: np.ndarray, min_frac: float = 0.45) -> dict:
    """Marco del mapa: la celda más grande delimitada por las líneas largas de la hoja
    (marco exterior, separación con la leyenda y el cajetín). Devuelve x0,y0,x1,y1 en píxeles
    y `confidence` (lados realmente dibujados y superficie razonable)."""
    H, W = gray.shape
    dark = (gray < 140).astype(np.uint8) * 255
    hor = cv2.morphologyEx(dark, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(15, int(W * 0.25)), 1)))
    ver = cv2.morphologyEx(dark, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(15, int(H * 0.25)))))
    ys = _line_positions(hor, 1, min_frac)
    xs = _line_positions(ver, 0, min_frac)

    def drawn(img, a, b, pos, horizontal):
        band = img[max(0, pos - 2):pos + 3, a:b] if horizontal else img[a:b, max(0, pos - 2):pos + 3]
        return float(((band > 0).any(axis=0 if horizontal else 1)).mean()) if band.size else 0.0

    best = None
    for i in range(len(xs) - 1):
        for j in range(len(ys) - 1):
            x0, x1, y0, y1 = xs[i], xs[i + 1], ys[j], ys[j + 1]
            area = (x1 - x0) * (y1 - y0) / float(W * H)
            if area < 0.2:
                continue
            sides = min(drawn(hor, x0, x1, y0, True), drawn(hor, x0, x1, y1, True),
                        drawn(ver, y0, y1, x0, False), drawn(ver, y0, y1, x1, False))
            if sides >= 0.8 and (best is None or area > best[0]):
                best = (area, x0, y0, x1, y1, sides)
    if best is None:
        m = int(0.02 * min(W, H))
        return {"x0": m, "y0": m, "x1": W - m, "y1": H - m, "confidence": 0.0, "area_frac": 1.0, "source": "page_fallback"}
    area, x0, y0, x1, y1, sides = best
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "confidence": round(sides * (1.0 if 0.3 <= area <= 0.97 else 0.5), 3),
            "area_frac": round(area, 3), "source": "long_lines"}


def features(bgr: np.ndarray, mm_px: float) -> dict:
    """Capas de rasgos de la hoja:
    - ink: trazos oscuros finos (planimetría, linderos, edificios), sobre cualquier fondo;
    - fill: zonas rellenas de color (calificaciones)."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    k = max(5, int(round(2.0 / mm_px)) | 1)
    blackhat = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    ink = (blackhat > 45).astype(np.uint8) * 255
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    fill = ((hsv[..., 1] > 45) & (hsv[..., 2] > 80)).astype(np.uint8) * 255
    ko = max(3, int(round(1.5 / mm_px)) | 1)
    fill = cv2.morphologyEx(fill, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (ko, ko)))
    return {"gray": gray, "ink": ink, "fill": fill}
