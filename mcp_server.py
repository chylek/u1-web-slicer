#!/usr/bin/env python3
"""MCP server (stdio, stdlib only) for the U1 web slicer: drives the same single global session the browser shows
(server.py on :3060), so every change is live in the phone UI.  Register: .mcp.json -> "u1web"."""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlparse

import config

API = config.URL
WAIT = 15  # s: a service that is being restarted is back by then (deploy/u1web.service: RestartSec=10)
SCHEMA = json.loads((Path(__file__).parent / "static/schema.json").read_text())


def start_server():
    """only with U1WEB_AUTOSTART=1: next to a service manager this copy would take the service's port and stay there,
    later with old code. Log: <data>/server.log"""
    config.DATA.mkdir(parents=True, exist_ok=True)
    with open(config.DATA / "server.log", "a") as log:
        subprocess.Popen(
            [sys.executable, str(Path(__file__).parent / "server.py")],
            cwd=Path(__file__).parent,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        )


def http(path, body=None):
    """the server's reply; a refusal is {"error": ...}. When nobody is there yet the request waits for the server"""
    req = urllib.request.Request(
        API + path, data=None if body is None else json.dumps(body).encode(), method="GET" if body is None else "POST"
    )
    start = config.AUTOSTART and urlparse(API).hostname in ("127.0.0.1", "localhost", "::1")
    end = time.time() + WAIT
    while True:
        try:  # a slice takes up to 15 minutes per plate, and the server always answers
            with urllib.request.urlopen(req, timeout=None if path == "/api/slice" else 900) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                return json.loads(e.read())
            except ValueError:  # e.g. the error page of a proxy
                return {"error": f"{API} answered HTTP {e.code} {e.reason}"}
        except urllib.error.URLError as e:
            if not isinstance(e.reason, ConnectionRefusedError):
                raise ValueError(f"can't reach the u1web server at {API}: {e.reason}") from e
            if time.time() > end:
                if not start:
                    raise ValueError(
                        f"the u1web server at {API} is not running: start it (its service, or python3 server.py; "
                        "docs/mcp.md: U1WEB_AUTOSTART)"
                    ) from e
                start_server()
                start, end = False, time.time() + WAIT
        except TimeoutError as e:
            raise ValueError("no answer for 15 minutes; get_scene shows whether the change was made") from e
        except (ConnectionError, HTTPException) as e:
            raise ValueError(
                "the server stopped before it answered; get_scene shows whether the change was made"
            ) from e
        except ValueError as e:
            raise ValueError(f"{API} did not answer with JSON: is this the u1web server?") from e
        time.sleep(0.3)


def ask(path, body=None):
    """like http(), but a refusal raises"""
    r = http(path, body)
    if isinstance(r, dict) and r.get("error"):
        raise ValueError(r["error"])
    return r


def op(**kw):
    return ask("/api/op", kw)


def map_colours(source, overrides):
    plan = ask(f"/api/colours/plan?source={source}")
    choice = {str(t["id"]): t["best"] for t in plan["targets"]}
    choice.update({str(k): v for k, v in overrides.items()})
    return op(op="apply_colour_map", filaments=plan["filaments"], map=choice)


def slice_now(plate):
    """slice the project as it is now: a run that somebody started before the last change has an old result"""
    for _ in range(2):
        r = http("/api/slice", {"plate": plate})
        if not (r.get("joined") and r.get("stale")):
            break
    if r.get("stale"):
        r["note"] = "OLD G-code: the project was changed while it was sliced. Slice again to include the change."
    return r


