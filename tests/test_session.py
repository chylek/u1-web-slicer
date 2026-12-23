"""Session operations end to end, without the Orca CLI: transforms, undo/redo, checkout, painting, colours, mixes,
profiles, plates, imports, filament presets, the prime tower and modifier objects."""

import io
import re
import zipfile

import pytest
from conftest import PALETTE

import colormix
import paintree
import session
import threemf

U1 = ["#E2DEDB", "#080A0D", "#F4C032", "#E72F1D"]  # white, black, yellow, red: a printer with yellow and black swapped


def test_transforms_and_scene_edits(new_session, project):
    s = new_session()
    s.open(project, "Coop.3mf")
    n0 = len(s.st["objects"])
    assert (s.st["wipe"]["x"], s.st["wipe"]["y"]) != (170.0, 140.0), "wipe tower should move off Roof_Front on open"
    p = s.obj("Perch")
    b0 = s.bbox(p)
    s.op({"op": "rotate", "id": "Perch", "deg": 90})
    b1 = s.bbox(p)
    assert abs((b0[1] - b0[0]) - (b1[3] - b1[2])) < 0.01
    s.op({"op": "set_object", "id": "Perch", "x": 100, "y": 100, "scale": 200})
    b2 = s.bbox(p)
    assert abs((b2[0] + b2[1]) / 2 - 100) < 0.01 and abs(b2[4]) < 1e-6 and abs(s.decompose(p)[1][0] - 2) < 1e-6
    m = list(p["m"])
    m[0:9] = [1, 0, 0, 0, 0, 1, 0, -1, 0]  # 90 degrees about X, lifted: drop must put it back on the bed
    m[11] = 50
    s.op({"op": "move", "id": "Perch", "m": m, "drop": True})
    b3 = s.bbox(p)
    assert abs(b3[4]) < 1e-6 and abs(b3[5] - b3[4] - 35) < 0.01, b3  # on the bed, 35 mm tall (was the Y extent)
    m = list(p["m"])
    m[11] += 12
    s.op({"op": "move", "id": "Perch", "m": m})
    assert abs(s.bbox(p)[4] - 12) < 1e-6  # a plain move may lift (or sink)
    s.op({"op": "drop", "id": "Perch"})
    assert abs(s.bbox(p)[4]) < 1e-6
    s.op({"op": "set_object", "id": "Perch", "rot": [90, 0, 30], "scale": [100, 150, 50], "z": 5})
    r_, s_ = s.decompose(p)
    assert max(abs(a - b) for a, b in zip(r_ + s_, [90, 0, 30, 1, 1.5, 0.5])) < 1e-6, (r_, s_)
    assert abs(s.bbox(p)[4] - 5) < 1e-6
    s.rotate(p, 45)
    assert abs(s.decompose(p)[0][2] - 75) < 1e-6 and abs(s.decompose(p)[0][0] - 90) < 1e-6  # Z turn only changes rz
    s.op({"op": "set_object", "id": "Perch", "rot": [0, 0, 0], "scale": 200, "z": 0})
    s.op({"op": "dup", "id": "Egg1", "count": 2})
    assert len(s.st["objects"]) == n0 + 2
    s.op({"op": "mix_add", "a": 1, "b": 3})
    s.op({"op": "set_ext", "id": "Body", "part": 3, "ext": 5})
    s.op({"op": "mix_del", "index": 0})
    assert s.obj("Body")["ext"][3] == 1  # the removed mix falls back to its main component
    s.op({"op": "set_object_settings", "id": "Perch", "settings": {"wall_loops": 4}})
    s.op({"op": "set_global", "settings": {"sparse_infill_density": "20%"}})
    s.op({"op": "arrange"})
    assert not s.off_bed()
    s2 = session.Session(s.jobs, s.art)  # persisted state survives a restart
    assert len(s2.st["objects"]) == n0 + 2 and s2.obj("Perch")["cfg"] == {"wall_loops": "4"}
    ui, _ = threemf.parse(s.build())
    assert len(ui["objects"]) == n0 + 2 and ui["settings"]["sparse_infill_density"] == "20%"
    r = s.op({"op": "add_part", "id": "Body", "kind": "modifier", "shape": "box"})
    body = s.obj("Body")
    s.op({"op": "set_part", "id": "Body", "part": r["part"], "cfg": {"sparse_infill_density": "80%"}})
    assert s.geos[body["gid"]]["parts"][-1]["type"] == "modifier_part"
    assert s.pcfg(body)[-1] == {"sparse_infill_density": "80%"}
    s.op({"op": "dup", "id": "Body", "arrange": False})
    copy = s.st["objects"][-1]
    s.op({"op": "add_part", "id": copy["id"], "kind": "negative", "shape": "cylinder", "size": [5, 5, 50]})
    assert copy["gid"] != body["gid"] and len(s.geos[body["gid"]]["parts"]) == 5  # copy-on-write kept the original
    s.op({"op": "add_primitive", "shape": "sphere", "size": [20, 20, 20]})
    ui, _ = threemf.parse(s.build())
    b = next(o for o in ui["objects"] if o["name"] == "Body")
    assert b["parts"][-1]["type"] == "modifier_part" and b["pcfg"][-1] == {"sparse_infill_density": "80%"}


