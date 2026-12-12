#!/usr/bin/env python3
"""Encaje de una hoja contra la cartografía de referencia (correlación normalizada).

Dos canales, cada uno contra su homólogo de la referencia:
  ink  (trazos de la hoja)   <-> lines  (linderos de parcela)
  fill (zonas de color)      <-> blocks (parcelas urbanas rellenas = manzanas)

Búsqueda en pirámide: posición gruesa en todo el municipio, varios candidatos, y
afinado por niveles. Después, cada tesela de la hoja se encaja por separado: esas
teselas son los puntos de control con los que se ajusta y se valida la colocación.
"""
from __future__ import annotations

import cv2
import numpy as np

PAIRS = (("ink", "lines"), ("fill", "blocks"))


def _blur(img: np.ndarray, sigma: float) -> np.ndarray:
    return cv2.GaussianBlur(img.astype(np.float32), (0, 0), sigma)


def _subpixel(m: np.ndarray, x: int, y: int) -> tuple[float, float]:
    dx = dy = 0.0
    if 0 < x < m.shape[1] - 1:
        l, c, r = m[y, x - 1], m[y, x], m[y, x + 1]
        d = l - 2 * c + r
        dx = float(0.5 * (l - r) / d) if d < 0 else 0.0
    if 0 < y < m.shape[0] - 1:
        u, c, b = m[y - 1, x], m[y, x], m[y + 1, x]
        d = u - 2 * c + b
        dy = float(0.5 * (u - b) / d) if d < 0 else 0.0
    return x + float(np.clip(dx, -0.5, 0.5)), y + float(np.clip(dy, -0.5, 0.5))