def find_settings(query, per_object=False, limit=25):
    """every word must occur; settings whose own name matches come first, the basic ones before the advanced"""
    words, hits = [w[:-1] if len(w) > 3 and w[-1] == "s" else w for w in query.lower().split()], []  # supports, walls
    for pg in SCHEMA["pages"]:
        for gr in pg["groups"]:
            for k in gr["opts"]:
                o = SCHEMA["opts"][k]
                if per_object and not o["obj"]:
                    continue
                name = f"{k} {o['label']}".lower()
                text = f"{name} {o['tip']} {pg['name']} {gr['name']}".lower()
                if all(w in text for w in words):
                    hits.append(
                        (not all(w in name for w in words), o["adv"], len(hits), k, f"{pg['name']} / {gr['name']}")
                    )
    if not hits:
        return f"no setting matches '{query}'"
    hits.sort()
    st, out = ask("/api/state"), []
    for *_, k, section in hits[:limit]:
        o = SCHEMA["opts"][k]
        out.append(
            {
                "key": k,
                "label": o["label"],
                "section": section,
                "type": o["type"],
                "unit": o["side"],
                "options": [e[0] for e in o["enum"]] if o["enum"] else None,
                "per_object": o["obj"],
                "level": "advanced" if o["adv"] else "basic",
                "value": st["overrides"].get(k, st["settings"].get(k)),
                "help": o["tip"][:300],
            }
        )
    if more := [h[3] for h in hits[limit:]]:
        out.append(
            {
                "more": f"{len(more)} more match, only their keys are listed: search for a key or more words",
                "keys": more,
            }
        )
    return out


def filament_presets(t=None):
    d = ask("/api/filaments")
    return [
        {
            "name": n,
            "type": v["filament_type"][0],
            "nozzle": v["nozzle_temperature"][0],
            "bed": v["hot_plate_temp"][0],
            "max_flow": v["filament_max_volumetric_speed"][0],
            "user": v.get("user", False),
        }
        for n, v in d.items()
        if not t or v["filament_type"][0].lower() == t.lower()
    ]


