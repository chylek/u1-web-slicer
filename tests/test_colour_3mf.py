"""What a 3MF holds and what becomes of it: parsing, mixes and fades, colour mapping, presets, foreign projects."""

import io
import json
import re
import struct
import zipfile

import pytest

import session
import threemf

AT = [1, 0, 0, 0, 1, 0, 0, 0, 1, 100, 100, 0]
MODEL, PARTS, CONFIG = "3D/3dmodel.model", "Metadata/model_settings.config", "Metadata/project_settings.config"


def box(ext=(1,), **part):
    """3MF of one object with a 10 mm box per filament in ext, side by side; part = more keys of its last part"""
    parts = [threemf.primitive("box", [10, 10, 10], f"P{i + 1}")["parts"][0] for i in range(len(ext))]
    for i, p in enumerate(parts):
        p["verts"] = [(x + 12 * i, y, z) for x, y, z in p["verts"]]
    parts[-1].update(part)
    obj = {"gid": "g", "name": "Box", "m": AT, "ext": list(ext)}
    return threemf.build(json.loads(threemf.BASE), {"g": {"name": "Box", "parts": parts}}, [obj])


def edit(data, more=None, **sub):
    """a 3MF with replacements in its model or parts file (old text -> new) and in its config, and with more files"""
    files = {
        n: zipfile.ZipFile(io.BytesIO(data)).read(n).decode() for n in zipfile.ZipFile(io.BytesIO(data)).namelist()
    }
    for a, b in [*sub.get("model", {}).items(), *sub.get("parts", {}).items()]:
        n = MODEL if a in sub.get("model", {}) else PARTS
        assert a in files[n], a
        files[n] = files[n].replace(a, b)
    if "cfg" in sub:
        files[CONFIG] = json.dumps({**json.loads(files[CONFIG]), **sub["cfg"]})
    return pack(files | (more or {}))