def test_undo_redo_and_checkout(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [20, 20, 20]})
    o = s.obj("o1")
    g0 = o["gid"]
    s.op({"op": "subdivide", "id": "o1", "part": 0, "max_edge": 5})
    g1 = s.obj("o1")["gid"]
    s.op({"op": "paint", "id": "o1", "part": 0, "set": {"2": [0, 1]}})
    g2 = s.obj("o1")["gid"]
    assert len({g0, g1, g2}) == 3 and s.geos[g1]["shape"] == s.geos[g2]["shape"]  # paint keeps the mesh, new gid
    assert s.geos[g1]["parts"][0]["paint"] is None and s.geos[g2]["parts"][0]["paint"][0] == "8"
    s.op({"op": "rotate", "id": "o1", "deg": 30})
    s.undo()
    assert abs(s.decompose(s.obj("o1"))[0][2]) < 1e-6
    s.undo()
    assert s.obj("o1")["gid"] == g1  # paint undone
    s.redo()
    assert s.obj("o1")["gid"] == g2
    s.op({"op": "set_ext", "id": "o1", "ext": 3})  # a new edit drops the redo branch
    with pytest.raises(ValueError):
        s.redo()
    assert s.state()["can_undo"] and not s.state()["can_redo"]
    s3 = session.Session(s.jobs, s.art)  # history survives a restart (+ blob gc)
    s3.undo()
    assert s3.obj("o1")["ext"] == [1]
    # checkout / checkin with a lock
    r = s3.op({"op": "checkout", "id": "o1"})
    tok = r["token"]
    with pytest.raises(ValueError, match="checked out"):
        s3.op({"op": "set_ext", "id": "o1", "ext": 2})
    s3.op({"op": "set_object_settings", "id": "o1", "settings": {"wall_loops": 5}, "token": tok})
    z = zipfile.ZipFile(r["path"])  # an external tool edits the file: every triangle painted with filament 4
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zo:
        for it in z.infolist():
            data = z.read(it.filename)
            if it.filename == "3D/3dmodel.model":
                data = re.sub(
                    rb'<triangle v1="(\d+)" v2="(\d+)" v3="(\d+)"[^/]*/>',
                    rb'<triangle v1="\1" v2="\2" v3="\3" paint_color="1C"/>',
                    data,
                )
            zo.writestr(it, data)
    open(r["path"], "wb").write(out.getvalue())
    s3.op({"op": "checkin", "id": "o1", "token": tok})
    o = s3.obj("o1")
    assert "lock" not in o and o["cfg"] == {"wall_loops": "5"}
    assert set(s3.geos[o["gid"]]["parts"][0]["paint"]) == {"1C"}
    s3.undo()
    assert "lock" not in s3.obj("o1")  # undo does not resurrect the lock


def test_rule_and_brush_painting(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [20, 20, 20]})
    q = s.bbox(s.obj("o1"))
    r = s.op({"op": "paint_region", "id": "o1", "filament": 2, "facing": "up", "max_angle": 10})
    assert r["msg"].startswith("painted 2 "), r
    s.op({"op": "paint_region", "id": "o1", "filament": 3, "z_min": q[4] + 10})
    part = s.geos[s.obj("o1")["gid"]]["parts"][0]
    paint = part["paint"]
    assert len(part["tris"]) == 12  # geometry never changes
    assert "0C" in paint and "8" not in paint  # top solid filament 3, sides split at z = 10
    assert any(paintree.state_of(paintree.decode(c)) == 255 for c in paint if c)
    s.op({"op": "add_part", "id": "o1", "kind": "modifier", "shape": "box", "size": [8, 8, 6], "z": q[5] - 3})
    s.op({"op": "paint_region", "id": "o1", "part": 0, "filament": 4, "inside_part": 1})
    part = s.geos[s.obj("o1")["gid"]]["parts"][0]
    assert any(
        st == 4
        for t, c in enumerate(part["paint"])
        if c
        for _, st in paintree.leaves(paintree.decode(c), tuple(part["verts"][i] for i in part["tris"][t]))
    )
    cx = (q[0] + q[1]) / 2
    strokes = [{"center": [cx, q[2], q[4] + 5], "radius": 3}]  # a dot on the front side
    s.op({"op": "paint_brush", "id": "o1", "part": 0, "filament": 1, "strokes": strokes})
    assert len(s.geos[s.obj("o1")["gid"]]["parts"][0]["tris"]) == 12
    with pytest.raises(ValueError):
        s.op({"op": "paint_region", "id": "o1", "filament": 2, "z_min": 999})
    ui, geos = threemf.parse(s.build())
    assert geos[ui["objects"][0]["gid"]]["parts"][0]["paint"]
    fils = [{"colour": "#112233"}, {"colour": "#445566"}, {"colour": "#778899"}, {"colour": "#AABBCC", "type": "PETG"}]
    s.op({"op": "set_filaments", "filaments": fils})
    assert s.st["filaments"][0]["colour"] == "#112233" and s.cfg["filament_colour"][3] == "#AABBCC"
    ui, _ = threemf.parse(s.build())
    assert ui["filaments"][0]["colour"] == "#112233"
    s.undo()
    assert s.st["filaments"][0]["colour"] != "#112233" and s.cfg["filament_colour"][0] != "#112233"  # profile too


def _paint_states(s):
    out = {}
    for o in s.st["objects"]:
        for p in s.geos[o["gid"]]["parts"]:
            for c in p.get("paint") or []:
                if c:
                    for st in paintree.used_states(c):
                        out[st] = out.get(st, 0) + 1
    return out


def test_colour_mapping_onto_the_printer(new_session, painted):
    s = new_session()
    s.open(painted, "Painted.3mf")
    plan = {p["id"]: p for p in s.colour_plan([{"colour": c} for c in U1])}
    assert plan[2]["best"]["kind"] == "phys" and plan[2]["best"]["ext"] == 3, plan[2]["best"]  # yellow -> slot 3
    assert plan[3]["best"]["ext"] == 2  # black -> slot 2
    before = _paint_states(s)
    s.op(
        {
            "op": "apply_colour_map",
            "filaments": [{"colour": c} for c in U1],
            "map": {str(k): v["best"] for k, v in plan.items()},
        }
    )
    after = _paint_states(s)
    assert after.get(3) == before.get(2) and after.get(2) == before.get(3), (
        before,
        after,
    )  # paint followed the colours
    assert [f["colour"] for f in s.st["filaments"]] == U1
    s.undo()
    assert _paint_states(s) == before
    # a model colour nothing matches -> a mix is created (orange from yellow + red)
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    s.op(
        {"op": "apply_colour_map", "filaments": [{"colour": c} for c in U1], "map": {"1": colormix.best("#F28A27", U1)}}
    )
    assert s.st["mix"] and s.obj("o1")["ext"] == [5] and s.mix_colours()[0] == colormix.best("#F28A27", U1)["colour"]