OBJ = {"type": "string", "description": "object id (o3) or exact name"}
PLATE = {"type": "integer", "description": "plate number, 1-based"}
SLOT = {"type": "integer", "minimum": 1, "description": "project filament slot, 1-based"}
FILAMENT = {"type": "integer", "description": "filament number, 1-based; the mixes follow the physical ones"}
TOOLS = {
    "get_scene": (
        "Current session: project, filaments, mixes, objects (id, name, plate, parts+filament, position, size, "
        "z_bottom = height of the bottom above the bed, rotation, scale, per-object overrides; `role` = the whole "
        "object acts as a modifier, negative volume or support blocker/enforcer for what it overlaps, isn't printed; "
        "`locked_by` = checked out), wipe tower per plate, print profile + my_changes (what the user changed on top of "
        "it), global overrides (profile and changes together), last slice result.",
        {},
        lambda a: http("/api/summary"),
    ),
    "list_files": (
        "3MF/STL files in the models folder (paths usable in open_project / add_model).",
        {},
        lambda a: http("/api/files"),
    ),
    "open_project": (
        "Open a 3MF from the models folder (replaces the session, stops a running slice). `warnings` = what of the "
        "file can't be kept.",
        {"path": {"type": "string"}},
        lambda a: http("/api/open", {"path": a["path"]}),
    ),
    "new_project": ("Start an empty Snapmaker U1 project (4 filaments).", {}, lambda a: http("/api/new", {})),
    "add_model": (
        "Add an STL/3MF/ZIP (path in the models folder, or absolute) to a plate (default 1, plates+1 creates a new "
        "one) and arrange that plate; msg says when it ended up on another plate. A "
        "zip is unpacked into <models>/uploads/<name>/ (STL/3MF only; the reply lists `ignored` files) and a "
        "zip inside the models folder is then deleted. `warnings` = what of the files can't be kept.",
        {"path": {"type": "string"}, "plate": PLATE},
        lambda a: http("/api/add_path", {"path": a["path"], "plate": a.get("plate")}),
    ),
    "list_filament_presets": (
        "Orca filament presets for the U1 (name, type, nozzle/bed °C, max flow). Optional type filter (PLA, "
        "PETG, TPU, ABS...).",
        {"type": {"type": "string"}},
        lambda a: filament_presets(a.get("type")),
    ),
    "set_filament_preset": (
        "Load an Orca filament preset (see list_filament_presets) into a project filament slot 1-4: type, "
        "temperatures, "
        "speeds/flow, retraction, cooling. sync_printer_colours and map_colours do it by themselves when the loaded "
        "material differs.",
        {"filament": SLOT, "preset": {"type": "string"}},
        lambda a: op(op="set_filament_preset", filament=a["filament"], preset=a["preset"]),
    ),
    "set_filament_temps": (
        "Override a filament slot's nozzle and/or bed temperature in °C (all layers), and/or any other filament "
        "setting "
        "via values {key: value} (e.g. filament_max_volumetric_speed, filament_flow_ratio, filament_retraction_length, "
        "filament_retraction_speed, fan_min_speed, fan_max_speed).",
        {
            "filament": SLOT,
            "nozzle": {"type": "integer"},
            "bed": {"type": "integer"},
            "values": {"type": "object"},
        },
        lambda a: op(
            op="set_filament_values",
            filament=a["filament"],
            nozzle=a.get("nozzle"),
            bed=a.get("bed"),
            values=a.get("values"),
        ),
    ),
    "save_filament_preset": (
        "Save a project filament slot (with its tweaks) as the user's own filament preset `name` (reusable via "
        "set_filament_preset).",
        {"filament": SLOT, "name": {"type": "string"}},
        lambda a: http("/api/filaments/save", {"filament": a["filament"], "name": a["name"]}),
    ),
    "set_filament": (
        "Assign a filament (1-based; mixes continue after the physical ones) to an object, or to one part "
        "(index or name).",
        {"object": OBJ, "filament": FILAMENT, "part": {"type": ["integer", "string"]}},
        lambda a: op(op="set_ext", id=a["object"], ext=a["filament"], part=a.get("part")),
    ),
    "transform_object": (
        "Absolute placement: x/y of the bbox centre and z = bottom height in mm (0 = on the bed; omitted = unchanged), "
        "rotation in degrees (number = about Z, or [x, y, z] with R = Rz·Ry·Rx), scale in % (number = uniform, "
        "or [x, y, z] along the object's own axes, negative = mirrored), "
        "optional rename. Orca refuses to slice an object floating above the bed.",
        {
            "object": OBJ,
            "x": {"type": "number"},
            "y": {"type": "number"},
            "z": {"type": "number"},
            "rotation": {"type": ["number", "array"], "items": {"type": ["number", "null"]}},
            "scale": {"type": ["number", "array"], "items": {"type": ["number", "null"]}},
            "name": {"type": "string"},
        },
        lambda a: op(
            op="set_object",
            id=a["object"],
            x=a.get("x"),
            y=a.get("y"),
            z=a.get("z"),
            rot=a.get("rotation"),
            scale=a.get("scale"),
            name=a.get("name"),
        ),
    ),
    "duplicate_object": (
        "Make copies of an object (at most 100 at a time; with the modifier and negative objects that act on it), then "
        "auto-arrange its plate.",
        {"object": OBJ, "count": {"type": "integer", "minimum": 1, "maximum": 100, "default": 1}},
        lambda a: op(op="dup", id=a["object"], count=a.get("count", 1)),
    ),
    "split_object": (
        "Split an object's disconnected pieces (e.g. a multi-part STL plate) into separate objects (default, each "
        "dropped to the bed; a modifier or negative volume goes with every piece it reaches) or into parts of the same "
        "object.",
        {"object": OBJ, "to": {"type": "string", "enum": ["objects", "parts"], "default": "objects"}},
        lambda a: op(op="split", id=a["object"], to=a.get("to", "objects")),
    ),
    "delete_object": ("Remove an object from the plate.", {"object": OBJ}, lambda a: op(op="del", id=a["object"])),
    "arrange": (
        "Auto-arrange one plate's objects around the bed centre (default plate 1), or all=true to repack every "
        "object onto as few plates as needed "
        "(objects that don't fit spill onto new plates). Places the wipe tower next to them.",
        {
            "plate": PLATE,
            "all": {"type": "boolean", "default": False},
            "gap": {
                "type": "number",
                "minimum": 1,
                "maximum": 50,
                "description": "mm between objects (normally 6); kept for later arranges, in the user's UI too",
            },
        },
        lambda a: op(op="arrange", all=a.get("all"), plate=a.get("plate", 1), gap=a.get("gap")),
    ),
    "set_plate": (
        "Move an object to another plate (plates+1 creates a new plate); it is placed in a free spot there.",
        {"object": OBJ, "plate": PLATE},
        lambda a: op(op="set_plate", id=a["object"], plate=a["plate"]),
    ),
    "add_plate": ("Add an empty plate.", {}, lambda a: op(op="add_plate")),
    "delete_plate": (
        "Delete a plate AND its objects; higher plates shift down.",
        {"plate": PLATE},
        lambda a: op(op="del_plate", plate=a["plate"]),
    ),
    "set_wipe_tower": (
        "Move the wipe (prime) tower of a plate (default 1; every plate has its own). x/y = Orca wipe_tower_x/y, "
        "footprint around it: get_scene.wipe_tower.footprints. A place outside the bed is refused.",
        {"x": {"type": "number"}, "y": {"type": "number"}, "plate": PLATE},
        lambda a: op(op="set_wipe", x=a["x"], y=a["y"], plate=a.get("plate")),
    ),
    "find_settings": (
        "Search the Orca print settings (label, key, section, help text; every word must occur) and show current "
        "values plus basic/advanced level: 25 in full, matches by name first, of the rest only the keys. Use before "
        "set_settings.",
        {"query": {"type": "string"}, "per_object": {"type": "boolean", "default": False}},
        lambda a: find_settings(a["query"], a.get("per_object", False)),
    ),
    "set_settings": (
        "Set print settings by key. Without 'object' they are global (project); with 'object' they are "
        "per-object overrides. Value null resets to the inherited value. Percent values like '15%'; Bool settings take "
        "true/false or '1'/'0'; Enum settings one of the options find_settings lists. A bad key or value is refused "
        "and then none of the settings is changed.",
        {"settings": {"type": "object", "description": "{key: value|null}"}, "object": OBJ},
        lambda a: (
            op(op="set_object_settings", id=a["object"], settings=a["settings"])
            if a.get("object")
            else op(op="set_global", settings=a["settings"])
        ),
    ),
    "add_mix": (
        "Create a Full-Spectrum mixed (virtual) filament from 2-4 physical filaments: either a + b + percent_b, or "
        "components [ids] + weights [%]. Layers alternate between them. Returns its filament number. "
        "Two filaments alternate in whole layers (1:1, 2:1 … 9:1), so percent_b 40 prints as 33; msg says so. "
        "With gradient [A% at bottom, A% at top] (a + b only, e.g. [90, 10]) the blend shifts smoothly with height "
        "over the Z range where the mix is painted/assigned (A = a); percent_b is ignored.",
        {
            "a": {"type": "integer"},
            "b": {"type": "integer"},
            "percent_b": {"type": "integer", "default": 50},
            "components": {"type": "array", "items": {"type": "integer"}},
            "weights": {"type": "array", "items": {"type": "integer"}},
            "gradient": {"type": "array", "items": {"type": "integer"}},
        },
        lambda a: (
            op(op="mix_add", ids=a["components"], weights=a.get("weights") or [1] * len(a["components"]))
            if a.get("components")
            else op(op="mix_add", a=a["a"], b=a["b"], pct=a.get("percent_b", 50), gradient=a.get("gradient"))
        ),
    ),
    "remove_mix": (
        "Delete a mix by its index (see get_scene.mixes); parts using it fall back to filament a.",
        {"index": {"type": "integer", "minimum": 0, "description": "0-based, as in get_scene.mixes"}},
        lambda a: op(op="mix_del", index=a["index"]),
    ),
    "add_primitive": (
        "Add a new object: box, cylinder or sphere with size [x, y, z] mm (default 20 mm), optional filament and "
        "position of its centre (only x or y: the other one is the bed centre; neither: a free spot). plates+1 creates "
        "a new plate.",
        {
            "shape": {"type": "string", "enum": ["box", "cylinder", "sphere"]},
            "size": {"type": "array", "items": {"type": "number"}},
            "x": {"type": "number"},
            "y": {"type": "number"},
            "filament": FILAMENT,
            "name": {"type": "string"},
            "plate": PLATE,
        },
        lambda a: op(
            op="add_primitive",
            shape=a.get("shape", "box"),
            size=a.get("size", [20, 20, 20]),
            x=a.get("x"),
            y=a.get("y"),
            ext=a.get("filament", 1),
            name=a.get("name"),
            plate=a.get("plate"),
        ),
    ),
    "add_part": (
        "Add a box/cylinder/sphere volume to an object: kind = modifier (own settings via set_part), negative "
        "(subtracts), part (adds solid), "
        "support_blocker or support_enforcer. size [x,y,z] mm (default 60 % of the object), x/y = centre, z = "
        "bottom (world mm; default centred).",
        {
            "object": OBJ,
            "kind": {"type": "string", "enum": ["modifier", "negative", "part", "support_blocker", "support_enforcer"]},
            "shape": {"type": "string", "enum": ["box", "cylinder", "sphere"]},
            "size": {"type": "array", "items": {"type": "number"}},
            "x": {"type": "number"},
            "y": {"type": "number"},
            "z": {"type": "number"},
            "filament": FILAMENT,
        },
        lambda a: op(
            op="add_part",
            id=a["object"],
            **{
                k: v
                for k, v in {
                    "kind": a.get("kind"),
                    "shape": a.get("shape"),
                    "size": a.get("size"),
                    "x": a.get("x"),
                    "y": a.get("y"),
                    "z": a.get("z"),
                    "ext": a.get("filament"),
                }.items()
                if v is not None
            },
        ),
    ),
    "set_part": (
        "Per-part settings (e.g. a modifier's infill), filament or name. settings replaces the part's overrides "
        "({} clears); an unknown key or bad value is refused.",
        {
            "object": OBJ,
            "part": {"type": ["integer", "string"]},
            "settings": {"type": "object"},
            "filament": FILAMENT,
            "name": {"type": "string"},
        },
        lambda a: op(
            op="set_part",
            id=a["object"],
            part=a["part"],
            **{
                k: v
                for k, v in {"cfg": a.get("settings"), "ext": a.get("filament"), "name": a.get("name")}.items()
                if v is not None
            },
        ),
    ),
    "remove_part": (
        "Delete a part/modifier from an object (not the last solid part).",
        {"object": OBJ, "part": {"type": ["integer", "string"]}},
        lambda a: op(op="del_part", id=a["object"], part=a["part"]),
    ),
    "merge_objects": (
        "Group objects: the source object's volumes (filament, settings, paint, world position kept) become parts "
        "of the target object; the source object disappears. One that acts as a modifier, negative volume or support "
        "blocker becomes such a volume. msg names settings that only whole objects can have and that are lost.",
        {"object": OBJ, "source": OBJ},
        lambda a: op(op="merge_object", id=a["object"], src=a["source"]),
    ),
    "detach_part": (
        "Take a solid part out of its object: it becomes its own object (same place, dropped to the bed), or with "
        "'into' a part of another object (stays where it is in the world). Modifiers and negative volumes go with "
        "every part they reach.",
        {"object": OBJ, "part": {"type": ["integer", "string"]}, "into": OBJ},
        lambda a: op(op="extract_part", id=a["object"], part=a["part"], into=a.get("into")),
    ),
    "paint_region": (
        "Paint triangles of an object by rule (no clicking): every given selector must match. World mm (see "
        "get_scene centre/size). "
        "filament 0 = erase. Selectors: z_min/z_max, x_min/x_max, y_min/y_max; facing "
        "'up'|'down'|'side'|'+x'|'-x'|'+y'|'-y' or [x,y,z] "
        "with max_angle (deg, default 45); sphere {center:[x,y,z], radius}; box {min:[..], max:[..]}; "
        "inside_part (index/name, e.g. a modifier "
        "volume, uses its bounding box); slab {normal:[x,y,z], d_min, d_max} = the band between two parallel planes "
        "(world mm along the unit normal from the origin) for diagonal "
        "stripes. The mesh is never changed: like Orca, triangles crossing the region "
        "border get a paint tree split "
        "down to `detail` mm (default 0.5), so borders are sharp even on coarse meshes.",
        {
            "object": OBJ,
            "filament": {"type": "integer"},
            "part": {"type": ["integer", "string"]},
            "z_min": {"type": "number"},
            "z_max": {"type": "number"},
            "x_min": {"type": "number"},
            "x_max": {"type": "number"},
            "y_min": {"type": "number"},
            "y_max": {"type": "number"},
            "facing": {"type": ["string", "array"]},
            "max_angle": {"type": "number"},
            "sphere": {"type": "object"},
            "box": {"type": "object"},
            "slab": {"type": "object"},
            "inside_part": {"type": ["integer", "string"]},
            "detail": {"type": "number"},
        },
        lambda a: op(op="paint_region", id=a.pop("object"), **a),
    ),
    "printer_status": (
        "Snapmaker U1 status via Moonraker: state, current file/progress/layer, temperatures and the loaded "
        "filaments (RFID type/colour per head).",
        {},
        lambda a: http("/api/printer"),
    ),
    "sync_printer_colours": (
        "Set the project's filaments to what is loaded in the U1 (undoable): the colours, and the material preset "
        "where another material or a Snapmaker spool with its own preset is loaded (listed in msg). "
        "An empty head changes nothing.",
        {},
        lambda a: http("/api/printer/sync", {}),
    ),
    "send_to_printer": (
        "Upload the last sliced G-code of `plate` (default: first sliced plate; each plate is its own G-code, "
        "printed one after another) to the U1 as `name` (.gcode added; default: the project's name, plus _plateN when "
        "it has several plates). If the file exists you get "
        "{exists:true} — ask, then repeat with overwrite=true. If the plate changed since slicing you get "
        "{stale:true}: slice again (stale_ok=true sends the old G-code anyway). start=true also starts printing "
        "(refused while the printer is printing/paused) — "
        "only start when the user explicitly asked to print now.",
        {
            "start": {"type": "boolean", "default": False},
            "plate": PLATE,
            "name": {"type": "string"},
            "overwrite": {"type": "boolean", "default": False},
            "stale_ok": {"type": "boolean", "default": False},
        },
        lambda a: http(
            "/api/printer/send",
            {
                "start": a.get("start"),
                "plate": a.get("plate"),
                "name": a.get("name"),
                "overwrite": a.get("overwrite"),
                "stale_ok": a.get("stale_ok"),
            },
        ),
    ),
    "colour_plan": (
        "How the project's colours would map onto a palette (source 'printer' = loaded filaments, 'project' = "
        "current): "
        "per used colour the best option (filament or Full Spectrum mix with dE) and alternatives. Empty heads are "
        "never offered, and only filaments of one material are mixed. A gradient stays one (option with `gradient`).",
        {"source": {"type": "string", "enum": ["printer", "project"], "default": "printer"}},
        lambda a: http(f"/api/colours/plan?source={a.get('source', 'printer')}"),
    ),
    "map_colours": (
        "Recolour the whole scene onto the printer's loaded filaments (or project palette): uses the best "
        "option per colour "
        "unless overrides {old_id: {kind:'phys', ext} | {kind:'mix', a, b, pct}} are given. Creates needed "
        "mixes, remaps parts + paint and loads the material presets of the spools (listed in msg). An override can be "
        "any option of colour_plan. Undoable.",
        {
            "source": {"type": "string", "enum": ["printer", "project"], "default": "printer"},
            "overrides": {"type": "object"},
        },
        lambda a: map_colours(a.get("source", "printer"), a.get("overrides") or {}),
    ),
    "replace_colour": (
        "Replace every use of filament `from` (painted areas and part colour) by filament `to` (physical or mix "
        "id), in one object (`object`) or the whole scene. Undoable.",
        {"from": {"type": "integer"}, "to": {"type": "integer"}, "object": {"type": "string"}},
        lambda a: op(
            op="replace_colour",
            **{"from": a["from"], "to": a["to"], **({"id": a["object"]} if a.get("object") else {})},
        ),
    ),
    "mixable_colours": (
        "Distinct colours that can be mixed from the current filaments (a, b, pct) — add one with add_mix.",
        {},
        lambda a: http("/api/colours/palette"),
    ),
    "list_profiles": (
        "Print-setting profiles: global (Orca U1 presets + saved ones; 'active' = last applied) and object "
        "profiles (favourite per-object overrides).",
        {},
        lambda a: http("/api/profiles"),
    ),
    "apply_profile": (
        "Apply a profile. kind 'global' replaces the project-level print settings; kind 'object' merges into "
        "one object's settings (or one part's with `part`). "
        "Filament colours/assignments are never part of a profile.",
        {
            "name": {"type": "string"},
            "kind": {"type": "string", "enum": ["global", "object"], "default": "global"},
            "object": OBJ,
            "part": {"type": ["integer", "string"]},
            "keep": {
                "type": "array",
                "items": {"type": "string"},
                "description": "global only: setting keys from get_scene.my_changes to keep on top of the new "
                "profile; omitted = all of the user's changes are dropped, so ask or keep them",
            },
        },
        lambda a: op(
            op="apply_profile",
            kind=a.get("kind", "global"),
            name=a["name"],
            keep=a.get("keep"),
            id=a.get("object"),
            part=a.get("part"),
        ),
    ),
    "save_profile": (
        "Save the current global print settings (kind 'global') or an object's own settings (kind 'object', "
        "needs object) as a named profile.",
        {
            "name": {"type": "string"},
            "kind": {"type": "string", "enum": ["global", "object"], "default": "global"},
            "object": OBJ,
        },
        lambda a: http(
            "/api/profiles/save", {"kind": a.get("kind", "global"), "name": a["name"], "id": a.get("object")}
        ),
    ),
    "undo": (
        "Undo the last change in the shared session (browser + MCP edits share one history).",
        {},
        lambda a: http("/api/undo", {}),
    ),
    "redo": ("Redo the last undone change.", {}, lambda a: http("/api/redo", {})),
    "history": (
        "Recent history entries (newest first; 'undone' ones can be redone).",
        {"n": {"type": "integer", "default": 20}},
        lambda a: http(f"/api/history?n={int(a.get('n', 20))}"),
    ),
    "checkout_object": (
        "Lock an object and export it as a single-object Orca 3MF for external editing (geometry, parts with subtypes, "
        "per-triangle paint_color = Orca code: filament 1 '4', 2 '8', 3 '0C', 4 '1C', 5 '2C'...). Returns token + "
        "path, and data_path = the same below the server's data folder (Docker: ./data on the host). "
        "While locked the UI/other ops can't change it (only its place). Edit the file in place (keep it one object), "
        "then checkin_object.",
        {"object": OBJ},
        lambda a: op(op="checkout", id=a["object"], by="MCP"),
    ),
    "checkin_object": (
        "Replace the checked-out object's geometry/parts/paint from the (edited) 3MF and unlock it. Position (also the "
        "height of its bottom), object settings, "
        "part settings (matched by part name, same names by their order) stay; filaments come from the file and must "
        "exist in the project. path (absolute, or below the data folder) defaults to the checkout file.",
        {
            "object": OBJ,
            "token": {"type": "string"},
            "path": {"type": "string"},
            "use_file_transform": {"type": "boolean", "default": False},
        },
        lambda a: op(
            op="checkin",
            id=a["object"],
            token=a["token"],
            path=a.get("path"),
            use_file_transform=a.get("use_file_transform", False),
        ),
    ),
    "release_object": (
        "Unlock a checked-out object without changes (token, or force=true to break someone else's lock).",
        {"object": OBJ, "token": {"type": "string"}, "force": {"type": "boolean", "default": False}},
        lambda a: op(op="release", id=a["object"], token=a.get("token"), force=a.get("force", False)),
    ),
    "slice": (
        "Slice with Snapmaker Orca (20-60 s per plate): every plate with objects, or just `plate`. Returns "
        "totals plus `plates` (per plate: time, grams, G-code URL or error; ok with an `error` = some plates failed). "
        "Plates that didn't change keep their G-code. An object above the bed that touches "
        "another one is made part of it first: `merged` lists these, undo takes it back. If your call times out, the "
        "slice goes on: call again, it waits for the running one (`joined`). `stale` = somebody changed the project "
        "while it was sliced, the G-code is without that change.",
        {"plate": PLATE},
        lambda a: slice_now(a.get("plate")),
    ),
    "save_project": (
        "Save the session as <models>/u1web/<name>.3mf (opens in Orca too). Without a name it keeps the project's. If "
        "that file exists and isn't the one this project was opened from or saved to, you get {ok:false, exists:true}: "
        "ask, then repeat with overwrite=true or another name.",
        {"name": {"type": "string"}, "overwrite": {"type": "boolean", "default": False}},
        lambda a: http("/api/save", {"name": a.get("name"), "overwrite": a.get("overwrite")}),
    ),
}
REQUIRED = {
    "apply_profile": ["name"],
    "save_profile": ["name"],
    "add_mix": [],
    "paint_region": ["object", "filament"],
    "checkout_object": ["object"],
    "checkin_object": ["object", "token"],
    "release_object": ["object"],
    "add_part": ["object"],
    "set_part": ["object", "part"],
    "remove_part": ["object", "part"],
    "open_project": ["path"],
    "add_model": ["path"],
    "set_plate": ["object", "plate"],
    "set_filament_preset": ["filament", "preset"],
    "set_filament_temps": ["filament"],
    "save_filament_preset": ["filament", "name"],
    "delete_plate": ["plate"],
    "set_filament": ["object", "filament"],
    "transform_object": ["object"],
    "duplicate_object": ["object"],
    "split_object": ["object"],
    "merge_objects": ["object", "source"],
    "detach_part": ["object", "part"],
    "delete_object": ["object"],
    "set_wipe_tower": ["x", "y"],
    "find_settings": ["query"],
    "set_settings": ["settings"],
    "remove_mix": ["index"],
    "replace_colour": ["from", "to"],
}