def pack(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for n, t in files.items():
            z.writestr(n, t)
    return out.getvalue()


def read(data, n=MODEL):
    return zipfile.ZipFile(io.BytesIO(data)).read(n).decode()


def size(s, o):
    b = s.bbox(o)
    return [round(b[i + 1] - b[i], 2) for i in (0, 2, 4)]


def flowless(n, model="Snapmaker U1", **cfg):
    """the config of a project from before the flow variants, or of another printer: one value per filament"""
    c = threemf.resize_slots(json.loads(threemf.BASE), n)
    step = [int(x) for x in c["filament_flow_step_size"]]
    for k in threemf.FLOW_KEYS & set(c):
        if len(c[k]) == sum(step):
            c[k] = [c[k][sum(step[:i])] for i in range(n)]
    for k in ("filament_flow_step_size", "filament_flow_support"):
        c.pop(k, None)
    return {**c, "printer_model": model, **cfg}


def foreign(n, ext, **cfg):
    data = box(ext)
    return pack({MODEL: read(data), PARTS: read(data, PARTS), CONFIG: json.dumps(flowless(n, "Bambu Lab X1C", **cfg))})


# ---------- reading a 3MF


def test_mesh_used_by_two_parts_keeps_each_parts_own_data(new_session):
    """Orca saves a copied part as one mesh with two <part>s of the same id"""
    s = new_session()
    data = edit(
        box((1, 2, 3), type="negative_part"),
        model={'<component objectid="3"/>': '<component objectid="2" transform="1 0 0 0 1 0 0 0 1 12 0 0"/>'},
        parts={'<part id="3"': '<part id="2"'},
    )
    s.open(data, "a.3mf")
    (o,) = s.st["objects"]
    parts = s.geos[o["gid"]]["parts"]
    assert [(p["name"], p["type"]) for p in parts] == [
        ("P1", "normal_part"),
        ("P2", "normal_part"),
        ("P3", "negative_part"),
    ]
    assert o["ext"] == [1, 2, 3] and [min(x for x, *_ in p["verts"]) for p in parts] == [-5, 7, 19]


def test_plain_3mf_units_names_colours_and_nested_components(new_session):
    tri = lambda a: "".join(
        f'<triangle v1="{x}" v2="{y}" v3="{z}"{a}/>' for x, y, z in ((0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3))
    )
    mesh = lambda a="": (
        '<mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/>'
        f'<vertex x="0" y="0" z="1"/></vertices><triangles>{tri(a)}</triangles></mesh>'
    )
    core = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
    mat = "http://schemas.microsoft.com/3dmanufacturing/material/2015/02"
    file = lambda a="", blue="#0000FFFF": pack(
        {
            MODEL: f'<model unit="inch" xmlns="{core}" xmlns:m="{mat}"><resources>'
            f'<m:colorgroup id="9"><m:color color="#FF0000FF"/><m:color color="{blue}"/></m:colorgroup>'
            f'<object id="1" name="Gear">{mesh()}</object><object id="2" name="Core">{mesh(a)}</object>'
            '<object id="3"><components><component objectid="1"/></components></object>'
            '<object id="4" name="Pair"><components><component objectid="3"/>'
            '<component objectid="3" transform="1 0 0 0 1 0 0 0 1 2 0 0"/></components></object>'
            '</resources><build><item objectid="4"/>'
            '<item objectid="2" transform="1 0 0 0 1 0 0 0 1 4 0 0"/></build></model>'
        }
    )
    s = new_session()
    s.open(file(), "cad.3mf")
    assert [(o["name"], size(s, o)) for o in s.st["objects"]] == [
        ("Pair", [76.2, 25.4, 25.4]),
        ("Core", [25.4, 25.4, 25.4]),
    ]
    assert round(s.bbox(s.st["objects"][1])[0], 1) == 101.6  # the positions are in inches too
    assert {f["colour"] for f in s.st["filaments"]} == {f["colour"] for f in threemf.new_scene()["filaments"]}
    s.open(file(' pid="9" p1="1"'), "colours.3mf")  # the part without a colour has the first filament's
    assert "#0000FF" in [f["colour"] for f in s.st["filaments"][:2]]
    assert s.st["objects"][0]["ext"][0] != s.st["objects"][1]["ext"][0]
    s.open(file(' pid="9" p1="1"', "blue"), "badcolour.3mf")  # no colour at all: like a part without one
    assert [o["ext"] for o in s.st["objects"]] == [[1, 1], [1]]


def test_plates_without_objects_and_instances_on_two_plates(new_session):
    s = new_session()
    for p in range(1, 5):
        s.op(
            {"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "name": f"P{p}", "plate": p, "x": 50, "y": 60}
        )
    s.op({"op": "add_plate"})
    data = s.build()
    s.open(data, "five.3mf")  # Orca's plate grid has 3 columns for five plates, 2 for four
    assert s.st["plates"] == 5 and not s.off_bed()
    assert [(o["plate"], *(round(v) for v in s.bbox(o)[::2])) for o in s.st["objects"]] == [
        (p, 45, 55, 0) for p in range(1, 5)
    ]
    item = re.search(r'<item objectid="2" transform="([^"]*)" printable="1"/>', read(data))
    v = item[1].split()
    v[9] = str(float(v[9]) + 324)  # one plate further
    second = (
        '  <model_instance>\n   <metadata key="object_id" value="2"/>\n   <metadata key="instance_id" value="1"/>\n'
    )
    plate2 = '<metadata key="plater_id" value="2"/>'
    data = edit(
        data,
        model={item[0]: item[0] + item[0].replace(item[1], " ".join(v))},
        parts={plate2: f"{plate2}\n{second}  </model_instance>"},
    )
    s.open(data, "copies.3mf")
    assert [(o["plate"], round(s.bbox(o)[0])) for o in s.st["objects"] if o["name"] == "P1"] == [(1, 45), (2, 45)]


def test_paint_of_a_mirrored_part_goes_to_orca_as_it_was(new_session):
    """Orca turns the triangles of an inside-out mesh round, and a split tree in it then lands elsewhere"""
    s = new_session()
    paint = ["8", *[None] * 11]
    data = edit(
        box(paint=paint),
        model={'<component objectid="1"/>': '<component objectid="1" transform="-1 0 0 0 1 0 0 0 1 0 0 0"/>'},
    )
    s.open(data, "m.3mf")
    for out in (read(s.build()), read(s.build(plate=1))):
        assert re.search(r'<component objectid="1" transform="-1 0 0 0 1 0 0 0 1 0 0 0"/>', out)
        assert re.findall("<vertex.*/>", out) == re.findall("<vertex.*/>", read(data))
    s.op({"op": "paint_region", "id": s.st["objects"][0]["id"], "filament": 3, "facing": "up", "max_angle": 10})
    p = s.geos[s.st["objects"][0]["gid"]]["parts"][0]
    up = [t for t, c in zip(p["tris"], p["paint"]) if c and threemf.paint_state(c) == 3]
    assert len(up) == 2 and all(p["verts"][i][2] == 10 for t in up for i in t)  # not the bottom


def test_marks_are_kept_and_the_rest_is_reported(new_session):
    s = new_session()
    seam = ["4", *[None] * 11]
    data = box(marks={"paint_supports": seam, "paint_seam": seam})
    assert s.open(data, "own.3mf") == []
    o = s.st["objects"][0]
    s.op({"op": "dup", "id": o["id"], "count": 1})
    s.op({"op": "paint_region", "id": o["id"], "filament": 2, "facing": "up", "max_angle": 10})
    for out in (s.build(), s.build(plate=1)):
        assert read(out).count('paint_supports="4"') == read(out).count('paint_seam="4"') == 2
    pause = '<custom_gcodes_per_layer><plate><layer top_z="10" type="1"/></plate></custom_gcodes_per_layer>'
    other = read(data).replace('objectid="2"', 'objectid="3"')  # a second object, not printable
    more = re.search(r'<object id="2".*?</object>', other, re.S)[0].replace('id="2"', 'id="3"', 1)
    hidden = {
        "</resources>": more + "</resources>",
        "</build>": re.search("<item.*?/>", other)[0].replace('printable="1"', 'printable="0"') + "</build>",
    }
    warn = s.open(edit(data, {"Metadata/custom_gcode_per_layer.xml": pause}, model=hidden), "orca.3mf")
    assert len(warn) == 2 and "pauses" in warn[0] and "not printable: obj3" in warn[1], warn
    assert len(s.st["objects"]) == 1


@pytest.mark.parametrize("name", ["bell\x07x", "\ud83dx", "a & <b>"])
def test_any_name_can_be_saved(new_session, name):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "name": name})
    s.open(s.build(), "n.3mf")
    assert s.st["objects"][0]["name"] == re.sub("[\x07\ud83d]", "", name)


