#!/usr/bin/env bash
# Empaqueta el plugin en dist/<nombre>-<versión>.plugin (un zip del repo sin lo ignorado por git).
#
# Uso:
#   ./build_plugin.sh            -> dist/nestra-urban-georeferencing-<versión>.plugin
#   ./build_plugin.sh --out DIR  -> DIR/nestra-urban-georeferencing-<versión>.plugin
#
# La versión sale de .claude-plugin/plugin.json. No empaqueta si no coincide con la de
# marketplace.json o si CHANGELOG.md no tiene una entrada para ella. El .plugin no se
# sube a git (dist/ está en .gitignore): se adjunta a la release del tag vX.Y.Z.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
OUT="$SRC/dist"
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="$2"; shift 2 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "opción desconocida: $1" >&2; exit 2 ;;
  esac
done

python3 - "$SRC" "$OUT" <<'PY'
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

src, out = Path(sys.argv[1]), Path(sys.argv[2])
plugin = json.loads((src / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
name, version = plugin["name"], plugin["version"]
if not re.fullmatch(r"\d+\.\d+\.\d+", version):
    sys.exit(f"[build] versión no semver en plugin.json: {version!r}")
market = json.loads((src / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
mv = next((p.get("version") for p in market.get("plugins", []) if p.get("name") == name), None)
if mv != version:
    sys.exit(f"[build] plugin.json dice {version} y marketplace.json dice {mv}: súbelas a la vez")
changelog = (src / "CHANGELOG.md").read_text(encoding="utf-8") if (src / "CHANGELOG.md").exists() else ""
if f"## [{version}]" not in changelog:
    sys.exit(f"[build] CHANGELOG.md no tiene la entrada «## [{version}]»")

SKIP_DIRS = {".git", ".idea", "dist", "runs", "ugr_work", ".ugr_scratch", "_to_delete", "__pycache__"}
try:  # lo que git ve: versionado + nuevo sin ignorar
    listed = subprocess.run(["git", "-C", str(src), "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                            check=True, capture_output=True).stdout.decode("utf-8").split("\0")
    files = [f for f in listed if f and (src / f).is_file()]
except (OSError, subprocess.CalledProcessError):
    files = []
    for root, dirs, names in os.walk(src):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        files += [str((Path(root) / n).relative_to(src)) for n in names if n != ".DS_Store" and not n.endswith((".pyc", ".plugin"))]
files = sorted(f for f in files if not (set(Path(f).parts) & SKIP_DIRS) and not f.endswith(".plugin"))
for must in (".claude-plugin/plugin.json", "skills/urban-plan-georeferencer/SKILL.md"):
    if must not in files:
        sys.exit(f"[build] falta {must}")

out.mkdir(parents=True, exist_ok=True)
dest = out / f"{name}-{version}.plugin"
with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
    for f in files:
        z.write(src / f, f)
dirty = subprocess.run(["git", "-C", str(src), "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
tag = subprocess.run(["git", "-C", str(src), "tag", "--list", f"v{version}"], capture_output=True, text=True).stdout.strip()
print(f"[build] {dest}  ({len(files)} ficheros, {dest.stat().st_size // 1024} KB)")
if dirty:
    print("[build] aviso: hay cambios sin commit; el paquete lleva el estado de la carpeta, no el del último commit")
if not tag:
    print(f"[build] aviso: no existe el tag v{version}")
PY