def test_multi_component_mixes(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    s.op({"op": "mix_add", "ids": [2, 4, 3], "weights": [50, 30, 20]})
    assert "g243" in s.st["mix"] and "w50/30/20" in s.st["mix"], s.st["mix"]
    assert session.parse_mix_row(session.encode_mix((1, 2, 3, 4), (40, 30, 20, 10))) == ((1, 2, 3, 4), (40, 30, 20, 10))
    s.op({"op": "set_ext", "id": "o1", "ext": 5})
    ui, _ = threemf.parse(s.build())
    assert "g243" in ui["mix"]
    s.op({"op": "mix_del", "index": 0})
    assert s.obj("o1")["ext"] == [2]  # falls back to the main component
    n0 = len(s.mix_rows())
    s.op({"op": "mix_add", "a": 3, "b": 4, "pct": 25})
    r = s.op({"op": "mix_add", "a": 3, "b": 4, "pct": 25})
    assert len(s.mix_rows()) == n0 + 1 and "already" in r["msg"]  # an identical mix is not added twice
    s.st["mix"] += ";3,4,1,1,25"  # simulate an old duplicate that is in use
    s.obj("o1")["ext"] = [4 + len(s.mix_rows())]
    s.op({"op": "dedupe_mixes"})
    assert len(s.mix_rows()) == 1 and s.obj("o1")["ext"] == [5]


def test_foreign_printer_rebased_on_profile(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    s.cfg = dict(s.cfg, printer_model="Bambu Lab X1 Carbon", printer_settings_id="Bambu Lab X1 Carbon 0.4 nozzle")
    s.st["filaments"][0]["colour"] = "#123456"
    s.op({"op": "apply_profile", "kind": "global", "name": "0.20mm Standard"})
    assert s.cfg["printer_model"] == "Snapmaker U1" and s.st["filaments"][0]["colour"] == "#123456"
    assert s.cfg["filament_colour"][0] == "#123456" and len(s.st["overrides"]) < 30
    assert s.profile_status() == ("0.20mm Standard", False)


def test_profiles(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    s.op({"op": "apply_profile", "kind": "global", "name": "0.12mm Standard"})
    assert s.st["overrides"].get("layer_height") == "0.12" and s.st["profile"] == "0.12mm Standard"
    s.op({"op": "set_global", "settings": {"wall_loops": "5", "wall_filament": "3"}})
    assert s.profile_status() == ("0.12mm Standard", True)
    assert s.my_changes() == {"wall_loops": "5", "wall_filament": "3"}
    s.op({"op": "apply_profile", "kind": "global", "name": "0.08mm Standard", "keep": ["wall_loops"]})
    ov = s.st["overrides"]
    assert ov["wall_loops"] == "5" and "wall_filament" not in ov and ov["layer_height"] == "0.08"
    assert s.my_changes() == {"wall_loops": "5"}  # still marked as the user's, not the profile's
    s.op({"op": "apply_profile", "kind": "global", "name": "0.12mm Standard"})
    s.op({"op": "set_global", "settings": {"wall_loops": "5", "wall_filament": "3"}})
    s.profile_save("global", "Strong")
    s.op({"op": "apply_profile", "kind": "global", "name": "0.08mm Standard"})
    s.op({"op": "apply_profile", "kind": "global", "name": "Strong"})
    ov = s.st["overrides"]
    assert ov["wall_loops"] == "5" and ov["layer_height"] == "0.12" and "wall_filament" not in ov
    s.op(
        {"op": "set_object_settings", "id": "o1", "settings": {"enable_support": "1", "support_threshold_angle": "40"}}
    )
    s.profile_save("object", "Tree supports", "o1")
    s.op({"op": "dup", "id": "o1", "arrange": False})
    o2 = s.st["objects"][-1]["id"]
    s.op({"op": "set_object_settings", "id": o2, "settings": {"enable_support": None, "support_threshold_angle": None}})
    s.op({"op": "apply_profile", "kind": "object", "name": "Tree supports", "id": o2})
    assert s.obj(o2)["cfg"]["support_threshold_angle"] == "40"
    assert any(p["name"] == "Strong" for p in s.profiles()["global"])
    s.profile_delete("global", "Strong")
    assert not any(p["name"] == "Strong" for p in s.profiles()["global"])


def test_slice_result_goes_stale(new_session, painted):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    s.st["result"] = {"ok": True, "job": "x"}
    s.op({"op": "rotate", "id": "o1", "deg": 10})
    assert s.st["result"]["stale"]
    s.st["result"] = {"ok": True, "job": "y"}
    s.undo()
    assert s.st["result"]["stale"]
    s.st["result"] = {"ok": True, "job": "z"}
    s.add(painted, "p.3mf")
    assert s.st["result"]["stale"]
    s.op({"op": "clear_result"})
    assert s.st["result"] is None  # the user discards the slice
    s.new()
    assert s.st["result"] is None


def test_multiple_plates(new_session):
    s = new_session()
    for _ in range(6):
        s.op({"op": "add_primitive", "shape": "box", "size": [120, 120, 20]})
    s.op({"op": "arrange", "all": True})
    plates = [o["plate"] for o in s.st["objects"]]
    assert s.nplates() >= 2 and max(plates) == s.nplates() and not s.off_bed() and not s.overlaps()
    per = {p: len(s.on_plate(p)) for p in range(1, s.nplates() + 1)}
    assert all(1 <= n <= 4 for n in per.values()), per
    ui, _ = threemf.parse(s.build())
    assert ui["plates"] == s.nplates() and [o["plate"] for o in ui["objects"]] == plates
    u1, _ = threemf.parse(s.build(plate=2))
    assert len(u1["objects"]) == per[2] and u1["plates"] == 1
    s.op({"op": "set_plate", "id": "o1", "plate": s.nplates() + 1})
    assert s.obj("o1")["plate"] == s.nplates()
    n0 = s.nplates()
    s.op({"op": "del_plate", "plate": n0})
    assert s.nplates() == n0 - 1 and len(s.st["objects"]) == 5


def test_zip_import_is_one_undo_step(new_session, painted):
    s = new_session()
    n = len(threemf.parse(painted)[0]["objects"])
    ids = s.add(None, "kit.zip", files=[(painted, "a.3mf"), (b"junk", "b.stl"), (painted, "c.3mf")])
    assert len(ids) == 2 * n and [name for name, _ in s.add_skipped] == ["b.stl"]
    s.undo()
    assert not s.st["objects"]


def test_filament_presets(new_session, project):
    s = new_session()
    s.open(project, "Coop.3mf")
    c0 = dict(s.cfg)
    s.op({"op": "set_filament_preset", "filament": 3, "preset": "Snapmaker TPU 90A @U1 0.4 nozzle"})
    c = s.cfg
    tot = sum(map(int, c["filament_flow_step_size"]))
    assert c["filament_type"][2] == "TPU" and all(len(c[k]) == tot for k in session.FLOW_KEYS if k in c)
    assert s.fil_info()[2]["nozzle"] == "230"
    s.op({"op": "set_filament_preset", "filament": 3, "preset": "Snapmaker PLA SnapSpeed @U1 0.4 nozzle"})
    same = [k for k in c0 if s.cfg[k] != c0[k]]
    assert same == ["filament_settings_id"], same  # back to the original 1:1; only the preset name was renamed in 2.4.2
    tpu = {"colour": "#FFFFFF", "type": "TPU", "vendor": "Generic", "sub_type": "90A"}
    s.op({"op": "set_filaments", "filaments": [{}, {}, tpu, {}]})
    assert s.fil_info()[2]["preset"] == "Generic TPU @U1 0.4 nozzle" and s.fil_info()[2]["type"] == "TPU"
    s.op({"op": "set_filament_preset", "filament": 3, "preset": "Snapmaker TPU 90A @U1 0.4 nozzle"})
    vals = {"filament_max_volumetric_speed": "3.5", "filament_retraction_length": "0.8"}
    s.op({"op": "set_filament_values", "filament": 3, "values": vals})
    s.filament_save(3, "TPU mine")
    fi = s.fil_info()[2]
    assert fi["preset"] == "TPU mine" and fi["vals"]["filament_max_volumetric_speed"] == "3.5"
    assert s.fil_presets()["TPU mine"]["filament_retraction_length"] == ["0.8"]


def test_prime_tower_follows_filament_use(new_session, project):
    s = new_session()
    s.open(project, "Coop.3mf")
    for o in s.st["objects"]:
        for i in range(len(o["ext"])):
            s.op({"op": "set_ext", "id": o["id"], "part": i, "ext": 1})
    assert not s.st["wipe"]["enabled"]
    pos = [s.bbox(o) for o in s.st["objects"]]
    first = s.st["objects"][0]["id"]
    s.op({"op": "set_ext", "id": first, "part": 0, "ext": 2})
    assert s.st["wipe"]["enabled"] and [s.bbox(o) for o in s.st["objects"]] == pos  # objects never move
    s.op({"op": "set_ext", "id": first, "part": 0, "ext": 1})
    assert not s.st["wipe"]["enabled"]


def test_modifier_objects_and_replace_colour(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [20, 20, 20], "x": 50, "y": 50})
    a = s.st["objects"][0]["id"]
    r = s.op({"op": "add_part", "id": a, "kind": "modifier", "shape": "box", "size": [5, 5, 5]})
    s.op({"op": "move_part", "id": a, "part": r["part"], "x": 55, "y": 45, "z": 3})
    g = s.geos[s.obj(a)["gid"]]["parts"][r["part"]]["verts"]
    t = s.obj(a)["m"]
    assert (
        abs(sum(v[0] for v in g) / len(g) + t[9] - 55) < 0.01 and abs(sum(v[2] for v in g) / len(g) + t[11] - 3) < 0.01
    )
    # gizmo: rotate 90° about Z and double X, about the world point (55, 45, 3) -> 5x5x5 becomes 5 wide in x, 10 in y
    s.op({"op": "xform_part", "id": a, "part": r["part"], "d": [0, 2, 0, 0, -1, 0, 0, 0, 0, 0, 1, 0, 100, -65, 0, 1]})
    g = s.geos[s.obj(a)["gid"]]["parts"][r["part"]]["verts"]
    xs, ys = [v[0] + t[9] for v in g], [v[1] + t[10] for v in g]
    assert abs(max(xs) - min(xs) - 5) < 0.01 and abs(max(ys) - min(ys) - 10) < 0.01
    assert abs(sum(xs) / len(xs) - 55) < 0.01 and abs(sum(ys) / len(ys) - 45) < 0.01
    s.op({"op": "add_primitive", "shape": "box", "size": [8, 8, 8], "x": 50, "y": 50})
    m = s.st["objects"][1]["id"]
    s.op({"op": "set_object", "id": m, "x": 50, "y": 50})
    s.op({"op": "set_role", "id": m, "role": "modifier_part"})
    s.op({"op": "dup", "id": a})
    s.op({"op": "arrange", "all": True})
    geos, objs = s._merged(s.st["objects"])
    assert len(objs) == 2 and [p["type"] for p in geos[objs[0]["gid"]]["parts"]][-1] == "modifier_part"
    assert len(objs[0]["ext"]) == 3
    # replace_colour: a painted colour -> another filament, scoped to one object, undoable
    o0 = s.st["objects"][0]["id"]
    s.op({"op": "paint_region", "id": o0, "filament": 3, "facing": "up", "max_angle": 10})
    assert 3 in s.used_ids([s.obj(o0)])
    s.op({"op": "replace_colour", "id": o0, "from": 3, "to": 1})
    assert 3 not in s.used_ids([s.obj(o0)])
    with pytest.raises(ValueError):
        s.op({"op": "replace_colour", "id": o0, "from": 3, "to": 1})
    s.undo()
    assert 3 in s.used_ids([s.obj(o0)])


def test_move_part_to_its_own_centre_is_a_noop(new_session):
    """the part dialog shows the bbox centre; move_part must use the same point (vertex mean differs)"""
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [20, 20, 20], "x": 50, "y": 50})
    a = s.st["objects"][0]["id"]
    r = s.op({"op": "add_part", "id": a, "kind": "modifier", "shape": "box", "size": [5, 5, 5]})
    p = s.own_geo(s.obj(a))["parts"][r["part"]]
    p["verts"] = (
        list(p["verts"]) + [(p["verts"][0][0], p["verts"][0][1], p["verts"][0][2])] * 20
    )  # lopsided vertex mean
    before = s.bbox(s.obj(a))
    verts = s.geos[s.obj(a)["gid"]]["parts"][r["part"]]["verts"]
    m = s.obj(a)["m"]
    c = [(min(v[j] for v in verts) + max(v[j] for v in verts)) / 2 for j in range(3)]
    w = [c[0] + m[9], c[1] + m[10], c[2] + m[11]]
    s.op({"op": "move_part", "id": a, "part": r["part"], "x": w[0], "y": w[1], "z": w[2]})
    v2 = s.geos[s.obj(a)["gid"]]["parts"][r["part"]]["verts"]
    assert all(abs(x - y) < 1e-6 for u, v in zip(verts, v2) for x, y in zip(u, v))
    assert s.bbox(s.obj(a)) == before