def test_stl_with_a_wrong_header_or_without_sense(new_session):
    corners = [((0, 0, 0), (0, 9, 0), (9, 0, 0)), ((0, 0, 0), (9, 0, 0), (0, 0, 9)), ((9, 0, 0), (0, 9, 0), (0, 0, 9))]
    stl = lambda tris, n: (
        b"\0" * 80
        + struct.pack("<I", n)
        + b"".join(struct.pack("<12fH", 0, 0, 0, *(c for p in t for c in p), 0) for t in tris)
    )
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    s.add(stl(corners, 0), "count.stl")
    s.add(stl(corners, 3) + b"\0\0", "tail.stl")
    s.add("".join(f"VERTEX {x} {y} {z}\n" for t in corners for x, y, z in t).encode(), "UPPER.STL")
    assert [size(s, o) for o in s.st["objects"][1:]] == [[9, 9, 9]] * 3
    for bad, why in (
        (stl([((float("nan"), 0, 0), (1, 1, 1), (2, 2, 2)), *corners], 4), "no numbers"),
        (stl([*corners, ((float("inf"), 0, 0), (1, 1, 1), (2, 2, 2))], 4), "no numbers"),
        (b"<html>not found</html>" * 20, "not an STL"),
        (b"", "not an STL"),
    ):
        with pytest.raises(ValueError, match=why):
            s.add(bad, "bad.stl")
    assert len(s.st["objects"]) == 4


@pytest.mark.parametrize("m", ["nan 0 0 0 1 0 0 0 1 0 0 0", "1 0 0 0 1 0 0 0 1 inf 0 0", "1 0 0"])
def test_a_broken_position_in_a_3mf_is_refused(new_session, m):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    data = edit(box(), model={"<component ": f'<component transform="{m}" '})
    with pytest.raises(ValueError, match="broken position"):  # it kept Arrange busy forever
        s.add(data, "a.3mf")
    data = edit(box(), model={'printable="1"': 'printable="0"'})
    with pytest.raises(ValueError, match="nothing could be added; .*not printable: Box"):
        s.add(data, "a.3mf")


# ---------- mixes


