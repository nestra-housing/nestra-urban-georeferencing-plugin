#!/usr/bin/env python3
"""Utilidades comunes del georreferenciador (stdlib, Python 3.9+).

Escritura atómica (.tmp + os.replace), RUN con manifiesto y eventos, HTTP con
User-Agent honesto (respeta HTTPS_PROXY y SSL_CERT_FILE) y token fuera del plugin.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import ssl
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = SKILL_DIR / "config"

EXIT_OK = 0
EXIT_INPUT = 2      # entrada inválida / falta un fichero o una dependencia
EXIT_GATE = 3       # un gate de calidad no pasa
EXIT_PERSIST = 4    # el backend no guardó lo enviado
EXIT_AUTH = 5       # 401/403 del backend: token ausente o caducado
EXIT_NOTHING = 10   # no hay nada que hacer (sin hojas, sin aceptadas)

SIGNED_URL_KEYS = ("public_gcs_path", "download_url", "signed_url", "image_url", "url")
_CFG: dict[str, Any] = {}


def load_config(name: str = "pipeline") -> dict:
    if name not in _CFG:
        with open(CONFIG_DIR / f"{name}.json", encoding="utf-8") as f:
            _CFG[name] = json.load(f)
    return _CFG[name]


def utcnow_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def read_json(path: Path | str, default: Any = None) -> Any:
    p = Path(path)
    if not p.exists():
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _jsonable(o: Any) -> Any:
    try:
        import numpy as np
        if isinstance(o, np.generic):
            return o.item()
        if isinstance(o, np.ndarray):
            return o.tolist()
    except ImportError:
        pass
    if isinstance(o, Path):
        return str(o)
    raise TypeError(f"no serializable: {type(o)}")


def atomic_write_json(path: Path | str, obj: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, default=_jsonable)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)


def atomic_write_text(path: Path | str, text: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, p)


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def which(tool: str) -> str | None:
    return shutil.which(tool)


def fold(s: Any) -> str:
    nf = unicodedata.normalize("NFKD", str(s or ""))
    return "".join(c for c in nf if not unicodedata.combining(c)).upper().strip()


def safe_name(s: str, maxlen: int = 80) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", fold(s)).strip("_")[:maxlen] or "hoja"


def log(msg: str) -> None:
    print(f"[ugr] {msg}", file=sys.stderr, flush=True)


def die(msg: str, code: int = EXIT_INPUT) -> None:
    print(f"[ugr][ERROR] {msg}", file=sys.stderr)
    sys.exit(code)


# ----------------------------------------------------------------- RUN
def event(run: Path | str, kind: str, **fields: Any) -> None:
    rec = {"ts": utcnow_iso(), "event": kind, **fields}
    p = Path(run) / "events.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, default=_jsonable) + "\n")


def manifest_path(run: Path | str) -> Path:
    return Path(run) / "run_manifest.json"


def load_manifest(run: Path | str) -> dict:
    return read_json(manifest_path(run), default={}) or {}


def update_manifest(run: Path | str, stage: str, payload: dict, gate: tuple[str, bool] | None = None) -> dict:
    m = load_manifest(run)
    m.setdefault("stages", {})[stage] = {"at": utcnow_iso(), **payload}
    if gate:
        m.setdefault("gates", {})[gate[0]] = {"passed": bool(gate[1]), "at": utcnow_iso()}
    m["updated_at"] = utcnow_iso()
    atomic_write_json(manifest_path(run), m)
    return m


def require(path: Path | str, what: str) -> None:
    if not Path(path).exists():
        die(f"falta {what}: {path}")


def load_sheets(run: Path | str) -> list[dict]:
    require(Path(run) / "sheets.json", "sheets.json (ejecuta `ugr.py inventory`)")
    return read_json(Path(run) / "sheets.json")["sheets"]


def save_sheets(run: Path | str, sheets: list[dict]) -> None:
    atomic_write_json(Path(run) / "sheets.json", {"updated_at": utcnow_iso(), "sheets": sheets})


# ----------------------------------------------------------------- HTTP
def _ssl_context() -> ssl.SSLContext:
    cafile = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
    if cafile and os.path.exists(cafile):
        return ssl.create_default_context(cafile=cafile)
    return ssl.create_default_context()


class HttpResult:
    def __init__(self, status: int, headers: dict, body: bytes, url: str):
        self.status, self.body, self.url = status, body, url
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8", errors="replace"))


def http_request(url: str, method: str = "GET", data: bytes | None = None,
                 headers: dict | None = None, timeout: float | None = None) -> HttpResult:
    cfg = load_config()
    hdrs = {"User-Agent": os.environ.get("UGR_USER_AGENT") or cfg["user_agent"]}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout or cfg["http"]["timeout_s"], context=_ssl_context()) as r:
            return HttpResult(r.status, dict(r.headers), r.read(), r.geturl())
    except urllib.error.HTTPError as e:
        return HttpResult(e.code, dict(e.headers or {}), e.read() or b"", url)


def http_download(url: str, dest: Path, headers: dict | None = None, timeout: float = 600) -> int:
    """Descarga a disco en streaming. Devuelve el estado HTTP (el fichero solo queda si es 200)."""
    cfg = load_config()
    hdrs = {"User-Agent": os.environ.get("UGR_USER_AGENT") or cfg["user_agent"]}
    hdrs.update(headers or {})
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=hdrs), timeout=timeout, context=_ssl_context()) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
            status = r.status
    except urllib.error.HTTPError as e:
        return e.code
    os.replace(tmp, dest)
    return status


def api_base() -> str:
    return (os.environ.get("NESTRA_API_BASE_URL") or load_config()["backend"]["base_url_default"]).rstrip("/")


def load_token() -> str | None:
    """Token del backoffice: NESTRA_TOKEN o fichero 0600 fuera de las carpetas conectadas."""
    tok = os.environ.get("NESTRA_TOKEN")
    if tok:
        return tok.strip()
    path = os.environ.get("NESTRA_TOKEN_FILE") or os.path.expanduser("~/.config/nestra/token")
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def api(method: str, path: str, body: Any = None, timeout: float | None = None) -> HttpResult:
    tok = load_token()
    if not tok:
        die("falta el token del backoffice (NESTRA_TOKEN o ~/.config/nestra/token)", EXIT_AUTH)
    headers = {"Authorization": f"Bearer {tok}", "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    r = http_request(api_base() + path, method=method, data=data, headers=headers, timeout=timeout)
    if r.status in (401, 403):
        die(f"el backend responde {r.status}: token ausente o caducado", EXIT_AUTH)
    return r


def scrub_signed(obj: Any) -> Any:
    """Borra las URL firmadas (caducan y no deben quedar en disco)."""
    if isinstance(obj, dict):
        return {k: ("<redacted>" if k in SIGNED_URL_KEYS and isinstance(v, str) and v.startswith("http") else scrub_signed(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub_signed(x) for x in obj]
    return obj


def unwrap_mcp(raw: Any) -> Any:
    """Quita los envoltorios habituales de una respuesta MCP guardada tal cual."""
    for _ in range(4):
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
                continue
            except ValueError:
                return raw
        if isinstance(raw, dict):
            if isinstance(raw.get("structuredContent"), (dict, list)):
                raw = raw["structuredContent"]
                continue
            content = raw.get("content")
            if isinstance(content, list) and content and all(isinstance(c, dict) for c in content):
                texts = [c.get("text") for c in content if c.get("text")]
                if texts:
                    raw = texts[0] if len(texts) == 1 else "[" + ",".join(texts) + "]"
                    continue
            if "result" in raw and len(raw) <= 2:
                raw = raw["result"]
                continue
        return raw
    return raw