JSON_TYPES = {  # numbers as text are left to the server, it says what is wrong with them
    "string": str,
    "boolean": bool,
    "object": dict,
    "array": list,
    "integer": (int, float, str),
    "number": (int, float, str),
}


def check_args(name, args):
    """the arguments as the tool declares them, null left out. A wrong one is refused, never guessed or dropped: the
    text "false" for `start` must not start a print"""
    props = TOOLS[name][1]
    args = {k: v for k, v in args.items() if v is not None}
    for k, v in args.items():
        if k not in props:
            raise ValueError(f"{name} has no argument '{k}'" + (f", only {', '.join(props)}" if props else ""))
        if v == "":  # for `object` it would mean the whole project
            raise ValueError(f"{k} must not be empty")
        types = props[k]["type"] if isinstance(props[k]["type"], list) else [props[k]["type"]]
        if not any(isinstance(v, JSON_TYPES[t]) and isinstance(v, bool) == (t == "boolean") for t in types):
            raise ValueError(f"{k} must be {' or '.join(types)}, not {json.dumps(v)}")
        if v not in props[k].get("enum", [v]):
            raise ValueError(f"{k} must be one of {', '.join(props[k]['enum'])}, not '{v}'")
    if missing := [k for k in REQUIRED.get(name, []) if k not in args]:
        raise ValueError(f"missing argument: {', '.join(missing)}")
    return args


