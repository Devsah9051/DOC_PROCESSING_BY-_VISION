"""ADR-041 Phase 0.2 / 0.3: declared dependencies + config parity."""
from __future__ import annotations

import ast
import dataclasses
import importlib.metadata as md
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = {"app", "stages", "scripts", "tests"}


def _declared() -> set[str]:
    import tomllib
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    out = set()
    for dep in data["project"]["dependencies"]:
        name = re.split(r"[<>=!~\[; ]", dep, maxsplit=1)[0]
        out.add(re.sub(r"[-_.]+", "-", name).lower())
    return out


def _third_party_imports() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for pkg in ("app", "stages"):
        for path in (ROOT / pkg).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module]
                for n in names:
                    top = n.split(".")[0]
                    if top in sys.stdlib_module_names or top in LOCAL or top == "__future__":
                        continue
                    found.setdefault(top, set()).add(str(path.relative_to(ROOT)))
    return found


def test_every_third_party_import_is_declared():
    declared = _declared()
    dists = md.packages_distributions()
    missing = {}
    # import name -> distribution name, for packages whose names differ; used
    # when the distribution is declared but not installed in this venv (the
    # test checks pyproject.toml, not the local install).
    known = {"paddle": "paddlepaddle", "cv2": "opencv-python-headless", "fitz": "pymupdf",
             "pymupdf": "pymupdf", "yaml": "pyyaml", "yara": "yara-python"}
    for mod, files in _third_party_imports().items():
        owners = {re.sub(r"[-_.]+", "-", d).lower() for d in dists.get(mod, [])}
        if not owners:
            owners = {known.get(mod, re.sub(r"[-_.]+", "-", mod).lower())}
        if not owners & declared:
            missing[mod] = (sorted(owners), sorted(files)[:2])
    assert not missing, f"undeclared third-party imports: {missing}"


def test_scanner_dependencies_declared():
    assert {"pikepdf", "yara-python", "defusedxml"} <= _declared()


def test_config_defaults_match_yaml_for_every_field():
    """Config() code defaults == Config.load() (config.yaml) for every field."""
    from app.config import Config
    code, loaded = Config(), Config.load()
    diffs = {f.name: (getattr(code, f.name), getattr(loaded, f.name))
             for f in dataclasses.fields(Config)
             if getattr(code, f.name) != getattr(loaded, f.name)}
    assert not diffs, f"code default != config.yaml: {diffs}"


def test_every_yaml_key_is_a_config_field():
    import yaml
    from app.config import Config
    data = yaml.safe_load((ROOT / "config" / "config.yaml").read_text(encoding="utf-8"))
    fields = {f.name for f in dataclasses.fields(Config)}
    assert not (set(data) - fields), set(data) - fields


def test_cv2_functional_and_ocr_imports():
    """opencv-python-headless (declared) and opencv-contrib-python (required by
    PaddleX) share one cv2/ folder; removing either can leave a broken cv2 (seen
    in Phase 0: cv2.IMREAD_COLOR vanished and OCR failed silently). Guard that
    cv2 is functional and OCR imports work."""
    import numpy as np
    import cv2
    ok, buf = cv2.imencode(".png", np.zeros((4, 4, 3), dtype=np.uint8))
    assert ok and cv2.imdecode(buf, cv2.IMREAD_COLOR).shape == (4, 4, 3)
    assert hasattr(cv2, "IMREAD_COLOR") and hasattr(cv2, "imdecode")
    import paddleocr  # noqa: F401  (OCR engine importable)