def test_palette_fixture_matches_expectations():
    assert colormix.best(PALETTE[1], U1)["ext"] == 3 and colormix.best(PALETTE[2], U1)["ext"] == 2


def test_arrange_drops_empty_plates(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [20, 20, 20]})
    s.op({"op": "add_plate"})
    s.op({"op": "add_plate"})
    s.op({"op": "arrange", "plate": 2})  # empty plate: used to raise max() TypeError
    assert s.nplates() == 1
    s.op({"op": "add_plate"})
    s.op({"op": "arrange", "all": True})
    assert s.nplates() == 1


def test_profile_default_and_modified(new_session):
    s = new_session()
    name, mod = s.profile_status()
    assert name == "0.20mm Standard" and not mod  # the project's own preset is preselected
    s.op({"op": "apply_profile", "kind": "global", "name": "0.20mm Standard"})
    assert s.profile_status() == ("0.20mm Standard", False)
    s.op({"op": "set_global", "settings": {"layer_height": "0.33"}})
    assert s.profile_status() == ("0.20mm Standard", True)  # still that profile, flagged modified


def test_grow_cfg_pads_slots(new_session):
    from threemf import resize_slots

    c = new_session().cfg
    n = len(c["filament_type"])
    g = resize_slots(c, n + 2)
    assert len(g["filament_type"]) == n + 2 and len(g["filament_colour"]) == n + 2
    assert sum(int(x) for x in g["filament_flow_step_size"]) == len(g["filament_max_volumetric_speed"])


