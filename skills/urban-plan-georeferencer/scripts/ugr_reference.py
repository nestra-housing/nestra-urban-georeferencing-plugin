#!/usr/bin/env python3
"""Cartografía de referencia ya georreferenciada contra la que se coloca una hoja.

Proveedores: parcelas del Catastro (INSPIRE CadastralParcels, ATOM por municipio) y
cualquier GeoJSON de polígonos (parcelas, manzanas, zonas de un visor oficial, DWG
municipal exportado). Todo se guarda en UTM ETRS89 del huso del municipio.
"""
from __future__ import annotations

import json
import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import cv2
import numpy as np

import ugr_geo as geo
from ugr_common import fold, http_download, http_request, log

ATOM_PROVINCE = "https://www.catastro.hacienda.gob.es/INSPIRE/CadastralParcels/{p}/ES.SDGC.CP.atom_{p}.xml"
_RUSTIC_RE = re.compile(r"^\d{5}[A-Z]\d{8}$")
NO_DGC_PROVINCES = {"01": "Álava", "20": "Gipuzkoa", "48": "Bizkaia", "31": "Navarra"}  # catastros forales


class Reference:
    """Anillos de polígonos en UTM (ETRS89) con su caja y si son urbanos."""

    def __init__(self, coords: np.ndarray, offsets: np.ndarray, urban: np.ndarray, zone: int, source: str):
        self.coords, self.offsets, self.urban, self.zone, self.source = coords, offsets, urban, zone, source
        n = len(offsets) - 1
        self.boxes = np.zeros((n, 4))
        for i in range(n):
            r = coords[offsets[i]:offsets[i + 1]]
            self.boxes[i] = (r[:, 0].min(), r[:, 1].min(), r[:, 0].max(), r[:, 1].max())
        self.bbox = (self.boxes[:, 0].min(), self.boxes[:, 1].min(), self.boxes[:, 2].max(), self.boxes[:, 3].max()) if n else (0, 0, 0, 0)

    def __len__(self) -> int:
        return len(self.offsets) - 1

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(path, coords=self.coords.astype(np.float64), offsets=self.offsets, urban=self.urban,
                            zone=np.array(self.zone), source=np.array(self.source))

    @classmethod
    def load(cls, path: Path) -> "Reference":
        z = np.load(path, allow_pickle=False)
        return cls(z["coords"], z["offsets"], z["urban"], int(z["zone"]), str(z["source"]))

    def raster(self, window: tuple, res: float, kind: str) -> np.ndarray:
        """Dibuja la referencia en la ventana UTM (x0,y0,x1,y1) a `res` m/píxel.
        kind = 'lines' (linderos) o 'blocks' (parcelas urbanas rellenas = manzanas)."""
        x0, y0, x1, y1 = window
        W, H = int(round((x1 - x0) / res)), int(round((y1 - y0) / res))
        if W * H > 120e6:
            raise MemoryError(f"ventana de referencia demasiado grande: {W}x{H}")
        img = np.zeros((H, W), np.uint8)
        b = self.boxes
        sel = np.flatnonzero((b[:, 2] >= x0) & (b[:, 0] <= x1) & (b[:, 3] >= y0) & (b[:, 1] <= y1))
        polys = []
        for i in sel:
            if kind == "blocks" and not self.urban[i]:
                continue
            r = self.coords[self.offsets[i]:self.offsets[i + 1]]
            polys.append(np.c_[(r[:, 0] - x0) / res, (y1 - r[:, 1]) / res].round().astype(np.int32))
        if polys:
            if kind == "blocks":
                cv2.fillPoly(img, polys, 255)
            else:
                cv2.polylines(img, polys, True, 255, 1)
        return img


def _build(rings: list[np.ndarray], urban: list[bool], zone: int, source: str) -> Reference:
    offsets = np.zeros(len(rings) + 1, np.int64)
    offsets[1:] = np.cumsum([len(r) for r in rings])
    coords = np.vstack(rings) if rings else np.zeros((0, 2))
    return Reference(coords, offsets, np.array(urban, bool), zone, source)


def _is_urban(ref: str | None, area: float | None, props: dict | None = None) -> bool:
    tipo = fold((props or {}).get("tipo") or "")
    if tipo:
        return tipo.startswith("URB")
    if ref:
        return not _RUSTIC_RE.match(ref.strip().upper())
    return area is not None and area < 3000


