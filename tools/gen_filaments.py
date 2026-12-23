#!/usr/bin/env python3
"""Snapmaker Orca filament presets for the U1 0.4 nozzle -> static/filaments.json {name: {key: [values]}}
(inherits resolved; only keys a U1 project stores per filament; keys no profile of the chain sets get Orca's default, so
that switching a slot's preset never leaves a value of the previous one).
Usage: python3 tools/gen_filaments.py ~/src/snapmaker-orca"""

import json
import re
import sys
from pathlib import Path

src = Path(sys.argv[1] if len(sys.argv) > 1 else Path.home() / "src/snapmaker-orca")
root = src / "resources/profiles/Snapmaker/filament"
REPO = Path(__file__).resolve().parents[1]
by_name = {}
for f in root.glob("*.json"):
    d = json.loads(f.read_text(encoding="utf-8-sig"))
    by_name[d.get("name", f.stem)] = d
# keys a project keeps per filament = list options of a real U1 project (4 filaments, flow-interleaved or not)
proj = json.loads((REPO / "base_project_settings.config").read_text())
keys = {k for k, v in proj.items() if isinstance(v, list) and len(v) in (4, 7)}


def resolved(name, seen=()):
    d = by_name[name]
    base = resolved(d["inherits"], seen + (name,)) if d.get("inherits") in by_name and name not in seen else {}
    return {**base, **d}


keys &= {k for n in by_name for k in resolved(n)} - {"compatible_printers", "inherits"}
# 2.4.2 Gradient/Marble list these twice, but U1 projects store them once per filament (not flow-interleaved)
NOT_FLOW = ("filament_retraction_minimum_travel", "filament_retract_lift_below", "filament_retract_before_wipe")
out = {}
for name, d in sorted(by_name.items()):
    if d.get("instantiation") != "true" or "Snapmaker U1 (0.4 nozzle)" not in d.get("compatible_printers", []):
        continue
    r = resolved(name)
    v = {k: (x if isinstance(x, list) else [x]) for k, x in r.items() if k in keys}
    L = len(v.get("filament_flow_support", [None]))  # some presets carry more variants than they declare: cut
    v = {k: x[:L] if len(x) > L else x for k, x in v.items()}
    for k in NOT_FLOW:
        if k in v:
            v[k] = v[k][:1]
    v["filament_settings_id"] = [name]
    v["filament_ids"] = [r.get("setting_id") or r.get("filament_id", "")]  # projects store the setting id here
    out[name] = v


def default(k):
    """Orca's default of option k as a preset file spells it (PrintConfig.cpp)"""
    m = re.search(rf'def\s*=\s*this->add\("{k}",(.*?)(?=def\s*=\s*this->add|\Z)', pc, re.S)
    if not m:  # "filament_" + a printer option, made in a loop: the filament leaves it to the printer
        return "nil"
    typ, val = re.search(r"set_default_value\(new ConfigOption(\w+)\s*\{(.*?)\}\s*\)", m[1], re.S).groups()
    val = val.strip()
    if typ == "Strings":
        return json.loads('"' + "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', val)) + '"')
    if typ == "Bools":
        return "1" if val == "true" else "0"
    if typ == "EnumsGeneric":
        name = val.removeprefix("(int)")
        return re.search(rf'\{{\s*"([^"]*)",\s*{name}\s*\}}', pc)[1]
    return f"{float(val.rstrip('f')):g}" + ("%" if typ == "Percents" else "")


pc = (src / "src/libslic3r/PrintConfig.cpp").read_text()
for k in sorted({k for v in out.values() for k in v}):
    if any(k not in v for v in out.values()):
        d = "standard" if k == "filament_flow_support" else default(k)
        for v in out.values():
            v.setdefault(k, [d])
json.dump(out, open(REPO / "static/filaments.json", "w"), indent=0)
print(len(out), "filaments,", len(keys), "keys:", ", ".join(out))