def test_a_pair_has_the_shares_orca_prints(new_session):
    s = new_session()
    add = lambda **k: s.op({"op": "mix_add", "a": 1, "b": 3, **k})
    r = add(pct=40)  # whole layers: two to one
    assert s.mix_rows() == [((1, 3), (67, 33))] and "67/33" in r["msg"]
    assert add(pct=35)["id"] == add(pct=30)["id"] == r["id"] == 5
    assert "prints" not in add(pct=25)["msg"] and "prints" not in add(pct=50)["msg"]
    for t in s.colour_plan([{"colour": c} for c in ("#FFFFFF", "#FF0000", "#0000FF", "#FFFF00")]):
        for o in t["options"]:
            assert len(o.get("weights", "")) != 2 or max(o["weights"]) in (50, 67, 75, 80, 83, 86, 88, 89, 90)
    s.op({"op": "set_global", "settings": {"dithering_local_z_mode": "1"}})  # Subdivide Mix Layer prints any share
    add(pct=40)
    assert s.mix_rows()[-1] == ((1, 3), (60, 40))


def test_mix_rows_are_read_as_orca_does(new_session):
    s = new_session()
    data = box((5,))
    cycle = "1,2,1,1,50,0,g,w,m2,z0,xa0,xb0,d0,o0,u7,cm1,1233"
    s.open(edit(data, cfg={"mixed_filament_definitions": f"1,9,1,1,50;x,2,1,1,50;1,2;{cycle};1,4,1,0,25"}), "m.3mf")
    assert [r[0] for r in s.mix_rows()] == [(3, 1, 2), (1, 4)]  # Orca skips the others, and so their numbers
    assert s.mix_rows()[0][1] == (50, 25, 25) and len(s.state()["mix_colours"]) == 2
    assert "1,4,1,1,25" in s.st["mix"]  # an automatic row: the CLI would leave it out
    s.op({"op": "mix_del", "index": 1})
    s.add(data, "more.3mf")
    assert cycle in read(s.build(plate=1), CONFIG)  # with the pattern that u1web only shows as shares


def test_a_saved_fade_is_no_paint(new_session):
    s = new_session()
    s.op({"op": "mix_add", "a": 1, "b": 2, "gradient": [90, 10]})
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": 5})
    cfg = json.loads(read(s.build(plate=1), CONFIG))
    assert cfg["dithering_local_z_mode"] == "1"
    s.open(s.build(), "fade.3mf")
    assert s.st["settings"]["dithering_local_z_mode"] == "0" and s.used_filaments() == {5}
    s.op({"op": "set_ext", "id": s.st["objects"][0]["id"], "ext": 3})
    assert s.used_filaments() == {3} and "paint_color" not in read(s.build(plate=1))


def test_a_fade_stays_one_when_mapped_or_added(new_session):
    s = new_session()
    s.op({"op": "mix_add", "a": 3, "b": 4, "gradient": [90, 10]})
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": 5})
    fils = [{"colour": f["colour"], "type": "PLA"} for f in s.st["filaments"]]
    data = s.build()
    s.add(data, "same.3mf")
    assert [o["ext"] for o in s.st["objects"]] == [[5], [5]] and len(s.mix_rows()) == 1
    swapped = [fils[3], fils[2], fils[1], fils[0]]
    plan = {str(t["id"]): t["best"] for t in s.colour_plan(swapped)}
    s.op({"op": "apply_colour_map", "filaments": swapped, "map": plan})
    assert s.mix_rows() == [((2, 1), (90, 10), (90, 10))]
    flat = next(o for o in s.colour_plan(swapped)[0]["options"] if o["kind"] == "phys")
    assert "one flat colour" in s.op({"op": "apply_colour_map", "filaments": swapped, "map": {"5": flat}})["msg"]