def load_geojson(path: Path, zone: int | None = None) -> Reference:
    """GeoJSON de polígonos en lon/lat (o ya en UTM si las coordenadas son métricas)."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    rings, urban = [], []
    for ft in data.get("features", []):
        g, props = ft.get("geometry"), ft.get("properties") or {}
        if not g or g["type"] not in ("Polygon", "MultiPolygon"):
            continue
        ref = props.get("refcat") or props.get("nationalCadastralReference") or props.get("localId")
        area = props.get("areaValue_m2") or props.get("areaValue")
        u = _is_urban(ref, area, props)
        for poly in ([g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]):
            for ring in poly:
                a = np.asarray(ring, float)[:, :2]
                if len(a) < 3:
                    continue
                if np.abs(a).max() <= 180:  # lon/lat
                    if zone is None:
                        zone = geo.utm_zone_for(float(a[0, 0]), float(a[0, 1]))
                    E, N = geo.geo_to_utm(a[:, 0], a[:, 1], zone)
                    a = np.c_[E, N]
                rings.append(a)
                urban.append(u)
    if zone is None:
        raise ValueError(f"{path}: coordenadas métricas sin huso; pasa --zone")
    return _build(rings, urban, zone, f"geojson:{Path(path).name}")


def load_inspire_zip(path: Path) -> Reference:
    """Parcelas del ZIP INSPIRE del Catastro (A.ES.SDGC.CP.<código>.zip), en su UTM ETRS89 de origen."""
    rings, urban, zone = [], [], None
    with zipfile.ZipFile(path) as zf:
        name = next(n for n in zf.namelist() if n.lower().endswith("cadastralparcel.gml"))
        with zf.open(name) as f:
            cur: list[np.ndarray] = []
            for ev, el in ET.iterparse(f, events=("end",)):
                tag = el.tag.rsplit("}", 1)[-1]
                if tag == "posList" and el.text:
                    v = np.array(el.text.split(), float)
                    if len(v) >= 6:
                        cur.append(v.reshape(-1, 2))
                elif tag == "MultiSurface" and zone is None:
                    m = re.search(r"EPSG(?:/0/|::?)(\d+)", el.get("srsName", ""))
                    if m:
                        zone = int(m[1]) % 100
                elif tag == "CadastralParcel":
                    ref = next((c.text for c in el if c.tag.endswith("nationalCadastralReference")), None)
                    u = _is_urban(ref, None)
                    rings.extend(cur)
                    urban.extend([u] * len(cur))
                    cur = []
                    el.clear()
    if zone is None:
        raise ValueError(f"{path}: no se reconoce el sistema de referencia del GML")
    return _build(rings, urban, zone, f"catastro_inspire:{Path(path).name}")


def parse_atom(xml_text: str) -> list[dict]:
    """Entradas del ATOM provincial: código catastral, nombre y URL del ZIP de cada municipio."""
    out = []
    for m in re.finditer(r'href="([^"]+/(\d{5})-([^/"]+)/A\.ES\.SDGC\.CP\.\d{5}\.zip)"', xml_text):
        out.append({"url": m[1].replace(" ", "%20"), "code": m[2], "name": m[3]})
    return out


def find_municipality(entries: list[dict], ine: str, name: str | None, catastro_code: str | None = None) -> dict:
    """El código catastral suele coincidir con el INE, pero no siempre (capitales: 900): se
    comprueba el nombre y, si no cuadra, se busca por nombre. Sin coincidencia clara no se elige."""
    by_code = {e["code"]: e for e in entries}
    if catastro_code:
        if catastro_code in by_code:
            return {"status": "OK", "entry": by_code[catastro_code], "by": "catastro_code"}
        return {"status": "NOT_FOUND", "candidates": []}
    toks = {t for t in re.split(r"[^A-Z0-9]+", fold(name or "")) if len(t) > 2}

    def overlap(e):
        et = {t for t in re.split(r"[^A-Z0-9]+", fold(e["name"])) if len(t) > 2}
        return len(toks & et) / max(1, min(len(toks), len(et)))
    e = by_code.get(ine)
    if e and (not toks or overlap(e) >= 0.5):
        return {"status": "OK", "entry": e, "by": "ine_code"}
    scored = sorted(((overlap(x), x) for x in entries), key=lambda t: -t[0])
    good = [x for s, x in scored if s >= 0.99]
    if len(good) == 1:
        return {"status": "OK", "entry": good[0], "by": "name"}
    return {"status": "AMBIGUOUS", "candidates": [x for s, x in scored[:5] if s > 0],
            "same_code_entry": e}


def download_catastro(ine: str, name: str | None, dest_dir: Path, catastro_code: str | None = None) -> dict:
    """Descarga el ZIP de parcelas del municipio desde el ATOM del Catastro."""
    prov = ine[:2]
    if prov in NO_DGC_PROVINCES:
        return {"status": "NO_DGC", "detail": f"{NO_DGC_PROVINCES[prov]} tiene catastro foral: aporta la referencia con --geojson"}
    r = http_request(ATOM_PROVINCE.format(p=prov))
    if r.status != 200:
        return {"status": "ATOM_UNAVAILABLE", "http": r.status, "url": ATOM_PROVINCE.format(p=prov)}
    found = find_municipality(parse_atom(r.body.decode("latin-1", errors="replace")), ine, name, catastro_code)
    if found["status"] != "OK":
        return found
    e = found["entry"]
    dest = dest_dir / f"A.ES.SDGC.CP.{e['code']}.zip"
    if not dest.exists():
        log(f"descargando Catastro {e['code']} {e['name']}")
        st = http_download(e["url"], dest)
        if st != 200:
            return {"status": "DOWNLOAD_FAILED", "http": st, "url": e["url"]}
    return {"status": "OK", "zip": str(dest), "catastro_code": e["code"], "catastro_name": e["name"], "matched_by": found["by"]}
