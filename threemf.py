"""Orca/Bambu-style 3MF <-> scene for the web UI, plus STL import. Stdlib only.
Scene object = {gid, name, m:[12 numbers, 3MF row-vector matrix], parts:[{name, extruder}]}.
Geometry (kept server-side per gid): {name, parts:[{name, verts, tris, paint}]} in object-local coordinates."""

import base64
import collections
import io
import json
import math
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

NS = {
    "m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02",
    "mat": "http://schemas.microsoft.com/3dmanufacturing/material/2015/02",
}
P = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}path"
MAIN = "3D/3dmodel.model"
BASE = (Path(__file__).parent / "base_project_settings.config").read_bytes()
ID = "1 0 0 0 1 0 0 0 1 0 0 0"
UNITS = {"micron": 0.001, "centimeter": 10, "inch": 25.4, "foot": 304.8, "meter": 1000}  # -> mm
MARKS = ("paint_supports", "paint_seam", "paint_fuzzy_skin")  # Orca's other brushes: only carried along
# settings exposed in the UI (static/schema.json from tools/gen_schema.py): global = project config,
# per object = <metadata> in model_settings.config
SCHEMA = json.loads((Path(__file__).parent / "static/schema.json").read_text())["opts"]
SETTINGS = set(SCHEMA)
OBJ_SETTINGS = {k for k, o in SCHEMA.items() if o["obj"]}
PART_SETTINGS = {k for k, o in SCHEMA.items() if o["part"]}  # Orca reads only these from a part
FIL_SCHEMA = json.loads((Path(__file__).parent / "static/schema.json").read_text())["filament"]
FILAMENTS = json.loads((Path(__file__).parent / "static/filaments.json").read_text())  # gen_filaments.py
FLOW_KEYS = {k for v in FILAMENTS.values() for k, x in v.items() if len(x) > 1} | {"filament_flow_support"}
SLOT_KEYS = {k for v in FILAMENTS.values() for k in v}


def per_slot(k):
    """is project key k a list with an entry per filament? The length says nothing: on a 4-filament project the bed's
    4 corners and the 4 nozzles' settings look the same"""
    return k in SLOT_KEYS or k.startswith("filament_")


def scalar(v):
    """per-nozzle list -> its (single, uniform) value; metadata '60,60' -> '60'"""
    return v[0] if isinstance(v, list) else v


def hex_colour(v, default="#FFFFFF"):
    """a colour from a file as #RRGGBB (without the transparency); default for a text that is none"""
    m = re.match(r"\s*#?([0-9A-Fa-f]{6})", str(v))
    return "#" + m[1].upper() if m else default


def clean(k, v, o):
    """value v (from the UI or an agent) of setting k as Orca writes it: true -> "1", "0,2" -> "0.2". o = its schema
    entry. Orca itself would take what it doesn't understand as 0, "off" or the default, without a word"""
    name = f"{o['label']} ({k})" if "label" in o else k
    if isinstance(v, (list, dict)):
        raise ValueError(f"{name}: one value expected, got {json.dumps(v)}")
    s = str(v).strip()
    if o.get("nil") and s == "nil":  # the filament leaves this to the printer
        return s
    if o["type"] == "Bool":
        b = {"true": "1", "false": "0", "1": "1", "0": "0"}.get(s.lower())
        if b is None:
            raise ValueError(f"{name} must be 1 or 0 (on or off), not '{s}'")
        return b
    if o["type"] == "Enum" and o["enum"]:
        if s not in [e[0] for e in o["enum"]]:
            raise ValueError(f"{name} can't be '{s}'; possible: " + ", ".join(e[0] for e in o["enum"]))
        return s
    if o["type"] not in ("Int", "Float", "Percent", "FloatOrPercent"):
        return str(v)
    pct = "%" if s.endswith("%") and "Percent" in o["type"] else ""
    x = s.removesuffix(pct).strip().replace(",", ".")
    try:
        f = float(x) if re.fullmatch(r"[-+]?[\d.]+(e[-+]?\d+)?", x) and not isinstance(v, bool) else None
    except ValueError:  # "1.2.3"
        f = None
    whole = o["type"] == "Int"
    if f is None or (whole and f % 1):
        raise ValueError(f"{name} must be a {'whole ' if whole else ''}number, not '{s}'")
    lo, hi = (float(o[a]) if o.get(a) is not None else None for a in ("min", "max"))
    if (lo is not None and f < lo) or (hi is not None and f > hi):  # Orca refuses the whole project then
        rng = f"at least {lo:g}" if hi is None else f"at most {hi:g}" if lo is None else f"{lo:g} to {hi:g}"
        raise ValueError(f"{name} must be {rng}, not {s}")
    if not f and k in ("layer_height", "initial_layer_print_height"):
        raise ValueError(f"{name} must be more than 0")
    return (str(int(f)) if whole else x) + ("%" if o["type"] == "Percent" else pct)


def _apply(v, verts):
    """the vertices moved by matrix v (12 numbers, 3MF row vectors)"""
    return [
        (
            x * v[0] + y * v[3] + z * v[6] + v[9],
            x * v[1] + y * v[4] + z * v[7] + v[10],
            x * v[2] + y * v[5] + z * v[8] + v[11],
        )
        for x, y, z in verts
    ]