def test_a_fade_too_small_for_the_layers_is_said(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    add = lambda g: s.op({"op": "mix_add", "a": 1, "b": 2, "gradient": g})
    assert "flat blend" in add([60, 53])["msg"] and "flat blend" not in add([90, 10])["msg"]
    oid = s.st["objects"][0]["id"]
    s.op({"op": "set_ext", "id": oid, "ext": 6})
    assert not s.flat_fades(1) and "r1/0.7400/0.2600" in s._mix_printable(s.st["objects"])[0]
    s.op({"op": "set_object", "id": oid, "settings": {"layer_height": "0.1"}})  # its layers count, not the project's
    assert "r1/0.5800/0.4200" in s._mix_printable(s.st["objects"])[0]
    s.op({"op": "set_object", "id": oid, "settings": {"layer_height": "0.08"}})
    assert "filament 6" in s.flat_fades(1)[0]


def test_mixes_beside_a_fade_keep_their_shares(new_session):
    s = new_session()
    for ids, ws in (([1, 2], [90, 10]), ([4, 1, 2], [80, 10, 10])):
        s.op({"op": "mix_add", "ids": ids, "weights": ws})
    s.op({"op": "mix_add", "a": 3, "b": 4, "gradient": [90, 10]})
    for e in (5, 6):
        s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": e})
    rows = lambda: json.loads(read(s.build(plate=1), CONFIG))["mixed_filament_definitions"].split(";")
    was = s.st["mix"].split(";")
    assert rows()[:2] == was[:2]
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": 7})  # Orca splits the layers for it
    assert [sorted(r.rpartition(",")[2]) for r in rows()[:2]] == [list("1" * 9 + "2"), list("12" + "4" * 8)]
    assert [session.parse_mix_row(r) for r in rows()[:2]] == s.mix_rows()[:2] and s.st["mix"].split(";") == was
    s = new_session()
    s.op({"op": "set_global", "settings": {"dithering_local_z_mode": "1"}})
    s.op({"op": "mix_add", "a": 1, "b": 2, "pct": 40})
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": 5})
    assert 'paint_color="2C"' in read(s.build(plate=1))  # any share prints only where the mix is painted


# ---------- colours and spools

SPOOLS = [
    {"colour": "#FFFFFF", "type": "PLA", "vendor": "Snapmaker", "sub_type": "SnapSpeed", "loaded": True},
    {"colour": "#FF0000", "type": "PETG", "vendor": "Snapmaker", "sub_type": "", "loaded": True},
    {"colour": "#FFFF00", "type": "PLA", "vendor": "Snapmaker", "sub_type": "Silk", "loaded": True},
    {"colour": "#00AA00", "type": "PLA", "vendor": "Snapmaker", "sub_type": "", "loaded": False},
]


def test_mapping_uses_what_is_loaded(new_session):
    s = new_session()
    s.op({"op": "set_filament_colour", "filament": 1, "colour": "#F01010"})
    s.op({"op": "set_filament_colour", "filament": 2, "colour": "#00B000"})
    for ext in (1, 2):
        s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": ext})
    plan = {t["id"]: t for t in s.colour_plan(SPOOLS)}
    for o in (o for t in plan.values() for o in t["options"]):
        assert o.get("ext") != 4 and set(o.get("ids", [1, 3])) == {1, 3}, o  # not empty, not PLA with PETG
    assert plan[1]["best"]["ext"] == 2
    r = s.op({"op": "apply_colour_map", "filaments": SPOOLS, "map": {str(i): t["best"] for i, t in plan.items()}})
    assert s.st["objects"][0]["ext"] == [2] and "Snapmaker PETG" in r["msg"]
    now = s.fil_info()
    assert [(f["type"], f["nozzle"]) for f in now[:3]] == [("PLA", "220"), ("PETG", "245"), ("PLA", "230")]
    assert now[3]["colour"] != "#00AA00"
    with pytest.raises(ValueError, match="not loaded"):
        s.op({"op": "apply_colour_map", "filaments": SPOOLS, "map": {"1": {"kind": "phys", "ext": 4}}})
    with pytest.raises(ValueError, match="no filament is loaded"):
        s.colour_plan([f | {"loaded": False} for f in SPOOLS])


def test_sync_knows_the_vendors_own_presets(new_session):
    s = new_session()
    r = s.op({"op": "set_filaments", "filaments": SPOOLS})
    assert [f["preset"].split(" @")[0] for f in s.fil_info()[:3]] == [
        "Snapmaker PLA SnapSpeed",
        "Snapmaker PETG",
        "Snapmaker PLA Silk",
    ]
    assert "Snapmaker PETG" in r["msg"] and "PLA Silk" in r["msg"]
    assert "material" not in s.op({"op": "set_filaments", "filaments": SPOOLS})["msg"]  # nothing new
    gone = [{"colour": "#123456", "type": "ABS", "loaded": i > 1} for i in range(4)]
    assert "head 1, 2: not changed" in s.op({"op": "set_filaments", "filaments": gone})["msg"]


def test_filament_settings_and_inheriting_modifiers_when_mapped(new_session):
    """a support filament follows its colour; a modifier without a filament (0) keeps that of the body"""
    data = box((1, 0), type="modifier_part")
    s = new_session()
    s.add(data, "a.3mf")
    assert s.st["objects"][0]["ext"] == [1, 0] and set(s.used_ids()) == {1}
    s.op({"op": "set_global", "settings": {"enable_support": "1", "support_interface_filament": "2"}})
    f = [{"colour": f["colour"], "type": "PLA"} for f in s.st["filaments"]]
    swap = {"1": {"kind": "phys", "ext": 2}, "2": {"kind": "phys", "ext": 1}}
    s.op({"op": "apply_colour_map", "filaments": [f[1], f[0], *f[2:]], "map": swap})
    assert s.st["objects"][0]["ext"] == [2, 0] and s.st["overrides"]["support_interface_filament"] == "1"
    s.op({"op": "set_global", "settings": {"support_interface_filament": "4"}})
    s.op({"op": "set_filament_count", "count": 2})
    assert s.st["overrides"]["support_interface_filament"] == "0"


def test_parts_without_a_filament_have_what_orca_gives_them(new_session):
    """Orca's "default" (0): a solid part prints with its object's filament or 1, a modifier with that of its body"""
    ext = '<metadata key="extruder" value="{}"/>'.format
    s = new_session()
    s.open(edit(box((9,)), parts={ext(9): ext(0)}), "a.3mf")
    assert s.st["objects"][0]["ext"] == [1] and set(s.used_ids()) == {1}
    three = edit(box((2, 0, 7), type="modifier_part"), parts={ext(7): "", ext(2): ext(3)})
    s.open(three, "a.3mf")
    assert s.st["objects"][0]["ext"] == [3, 3, 0]
    s.open(box((2, 0), type="modifier_part"), "a.3mf")
    assert s.printed_filaments(s.st["objects"]) == ({2}, {2}) and s.tower(1) is None  # one filament: no tower


def test_wall_and_infill_filaments_reach_the_parts(new_session):
    """Orca takes them from the part: the filament we write with every part beats those of the object"""
    s = new_session()
    s.open(box((1, 1)), "two.3mf")
    oid = s.st["objects"][0]["id"]
    s.op({"op": "set_object", "id": oid, "settings": {"sparse_infill_filament": "3"}})
    key = '<metadata key="sparse_infill_filament" value="3"/>'
    assert read(s.build(plate=1), PARTS).count(key) == 3 and read(s.build(), PARTS).count(key) == 1
    s.op({"op": "set_object", "id": oid, "settings": {"sparse_infill_filament": None}})
    s.op({"op": "set_global", "settings": {"sparse_infill_filament": "3"}})
    assert read(s.build(plate=1), PARTS).count(key) == 2


def test_added_parts_keep_their_settings(new_session):
    s = new_session()
    s.open(box((1, 1), type="modifier_part"), "a.3mf")
    oid = s.st["objects"][0]["id"]
    s.op({"op": "set_part", "id": oid, "part": 1, "settings": {"sparse_infill_density": "100%"}})
    data = s.build()
    s.add(data, "b.3mf")
    assert s.pcfg(s.st["objects"][1]) == [{}, {"sparse_infill_density": "100%"}]


def test_added_parts_of_a_file_without_colours_keep_their_filaments(new_session):
    s, data = new_session(), box((2, 4, 6))
    files = {n: read(data, n) for n in (MODEL, PARTS)}  # no project settings, like the files of a generator
    s.add(pack(files), "generated.3mf")
    assert s.st["objects"][0]["ext"] == [2, 4, 1]


def test_many_filaments_do_not_block(new_session):
    """10 filaments took 17 s with the lock held: every mix of 3 and 4 of them"""
    import colormix

    pal = tuple(f"#{i * 53 % 256:02X}{i * 97 % 256:02X}{i * 151 % 256:02X}" for i in range(1, 17))
    assert len(colormix.mixes(pal, (tuple(range(1, 17)),))) < 3000
    assert any(len(ids) == 4 for ids, *_ in colormix.mixes(pal[:4], ((1, 2, 3, 4),)))


# ---------- presets, profiles, projects of other printers


def test_reopened_project_shows_its_changes(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    mine = {"fuzzy_skin": "external", "brim_type": "no_brim", "wall_loops": "5"}
    s.op({"op": "set_global", "settings": mine})
    built = json.loads(read(s.build(), CONFIG))
    s.open(s.build(), "p.3mf")
    assert s.st["overrides"] == mine and s.profile_status() == ("0.20mm Standard", True)
    assert json.loads(read(s.build(), CONFIG)) == built
    s.op({"op": "apply_profile", "kind": "global", "name": "0.20mm Standard"})
    now = {**s.st["settings"], **s.st["overrides"]}
    assert [now[k] for k in mine] == ["none", "auto_brim", "2"] and s.profile_status()[1] is False


def test_temperatures_of_a_project_without_flow_data(new_session):
    """each slot keeps its own, in the file for Orca too, also when a preset with two flow variants goes in"""
    temps = ["205", "215", "240", "190"]
    old = flowless(4, nozzle_temperature=temps, nozzle_temperature_initial_layer=temps)

    def slots(cfg):
        step = [int(x) for x in cfg["filament_flow_step_size"]]
        at = [sum(step[:i]) for i in range(4)]
        assert len(cfg["nozzle_temperature"]) == len(cfg["filament_flow_support"]) == sum(step)
        return [cfg["nozzle_temperature"][i] for i in at], [cfg["filament_flow_support"][i] for i in at]

    s = new_session()
    data = box((1,))
    s.open(pack({MODEL: read(data), PARTS: read(data, PARTS), CONFIG: json.dumps(old)}), "old.3mf")
    assert slots(json.loads(read(s.build(plate=1), CONFIG)))[0] == temps == [f["nozzle"] for f in s.fil_info()]
    old["filament_flow_step_size"] = ["1"] * 4  # like SM_Bunny_3dMissPrints.3mf
    s.open(pack({MODEL: read(data), PARTS: read(data, PARTS), CONFIG: json.dumps(old)}), "bunny.3mf")
    two = next(n for n, v in session.FILAMENTS.items() if len(set(v["nozzle_temperature"])) == 2)
    for i in (1, 2):
        s.op({"op": "set_filament_preset", "filament": i, "preset": two})
    t, support = slots(json.loads(read(s.build(plate=1), CONFIG)))
    assert t[:2] == [session.FILAMENTS[two]["nozzle_temperature"][0]] * 2 and t[2:] == temps[2:]
    assert support == ["standard"] * 4


def test_bed_temperature_counts_for_every_plate_type(new_session):
    s = new_session()
    s.op({"op": "set_filament", "filament": 2, "values": {"hot_plate_temp": "71"}})
    beds = [k for k in s.cfg if k.endswith(("plate_temp", "plate_temp_initial_layer"))]
    assert len(beds) > 5 and all(s.cfg[k][1] == "71" and s.cfg[k][0] != "71" for k in beds)


def test_conversion_to_the_u1_keeps_what_was_set_here(new_session):
    s = new_session()
    s.open(foreign(2, (1, 2), filament_type=["PLA", "ABS-GF"]), "bambu.3mf")
    mine = {"enable_support": "1", "layer_height": "0.12", "brim_type": "outer_only"}
    s.op({"op": "set_global", "settings": mine})
    s.op({"op": "set_filament_temps", "filament": 1, "nozzle": 195})
    msg = s.op({"op": "rebase_u1"})["msg"]
    assert s.st["overrides"] == mine and "except the 3" in msg
    assert "no U1 preset for ABS-GF" in msg and s.st["filaments"][1]["type"] == "ABS"
    assert s.fil_info()[0]["nozzle"] == "195" and s.cfg["printer_model"] == "Snapmaker U1"


def test_more_filaments_than_the_u1_has(new_session):
    s = new_session()
    s.open(foreign(6, (1, 6)), "bambu6.3mf")
    assert s.too_many(1) == ["Box uses filament 6"]
    for m in (5, 4):  # one by one, as the button does
        s.op({"op": "set_filament_count", "count": m})
    assert len(s.st["filaments"]) == 4 and s.st["objects"][0]["ext"] == [1, 1] and s.too_many(1) == []
    with pytest.raises(ValueError):
        s.op({"op": "set_filament_count", "count": 5})


def test_a_colour_text_that_is_none(new_session):
    """it stayed the filament's colour: an empty swatch, and every mix with it failed"""
    s = new_session()
    s.open(foreign(4, (1, 2), filament_colour=["#ff0000", "", "red", "#00FF0080"]), "x.3mf")
    assert [f["colour"] for f in s.st["filaments"]] == ["#FF0000", "#FFFFFF", "#FFFFFF", "#00FF00"]
    assert s.cfg["filament_colour"] == [f["colour"] for f in s.st["filaments"]]
    s.op({"op": "mix_add", "a": 1, "b": 2})
