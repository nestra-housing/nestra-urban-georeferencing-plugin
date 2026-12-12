#!/usr/bin/env python3
"""Pruebas del georreferenciador (unittest, sin red ni datos externos).

    python3 -m unittest discover -s skills/urban-plan-georeferencer/tests -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import ugr_backend as B  # noqa: E402
import ugr_common as C  # noqa: E402
import ugr_geo as geo  # noqa: E402
import ugr_grid as grid  # noqa: E402
import ugr_pdf as pdf  # noqa: E402
import ugr_reference as R  # noqa: E402
import ugr_solve as S  # noqa: E402
import ugr_validate as V  # noqa: E402


def synthetic_reference(seed: int = 3) -> R.Reference:
    """Un «catastro» inventado: manzanas irregulares con parcelas, en UTM 31N."""
    rng = np.random.default_rng(seed)
    rings, urban = [], []
    y = 4310000.0
    while y < 4313000:
        x = 365000.0 + rng.uniform(0, 60)
        while x < 368000:
            w, h = rng.uniform(40, 190), rng.uniform(45, 150)
            y0 = y + rng.uniform(-18, 18)
            sk, sv = rng.uniform(-25, 25), rng.uniform(-15, 15)
            n = int(rng.integers(1, 5))
            for i in range(n):
                a, b = x + w * i / n, x + w * (i + 1) / n
                rings.append(np.array([[a, y0 + sv * i / n], [b, y0 + sv * (i + 1) / n], [b + sk, y0 + h + sv * (i + 1) / n],
                                       [a + sk, y0 + h + sv * i / n], [a, y0 + sv * i / n]]))
                urban.append(True)
            x += w + rng.uniform(8, 40)
        y += 160 + rng.uniform(5, 30)
    return R._build(rings, urban, 31, "synthetic")


def synthetic_sheet(ref: R.Reference, path: Path, dpi: float = 101.6, den: float = 1000.0, origin=(366200.0, 4311800.0)) -> dict:
    """Dibuja una hoja 1:den a partir de la referencia: marco, cajetín a la derecha y linderos."""
    W, H = 3000, 2100
    img = np.full((H, W, 3), 255, np.uint8)
    f = {"x0": 150, "y0": 120, "x1": 2400, "y1": 1950}
    mpp = den * 25.4 / dpi / 1000.0
    win = (origin[0], origin[1] - (f["y1"] - f["y0"]) * mpp, origin[0] + (f["x1"] - f["x0"]) * mpp, origin[1])
    lines = ref.raster(win, mpp, "lines")
    blocks = ref.raster(win, mpp, "blocks")
    sub = img[f["y0"]:f["y0"] + lines.shape[0], f["x0"]:f["x0"] + lines.shape[1]]
    sub[blocks > 0] = (120, 220, 250)
    sub[lines > 0] = (0, 0, 0)
    for x in (f["x0"], f["x1"], 2900):
        cv2.line(img, (x, f["y0"]), (x, f["y1"]), (0, 0, 0), 3)
    for yy in (f["y0"], f["y1"]):
        cv2.line(img, (f["x0"], yy), (2900, yy), (0, 0, 0), 3)
    cv2.imwrite(str(path), img)
    truth = np.array([[mpp, 0.0, origin[0] - f["x0"] * mpp], [0.0, -mpp, origin[1] + f["y0"] * mpp]])
    return {"frame": f, "truth": truth, "dpi": dpi, "size": (W, H)}


class GeoTests(unittest.TestCase):
    def test_utm_matches_reference_values(self):
        E, N = geo.geo_to_utm(1.5133597, 39.1045177, 31)       # valores de pyproj (EPSG:4258 -> 25831)
        self.assertAlmostEqual(float(E), 371455.8324, places=3)
        self.assertAlmostEqual(float(N), 4329427.1103, places=3)
        lon, lat = geo.utm_to_geo(E, N, 31)
        self.assertAlmostEqual(float(lon), 1.5133597, places=9)
        self.assertAlmostEqual(float(lat), 39.1045177, places=9)

    def test_ed50_helmert_regions(self):
        for zone, (e, n), exp in ((31, (370000, 4317000), (369905.62, 4316794.26)),      # Ibiza
                                  (30, (440000, 4474000), (439890.91, 4473792.60)),      # Madrid
                                  (29, (540000, 4750000), (539874.58, 4749785.76))):     # Galicia
            lon, lat = geo.utm_to_geo(e, n, zone, geo.INTL24)
            E, N = geo.geo_to_utm(*geo.ed50_to_etrs89_geo(lon, lat), zone)
            self.assertLess(abs(float(E) - exp[0]), 0.15)
            self.assertLess(abs(float(N) - exp[1]), 0.15)

    def test_backend_zone_rule(self):
        self.assertEqual(geo.utm_zone_for(1.5, 39.0), 31)
        self.assertEqual(geo.utm_zone_for(-3.7, 40.4), 30)
        self.assertEqual(geo.utm_zone_for(-8.5, 42.9), 29)
        self.assertEqual(geo.utm_zone_for(-15.4, 28.1), 28)

    def test_fits(self):
        P = np.array([[0, 0], [1000, 0], [1000, 800], [0, 800], [500, 400.0]])
        A = np.array([[0.25, 0.002, 370000.0], [0.002, -0.25, 4317000.0]])
        U = geo.apply(A, P)
        self.assertTrue(np.allclose(geo.fit_similarity(P, U), A, atol=1e-6))
        d = geo.decompose(A)
        self.assertAlmostEqual(d["rotation_deg"], np.degrees(np.arctan2(0.002, 0.25)), places=6)
        self.assertGreater(geo.residuals(geo.fit_backend3(P, U), P, U).max(), 1.0)   # el giro no cabe en 3 parámetros
        A0 = np.array([[0.25, 0, 370000.0], [0, -0.25, 4317000.0]])
        self.assertLess(geo.residuals(geo.fit_backend3(P, geo.apply(A0, P)), P, geo.apply(A0, P)).max(), 1e-6)


class SheetReadingTests(unittest.TestCase):
    def test_scales(self):
        info = {"width_pt": 2592.0, "height_pt": 1728.0}
        self.assertEqual(pdf.rank_scales(pdf.parse_scales("ESCALA 1/1000 (A1) 1/2000 (A3)"), info), [1000, 2000])
        self.assertEqual(pdf.rank_scales(pdf.parse_scales("1/2000 (A3)"), info), [1000, 2000])   # el OCR solo leyó la de A3
        self.assertEqual(pdf.rank_scales(pdf.parse_scales("A1: 1/10.000 A3: 1/20.000"), {"width_pt": 2372, "height_pt": 1678}), [10000, 20000])
        self.assertEqual(pdf.parse_scales("E: 1:5.000")[0]["denominator"], 5000)
        self.assertEqual(pdf.parse_scales("sin escala"), [])

    def test_lattice(self):
        ink = np.zeros((1500, 2000), np.uint8)
        for j in range(5):
            for i in range(7):
                x, y = 137 + i * 263, 91 + j * 263
                cv2.line(ink, (x - 9, y), (x + 9, y), 255, 1)
                cv2.line(ink, (x, y - 9), (x, y + 9), 255, 1)
        frame = {"x0": 20, "y0": 20, "x1": 1980, "y1": 1480}
        lat = grid.fit_lattice(grid.find_crosses(ink, 0.25), frame, 0.25)
        self.assertIsNotNone(lat)
        self.assertAlmostEqual(lat["spacing_px"], 263.0, delta=0.3)
        self.assertEqual(lat["n_nodes"], 35)
        hyp = grid.interval_hypotheses(lat["spacing_mm"], [1500])           # 65,75 mm × 1500 ≈ 98,6 m -> 100 m
        self.assertEqual(hyp[0]["interval_m"], 100)
        self.assertAlmostEqual(hyp[0]["true_denominator"], 100000 / lat["spacing_mm"], places=6)


class ReferenceTests(unittest.TestCase):
    ATOM = ('<entry><title> 35016-PALMAS (LAS) Cadastral Parcels</title><link rel="enclosure" '
            'href="https://www.catastro.hacienda.gob.es/INSPIRE/CadastralParcels/35/35016-OLIVA (LA)/A.ES.SDGC.CP.35016.zip"/></entry>'
            '<entry><link rel="enclosure" href="https://www.catastro.hacienda.gob.es/INSPIRE/CadastralParcels/35/'
            '35017-LAS PALMAS DE GRAN CANARIA/A.ES.SDGC.CP.35017.zip"/></entry>')

    def test_catastro_code_is_not_always_ine(self):
        entries = R.parse_atom(self.ATOM)
        self.assertEqual(len(entries), 2)
        found = R.find_municipality(entries, "35016", "Las Palmas de Gran Canaria")   # INE 35016, Catastro 35017
        self.assertEqual(found["status"], "OK")
        self.assertEqual(found["entry"]["code"], "35017")
        self.assertEqual(R.find_municipality(entries, "35016", "Telde")["status"], "AMBIGUOUS")

    def test_geojson_loader(self):
        fc = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"refcat": "001100100CD61F"}, "geometry": {"type": "Polygon", "coordinates": [[[1.448, 38.982], [1.449, 38.982], [1.449, 38.983], [1.448, 38.982]]]}},
            {"type": "Feature", "properties": {"refcat": "07054A00100001"}, "geometry": {"type": "Polygon", "coordinates": [[[1.45, 38.98], [1.46, 38.98], [1.46, 38.99], [1.45, 38.98]]]}}]}
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "r.geojson"
            p.write_text(json.dumps(fc))
            ref = R.load_geojson(p)
        self.assertEqual((len(ref), ref.zone, ref.urban.tolist()), (2, 31, [True, False]))


class BackendContractTests(unittest.TestCase):
    def test_flatten_documents(self):
        payload = {"content": [{"type": "text", "text": json.dumps([{"id": 1, "documents": [
            {"id": "aa", "filename": "SEU-05.pdf", "doc_type": "urban_plan", "content_hash": "AB" * 32, "public_gcs_path": "https://x/y"}]}])}]}
        docs = B.flatten_documents(payload)
        self.assertEqual(docs[0]["id"], "aa")
        self.assertEqual(docs[0]["content_hash"], "ab" * 32)
        self.assertEqual(C.scrub_signed({"documents": docs})["documents"][0]["url"], "<redacted>")


class EndToEndTests(unittest.TestCase):
    """Una hoja sintética dibujada desde la referencia tiene que volver a su sitio."""

    def _solve(self, den_candidates, **kw):
        ref = synthetic_reference()
        cfg = C.load_config()
        with tempfile.TemporaryDirectory() as td:
            png = Path(td) / "sheet.png"
            meta = synthetic_sheet(ref, png, **kw)
            gray = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
            frame = pdf.detect_frame(gray)
            sheet = {"sheet_id": "synthetic", "dpi": meta["dpi"], "frame_px": frame, "frame_confidence": frame["confidence"],
                     "scale_candidates": den_candidates, "scale_source": "text_layer", "page_number": 1,
                     "page": {"width_pt": meta["size"][0] * 72 / meta["dpi"], "height_pt": meta["size"][1] * 72 / meta["dpi"]}}
            sol = S.solve_sheet(sheet, ref, cfg, png)
        return sol, sheet, meta, cfg

    def test_frame_and_placement(self):
        sol, sheet, meta, cfg = self._solve([1000])
        for k in ("x0", "y0", "x1", "y1"):
            self.assertAlmostEqual(sheet["frame_px"][k], meta["frame"][k], delta=3)
        self.assertEqual(sol["status"], "SOLVED")
        corners = np.array([[150, 120], [2400, 120], [2400, 1950], [150, 1950]], float)
        err = np.hypot(*(geo.apply(np.array(sol["transform_px"]), corners) - geo.apply(meta["truth"], corners)).T).max()
        self.assertLess(err, 1.0)                                  # menos de 1 m en las esquinas a 1:1000
        v = V.evaluate(sol, sheet, cfg["gates"])
        self.assertEqual(v["status"], "ACCEPTED", v["reasons"])
        a = V.build_anchors(sol, sheet, cfg["gates"])
        self.assertEqual(len(a["points"]), 9)
        self.assertTrue(all(isinstance(p["pixel_x"], int) and p["label"].startswith("auto:") for p in a["points"]))
        self.assertLess(a["backend_fit"]["three_param_max_paper_mm"], 1.0)
        self.assertFalse(a["use_affine"])

    def test_wrong_printed_scale_is_not_accepted(self):
        # la hoja está a 1:1000 pero «el cajetín» dice 1:1100: no puede salir ACCEPTED con una escala que no cuadra
        sol, sheet, meta, cfg = self._solve([1100])
        v = V.evaluate(sol, sheet, cfg["gates"])
        self.assertNotEqual(v["status"], "ACCEPTED")



class SubmitRulesTests(unittest.TestCase):
    """Reglas de envío con el backend simulado: nunca se pisa a una persona y el simulacro no envía."""

    def _run(self, existing_anchors, live=False, in_grid=False, replace=False):
        import argparse
        import contextlib
        import io
        import ugr
        sent = []
        payload = {"sheet_id": "h1", "normative_document_id": "doc-1", "page": 1, "use_affine": False, "within_backend_tolerance": True,
                   "points": [{"pixel_x": 10 * i, "pixel_y": 10 * i, "lat": 39.0, "lon": 1.5, "label": f"auto:reference_match:{i}"} for i in range(1, 5)],
                   "map_frame": {"x_min": 0, "y_min": 0, "x_max": 100, "y_max": 100}, "map_scale_denominator": 1000,
                   "corners_lonlat": [[1.5, 39.0], [1.51, 39.0], [1.51, 38.99], [1.5, 38.99]]}

        class Resp:
            status = 200

            def json(self):
                return {"corners": payload["corners_lonlat"], "confidence_tier": "anchored"}

        orig = (B.grid_distribution, B.page_state, B.submit_page, B.submit_grid)
        cell = {"normative_document_id": "doc-1", "anchor_points": existing_anchors, "confidence_tier": "anchored" if existing_anchors else None}
        B.grid_distribution = lambda mid: {"status": "CONFIRMED", "cells": {"doc-1": cell}} if in_grid else None
        B.page_state = lambda mid, doc, page: {"anchors": existing_anchors, "corners": payload["corners_lonlat"]} if existing_anchors else None
        B.submit_page = lambda mid, doc, page, p: sent.append(("page", doc)) or Resp()
        B.submit_grid = lambda mid, doc, p: sent.append(("grid", doc)) or Resp()
        try:
            with tempfile.TemporaryDirectory() as td:
                run = Path(td)
                C.atomic_write_json(run / "municipality.json", {"municipality_id": 3556, "ine": "07054", "name": "x"})
                C.atomic_write_json(run / "anchors" / "h1.json", payload)
                C.atomic_write_json(run / "validation.json", {"sheets": [{"sheet_id": "h1", "status": "ACCEPTED", "reasons": [], "checks": {}}]})
                with contextlib.redirect_stdout(io.StringIO()):
                    code = ugr.cmd_submit(argparse.Namespace(run=str(run), live=live, replace_existing=replace))
                res = C.read_json(run / "submit.json")["results"][0]
        finally:
            B.grid_distribution, B.page_state, B.submit_page, B.submit_grid = orig
        return code, res, sent

    def test_dry_run_sends_nothing(self):
        code, res, sent = self._run([])
        self.assertEqual((code, res["action"], res["route"], sent), (0, "WOULD_SUBMIT", "georeferenced_page", []))

    def test_live_page_route_is_verified(self):
        code, res, sent = self._run([], live=True)
        self.assertEqual((code, res["action"], sent), (0, "SUBMITTED", [("page", "doc-1")]))
        self.assertTrue(res["verify"]["ok"])

    def test_human_anchors_are_never_replaced(self):
        human = [{"pixel_x": 1, "pixel_y": 2, "lat": 39.0, "lon": 1.5, "label": "A"}] * 4
        for in_grid in (False, True):
            code, res, sent = self._run(human, live=True, in_grid=in_grid)
            self.assertEqual((res["action"], sent), ("SKIP_ANCHORED_BY_PERSON", []))

    def test_own_anchors_can_be_refreshed(self):
        own = [{"pixel_x": 1, "pixel_y": 2, "lat": 39.0, "lon": 1.5, "label": "auto:reference_match:1"}] * 4
        code, res, sent = self._run(own, live=True)
        self.assertEqual(res["action"], "SUBMITTED")

    def test_grid_route_when_document_is_in_confirmed_grid(self):
        code, res, sent = self._run([], live=True, in_grid=True)
        self.assertEqual((res["route"], sent), ("anchored_grid", [("grid", "doc-1")]))


if __name__ == "__main__":
    unittest.main()
