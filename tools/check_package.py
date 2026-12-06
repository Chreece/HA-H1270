"""Fail closed when an integration asset would be lost during HACS updates."""
import ast
import json
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
COMP = ROOT / "custom_components/govee_light_local"
MANIFEST = json.loads((COMP / "manifest.json").read_text())
HACS = json.loads((ROOT / "hacs.json").read_text())
assert MANIFEST["domain"] == COMP.name
assert MANIFEST["documentation"] == "https://github.com/Chreece/HA-H1270"
assert MANIFEST["issue_tracker"] == "https://github.com/Chreece/HA-H1270/issues"
assert re.fullmatch(r"\d{4}\.\d{1,2}\.\d+", MANIFEST["version"])
assert HACS["filename"] == "govee_light_local.zip"
assert HACS["zip_release"] and HACS["hide_default_branch"]
assert (ROOT / ".github/releases" / (MANIFEST["version"] + ".md")).stat().st_size > 250
for path in COMP.rglob("*.py"):
    compile(path.read_bytes(), str(path), "exec")
for path in COMP.rglob("*.json"):
    json.loads(path.read_text(encoding="utf-8"))
required = [
    "__init__.py", "config_flow.py", "manifest.json", "recorder_snapshot.py",
    "services.yaml", "translations/en.json", "brand/icon.png",
    "www/h1270-studio-card.js", "www/h1270-studio-card-v1450.js",
]
missing = [name for name in required if not (COMP / name).is_file()
           or not (COMP / name).stat().st_size]
if missing:
    raise SystemExit("INCOMPLETE PACKAGE: " + ", ".join(missing))
# Translation entries used by runtime entities must be present in English.
english = json.loads((COMP / "translations/en.json").read_text())
for platform in ("light", "binary_sensor", "number", "sensor", "switch", "button"):
    tree = ast.parse((COMP / (platform + ".py")).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "_attr_translation_key"
            for t in node.targets
        ) and isinstance(node.value, ast.Constant):
            assert node.value.value in english.get("entity", {}).get(platform, {}), (
                "Missing translation", platform, node.value.value)
# All content needed by the integration is under its single HACS directory.
dist = ROOT / "dist"
dist.mkdir(exist_ok=True)
target = dist / HACS["filename"]
with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
    for path in sorted(COMP.rglob("*")):
        if path.is_symlink():
            raise SystemExit(f"Symlink not permitted: {path}")
        if path.is_file() and "__pycache__" not in path.parts and not path.name.endswith(".pyc"):
            out.write(path, path.relative_to(COMP).as_posix())
with zipfile.ZipFile(target) as out:
    assert out.testzip() is None
    assert set(required) <= set(out.namelist())
print(f"Verified package {target}")