def handle(meth, params):
    if meth == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "u1web", "version": config.VERSION},
            "instructions": f"Snapmaker U1 slicer session shared live with the user's browser UI ({API}). "
            "Call get_scene first; edits are visible to the user immediately. An edit that fails changes nothing.",
        }
    if meth == "ping":
        return {}
    if meth == "tools/list":
        return {
            "tools": [
                {
                    "name": n,
                    "description": d,
                    "inputSchema": {"type": "object", "properties": p, "required": REQUIRED.get(n, [])},
                }
                for n, (d, p, _) in TOOLS.items()
            ]
        }
    if meth == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in TOOLS or not isinstance(args, dict):
            raise ValueError("the arguments must be an object" if name in TOOLS else f"unknown tool: {name}")
        try:
            res = TOOLS[name][2](check_args(name, args))
            err = isinstance(res, dict) and bool(res.get("error")) and not res.get("ok")  # ok + error: a part failed
        except KeyError as e:
            res, err = {"error": f"missing argument: {e.args[0]}"}, True
        except Exception as e:
            res, err = {"error": str(e)}, True
        return {
            "content": [{"type": "text", "text": res if isinstance(res, str) else json.dumps(res, ensure_ascii=False)}],
            "isError": err,
        }
    raise LookupError(f"method not found: {meth}")


def reply(line):
    """one line from the client -> the JSON-RPC reply, None for a notification. A bad line must not end the server"""
    mid = None
    try:
        m = json.loads(line)
        if not isinstance(m, dict) or not isinstance(m.get("params") or {}, dict):
            code, msg = -32600, "a request is an object with method, id and params"
        elif "id" not in m:  # e.g. notifications/initialized
            return None
        else:
            mid = m["id"]
            return {"jsonrpc": "2.0", "id": mid, "result": handle(m.get("method"), m.get("params") or {})}
    except json.JSONDecodeError as e:
        code, msg = -32700, f"not valid JSON: {e}"
    except LookupError as e:
        code, msg = -32601, str(e.args[0])
    except ValueError as e:
        code, msg = -32602, str(e)
    except Exception as e:
        code, msg = -32603, f"internal error ({type(e).__name__}: {e})"
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": msg}}


def main():
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    for line in sys.stdin:
        if line.strip() and (out := reply(line)):
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