class Matcher:
    def __init__(self, ref, feats: dict, frame: dict, min_content: float = 0.004):
        self.ref, self.frame = ref, frame
        x0, y0, x1, y1 = frame["x0"], frame["y0"], frame["x1"], frame["y1"]
        self.pyr: dict[str, list[np.ndarray]] = {}
        self.weights: dict[str, float] = {}
        for ch, _ in PAIRS:
            m = np.zeros_like(feats[ch])
            m[y0:y1, x0:x1] = feats[ch][y0:y1, x0:x1]
            frac = float((m[y0:y1, x0:x1] > 0).mean())
            ok = frac >= min_content and (ch == "ink" or 0.02 <= frac <= 0.97)
            self.weights[ch] = (1.0 if ch == "ink" else min(1.0, frac / 0.15)) if ok else 0.0
            levels = [m]
            while min(levels[-1].shape) > 64:
                levels.append(cv2.resize(levels[-1], None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA))
            self.pyr[ch] = levels
        self.content = {ch: float((self.pyr[ch][0][y0:y1, x0:x1] > 0).mean()) for ch, _ in PAIRS}

    # ------------------------------------------------------------ plantillas
    def local_bounds(self, A: np.ndarray, rect: tuple | None = None) -> tuple:
        x0, y0, x1, y1 = rect or (self.frame["x0"], self.frame["y0"], self.frame["x1"], self.frame["y1"])
        c = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], float) @ A[:, :2].T + A[:, 2]
        return c[:, 0].min(), c[:, 1].min(), c[:, 0].max(), c[:, 1].max()

    def template(self, ch: str, A: np.ndarray, res: float, rect: tuple | None = None):
        """Rasgos de la hoja llevados a norte arriba, a `res` m/píxel, con la transformación A
        (píxel -> metros). Devuelve la imagen y (x mínima, y máxima) de su esquina superior izquierda."""
        lx0, ly0, lx1, ly1 = self.local_bounds(A, rect)
        W, H = max(8, int(round((lx1 - lx0) / res))), max(8, int(round((ly1 - ly0) / res)))
        mpp = float(np.hypot(A[0, 0], A[1, 0]))
        lvl = int(np.clip(np.floor(np.log2(max(1.0, res / mpp))), 0, len(self.pyr[ch]) - 1))
        f = 2.0 ** lvl
        M = np.array([[A[0, 0] * f / res, A[0, 1] * f / res, (A[0, 2] - lx0) / res],
                      [-A[1, 0] * f / res, -A[1, 1] * f / res, (ly1 - A[1, 2]) / res]])
        src = self.pyr[ch][lvl]
        if rect is not None:  # solo la tesela
            keep = np.zeros_like(src)
            a, b, c, d = (int(v / f) for v in rect)
            keep[b:d, a:c] = src[b:d, a:c]
            src = keep
        img = cv2.warpAffine(src, M, (W, H), flags=cv2.INTER_LINEAR)
        return img, (lx0, ly1)

    # ------------------------------------------------------------ correlación
    def score_map(self, A: np.ndarray, res: float, window: tuple, sigma: float = 1.2, rect: tuple | None = None,
                  mask_empty: bool = False):
        """Mapa de correlación combinado de los canales útiles. El índice (v, u) del mapa es la
        esquina superior izquierda de la plantilla en la ventana de referencia."""
        total, wsum, origin, shape = None, 0.0, None, None
        for ch, kind in PAIRS:
            w = self.weights[ch]
            if w <= 0:
                continue
            T, origin = self.template(ch, A, res, rect)
            if float((T > 0).mean()) < 0.002:
                continue
            R = self.ref.raster(window, res, kind)
            if R.shape[0] <= T.shape[0] or R.shape[1] <= T.shape[1]:
                continue
            Rb, Tb = _blur(R, sigma), _blur(T, sigma)
            m = cv2.matchTemplate(Rb, Tb, cv2.TM_CCOEFF_NORMED)
            m = np.nan_to_num(m, nan=-1.0, posinf=-1.0, neginf=-1.0)
            np.clip(m, -1.0, 1.0, out=m)
            # donde la referencia está casi vacía no puede caer una hoja con contenido
            if mask_empty:
                dens = cv2.boxFilter((R > 0).astype(np.float32), -1, (T.shape[1], T.shape[0]), anchor=(0, 0),
                                     normalize=True, borderType=cv2.BORDER_CONSTANT)[:m.shape[0], :m.shape[1]]
                m[dens < 0.1 * float((T > 0).mean())] = -1.0
            total = m * w if total is None else total + m * w
            wsum += w
            shape = T.shape
        if total is None:
            return None, None, None
        return total / wsum, origin, shape

    def _translation(self, u: float, v: float, res: float, window: tuple, origin: tuple) -> tuple[float, float]:
        return window[0] + u * res - origin[0], window[3] - v * res - origin[1]

    def coarse(self, A: np.ndarray, window: tuple, res: float, top_k: int = 6) -> list[dict]:
        m, origin, shape = self.score_map(A, res, window, mask_empty=True)
        if m is None:
            return []
        m = m.copy()
        out, rad = [], max(4, min(shape) // 2)
        for _ in range(top_k):
            _, val, _, (x, y) = cv2.minMaxLoc(m)
            if val <= -1:
                break
            u, v = _subpixel(m, x, y)
            tE, tN = self._translation(u, v, res, window, origin)
            out.append({"score": float(val), "tE": tE, "tN": tN, "res": res})
            m[max(0, y - rad):y + rad + 1, max(0, x - rad):x + rad + 1] = -1.0
        return out

    def refine(self, A: np.ndarray, tE: float, tN: float, res: float, radius_m: float, rect: tuple | None = None,
               prior: float = 0.0) -> dict | None:
        """Afinado local: busca la traslación en ±radius_m alrededor de (tE, tN)."""
        lx0, ly0, lx1, ly1 = self.local_bounds(A, rect)
        window = (lx0 + tE - radius_m, ly0 + tN - radius_m, lx1 + tE + radius_m, ly1 + tN + radius_m)
        m, origin, shape = self.score_map(A, res, window, rect=rect)
        if m is None:
            return None
        if prior > 0:  # entre picos parecidos (tramas repetidas) gana el más cercano a la colocación de partida
            yy, xx = np.mgrid[0:m.shape[0], 0:m.shape[1]]
            d2 = ((xx - (m.shape[1] - 1) / 2.0) ** 2 + (yy - (m.shape[0] - 1) / 2.0) ** 2) / max(1.0, (radius_m / res) ** 2)
            _, _, _, (x, y) = cv2.minMaxLoc((m - prior * d2).astype(np.float32))
            val = float(m[y, x])
        else:
            _, val, _, (x, y) = cv2.minMaxLoc(m)
        u, v = _subpixel(m, x, y)
        t2 = self._translation(u, v, res, window, origin)
        mm = m.copy()
        r = max(2, int(round(3.0 / max(res, 1e-6)))) if res < 3 else 2
        mm[max(0, y - r):y + r + 1, max(0, x - r):x + r + 1] = -1.0
        second = float(mm.max()) if mm.size else -1.0
        return {"score": float(val), "second": second, "tE": float(t2[0]), "tN": float(t2[1]), "res": res}

    def locate(self, A: np.ndarray, window: tuple, levels: list[float], top_k: int = 6) -> list[dict]:
        """Posición de la hoja en la ventana: gruesa en el primer nivel y afinada en los siguientes
        para cada candidato. Devuelve los candidatos ordenados por la correlación del nivel más fino."""
        cands = self.coarse(A, window, levels[0], top_k)
        out = []
        for c in cands:
            cur, ok = dict(c), True
            for i, res in enumerate(levels[1:], 1):
                r = self.refine(A, cur["tE"], cur["tN"], res, radius_m=2.5 * levels[i - 1])
                if r is None:
                    ok = False
                    break
                cur = r
            if ok:
                cur["coarse_score"] = c["score"]
                out.append(cur)
        out.sort(key=lambda d: -d["score"])
        merged: list[dict] = []
        for c in out:  # el mismo sitio alcanzado desde dos candidatos cuenta una vez
            if all(np.hypot(c["tE"] - o["tE"], c["tN"] - o["tN"]) > 4 * levels[-1] for o in merged):
                merged.append(c)
        return merged

    def tiles(self, A_utm: np.ndarray, res: float, nx: int, ny: int, radius_m: float, min_content: float = 0.01,
              prior: float = 0.0) -> list[dict]:
        """Encaja cada tesela de la hoja por separado alrededor de la colocación A_utm (píxel -> UTM).
        Cada tesela con contenido da un punto de control: su centro en la hoja y dónde cae de verdad."""
        x0, y0, x1, y1 = self.frame["x0"], self.frame["y0"], self.frame["x1"], self.frame["y1"]
        out = []
        for j in range(ny):
            for i in range(nx):
                rect = (int(x0 + (x1 - x0) * i / nx), int(y0 + (y1 - y0) * j / ny),
                        int(x0 + (x1 - x0) * (i + 1) / nx), int(y0 + (y1 - y0) * (j + 1) / ny))
                ink = self.pyr["ink"][0][rect[1]:rect[3], rect[0]:rect[2]]
                if float((ink > 0).mean()) < min_content:
                    continue
                r = self.refine(A_utm, 0.0, 0.0, res, radius_m, rect=rect, prior=prior)
                if r is None:
                    continue
                c = np.array([(rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0])
                pred = A_utm[:, :2] @ c + A_utm[:, 2]
                out.append({"tile": [i, j], "px": c.tolist(), "utm_pred": pred.tolist(),
                            "utm": [float(pred[0] + r["tE"]), float(pred[1] + r["tN"])],
                            "offset_m": [r["tE"], r["tN"]], "score": r["score"], "second": r["second"]})
        return out
