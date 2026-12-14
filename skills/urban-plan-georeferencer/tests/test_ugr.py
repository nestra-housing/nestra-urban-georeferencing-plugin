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


def _run_dir(td, municipality_id=3556) -> Path:
    run = Path(td)
    C.atomic_write_json(run / "municipality.json", {"municipality_id": municipality_id, "ine": "07054", "name": "x"})
    return run


def _quiet(fn, *args):
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        code = fn(*args)
    return code, (json.loads(buf.getvalue()) if buf.getvalue().strip().startswith("{") else None)


def _fake_sheet(i, **over):
    base = {"normative_document_id": f"00000000-0000-0000-0000-{i:012d}", "filename": f"H-{i:02d}.pdf", "doc_type": "urban_plan",
            "other_categories": [], "layer_categories": ["qualification"], "content_hash": f"{i:064x}",
            "download_url": f"https://storage.googleapis.com/bucket/h{i}?X-Goog-Signature=abc", "route": "georeferenced_page", "placements": []}
    return {**base, **over}


class PlanSheetsReadingTests(unittest.TestCase):
    """Las hojas se leen por MCP: el script pide las páginas que faltan y comprueba lo que descarga."""

    def _inventory(self, run):
        import argparse
        import ugr
        return _quiet(ugr.cmd_inventory, argparse.Namespace(run=str(run), folder=None, doc_types=None, only=None, limit=None, max_pages=40))

    def test_asks_for_each_missing_page(self):
        with tempfile.TemporaryDirectory() as td:
            run = _run_dir(td)
            code, out = self._inventory(run)
            self.assertEqual((code, out["status"]), (C.EXIT_NEED_CALL, "NEED_MCP_CALL"))
            self.assertEqual(out["next_call"]["tool"], "get_plan_sheets")
            self.assertEqual(out["next_call"]["args"], {"municipality_id": 3556, "limit": 25, "offset": 0})
            page = {"municipality_id": 3556, "total": 30, "limit": 25, "offset": 0, "distribution": None, "sheets": [_fake_sheet(i) for i in range(25)]}
            # el agente guarda la respuesta tal cual; a veces llega con el envoltorio MCP
            C.atomic_write_json(out["next_call"]["save_response_to"], {"content": [{"type": "text", "text": json.dumps(page)}]})
            code, out = self._inventory(run)
            self.assertEqual((code, out["read"], out["next_call"]["args"]["offset"]), (C.EXIT_NEED_CALL, 25, 25))

    def test_download_must_match_the_backend_hash(self):
        import ugr_common
        with tempfile.TemporaryDirectory() as td:
            run = _run_dir(td)
            page = {"municipality_id": 3556, "total": 1, "limit": 25, "offset": 0, "distribution": None, "sheets": [_fake_sheet(1)]}
            C.atomic_write_json(B.pages_dir(run) / "p00000.json", page)
            real = ugr_common.http_download

            def fake(url, dest, headers=None, timeout=600):
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(b"otro fichero")
                return 200
            ugr_common.http_download = fake
            try:
                code, out = self._inventory(run)
            finally:
                ugr_common.http_download = real
            self.assertEqual(code, C.EXIT_NOTHING)
            self.assertIn("content_hash", out["download_problems"][0]["problem"])
            self.assertEqual(out["refetch_calls"][0]["args"]["offset"], 0)
            self.assertFalse(list((run / "raw").glob("*.pdf")))                      # no se trabaja sobre un fichero que no es el del backend
            self.assertEqual(C.read_json(B.pages_dir(run) / "p00000.json")["sheets"][0]["download_url"], "<redacted>")

    def test_listing_state(self):
        with tempfile.TemporaryDirectory() as td:
            run = _run_dir(td)
            self.assertEqual(B.next_offset(B.load_plan_sheets(run)), 0)
            C.atomic_write_json(B.pages_dir(run) / "p00025.json", {"total": 30, "offset": 25, "sheets": [_fake_sheet(i) for i in range(25, 30)]})
            self.assertEqual(B.next_offset(B.load_plan_sheets(run)), 0)                # falta la primera página
            C.atomic_write_json(B.pages_dir(run) / "p00000.json", {"total": 30, "offset": 0, "sheets": [_fake_sheet(i) for i in range(25)]})
            state = B.load_plan_sheets(run)
            self.assertEqual((B.next_offset(state), len(state["sheets"])), (None, 30))
        self.assertEqual(set(C.load_config()["backend"]["sheet_doc_types"]), {"urban_plan", "management_plan", "classification_plan", "height", "heritage"})
        self.assertEqual(B.sheet_categories(_fake_sheet(1, other_categories=["height"])), ["urban_plan", "height"])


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
        gap = np.abs(np.array(a["expected_corners_lonlat"]) - np.array(a["corners_lonlat"])).max()
        self.assertLess(gap, 1e-5)                                 # el ajuste del backend deja el marco donde lo puso el plugin

    def test_wrong_printed_scale_is_not_accepted(self):
        # la hoja está a 1:1000 pero «el cajetín» dice 1:1100: no puede salir ACCEPTED con una escala que no cuadra
        sol, sheet, meta, cfg = self._solve([1100])
        v = V.evaluate(sol, sheet, cfg["gates"])
        self.assertNotEqual(v["status"], "ACCEPTED")



