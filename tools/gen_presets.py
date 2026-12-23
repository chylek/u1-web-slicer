#!/usr/bin/env python3
"""Snapmaker Orca U1 (0.4 nozzle) process presets -> static/presets.json {name: {setting: value}} (inherits resolved,
only settings in the UI schema, per-nozzle lists collapsed). A setting that only some of them name has Orca's default in
the others; session.py takes the settings that none of them names from the base project.
Usage: python3 tools/gen_presets.py ~/src/snapmaker-orca"""

import json
import re
import sys
from pathlib import Path

src = Path(sys.argv[1] if len(sys.argv) > 1 else Path.home() / "src/snapmaker-orca")
root = src / "resources/profiles/Snapmaker/process"
REPO = Path(__file__).resolve().parents[1]
schema = json.loads((REPO / "static/schema.json").read_text())["opts"]
by_name = {}
for f in root.glob("*.json"):
    d = json.loads(f.read_text(encoding="utf-8-sig"))
    by_name[d.get("name", f.stem)] = d


def resolved(name, seen=()):
    d = by_name[name]
    base = (
        resolved(d["inherits"], seen + (name,))
        if d.get("inherits") and d["inherits"] in by_name and name not in seen
        else {}
    )
    return {**base, **d}


out = {}
for name, d in sorted(by_name.items()):
    if "U1" not in name or "0.4 nozzle" not in name or d.get("instantiation") != "true":
        continue
    r = resolved(name)
    out[name.replace(" @Snapmaker U1 (0.4 nozzle)", "")] = {
        k: (v[0] if isinstance(v, list) else v) for k, v in r.items() if k in schema and not isinstance(v, dict)
    }


def default(k):
    """Orca's default of option k as a preset file spells it (PrintConfig.cpp)"""
    d = re.search(rf'def\s*=\s*this->add\("{k}",(.*?)(?=def\s*=\s*this->add|\Z)', pc, re.S)[1]
    typ, val = re.search(r"set_default_value\(new ConfigOption(\w+)(?:<\w+>)?\s*[({](.*?)[)}]\s*\)", d).groups()
    val, _, pct = val.replace(" ", "").partition(",")
    if typ == "Enum":
        return re.search(rf'\{{\s*"([^"]*)",\s*{val}\s*\}}', pc)[1]
    return f"{float(val):g}" + ("%" if typ == "Percent" or pct == "true" else "")


pc = (src / "src/libslic3r/PrintConfig.cpp").read_text()
# not inner_wall_acceleration: the base project has 4000 mm/s² (Orca 10000), and so have all projects made with u1web
for k in sorted({k for v in out.values() for k in v} - {"inner_wall_acceleration"}):
    if any(k not in v for v in out.values()):
        d = default(k)
        for v in out.values():
            v.setdefault(k, d)
json.dump(out, open(REPO / "static/presets.json", "w"), indent=1)
print(len(out), "presets:", ", ".join(out))
