"""Print / update the README configuration table from app.config.Config (ADR-041 A7).

    PYTHONPATH=. python scripts/docs/config_table.py            # print the table
    PYTHONPATH=. python scripts/docs/config_table.py --write    # replace the block in README.md

The block lives between <!-- config-table:start --> and <!-- config-table:end -->.
Defaults come from Config() (== config/config.yaml, enforced by a test); the
description is the trailing `# comment` of the key in config/config.yaml.
"""
from __future__ import annotations

import dataclasses
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
START, END = "<!-- config-table:start -->", "<!-- config-table:end -->"


def _yaml_comments() -> dict:
    out = {}
    for line in (ROOT / "config" / "config.yaml").read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([a-z_0-9]+):[^#]*#\s*(.+)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def table() -> str:
    sys.path.insert(0, str(ROOT))
    from app.config import Config
    cfg = Config()
    notes = _yaml_comments()
    rows = ["| Key | Default | Notes |", "|---|---|---|"]
    for f in dataclasses.fields(Config):
        v = getattr(cfg, f.name)
        if isinstance(v, (dict, list)) and len(json.dumps(v)) > 60:
            shown = f"({type(v).__name__}, {len(v)} entries - see config.yaml)"
        else:
            shown = json.dumps(v) if not isinstance(v, str) else v
        rows.append(f"| `{f.name}` | {shown} | {notes.get(f.name, '').replace('|', '/')} |")
    return "\n".join(rows)


def main() -> int:
    t = table()
    if "--write" not in sys.argv:
        print(t)
        return 0
    readme = ROOT / "README.md"
    s = readme.read_text(encoding="utf-8")
    block = f"{START}\n{t}\n{END}"
    if START in s and END in s:
        s = s[: s.index(START)] + block + s[s.index(END) + len(END):]
    else:
        s = s.rstrip("\n") + "\n\n## Configuration (generated)\n\n" + block + "\n"
    readme.write_text(s, encoding="utf-8")
    print("README.md config table updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