def _model(data):
    """a .model file -> ({object id: {name, verts, tris, paint, marks, colours} or {name, comps: [(file or "", id,
    transform)]}}, build items [(object id, matrix, printable)]), all in mm. colours = one per triangle, from the file's
    own colour groups or materials (or None)"""
    root = ET.fromstring(data)
    unit = UNITS.get(root.get("unit"), 1)

    def tf(e):
        v = [float(x) * (unit if i > 8 else 1) for i, x in enumerate((e.get("transform") or ID).split())]
        if len(v) != 12 or not math.isfinite(sum(v)):
            raise ValueError(f"it has a broken position '{e.get('transform')}': export it again")
        return v

    marks = [k for k in MARKS if k.encode() in data]
    groups = {
        g.get("id"): [hex_colour(c.get("color") or c.get("displaycolor"), None) for c in g]
        for q in ("mat:colorgroup", "m:basematerials")
        for g in root.iterfind(f"m:resources/{q}", NS)
    }

    def colour(pid, i):
        c = groups.get(pid) or []
        return c[int(i or 0)] if int(i or 0) < len(c) else None

    out = {}
    for o in root.iterfind("m:resources/m:object", NS):
        own = colour(o.get("pid"), o.get("pindex"))
        d = out[o.get("id")] = {"name": o.get("name"), "colour": own}
        me = o.find("m:mesh", NS)
        if me is None:
            d["comps"] = [
                ((c.get(P) or "").lstrip("/"), c.get("objectid"), tf(c))
                for c in o.iterfind("m:components/m:component", NS)
            ]
            continue
        vs = [(float(v.get("x")), float(v.get("y")), float(v.get("z"))) for v in me.iterfind("m:vertices/m:vertex", NS)]
        if not math.isfinite(sum(map(sum, vs))):
            raise ValueError(BAD_NUMBER)
        tr = list(me.iterfind("m:triangles/m:triangle", NS))
        d["verts"] = [(x * unit, y * unit, z * unit) for x, y, z in vs] if unit != 1 else vs
        d["tris"] = [(int(t.get("v1")), int(t.get("v2")), int(t.get("v3"))) for t in tr]
        pa = [t.get("paint_color") for t in tr]
        d["paint"] = pa if any(pa) else None
        d["marks"] = {k: m for k in marks if any(m := [t.get(k) for t in tr])}
        if groups:
            d["colours"] = [colour(t.get("pid"), t.get("p1")) if t.get("pid") else own for t in tr]
    return out, [(i.get("objectid"), tf(i), i.get("printable") != "0") for i in root.iterfind("m:build/m:item", NS)]


BAD_NUMBER = "it contains coordinates that are no numbers (NaN or infinite): export it again"


def volume(part):
    """6 x its signed volume: negative when the triangles are inside out, like after mirroring"""
    V = part["verts"]
    return math.fsum(
        V[a][0] * (V[b][1] * V[c][2] - V[b][2] * V[c][1])
        - V[a][1] * (V[b][0] * V[c][2] - V[b][2] * V[c][0])
        + V[a][2] * (V[b][0] * V[c][1] - V[b][1] * V[c][0])
        for a, b, c in part["tris"]
    )


def pos_b64(vs, ts):
    return base64.b64encode(struct.pack(f"<{len(ts) * 9}f", *[c for t in ts for i in t for c in vs[i]])).decode()


def paint_state(code):
    """Orca paint_color -> filament of an unsplit triangle; 255 when the triangle carries a split tree (see "
    "paintree)."""
    import paintree

    return paintree.state_of(paintree.decode(code)) if code else 0


def paint_code(state):
    """filament number -> Orca paint_color for an unsplit triangle (inverse of paint_state): 1 '4', 2 '8', 3 "
    "'0C', 4 '1C', 5 '2C' …"""
    if not state:
        return None
    return "%X" % (state << 2) if state < 3 else "%XC" % (state - 3)


def subdivide(part, max_edge, max_tris=300000):
    """uniform 4-way split (shared edge midpoints -> stays watertight) until the longest edge <= max_edge or the
    triangle budget is hit. Children keep the parent's paint. Returns the number of passes."""
    passes = 0
    while True:
        V, Tr = part["verts"], part["tris"]
        longest = max(math.dist(V[a], V[b]) for t in Tr for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])))
        if longest <= max_edge or len(Tr) * 4 > max_tris:
            return passes
        V = list(V)
        mid = {}
        nt = []
        kids = lambda codes: [c for c in codes for _ in range(4)] if codes else codes

        def m(a, b):
            k = (a, b) if a < b else (b, a)
            if k not in mid:
                mid[k] = len(V)
                V.append(tuple((V[a][i] + V[b][i]) / 2 for i in range(3)))
            return mid[k]

        for a, b, c in Tr:
            ab, bc, ca = m(a, b), m(b, c), m(c, a)
            nt += [(a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)]
        part.update(verts=V, tris=nt, paint=kids(part["paint"]))
        if part.get("marks"):
            part["marks"] = {k: kids(m) for k, m in part["marks"].items()}
        passes += 1


def plate_cols(n):
    """Orca compute_colum_count: plates are laid out in a grid of ~sqrt(n) columns"""
    v = math.sqrt(n)
    r = round(v)
    return r + 1 if v > r else max(1, r)