def test_build_fits_flush_matrix():
    import threemf

    c = {
        "filament_colour": list("abcd"),
        "flush_volumes_matrix": ["0", "265", "690", "0"],
        "flush_volumes_vector": ["140"] * 4,
    }
    f = threemf.fit_flush(c)
    assert (
        len(f["flush_volumes_matrix"]) == 16
        and f["flush_volumes_matrix"][1] == "265"
        and f["flush_volumes_matrix"][5] == "0"
    )
    assert len(f["flush_volumes_vector"]) == 8


def test_geo_resends_only_changed_meshes(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [20, 20, 20]})
    a = s.st["objects"][0]["id"]
    r = s.op({"op": "add_part", "id": a, "kind": "modifier", "shape": "box", "size": [5, 5, 5]})
    g1 = s.geo(s.obj(a)["gid"])
    have = {p["key"] for p in g1["parts"]}
    s.op({"op": "xform_part", "id": a, "part": r["part"], "d": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 3, 0, 0, 1]})
    g2 = s.geo(s.obj(a)["gid"], have)
    assert "pos" not in g2["parts"][0] and g2["parts"][0]["key"] == g1["parts"][0]["key"]  # the solid is not resent
    assert "pos" in g2["parts"][1] and g2["parts"][1]["key"] not in have  # the moved modifier is