class SubmitFlowTests(unittest.TestCase):
    """El envío va por submit_sheet_anchors: el script prepara las llamadas y comprueba las respuestas."""

    CORNERS = [[1.5, 39.0], [1.51, 39.0], [1.51, 38.99], [1.5, 38.99]]

    def _run(self, td, n=1, placements=None, use_affine=False, route="georeferenced_page"):
        run = _run_dir(td)
        sheets, verdicts = [], []
        for i in range(1, n + 1):
            sid, doc = f"h{i}", f"00000000-0000-0000-0000-{i:012d}"
            sheets.append({"sheet_id": sid, "is_map": True, "normative_document_id": doc, "sha256": f"{i:064x}", "backend_route": route,
                           "placements": placements or [], "page_number": 1})
            C.atomic_write_json(run / "anchors" / f"{sid}.json", {
                "sheet_id": sid, "normative_document_id": doc, "page": 1, "use_affine": use_affine, "within_backend_tolerance": True,
                "method": "reference_match", "map_scale_denominator": 1000, "map_frame": {"x_min": 0, "y_min": 0, "x_max": 100, "y_max": 100},
                "points": [{"pixel_x": 10 * k, "pixel_y": 10 * k, "lat": 39.0, "lon": 1.5, "label": f"auto:reference_match:{k}"} for k in range(1, 10)],
                "expected_corners_lonlat": self.CORNERS, "corners_lonlat": self.CORNERS})
            verdicts.append({"sheet_id": sid, "status": "ACCEPTED", "reasons": [], "checks": {}})
        C.save_sheets(run, sheets)
        C.atomic_write_json(run / "validation.json", {"sheets": verdicts})
        return run

    def _submit(self, run, live=False, replace=False):
        import argparse
        import ugr
        return _quiet(ugr.cmd_submit, argparse.Namespace(run=str(run), live=live, replace_existing=replace))

    def _submitted(self, run):
        import argparse
        import ugr
        return _quiet(ugr.cmd_submitted, argparse.Namespace(run=str(run)))

    def _answer(self, call, status, corners=None, **extra):
        args = C.read_json(call["call_file"])["args"]
        C.atomic_write_json(call["save_response_to"], {"municipality_id": args["municipality_id"], "dry_run": args["dry_run"], "sheets": [
            {"normative_document_id": s["normative_document_id"], "page": s["page"], "status": status, "route": "georeferenced_page",
             "corners": corners or self.CORNERS, **extra} for s in args["sheets"]]})

    def test_call_follows_the_backend_contract(self):
        with tempfile.TemporaryDirectory() as td:
            run = self._run(td)
            code, out = self._submit(run)
            self.assertEqual((code, out["phase"], out["tool"]), (0, "dry", "submit_sheet_anchors"))
            call = C.read_json(out["calls"][0]["call_file"])
            self.assertEqual(set(call["args"]), {"municipality_id", "sheets", "dry_run", "replace_manual"})
            self.assertTrue(call["args"]["dry_run"])
            sheet = call["args"]["sheets"][0]
            self.assertEqual(set(sheet), {"normative_document_id", "page", "content_hash", "points", "map_frame", "map_scale_denominator", "use_affine", "method"})
            self.assertEqual((len(sheet["content_hash"]), len(sheet["points"]), set(sheet["points"][0])), (64, 9, {"pixel_x", "pixel_y", "lat", "lon"}))

    def test_dry_run_then_live(self):
        with tempfile.TemporaryDirectory() as td:
            run = self._run(td)
            with self.assertRaises(SystemExit) as early:                       # no hay envío real sin simulacro verificado
                self._submit(run, live=True)
            self.assertEqual(early.exception.code, C.EXIT_GATE)
            _, out = self._submit(run)
            self.assertEqual(self._submitted(run)[0], C.EXIT_NEED_CALL)       # la respuesta aún no está guardada
            self._answer(out["calls"][0], "would_store")
            code, res = self._submitted(run)
            self.assertEqual((code, res["counts"], res["next"]), (0, {"WOULD_STORE": 1}, "ugr.py submit RUN --live"))
            _, out = self._submit(run, live=True)
            self.assertFalse(C.read_json(out["calls"][0]["call_file"])["args"]["dry_run"])
            self._answer(out["calls"][0], "stored")
            code, res = self._submitted(run)
            self.assertEqual((code, res["counts"]), (0, {"STORED": 1}))

    def test_refusal_and_wrong_corners_are_not_success(self):
        with tempfile.TemporaryDirectory() as td:
            run = self._run(td)
            _, out = self._submit(run)
            self._answer(out["calls"][0], "would_store", corners=[[1.6, 39.0], [1.61, 39.0], [1.61, 38.99], [1.6, 38.99]])
            code, res = self._submitted(run)
            self.assertEqual((code, res["problems"][0]["verify"]["ok"]), (C.EXIT_GATE, False))
            code, out = self._submit(run, live=True)                            # nada superó el simulacro: no hay qué enviar
            self.assertEqual((code, out["counts"], out["calls"]), (C.EXIT_NOTHING, {"SKIP_NOT_CLEARED_IN_DRY_RUN": 1}, []))
        with tempfile.TemporaryDirectory() as td:
            run = self._run(td)
            _, out = self._submit(run)
            self._answer(out["calls"][0], "would_store")
            self._submitted(run)
            _, out = self._submit(run, live=True)
            self._answer(out["calls"][0], "refused", error={"code": "residual_too_high", "message": "7.2 mm"})
            code, res = self._submitted(run)
            self.assertEqual((code, res["problems"][0]["error"]["code"]), (C.EXIT_PERSIST, "residual_too_high"))

    def test_existing_placements_decide_before_anything_is_sent(self):
        manual = [{"page": 1, "state": "anchored", "source": "manual", "anchor_count": 4}]
        with tempfile.TemporaryDirectory() as td:
            run = self._run(td, placements=manual)
            code, out = self._submit(run)
            self.assertEqual((code, out["counts"], out["calls"]), (C.EXIT_NOTHING, {"SKIP_ANCHORED_BY_PERSON": 1}, []))
            code, out = self._submit(run, replace=True)                        # solo si la persona lo pide
            self.assertTrue(C.read_json(out["calls"][0]["call_file"])["args"]["replace_manual"])
        with tempfile.TemporaryDirectory() as td:
            run = self._run(td, placements=[{"page": 1, "state": "anchored", "source": "auto", "anchor_count": 9}])
            self.assertEqual(self._submit(run)[1]["counts"], {"SEND": 1})      # lo propio se puede rehacer
        with tempfile.TemporaryDirectory() as td:
            run = self._run(td, placements=[{"page": 1, "state": "grid_bridge", "source": "manual", "anchor_count": 0}], route="height_document")
            self.assertEqual(self._submit(run)[1]["counts"], {"SKIP_FOLLOWS_GRID": 1})
        with tempfile.TemporaryDirectory() as td:
            run = self._run(td, use_affine=True, route="anchored_grid")
            self.assertEqual(self._submit(run)[1]["counts"], {"SKIP_ROUTE_NEEDS_ROTATION": 1})

    def test_ten_sheets_per_call(self):
        with tempfile.TemporaryDirectory() as td:
            run = self._run(td, n=23)
            _, out = self._submit(run)
            self.assertEqual([c["sheets"] for c in out["calls"]], [10, 10, 3])


class PackagingTests(unittest.TestCase):
    """La versión es una sola: plugin.json, marketplace.json y la entrada del changelog."""

    def test_versions_agree(self):
        root = Path(__file__).resolve().parents[3]
        manifest = root / ".claude-plugin" / "plugin.json"
        if not manifest.exists():
            self.skipTest("skill instalada suelta, sin manifiesto de plugin")
        plugin = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertRegex(plugin["version"], r"^\d+\.\d+\.\d+$")
        market = json.loads((root / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        versions = [p["version"] for p in market["plugins"] if p["name"] == plugin["name"]]
        self.assertEqual(versions, [plugin["version"]])
        if (root / "CHANGELOG.md").exists():
            self.assertIn(f"## [{plugin['version']}]", (root / "CHANGELOG.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