def plate_origin(p, n, bed_):
    """world offset of plate p (1-based) when there are n plates (Orca PartPlateList::compute_shape_position, "
    "gap 1/5)"""
    cols = plate_cols(n)
    i = p - 1
    return ((i % cols) * (bed_["x1"] - bed_["x0"]) * 1.2, -(i // cols) * (bed_["y1"] - bed_["y0"]) * 1.2)


def _volumes(z, files, path, oid, tfs=()):
    """the meshes of object oid of a file, components inside components too -> [(id, mesh, transforms in the order they
    apply)]"""
    if path not in files:
        files[path] = _model(z.read(path))[0]
    if oid not in files[path]:
        raise ValueError(f"object {oid} is missing in the file")
    o = files[path][oid]
    if "comps" not in o:
        return [(oid, o, tfs)]
    return [v for sub, i, tf in o["comps"] for v in _volumes(z, files, sub or path, i, (tf, *tfs))]


def _use_colours(cfg, geos, exts):
    """a 3MF from another program with parts or triangles in two or more colours: up to four of them become the first
    filaments, the parts and triangles go to theirs (the nearest one of a fifth). One colour is just the CAD program's
    grey. exts = {gid: filament of each part}, changed in place. -> does the file have colours"""
    import colormix

    parts = [(p, exts[g], i) for g, geo in geos.items() for i, p in enumerate(geo["parts"])]
    tris = lambda p: [c or cfg["filament_colour"][0] for c in p.pop("colours", None) or [None] * len(p["tris"])]
    parts = [(p, ext, i, tris(p)) for p, ext, i in parts]
    n = collections.Counter(c for *_, cs in parts for c in cs)
    if len(n) < 2:
        return False
    pal = [c for c, _ in n.most_common(4)]
    pal = [c for c in n if c in pal]  # in the order of the file
    slot = {c: 1 + min(range(len(pal)), key=lambda k: colormix.de2000(c, pal[k])) for c in n}
    cfg["filament_colour"] = pal + cfg["filament_colour"][len(pal) :]
    for p, ext, i, cs in parts:
        ext[i] = slot[collections.Counter(cs).most_common(1)[0][0]]
        if len({slot[c] for c in cs}) > 1:
            p["paint"] = [None if slot[c] == ext[i] else paint_code(slot[c]) for c in cs]
    return True


def _not_kept(z, ms, cfg):
    """what an Orca or Bambu project has that u1web can't keep, as warnings"""
    out, names = [], set(z.namelist())
    has = lambda f, what: f"Metadata/{f}" in names and what in z.read(f"Metadata/{f}")
    for f, what, label in (
        ("custom_gcode_per_layer.xml", b"<layer ", "pauses, filament changes or G-code at a height"),
        ("layer_config_ranges.xml", b"<range", "settings for a height range"),
        ("layer_heights_profile.txt", b"|", "variable layer height"),
        ("brim_ear_points.txt", b"|", "brim ears"),
    ):
        if has(f, what):
            out.append(label)
    md = [(m.get("key"), m.get("value")) for m in ms.iterfind("plate/metadata")]
    if any(k == "plater_name" and v for k, v in md):
        out.append("plate names")
    if any(k in cfg and k not in ("filament_maps", "filament_map_mode") for k, _ in md):
        out.append("settings of a single plate")
    own = {m.get("key") for q in ("object/metadata", "object/part/metadata") for m in ms.iterfind(q)}
    if own := sorted(k for k in own if k in cfg and k not in OBJ_SETTINGS and k != "name"):
        out.append("these settings of single objects: " + ", ".join(own))
    return ["Not kept from this file: " + "; ".join(out)] if out else []


def parse(data):
    """-> (ui dict, geos {gid: geo}). 3MF only."""
    z = zipfile.ZipFile(io.BytesIO(data))
    names = set(z.namelist())
    # plain 3MFs (our generators, other slicers) lack Orca's configs: fall back to the U1 base profile / default names
    plain = "Metadata/project_settings.config" not in names
    cfg = repair(json.loads(BASE if plain else z.read("Metadata/project_settings.config")))
    ms = (
        ET.fromstring(z.read("Metadata/model_settings.config"))
        if "Metadata/model_settings.config" in names
        else ET.Element("config")
    )
    info = {}
    for o in ms.iterfind("object"):
        md = {m.get("key"): m.get("value") for m in o.iterfind("metadata")}
        info[o.get("id")] = {
            "name": md.get("name"),
            "extruder": int(md.get("extruder", 1)),
            "cfg": {k: (v.split(",")[0] if SCHEMA[k].get("vec") else v) for k, v in md.items() if k in OBJ_SETTINGS},
            "parts": [
                {
                    "id": p.get("id"),
                    "_subtype": p.get("subtype", "normal_part"),
                    **{m.get("key"): m.get("value") for m in p.iterfind("metadata")},
                }
                for p in o.iterfind("part")
            ],
        }
    plate_of, n_plates = {}, 1  # Orca <plate> blocks: (assembly object id, its how manieth copy) -> plate number
    for i, pl in enumerate(ms.iterfind("plate"), 1):
        pid = int(next((m.get("value") for m in pl.iterfind("metadata") if m.get("key") == "plater_id"), 1))
        n_plates = max(n_plates, pid, i)  # the empty ones count for the grid too
        for mi in pl.iterfind("model_instance"):
            md = {m.get("key"): m.get("value") for m in mi.iterfind("metadata")}
            plate_of[md.get("object_id"), int(md.get("instance_id") or 0)] = pid
    bed_ = bed(cfg)
    top, items = _model(z.read(MAIN))
    files, geos, objs, exts, more = {"": top}, {}, [], {}, {}
    copies, hidden = collections.Counter(), []
    for oid, m, printable in items:
        inst = copies[oid]
        copies[oid] += 1
        if oid not in top:
            continue
        meta = info.get(oid, {"extruder": 1, "parts": []})
        name = meta.get("name") or top[oid]["name"] or f"obj{oid}"
        aside = meta["parts"] and all(p["_subtype"] != "normal_part" for p in meta["parts"])  # see role below
        if not printable and not aside:
            hidden.append(name)
            continue
        gid = "g" + oid
        if gid not in geos:
            parts, exts[gid], pcfg = [], [], []
            for i, (cid, mesh, tfs) in enumerate(_volumes(z, files, "", oid)):
                vs = mesh["verts"]
                for tf in tfs:
                    vs = _apply(tf, vs)
                # like Orca: the i-th part, when the ids agree (parts that share a mesh have the same id), else by id
                pm = meta["parts"][i] if i < len(meta["parts"]) and meta["parts"][i]["id"] == cid else None
                pm = pm or next((p for p in meta["parts"] if p["id"] == cid), {})
                # 0 or nothing: a solid part has its object's filament (Orca's "default" there is 1), any other that of
                # the part it is in
                e, paint = int(pm.get("extruder") or 0), mesh["paint"]
                if pm.get("_subtype", "normal_part") == "normal_part":
                    e = e or meta["extruder"] or 1
                if paint and set(paint) == {paint_code(e)}:  # all in its own filament: how we saved gradients once
                    paint = None
                part = {
                    "name": pm.get("name") or (not info and mesh["name"]) or name,
                    "verts": vs,
                    "tris": mesh["tris"],
                    "paint": paint,
                    "type": pm.get("_subtype", "normal_part"),
                }
                if mesh["marks"]:
                    part["marks"] = mesh["marks"]
                if plain and "colours" in mesh:
                    part["colours"] = [c or top[oid]["colour"] for c in mesh["colours"]]
                parts.append(part)
                exts[gid].append(e)
                pcfg.append(
                    {k: (v.split(",")[0] if SCHEMA[k].get("vec") else v) for k, v in pm.items() if k in OBJ_SETTINGS}
                )
            if not any(p["verts"] for p in parts):
                raise ValueError(f"{name} is empty: it has no triangles")
            role = None  # no solid part: an object that acts as a modifier (or negative, blocker...), touching nothing
            if aside and parts:
                role = parts[0]["type"]
                for p in parts:
                    p["type"] = "normal_part"
            geos[gid], more[gid] = {"name": name, "parts": parts}, (pcfg, role)
        pcfg, role = more[gid]
        p = plate_of.get((oid, inst)) or plate_of.get((oid, 0), 1)
        ox, oy = plate_origin(p, n_plates, bed_)
        m[9] -= ox
        m[10] -= oy  # keep plate-local coordinates
        cfg_ = dict(meta.get("cfg", {}))
        objs.append(dict(id=gid, gid=gid, name=name, m=m, cfg=cfg_, pcfg=[dict(c) for c in pcfg], plate=p, role=role))
    colours = _use_colours(cfg, geos, exts) if plain else True
    for o in objs:
        o["parts"] = [
            {"name": p["name"], "type": p["type"], "extruder": e}
            for p, e in zip(geos[o["gid"]]["parts"], exts[o["gid"]])
        ]
    warnings = _not_kept(z, ms, cfg)
    if hidden:
        warnings.append("Left out, because they are set to not printable: " + ", ".join(hidden))
    return {
        "bed": bed(cfg),
        "filaments": filaments(cfg),
        "wipe": {
            "x": float(cfg["wipe_tower_x"][0]),
            "y": float(cfg["wipe_tower_y"][0]),
            "pos": [[float(x), float(y)] for x, y in zip(cfg["wipe_tower_x"], cfg["wipe_tower_y"])],
            "w": float(cfg["prime_tower_width"]),
            "enabled": cfg.get("enable_prime_tower") == "1",
        },
        "objects": objs,
        "mix": cfg.get("mixed_filament_definitions", ""),
        "settings": {k: scalar(cfg[k]) for k in SETTINGS if k in cfg},
        "plates": n_plates,
        "cfg": cfg,
        "colours": colours,  # False: the file says nothing about them
        "warnings": warnings,
    }, geos


def filaments(cfg):
    ids = cfg.get("filament_settings_id") or [""] * len(cfg["filament_type"])
    return [{"colour": c, "type": t, "preset": p} for c, t, p in zip(cfg["filament_colour"], cfg["filament_type"], ids)]


def bed(cfg):
    area = [tuple(float(n) for n in p.split("x")) for p in cfg["printable_area"]]
    xs, ys = [a[0] for a in area], [a[1] for a in area]
    return {"x0": min(xs), "y0": min(ys), "x1": max(xs), "y1": max(ys), "h": float(cfg["printable_height"])}


def resize_slots(cfg, m):
    """cfg with m filament slots: new ones copy the last slot, surplus ones are cut off. Flow-variant keys are stored
    interleaved, filament i owns filament_flow_step_size[i] entries"""
    n = len(cfg["filament_type"])
    step = [int(x) for x in cfg.get("filament_flow_step_size") or ["1"] * n]
    cfg = dict(cfg)
    for k, v in cfg.items():
        if not isinstance(v, list) or not per_slot(k):
            continue
        if k in FLOW_KEYS and len(v) == sum(step):
            cfg[k] = v[: sum(step[:m])] + v[sum(step[:-1]) :] * (m - n)
        elif len(v) == n:
            cfg[k] = v[:m] + v[-1:] * (m - n)
    cfg["filament_flow_step_size"] = [str(x) for x in step[:m] + step[-1:] * (m - n)]
    return cfg


def repair(cfg):
    """a project config whose lists fit together. Before 0.6 a changed filament count also resized the U1's own lists
    (the bed lost corners), and saving a project without the flow-variant keys gave it the base profile's step sizes"""
    cfg, base = dict(cfg), json.loads(BASE)
    n = len(cfg["filament_type"])
    cfg["filament_colour"] = [hex_colour(c) for c in cfg["filament_colour"]]
    step, temps = cfg.get("filament_flow_step_size"), cfg.get("nozzle_temperature") or []
    if not step or len(step) != n or sum(map(int, step)) != len(temps):
        cfg["filament_flow_step_size"] = ["1"] * n  # one entry per filament
        for k in FLOW_KEYS & set(cfg):
            v = cfg[k]
            if len(v) != n:
                cfg[k] = v[:: len(v) // n] if v and len(v) % n == 0 else base_value(k, base, ["1"] * n)
    area = cfg["printable_area"]
    if cfg.get("printer_model") == base["printer_model"] and not len(area) == len(set(area)) == 4:
        cfg["printable_area"] = base["printable_area"]
        for k, v in base.items():
            if isinstance(v, list) and len(v) == 4 and not per_slot(k) and cfg.get(k) and len(cfg[k]) != 4:
                cfg[k] = (cfg[k] + cfg[k][-1:] * 4)[:4]
    return cfg


def base_value(k, base, step):
    """the base profile's value of key k for a project with these flow step sizes (one per filament)"""
    v = base[k]
    if not isinstance(v, list) or not per_slot(k):
        return v
    own = [int(x) for x in base["filament_flow_step_size"]]
    if k not in FLOW_KEYS:
        own, step = [1] * len(own), [1] * len(step)
    out = []
    for i, s in enumerate(map(int, step)):
        i = min(i, len(own) - 1)
        a = v[sum(own[:i]) : sum(own[: i + 1])] if k != "filament_flow_support" else ["standard", "high_flow"]
        out += (a + a[-1:] * s)[:s]
    return out


def new_scene():
    cfg = json.loads(BASE)
    return {
        "bed": bed(cfg),
        "filaments": filaments(cfg),
        "wipe": {
            "x": float(cfg["wipe_tower_x"][0]),
            "y": float(cfg["wipe_tower_y"][0]),
            "w": float(cfg["prime_tower_width"]),
            "enabled": True,
        },
        "objects": [],
        "mix": "",
        "settings": {k: scalar(cfg[k]) for k in SETTINGS if k in cfg},
        "plates": 1,
        "cfg": cfg,
    }


def load_stl(data, name):
    """Binary or ASCII STL -> geo with one part, centred in xy, sitting on z=0."""
    said, n = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else 0, (len(data) - 84) // 50
    if said and said == n:
        v = []
    else:
        num = rb"\s+([-+.\w]+)"
        v = [tuple(map(float, m)) for m in re.findall(rb"(?i)\bvertex" + num * 3, data)]
    if v:
        tris = [v[i : i + 3] for i in range(0, len(v) - 2, 3)]
    elif n > 0 and said <= n:  # the count in the header may be wrong or missing, the size of the file counts
        tris = [(f[3:6], f[6:9], f[9:12]) for f in struct.iter_unpack("<12f2x", data[84 : 84 + 50 * n])]
    else:
        raise ValueError("no triangles in it: cut short or not an STL")
    if not math.isfinite(sum(c for t in tris for p in t for c in p)):
        raise ValueError(BAD_NUMBER)
    idx, vs, ts = {}, [], []
    for t in tris:
        row = []
        for p in t:
            k = tuple(round(c, 4) for c in p)
            if k not in idx:
                idx[k] = len(vs)
                vs.append(k)
            row.append(idx[k])
        ts.append(tuple(row))
    return centred({"name": name, "parts": [{"name": name, "verts": vs, "tris": ts, "paint": None}]})


def primitive(shape, size, name=None):
    """box / cylinder / sphere mesh (one part), centred in xy, sitting on z=0. size = [x, y, z] mm."""
    sx, sy, sz = (float(v) for v in size)
    vs, ts = [], []
    if shape == "box":
        vs = [(x * sx / 2, y * sy / 2, z * sz) for z in (0, 1) for y in (-1, 1) for x in (-1, 1)]
        ts = [
            (0, 2, 1),
            (1, 2, 3),
            (4, 5, 6),
            (5, 7, 6),
            (0, 1, 4),
            (1, 5, 4),
            (2, 6, 3),
            (3, 6, 7),
            (0, 4, 2),
            (2, 4, 6),
            (1, 3, 5),
            (3, 7, 5),
        ]
    elif shape == "cylinder":
        n = 64
        vs = [(0, 0, 0), (0, 0, sz)] + [
            (sx / 2 * math.cos(2 * math.pi * i / n), sy / 2 * math.sin(2 * math.pi * i / n), z)
            for i in range(n)
            for z in (0, sz)
        ]
        for i in range(n):
            a0, a1, b0, b1 = 2 + 2 * i, 3 + 2 * i, 2 + 2 * ((i + 1) % n), 3 + 2 * ((i + 1) % n)
            ts += [(0, b0, a0), (1, a1, b1), (a0, b0, a1), (a1, b0, b1)]
    elif shape == "sphere":
        nu, nv = 48, 24
        vs = [(0, 0, 0), (0, 0, sz)]
        for j in range(1, nv):
            th = math.pi * j / nv
            for i in range(nu):
                ph = 2 * math.pi * i / nu
                vs.append(
                    (
                        sx / 2 * math.sin(th) * math.cos(ph),
                        sy / 2 * math.sin(th) * math.sin(ph),
                        sz / 2 * (1 - math.cos(th)),
                    )
                )
        ring = lambda j, i: 2 + (j - 1) * nu + i % nu
        for i in range(nu):
            ts.append((0, ring(1, i + 1), ring(1, i)))
            ts.append((1, ring(nv - 1, i), ring(nv - 1, i + 1)))
            for j in range(1, nv - 1):
                ts += [
                    (ring(j, i), ring(j, i + 1), ring(j + 1, i)),
                    (ring(j + 1, i), ring(j, i + 1), ring(j + 1, i + 1)),
                ]
    else:
        raise ValueError(f"unknown shape '{shape}' (box, cylinder, sphere)")
    nm = name or shape.capitalize()
    return {"name": nm, "parts": [{"name": nm, "verts": vs, "tris": ts, "paint": None, "type": "normal_part"}]}


def shells(part):
    """a part's disconnected shells (triangles sharing a vertex position) as separate parts, largest first;
    paint follows its triangles. One shell -> [part] unchanged."""
    V, T = part["verts"], part["tris"]
    weld, canon = {}, []
    for v in V:
        canon.append(weld.setdefault(tuple(round(c, 4) for c in v), len(weld)))
    up = list(range(len(weld)))

    def root(x):
        while up[x] != x:
            up[x] = up[up[x]]
            x = up[x]
        return x

    for t in T:
        a = root(canon[t[0]])
        for i in t[1:]:
            b = root(canon[i])
            if a != b:
                up[b] = a
    groups = {}
    for n, t in enumerate(T):
        groups.setdefault(root(canon[t[0]]), []).append(n)
    if len(groups) < 2:
        return [part]
    out = []
    paint = part.get("paint")
    for k, ts in enumerate(sorted(groups.values(), key=len, reverse=True), 1):
        remap, vs = {}, []
        for n in ts:
            for i in T[n]:
                if i not in remap:
                    remap[i] = len(vs)
                    vs.append(V[i])
        tris = [tuple(remap[i] for i in T[n]) for n in ts]
        pa = [paint[n] for n in ts] if paint else None
        q = dict(part, name=f"{part['name']} {k}", verts=vs, tris=tris, paint=pa if pa and any(pa) else None)
        if part.get("marks"):
            q["marks"] = {a: m for a, v in part["marks"].items() if any(m := [v[n] for n in ts])}
        out.append(q)
    return out


def centred(geo):
    allv = [v for p in geo["parts"] for v in p["verts"]]
    cx = (min(v[0] for v in allv) + max(v[0] for v in allv)) / 2
    cy = (min(v[1] for v in allv) + max(v[1] for v in allv)) / 2
    cz = min(v[2] for v in allv)
    for p in geo["parts"]:
        p["verts"] = [(x - cx, y - cy, z - cz) for x, y, z in p["verts"]]
    return geo


def fit_flush(cfg):
    """Purge-volume tables sized to the filament count (m*m matrix, 2 per filament). A table left short by an
    earlier slot growth makes Orca read past it and segfault once a high slot is used with another one."""
    cfg, m, base = dict(cfg), len(cfg["filament_colour"]), json.loads(BASE)
    # keys an older project lacks (e.g. filament_adhesiveness_category) come from the base profile: without them
    # Orca's wipe tower drops every tool change ("no wipe tower block for adhesiveness category") and paint is ignored
    step = cfg.setdefault("filament_flow_step_size", ["1"] * m)
    for k in base:
        if k not in cfg:
            cfg[k] = base_value(k, base, step)
    fm = cfg.get("flush_volumes_matrix")
    if fm and len(fm) != m * m:
        n = round(len(fm) ** 0.5)
        if n * n == len(fm):
            off = [float(x) for i, x in enumerate(fm) if i % (n + 1)]
            avg = str(round(sum(off) / len(off))) if off else "0"
            cfg["flush_volumes_matrix"] = [
                fm[i * n + j] if i < n and j < n else "0" if i == j else avg for i in range(m) for j in range(m)
            ]
    fv = cfg.get("flush_volumes_vector")
    if fv and len(fv) != 2 * m and len(fv) % 2 == 0:
        fv = fv[: 2 * m] + fv[-2:] * (m - len(fv) // 2)
        cfg["flush_volumes_vector"] = fv
    return cfg


def build(cfg, geos, objects, wipe=None, mix=None, settings=None, plates=None, ghost_tool=None):
    """objects: [{gid, name, m, ext:[per part], plate?}] -> 3MF bytes (template cfg = project settings dict).
    plates = number of plates for a multi-plate project file (objects in plate-local coords are offset into Orca's plate
    grid and listed in <plate> blocks); None = one plate (what we slice)."""
    cfg = fit_flush(cfg)
    # the U1 shows filament_multi_colors on its print screen: Orca keeps it equal to filament_colour for single-colour
    # slots, we only ever edit filament_colour -> the printer showed the base/imported project's old colours
    modes = cfg.get("filament_colour_mode") or []
    old = cfg.get("filament_multi_colors") or []
    cfg["filament_multi_colors"] = [
        old[i] if i < len(old) and i < len(modes) and str(modes[i]) != "0" else c
        for i, c in enumerate(cfg["filament_colour"])
    ]
    for k, v in (settings or {}).items():
        if k in SETTINGS and k in cfg:
            cfg[k] = [str(v)] * len(cfg[k]) if isinstance(cfg[k], list) else str(v)
    if (
        mix is not None
    ):  # Full Spectrum mixes: rows "a,b,enabled,custom,pctB" joined by ';'; virtual ids follow the physical ones
        cfg["mixed_filament_definitions"] = mix
    if wipe:
        pos = wipe.get("pos") or [(wipe["x"], wipe["y"])] * (plates or 1)  # one (x, y) per plate
        cfg["wipe_tower_x"], cfg["wipe_tower_y"] = [str(p[0]) for p in pos], [str(p[1]) for p in pos]
    bed_ = bed(cfg)
    inst = {}
    model = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">',
        '<metadata name="Application">Snapmaker_Orca-2.4.1</metadata>',
        '<metadata name="Snapmaker_Orca:3mfVersion">1</metadata>',
        "<resources>",
    ]
    cf = ['<?xml version="1.0" encoding="UTF-8"?>', "<config>"]
    build_, nid = [], 1
    for o in objects:
        geo = geos[o["gid"]]
        comps, pc = [], []
        pcfgs = o.get("pcfg") or [{}] * len(geo["parts"])
        for part, e, pcf in zip(geo["parts"], o["ext"], pcfgs):
            model.append(f'<object id="{nid}" type="model"><mesh><vertices>')
            # Orca turns the triangles of an inside-out mesh round, and its paint then lands elsewhere: a painted part
            # that was mirrored goes in as it was before, with the mirroring in its transform
            turned, verts = "", part["verts"]
            if (part["paint"] or part.get("marks")) and volume(part) < 0:
                turned, verts = ' transform="-1 0 0 0 1 0 0 0 1 0 0 0"', [(-x, y, z) for x, y, z in verts]
            model += [f'<vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>' for x, y, z in verts]
            model.append("</vertices><triangles>")
            attrs = [("paint_color", part["paint"]), *(part.get("marks") or {}).items()]
            attrs = [(k, v) for k, v in attrs if v]
            model += [
                f'<triangle v1="{a}" v2="{b}" v3="{c}"' + "".join(f' {k}="{v[i]}"' for k, v in attrs if v[i]) + "/>"
                for i, (a, b, c) in enumerate(part["tris"])
            ]
            model.append("</triangles></mesh></object>")
            comps.append(f'<component objectid="{nid}"{turned}/>')
            pmeta = "".join(
                f'\n   <metadata key="{k}" value="{_esc(_objval(cfg, k, v))}"/>'
                for k, v in (pcf or {}).items()
                if k in OBJ_SETTINGS
            )
            pc.append(
                f'  <part id="{nid}" subtype="{part.get("type", "normal_part")}">\n'
                f'   <metadata key="name" value="{_esc(part["name"])}"/>\n'
                f'   <metadata key="extruder" value="{e}"/>{pmeta}\n  </part>'
            )
            nid += 1
        model.append(f'<object id="{nid}" type="model"><components>{"".join(comps)}</components></object>')
        m = list(o["m"])
        if plates:
            ox, oy = plate_origin(o.get("plate", 1), plates, bed_)
            m[9] += ox
            m[10] += oy
            inst.setdefault(o.get("plate", 1), []).append(nid)
        tf, pr = " ".join(repr(float(x)) for x in m), int(o.get("printable", True))
        build_.append(f'<item objectid="{nid}" transform="{tf}" printable="{pr}"/>')
        cf += (
            [
                f' <object id="{nid}">',
                f'  <metadata key="name" value="{_esc(o["name"])}"/>',
                f'  <metadata key="extruder" value="{o["ext"][0]}"/>',
            ]
            + [
                f'  <metadata key="{k}" value="{_esc(_objval(cfg, k, v))}"/>'
                for k, v in (o.get("cfg") or {}).items()
                if k in OBJ_SETTINGS
            ]
            + pc
            + [" </object>"]
        )
        nid += 1
    model += ["</resources><build>"] + build_ + ["</build></model>"]
    for p in range(1, (plates or 0) + 1):
        cf += [
            " <plate>",
            f'  <metadata key="plater_id" value="{p}"/>',
            '  <metadata key="plater_name" value=""/>',
            '  <metadata key="locked" value="false"/>',
        ]
        for oid in inst.get(p, []):
            cf += [
                "  <model_instance>",
                f'   <metadata key="object_id" value="{oid}"/>',
                '   <metadata key="instance_id" value="0"/>',
                "  </model_instance>",
            ]
        cf.append(" </plate>")
    cf.append("</config>")
    ct = (
        '<?xml version="1.0" encoding="UTF-8"?><Types '
        'xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
        '<Default Extension="config" ContentType="text/xml"/></Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships '
        'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("3D/3dmodel.model", "\n".join(model))
        z.writestr("Metadata/model_settings.config", "\n".join(cf))
        z.writestr("Metadata/project_settings.config", json.dumps(cfg, indent=4))
        if ghost_tool:  # a tool change above any print, never executed: only makes Orca count a 2nd filament
            z.writestr(
                "Metadata/custom_gcode_per_layer.xml",
                '<?xml version="1.0" encoding="UTF-8"?><custom_gcodes_per_layer><plate><plate_info id="1"/>'
                f'<layer top_z="1000" type="2" extruder="{ghost_tool}" color="" extra="" gcode="tool_change"/>'
                '<mode value="MultiAsSingle"/></plate></custom_gcodes_per_layer>',
            )
    return out.getvalue()


def _objval(cfg, k, v):
    return ",".join([str(v)] * len(cfg[k])) if isinstance(cfg.get(k), list) else str(v)


def _esc(s):
    s = re.sub("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", s)  # not allowed in XML at all
    return s.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


if __name__ == "__main__":  # self-check: python3 threemf.py file.3mf
    import sys

    d = open(sys.argv[1], "rb").read()
    ui, geos = parse(d)
    objs = [
        {"gid": o["gid"], "name": o["name"], "m": o["m"], "ext": [p["extruder"] for p in o["parts"]]}
        for o in ui["objects"]
    ]
    ui2, g2 = parse(build(ui["cfg"], geos, objs, {"x": 200, "y": 30}))
    assert len(ui2["objects"]) == len(ui["objects"]) and ui2["wipe"]["x"] == 200
    assert [[p["extruder"] for p in o["parts"]] for o in ui2["objects"]] == [
        [p["extruder"] for p in o["parts"]] for o in ui["objects"]
    ]
    assert sum(len(p["tris"]) for g in geos.values() for p in g["parts"]) == sum(
        len(p["tris"]) for g in g2.values() for p in g["parts"]
    )
    objs[0]["cfg"] = {"layer_height": "0.2", "wall_loops": "4", "outer_wall_speed": "40"}
    u3, _ = parse(build(ui["cfg"], geos, objs, settings={"sparse_infill_density": "30%", "inner_wall_speed": "120"}))
    assert u3["objects"][0]["cfg"] == {"layer_height": "0.2", "wall_loops": "4", "outer_wall_speed": "40"}, u3[
        "objects"
    ][0]["cfg"]
    assert u3["settings"]["sparse_infill_density"] == "30%" and u3["settings"]["inner_wall_speed"] == "120"
    for sh in (
        "box",
        "cylinder",
        "sphere",
    ):  # closed meshes: every edge used exactly twice, outward normals (positive volume)
        g = primitive(sh, [20, 20, 10])["parts"][0]
        edges = {}
        for a, b, c in g["tris"]:
            for e in ((a, b), (b, c), (c, a)):
                edges[e] = edges.get(e, 0) + 1
        assert all(edges.get((b, a)) == 1 for a, b in edges), sh
        V = g["verts"]
        vol = (
            sum(
                V[a][0] * (V[b][1] * V[c][2] - V[b][2] * V[c][1])
                - V[a][1] * (V[b][0] * V[c][2] - V[b][2] * V[c][0])
                + V[a][2] * (V[b][0] * V[c][1] - V[b][1] * V[c][0])
                for a, b, c in g["tris"]
            )
            / 6
        )
        assert vol > 0, (sh, vol)
    assert [plate_cols(n) for n in (1, 2, 3, 4, 5, 9, 10)] == [1, 2, 2, 2, 3, 3, 4]
    two = [dict(o, plate=1 + i % 2) for i, o in enumerate(objs)]
    u4, _ = parse(build(ui["cfg"], geos, two, plates=2))
    assert u4["plates"] == 2 and [o["plate"] for o in u4["objects"]] == [o["plate"] for o in two]
    assert all(abs(a["m"][9] - b["m"][9]) < 1e-6 for a, b in zip(u4["objects"], two))  # plate-local coords survive
    assert [paint_state(c) for c in ("4", "8", "0C", "1C", "", "88083")] == [1, 2, 3, 4, 0, 255]
    assert all(paint_state(paint_code(k)) == k for k in range(1, 12)) and paint_code(0) is None
    cube = primitive("box", [20, 20, 20])["parts"][0]
    cube["paint"] = ["8"] + [None] * 11
    n = subdivide(cube, 3)  # face diagonal 28.3 mm -> 4 passes to get <= 3 mm
    assert (
        n == 4
        and len(cube["tris"]) == 12 * 4**n
        and cube["paint"][: 4**n] == ["8"] * 4**n
        and cube["paint"][4**n] is None
    )
    edges = {}
    for a, b, c in cube["tris"]:
        for e in ((a, b), (b, c), (c, a)):
            edges[e] = edges.get(e, 0) + 1
    assert all(edges.get((b, a)) == 1 for a, b in edges), "subdivision must stay watertight"
    print("roundtrip ok", len(ui["objects"]), "objects")