def test_colour_map_fewer_palette_than_slots(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    five = [{"colour": c} for c in U1] + [{"colour": "#123456"}]
    s.op({"op": "apply_colour_map", "filaments": five, "map": {"1": {"kind": "phys", "ext": 2}}})
    assert len(s.st["filaments"]) == 5
    s.op({"op": "apply_colour_map", "filaments": five[:4], "map": {"2": {"kind": "phys", "ext": 3}}})
    assert len(s.st["filaments"]) == 5 and s.st["filaments"][4]["colour"] == "#123456" and s.obj("o1")["ext"] == [3]


def test_filament_count_and_colour(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": 4})
    s.op({"op": "set_filament_count", "count": 3})
    assert len(s.st["filaments"]) == 3 and len(s.cfg["filament_colour"]) == 3 and len(s.cfg["filament_type"]) == 3
    assert s.obj("o1")["ext"] == [1]  # sat on the removed slot -> falls back to 1
    s.op({"op": "set_filament_count", "count": 4})
    assert len(s.st["filaments"]) == 4 and len(s.cfg["filament_colour"]) == 4
    s.op({"op": "set_filament_colour", "filament": 2, "colour": "#12ab34"})
    assert s.st["filaments"][1]["colour"] == "#12AB34" and s.cfg["filament_colour"][1] == "#12AB34"
    for bad in ({"filament": 2, "colour": "red"}, {"filament": 9, "colour": "#112233"}):
        with pytest.raises(ValueError):
            s.op({"op": "set_filament_colour", **bad})
    with pytest.raises(ValueError):
        s.op({"op": "set_filament_count", "count": 5})
    s.op({"op": "mix_add", "a": 1, "b": 2})
    with pytest.raises(ValueError):
        s.op({"op": "set_filament_count", "count": 3})


def test_prime_tower_is_per_plate(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": 2})
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": 3})  # two colours -> tower needed
    s.op({"op": "add_plate"})
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": 3, "plate": 2})
    assert s.nplates() == 2
    s.op({"op": "set_wipe", "x": 150, "y": 100, "plate": 2})
    a, b = s.wipe_xy(1), s.wipe_xy(2)
    assert b == (150, 100) and a != b  # moving plate 2's tower leaves plate 1's alone
    s.op({"op": "set_wipe", "x": 20, "y": 30, "plate": 1})
    assert s.wipe_xy(2) == (150, 100)
    ui, _ = threemf.parse(s.build())  # saved as one position per plate
    assert ui["wipe"]["pos"][:2] == [[20, 30], [150, 100]]


def test_prime_tower_follows_plate_delete_and_arrange(new_session):
    s = new_session()
    for pl in (1, 2, 3):
        for e in (2, 3):  # two colours per plate -> tower needed
            if pl > 1 and e == 2:
                s.op({"op": "add_plate"})
            s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": e, "plate": pl})
    for p, xy in ((1, (11, 12)), (2, (21, 22)), (3, (31, 32))):
        s.op({"op": "set_wipe", "x": xy[0], "y": xy[1], "plate": p})
    s.op({"op": "del_plate", "plate": 2})
    assert s.nplates() == 2 and (s.wipe_xy(1), s.wipe_xy(2)) == ((11, 12), (31, 32))  # old plate 3 keeps its tower
    s.op({"op": "arrange", "plate": 2})
    assert s.wipe_xy(2) != (31, 32) and s.wipe_xy(1) == (11, 12)  # arrange moved plate 2's tower only


def test_arrange_all_places_each_plates_tower(new_session):
    s = new_session()
    for pl in (1, 2):
        if pl > 1:
            s.op({"op": "add_plate"})
        for e in (2, 3):
            s.op({"op": "add_primitive", "shape": "box", "size": [100, 150, 20], "ext": e, "plate": pl})
    for p in (1, 2):
        s.op({"op": "set_wipe", "x": 5, "y": 5, "plate": p})
    s.op({"op": "arrange", "all": True})
    f = s.st["wipe"]["fp"]
    for p in range(1, s.nplates() + 1):
        x, y = s.wipe_xy(p)
        assert (x, y) != (5, 5), p  # moved beside the repacked objects
        for o in s.on_plate(p):
            q = s.bbox(o)
            beside = x + f[0] >= q[1] or x + f[1] <= q[0]
            assert beside or y + f[2] >= q[3] or y + f[3] <= q[2], (p, q)  # beside or behind, not on top


def test_arrange_uses_the_whole_plate(new_session):
    """8 wide cells + 24 small keys + prime tower fit one plate (the tower used to cost a full-depth strip, which
    left room for one column of cells and spilled 20 objects onto a second plate)"""
    s = new_session()
    for size, n in (([101.2, 41.1, 40], 7), ([101.2, 20.5, 40], 1), ([7.5, 19, 3.4], 24)):
        s.op({"op": "add_primitive", "shape": "box", "size": size, "ext": 2})
        s.op({"op": "dup", "id": s.st["objects"][-1]["id"], "count": n - 1, "arrange": False}) if n > 1 else None
    s.op({"op": "set_ext", "id": "o1", "part": 0, "ext": 3})  # second filament -> tower
    s.op({"op": "arrange", "all": True})
    assert len(s.st["objects"]) == 32 and s.nplates() == 1 and not s.off_bed() and not s.overlaps()
    b, f, (x, y) = s.st["bed"], s.st["wipe"]["fp"], s.wipe_xy(1)
    assert abs(y + f[3] - b["y1"]) < 4  # tower at the back edge, away from the door
    qs = [s.bbox(o) for o in s.st["objects"]]
    qs.append([x + f[0], x + f[1], y + f[2], y + f[3]])
    for i, p in enumerate(qs):
        for q in qs[i + 1 :]:
            assert max(q[0] - p[1], p[0] - q[1], q[2] - p[3], p[2] - q[3]) > session.GAP - 0.01, (p, q)
    pos = [o["m"][9:] for o in s.st["objects"]]
    s.op({"op": "arrange", "plate": 1})
    assert s.nplates() == 1
    assert all(abs(a - c) < 0.01 for o, m in zip(s.st["objects"], pos) for a, c in zip(o["m"][9:], m))  # stable


def test_arrange_counts_the_gap_to_the_tower_once(new_session):
    """a 191 mm wide object fits beside the tower with one 6 mm gap, not with two"""
    s = new_session()
    for size, n in (([191, 200, 5], 2), ([40, 40, 5], 5)):
        for i in range(n):
            s.op({"op": "add_primitive", "shape": "box", "size": size, "ext": 2 + i % 2})
    s.op({"op": "arrange", "all": True})
    assert s.nplates() == 2 and not s.off_bed() and not s.overlaps()


def test_arrange_gap_setting(new_session):
    s = new_session()
    assert s.state()["gap"] == session.GAP == 6
    for i in range(9):
        s.op({"op": "add_primitive", "shape": "box", "size": [83, 60, 5], "ext": 2 + i % 2})
    s.st["result"] = {"ok": True}

    def spacing():
        """least distance (between objects, to the tower, to the bed edge) over all plates"""
        f, b, ob, tw, ed = s.st["wipe"]["fp"], s.st["bed"], [], [], []
        dist = lambda p, q: max(q[0] - p[1], p[0] - q[1], q[2] - p[3], p[2] - q[3])
        for n in range(1, s.nplates() + 1):
            qs, (x, y) = [s.bbox(o) for o in s.on_plate(n)], s.wipe_xy(n)
            ob += [dist(p, q) for i, p in enumerate(qs) for q in qs[i + 1 :]]
            tw += [dist(p, [x + f[0], x + f[1], y + f[2], y + f[3]]) for p in qs]
            ed += [min(q[0] - b["x0"], b["x1"] - q[1], q[2] - b["y0"], b["y1"] - q[3]) for q in qs]
        return round(min(ob), 2), round(min(tw), 2), round(min(ed), 2)

    where = [list(o["m"]) for o in s.st["objects"]]
    s.op({"op": "set_gap", "gap": 3})
    assert [o["m"] for o in s.st["objects"]] == where and not s.st["result"].get("stale")  # only a setting
    for gap in (1, 3, 6, 15):
        s.op({"op": "arrange", "all": True, "gap": gap})
        ob, tw, ed = spacing()
        assert ob == gap and tw >= max(gap, 6) and ed >= min(max(gap, 3), 6), (gap, ob, tw, ed)
    s.op({"op": "set_gap", "gap": 3})
    s.undo()
    assert s.gap() == 3  # not part of the undo history
    s.new()
    assert s.gap() == 3 and session.Session(s.jobs, s.art).gap() == 3  # kept for the next project and a restart
    for bad in (0, -1, 51, float("nan"), "x"):
        with pytest.raises(ValueError):
            s.op({"op": "set_gap", "gap": bad})
    assert s.gap() == 3


def test_arrange_object_that_leaves_no_room_for_the_tower(new_session):
    s = new_session()
    for ext in (2, 3):
        s.op({"op": "add_primitive", "shape": "box", "size": [264, 264, 5], "ext": ext})
    s.op({"op": "arrange", "all": True})
    assert s.nplates() == 2 and not s.off_bed() and not s.overlaps()


def test_tower_only_on_plates_that_need_it(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": 2})  # plate 1: one filament
    s.op({"op": "add_plate"})
    for e in (2, 3):
        s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": e, "plate": 2})
    assert s.st["wipe"]["need"] == [False, True] and s.st["wipe"]["enabled"]
    # plate 1 packs without reserving room for a tower: its box ends up closer to the bed centre than with one
    s.op({"op": "arrange", "plate": 1})
    b = s.st["bed"]
    q = s.bbox(s.on_plate(1)[0])
    assert abs((q[0] + q[1]) / 2 - (b["x0"] + b["x1"]) / 2) < 1


def test_rebase_u1_op(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    s.cfg = dict(s.cfg, printer_model="Bambu Lab A1 mini")
    assert "Bambu Lab A1 mini" in s.op({"op": "rebase_u1"})["msg"] and s.cfg["printer_model"] == "Snapmaker U1"
    assert s.op({"op": "rebase_u1"})["msg"] == "already U1"


def test_gradient_mix(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    s.op({"op": "mix_add", "a": 1, "b": 3, "gradient": [90, 10]})
    assert s.st["mix"].endswith("r1/0.9000/0.1000"), s.st["mix"]
    assert s.mix_rows() == [((1, 3), (90, 10), (90, 10))]
    assert s.summary()["mixes"][0]["gradient"] == [90, 10]
    assert s.mix_colours() == [colormix.recipe_colour([f["colour"] for f in s.st["filaments"]], (1, 3), (50, 50))]
    assert "already" in s.op({"op": "mix_add", "a": 1, "b": 3, "gradient": [90, 10]})["msg"]
    with pytest.raises(ValueError):
        s.op({"op": "mix_add", "a": 1, "b": 3, "gradient": [50, 52]})


def test_gradient_part_is_painted_at_build(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    s.op({"op": "mix_add", "a": 1, "b": 3, "gradient": [90, 10]})
    s.op({"op": "set_ext", "id": "o1", "ext": 5})
    code = f'paint_color="{threemf.paint_code(5)}"'
    model = lambda data: zipfile.ZipFile(io.BytesIO(data)).read("3D/3dmodel.model").decode()
    assert model(s.build(plate=1)).count(code) == 12 and "paint_color" not in model(
        s.build()
    )  # not in the project file
    old = s._merged  # what was saved so before 0.6 gets rid of it again
    s._merged = lambda olist, rest: old(olist)
    assert model(s.build()).count(code) == 12 and threemf.parse(s.build())[1]["g2"]["parts"][0]["paint"] is None
    assert not s.geos[s.obj("o1")["gid"]]["parts"][0].get("paint")  # the stored model stays unpainted
    s2 = session.Session(s.jobs, s.art)  # after a restart the geometry store is lazy: build must still find it
    assert model(s2.build(plate=1)).count(code) == 12


def test_gradient_enables_subdivide_settings(new_session):
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    s.op({"op": "mix_add", "a": 1, "b": 3, "gradient": [90, 10]})
    assert "dithering_local_z_mode" not in s._ov(s.st["objects"])  # not used yet
    s.op({"op": "set_ext", "id": "o1", "ext": 5})
    assert s._ov(s.st["objects"])["dithering_local_z_mode"] == "1"


def test_gradient_squeezed_into_printable_swing(new_session):
    s = new_session()
    s.op({"op": "mix_add", "a": 1, "b": 3, "gradient": [90, 10]})
    s.op({"op": "set_global", "settings": {"layer_height": "0.1"}})
    assert s._mix_printable([])[0].endswith("r1/0.5800/0.4200"), s._mix_printable([])[
        0
    ]  # 0.04-0.06 mm sublayers: 60..40 %
    s.op({"op": "set_global", "settings": {"layer_height": "0.2"}})
    assert s._mix_printable([])[0].endswith("r1/0.7400/0.2600"), s._mix_printable([])[0]  # 80..20 %
    assert s.st["mix"].endswith("r1/0.9000/0.1000")  # the project keeps what the user asked for


def test_tower_brim_off_bed_is_caught_after_slice(new_session, tmp_path):
    """the 2026-12-01 failed print: corner placement used a body-only footprint, the first-layer brim hung ~4 mm past
    the bed edge, Orca didn't complain. The learned footprint must include the brim and push the tower back inside."""
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": 2})
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "ext": 3})
    b = s.st["bed"]
    wx, wy = b["x1"] - 38, b["y1"] - 38  # body (+0..+36) fits, brim (-5..+42) doesn't
    s.op({"op": "set_wipe", "x": wx, "y": wy, "plate": 1})
    assert s.wipe_xy(1) == (wx, wy)

    def gcode(ox, oy):  # first layer = body + 6 mm brim, layers 1-8 = 36 mm body
        sq = lambda z, d: (
            [f";Z:{z}", ";HEIGHT:0.2", ";TYPE:Prime tower", f"G0 X{ox - d} Y{oy - d}"]
            + [f"G1 X{ox + a} Y{oy + c} E1" for a, c in ((36 + d, -d), (36 + d, 36 + d), (-d, 36 + d), (-d, -d))]
        )
        g = tmp_path / "plate_1.gcode"
        g.write_text("\n".join(x for i in range(9) for x in sq(round(0.2 + 0.2 * i, 2), 6 if i == 0 else 0)) + "\n")
        return g

    assert s.after_slice({"ok": True}, gcode(wx, wy), store=False, plate=1) is True
    f, (x, y) = s.st["wipe"]["fp"], s.wipe_xy(1)
    assert f[1] >= 42 and f[0] <= -6  # brim learned
    assert x + f[0] >= b["x0"] and x + f[1] <= b["x1"] and y + f[2] >= b["y0"] and y + f[3] <= b["y1"]
    s.op({"op": "set_wipe", "x": 100, "y": 100, "plate": 1})
    g = gcode(100, 100)  # inside the bed: nothing to do
    assert s.after_slice({"ok": True}, g, store=False, plate=1) is False


def test_split_into_objects_and_parts(new_session):
    """one STL holding two separate boxes (one stacked on a gap above the other) -> 2 objects on the bed / 2 parts;
    paint follows its triangles, a modifier stays with the largest piece, undo restores the single object"""
    s = new_session()
    big = threemf.primitive("box", [20, 20, 20])["parts"][0]
    small = threemf.primitive("box", [10, 10, 10])["parts"][0]
    vs = big["verts"] + [(x + 30, y, z + 5) for x, y, z in small["verts"]]
    tris = big["tris"] + [tuple(i + len(big["verts"]) for i in t) for t in small["tris"]]
    facets = b"".join(
        b"facet normal 0 0 0\nouter loop\n" + b"".join(b"vertex %f %f %f\n" % vs[i] for i in t) + b"endloop\nendfacet\n"
        for t in tris
    )
    s.add(b"solid t\n" + facets + b"endsolid t\n", "pair.stl")
    o = s.st["objects"][0]
    with pytest.raises(ValueError):  # single box: nothing to split
        s2 = new_session()
        s2.op({"op": "add_primitive", "shape": "box", "size": [5, 5, 5]})
        s2.op({"op": "split", "id": s2.st["objects"][0]["id"]})
    s.op({"op": "paint_region", "id": o["id"], "filament": 3, "facing": "up", "max_angle": 10})
    s.op({"op": "add_part", "id": o["id"], "kind": "modifier", "shape": "box", "size": [5, 5, 5]})
    s.op({"op": "split", "id": o["id"], "to": "parts"})
    o = s.st["objects"][0]
    g = s.geos[o["gid"]]["parts"]
    assert [len(p["tris"]) for p in g] == [12, 12, 12] and g[2]["type"] == "modifier_part"
    assert all(p["paint"] for p in g[:2]) and len(o["ext"]) == len(o["pcfg"]) == 3
    s.undo()
    r = s.op({"op": "split", "id": s.st["objects"][0]["id"]})
    assert "2 objects" in r["msg"]
    a, b = s.st["objects"]
    assert len(s.geos[a["gid"]]["parts"]) == 2 and len(s.geos[b["gid"]]["parts"]) == 1  # modifier on the big one
    assert abs(s.bbox(b)[4]) < 1e-6 and abs(s.bbox(b)[1] - s.bbox(b)[0] - 10) < 1e-3  # small box dropped to the bed
    assert s.geos[b["gid"]]["parts"][0]["paint"]
    s.build()  # both pieces export
    s.undo()
    assert len(s.st["objects"]) == 1


def test_regroup_parts_between_objects(new_session):
    """split into parts, pull one part out as its own object, move it into another object, merge objects back"""
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [20, 20, 20], "x": 60, "y": 60})
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "x": 150, "y": 60})
    a, b = (o["id"] for o in s.st["objects"])
    s.op({"op": "add_primitive", "shape": "sphere", "size": [8, 8, 8], "x": 90, "y": 60})
    c = s.st["objects"][2]["id"]
    s.op({"op": "merge_object", "id": a, "src": c})
    s.op({"op": "set_part", "id": a, "part": 1, "cfg": {"wall_loops": "5"}})
    s.op({"op": "set_ext", "id": a, "part": 1, "ext": 3})
    w = s.bbox(s.obj(a))
    with pytest.raises(ValueError):  # a modifier or the last solid part can't leave
        s.op({"op": "extract_part", "id": b, "part": 0})
    r = s.op({"op": "extract_part", "id": a, "part": 1})
    assert "own object" in r["msg"] and len(s.st["objects"]) == 3
    n = s.st["objects"][-1]
    assert n["ext"] == [3] and n["pcfg"] == [{"wall_loops": "5"}] and abs(s.bbox(n)[0] - 86) < 1e-3
    assert len(s.geos[s.obj(a)["gid"]]["parts"]) == 1 and s.bbox(s.obj(a))[1] < w[1]
    s.undo()
    r = s.op({"op": "extract_part", "id": a, "part": 1, "into": b})
    ob = s.obj(b)
    assert "moved to" in r["msg"] and len(s.geos[ob["gid"]]["parts"]) == 2 and ob["pcfg"][1] == {"wall_loops": "5"}
    assert abs(s.bbox(ob)[0] - 86) < 1e-3  # stays where it was in the world
    s.op({"op": "merge_object", "id": a, "src": b})
    assert len(s.st["objects"]) == 1 and len(s.geos[s.obj(a)["gid"]]["parts"]) == 3


def test_profile_survives_save_and_reopen(new_session):
    s = new_session()
    s.op({"op": "apply_profile", "kind": "global", "name": "0.16mm Standard"})
    s2 = new_session()
    s2.open(s.build(), "P.3mf")
    assert s2.profile_status() == ("0.16mm Standard", False)


def test_multi_colours_follow_filament_colours(new_session):
    import threemf

    s = new_session()
    s.op({"op": "set_filament_colour", "filament": 2, "colour": "#123456"})
    for data in (s.build(), s.build(plate=1)):  # saved project and what gets sliced
        ui, _ = threemf.parse(data)
        assert ui["cfg"]["filament_multi_colors"] == ui["cfg"]["filament_colour"]
        assert ui["cfg"]["filament_colour"][1] == "#123456"


def test_lone_mix_keeps_prime_tower(new_session):
    """Orca drops the tower when the plate refers to a single filament, even a mix of two"""
    s = new_session()
    s.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
    xml = "Metadata/custom_gcode_per_layer.xml"
    names = lambda: zipfile.ZipFile(io.BytesIO(s.build(plate=1))).namelist()
    assert xml not in names()
    s.op({"op": "mix_add", "a": 3, "b": 4, "gradient": [90, 10]})
    s.op({"op": "set_ext", "id": "o1", "ext": 5})
    assert xml in names()
