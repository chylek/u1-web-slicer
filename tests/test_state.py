"""What the session promises about its state: an op is all or nothing, bad numbers and values are refused, the files
survive damage, locks and names survive undo, and older projects open again."""

import io
import json
import os
import re
import zipfile

import pytest

import session
import threemf

BOX = {"op": "add_primitive", "shape": "box", "size": [20, 20, 20]}


def snap(s):
    """everything that must be the same after a refused op: memory, disk and history"""
    return (
        json.dumps(s.st),
        s.cfg,
        s.rev,
        s.edits,
        (s.dir / "state.json").read_text(),
        s.history(),
        sorted(s.geos),
    )


def refused(s, match=None, **op):
    was = snap(s)
    with pytest.raises((ValueError, KeyError), match=match):
        s.op(op)
    assert snap(s) == was, op


def with_config(data, change):
    """the 3MF with its project config changed"""
    z, out = zipfile.ZipFile(io.BytesIO(data)), io.BytesIO()
    with zipfile.ZipFile(out, "w") as zo:
        for n in z.namelist():
            b = z.read(n)
            zo.writestr(n, json.dumps(change(json.loads(b))) if n.endswith("project_settings.config") else b)
    return out.getvalue()


# ---------- ops
def test_a_failed_op_changes_nothing(new_session, painted):
    s = new_session()
    s.op(BOX)
    s.op({"op": "add_part", "id": "o1", "kind": "part", "size": [5, 5, 5]})
    refused(s, "wal_loops", op="set_global", settings={"layer_height": "0.12", "wal_loops": 3})
    refused(s, "wal_loops", op="set_object_settings", id="o1", settings={"wall_loops": 3, "wal_loops": 3})
    refused(s, "already in that object", op="extract_part", id="o1", part=1, into="o1")
    refused(s, "infill_density", op="set_part", id="o1", part=1, cfg={"infill_density": "90%"})
    refused(s, "infill_density", op="set_object", id="o1", name="X", cfg={"infill_density": "90%"})
    refused(s, op="move", id="o1", m=[float("nan")] * 12)
    refused(s, "12 numbers", op="move", id="o1", m=[1, 0, 0])
    refused(s, "x must be a number", op="move_part", id="o1", part=1, x=float("nan"))
    refused(s, "16 numbers", op="xform_part", id="o1", part=1, d=[1, 0, 0])
    empty = {"name": "E", "parts": [{"name": "E", "verts": [], "tris": [], "paint": None}]}
    o = {"gid": "g", "name": "E", "m": [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0], "ext": [1]}
    broken = threemf.build(json.loads(threemf.BASE), {"g": empty}, [o])
    was = snap(s)
    with pytest.raises(ValueError, match="could not be read .E is empty"):
        s.add(broken, "e.3mf")
    assert snap(s) == was
    ids = s.add(None, "kit.zip", files=[(painted, "a.3mf"), (broken, "e.3mf"), (painted, "c.3mf")])
    assert [n for n, _ in s.add_skipped] == ["e.3mf"] and [o["id"] for o in s.st["objects"][1:]] == ids


def test_numbers_that_do_not_exist_are_refused(new_session):
    s = new_session()
    s.op(BOX)
    s.op({"op": "add_plate"})
    s.op({**BOX, "plate": 2, "ext": 4})
    s.op({"op": "mix_add", "a": 1, "b": 2})  # filament 5
    for bad in (0, 6, -1, "x", 1.5, True):
        for op in (
            {"op": "set_ext", "id": "o1", "ext": bad},
            {"op": "set_part", "id": "o1", "part": 0, "ext": bad},
            {"op": "add_part", "id": "o1", "ext": bad},
            {**BOX, "ext": bad},
            {"op": "set_filament", "filament": bad, "colour": "#112233"},
            {"op": "set_filament_values", "filament": bad, "nozzle": 260},
            {"op": "set_filament_preset", "filament": bad, "preset": "Generic PETG @U1 0.4 nozzle"},
            {"op": "replace_colour", "from": 1, "to": bad},
        ):
            refused(s, "filament", **op)
    refused(s, "filament 6", op="paint", id="o1", part=0, set={"6": [0]})
    refused(s, "filament 6", op="set_global", settings={"wall_filament": "6"})
    refused(s, "filament 5", op="set_object_settings", id="o1", settings={"support_filament": "5"})  # a mix
    s.op({"op": "set_object_settings", "id": "o1", "settings": {"wall_filament": "5"}}), s.undo()
    refused(s, "filament 6", op="paint_brush", id="o1", part=0, filament=6, strokes=[])
    fs = [{"colour": f["colour"]} for f in s.st["filaments"]]
    refused(s, "filament 9", op="apply_colour_map", filaments=fs, map={"1": {"kind": "phys", "ext": 9}})
    refused(s, "filament 7", op="apply_colour_map", filaments=fs, map={"1": {"kind": "mix", "a": 1, "b": 7}})
    for bad in (-1, 1, 7):
        for op in ("set_part", "del_part", "move_part", "subdivide", "set_ext"):
            refused(s, "has no part", op=op, id="o1", part=bad, ext=1)
    for bad in (0, 3, 9):
        refused(s, "plate", op="del_plate", plate=bad)
    for bad in (-1, 4, 9):  # 3 = a new one
        refused(s, "plate", **BOX, plate=bad)
    refused(s, "plate 9", op="move", id="o1", m=s.obj("o1")["m"], plate=9)
    refused(s, "mix -1", op="mix_del", index=-1)
    refused(s, "mix 1", op="mix_del", index=1)
    assert s.obj("o2")["ext"] == [4]


def test_values_are_checked_and_written_as_orca_does(new_session):
    s = new_session()
    s.op(BOX)
    new = {"enable_support": True, "layer_height": "0,16", "sparse_infill_density": 25, "wall_loops": 4.0}
    s.op({"op": "set_global", "settings": {**new, "outer_wall_line_width": "110%"}})
    assert s.st["overrides"] == {
        "enable_support": "1",
        "layer_height": "0.16",
        "sparse_infill_density": "25%",
        "wall_loops": "4",
        "outer_wall_line_width": "110%",
    }
    s.op({"op": "set_global", "settings": {"enable_support": "false", "layer_height": None}})
    assert "enable_support" not in s.st["overrides"] and "layer_height" not in s.st["overrides"]
    for k, bad, said in (
        ("sparse_infill_pattern", "gyriod", "gyroid"),
        ("support_type", "tree", r"tree\(auto\)"),
        ("bottom_surface_pattern", "x", "monotonic"),
        ("layer_height", "abc", "number"),
        ("layer_height", 0, "more than 0"),
        ("layer_height", "1.2.3", "number"),
        ("wall_loops", "2.5", "whole"),
        ("wall_loops", -1, "0 to 1000"),
        ("enable_support", "yes", "1 or 0"),
        ("wall_loops", True, "number"),
        ("wall_loops", [2], "one value"),
    ):
        refused(s, f"{k}.*{said}", op="set_global", settings={k: bad})
        if k in threemf.OBJ_SETTINGS:
            refused(s, k, op="set_object_settings", id="o1", settings={k: bad})
            refused(s, k, op="set_part", id="o1", part=0, settings={k: bad})
    base = json.loads(threemf.BASE)
    for vals in [base, *session.PRESETS.values()]:  # nothing of Orca's own is refused or changed
        for k, v in vals.items():
            if k in threemf.SETTINGS:
                assert threemf.clean(k, threemf.scalar(v), threemf.SCHEMA[k]) == str(threemf.scalar(v))
    for vals in session.FILAMENTS.values():
        for k in session.FIL_KEYS:
            assert {threemf.clean(k, v, threemf.FIL_SCHEMA[k]) for v in vals[k]} == set(vals[k]), k


def test_partial_edits_touch_only_what_is_sent(new_session):
    s = new_session()
    s.op(BOX)
    s.op({"op": "set_object", "id": "o1", "rot": [10, 20, 30], "scale": [100, 150, 80], "x": 50, "y": 60, "z": 2})
    o = s.obj("o1")
    m = list(o["m"])
    s.op({"op": "set_object", "id": "o1", "name": "N", "rot": [None] * 3, "scale": [None] * 3})
    assert o["m"] == m and o["name"] == "N"
    s.op({"op": "set_object", "id": "o1", "x": 70})
    assert o["m"][:9] == m[:9] and [round(v, 6) for v in o["m"][9:]] == [
        round(m[9] + 20, 6),
        *map(lambda v: round(v, 6), m[10:]),
    ]
    s.op({"op": "set_object", "id": "o1", "rot": [None, None, 45]})
    r, sc = s.decompose(o)
    assert [round(v, 6) for v in r + sc] == [10, 20, 45, 1, 1.5, 0.8]
    s.op({"op": "set_object", "id": "o1", "settings": {"wall_loops": 3, "brim_width": "4,5"}})
    s.op({"op": "set_object", "id": "o1", "settings": {"wall_loops": None, "enable_support": True}})
    assert o["cfg"] == {"brim_width": "4.5", "enable_support": "1"}
    s.op({"op": "set_part", "id": "o1", "part": 0, "cfg": {"wall_loops": 3}})
    s.op({"op": "set_part", "id": "o1", "part": 0, "settings": {"sparse_infill_density": "80%"}})
    assert s.pcfg(o) == [{"wall_loops": "3", "sparse_infill_density": "80%"}]
    s.op({"op": "set_part", "id": "o1", "part": 0, "cfg": {"wall_loops": 5}})  # the old way: all of them
    assert s.pcfg(o) == [{"wall_loops": "5"}]


# ---------- filaments
def test_filament_dialog_is_one_undo_step(new_session):
    s = new_session()
    before = s.fil_info()
    vals = {"nozzle_temperature": "233", "filament_flow_ratio": "0,98"}
    s.op(
        {
            "op": "set_filament",
            "filament": 2,
            "colour": "#2244ff",
            "preset": "Generic PETG @U1 0.4 nozzle",
            "values": vals,
        }
    )
    f = s.fil_info()[1]
    assert (f["colour"], f["type"], f["nozzle"], f["vals"]["filament_flow_ratio"]) == ("#2244FF", "PETG", "233", "0.98")
    s.undo()
    assert s.fil_info() == before
    refused(
        s, "retraction", op="set_filament", filament=1, colour="#112233", values={"filament_retraction_length": "x"}
    )
    refused(s, "0 to 2", op="set_filament_values", filament=1, values={"filament_flow_ratio": "98"})


def test_a_preset_replaces_every_value_of_the_slot(new_session):
    s = new_session()
    names = list(session.FILAMENTS)
    for name in names:
        out = []
        for first in ("Generic PVA @U1 0.4 nozzle", "Generic ABS @U1 0.4 nozzle"):
            cfg = session.filament_preset(session.filament_preset(s.cfg, 1, first), 1, name)
            out.append(session.slot_values(cfg, 1))
        assert out[0] == out[1], name
    tpu = session.slot_values(session.filament_preset(s.cfg, 2, "Snapmaker TPU @U1 0.4 nozzle"), 2)
    assert tpu["filament_flow_ratio"] == ["1"]


def test_saving_a_filament_preset_checks_the_slot_first(new_session):
    s = new_session()
    n = len(s.fil_presets())
    for bad in (0, 5):
        with pytest.raises(ValueError, match="does not exist"):
            s.filament_save(bad, "Mine")
    assert len(s.fil_presets()) == n
    (s.dir / "filaments.user.json").write_text('{"Broken": {"filament_type": []}}')  # saved from "slot 0" before
    assert "Broken" not in s.fil_presets()


def test_filament_count_leaves_the_printer_alone(new_session):
    s = new_session()
    s.op(BOX)
    full = s.cfg
    for n in (3, 2, 1, 4):
        s.op({"op": "set_filament_count", "count": n})
        for k in ("printable_area", "nozzle_diameter", "extruder_offset", "z_hop", "retraction_length"):
            assert s.cfg[k] == full[k], (n, k)
        assert len(s.cfg["filament_type"]) == n
        assert sum(map(int, s.cfg["filament_flow_step_size"])) == len(s.cfg["nozzle_temperature"])

    def cut(cfg):  # what earlier versions saved after "Remove last" twice and "Add filament"
        return {k: [*v[:2], v[1], v[1]] if isinstance(v, list) and len(v) == 4 else v for k, v in cfg.items()}

    s.open(with_config(s.build(), cut), "cut.3mf")
    assert s.st["bed"]["y1"] == 271 and s.cfg["printable_area"] == full["printable_area"]


@pytest.mark.parametrize("n", [1, 2, 3, 5])
def test_foreign_project_opens_again_after_saving(new_session, n):
    """a Bambu project has one entry per filament and no filament_flow_step_size"""

    def foreign(cfg):
        cfg = threemf.repair({k: v for k, v in threemf.resize_slots(cfg, n).items() if k != "filament_flow_step_size"})
        for k in ("filament_flow_step_size", "filament_flow_support", "filament_multitool_ramming"):
            cfg.pop(k)
        return dict(cfg, printer_model="Bambu Lab X1 Carbon", nozzle_temperature=[str(200 + i) for i in range(n)])

    s = new_session()
    s.op(BOX)
    s.open(with_config(s.build(), foreign), "bambu.3mf")
    temps = [str(200 + i) for i in range(n)]
    assert [f["nozzle"] for f in s.fil_info()] == temps
    s.save("saved")
    s.open((s.art / "u1web/saved.3mf").read_bytes(), "saved.3mf")
    assert [f["nozzle"] for f in s.fil_info()] == temps and s.cfg["filament_flow_support"] == ["standard"] * n
    old = lambda cfg: dict(cfg, filament_flow_step_size=["1"] + ["2"] * (n - 1), filament_flow_support=["standard"] * 7)
    s.open(with_config(s.build(), old), "older.3mf")  # saved by an earlier version
    assert [f["nozzle"] for f in s.fil_info()] == temps


# ---------- files
def test_a_write_that_fails_leaves_no_half_file(new_session, monkeypatch):
    s = new_session()
    s.op(BOX)
    was = snap(s)

    def full(f):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(session.os, "fsync", full)
    with pytest.raises(OSError):
        s.op({"op": "add_primitive", "shape": "sphere"})
    monkeypatch.undo()
    assert snap(s) == was and not list(s.dir.glob("**/*.tmp"))
    s.op({"op": "add_primitive", "shape": "cylinder"})
    s2 = session.Session(s.jobs, s.art)
    assert [o["name"] for o in s2.st["objects"]] == ["Box", "Cylinder"]


def test_damaged_files_cost_at_most_the_steps_that_need_them(new_session):
    s = new_session()
    s.op(BOX)
    s.op({"op": "paint", "id": "o1", "part": 0, "set": {"2": [0]}})
    painted = s.obj("o1")["gid"]
    s.op({"op": "paint", "id": "o1", "part": 0, "set": {"3": [1]}})
    last = s.obj("o1")["gid"]
    s.op({"op": "rotate", "id": "o1", "deg": 30})
    s.op({"op": "add_primitive", "shape": "sphere"})
    blobs = s.dir / "blobs"
    (blobs / f"g-{painted}.pkl").write_bytes(b"")  # an old step: the current project does not need it
    s = session.Session(s.jobs, s.art)
    assert [o["name"] for o in s.st["objects"]] == ["Box", "Sphere"] and s.history(1)[0]["current"]
    s.undo(), s.undo(), s.undo()
    assert s.obj("o1")["gid"] not in (painted, last)  # undo went on past the damaged step
    s.redo(), s.redo(), s.redo()
    assert len(s.st["objects"]) == 2
    (s.dir / "state.json").write_text("{")
    assert len(session.Session(s.jobs, s.art).st["objects"]) == 2  # the last undo step is the same state
    (blobs / f"g-{s.st['objects'][1]['gid']}.pkl").write_bytes(b"x")
    s = session.Session(s.jobs, s.art)
    assert [o["name"] for o in s.st["objects"]] == ["Box"] and s.obj("o1")["gid"] == last
    for name in ("profiles.json", "filaments.user.json"):
        (s.dir / name).write_text("")
    assert s.state()["profiles_rev"] == 0 and len(s.fil_presets()) == len(session.FILAMENTS)
    assert (s.dir / "profiles.json.damaged").exists()
    (blobs / f"c-{s.st['cfg_id']}.json").write_bytes(b"{")  # the settings every step uses: an empty project it is
    s = session.Session(s.jobs, s.art)
    assert s.st["objects"] == []
    s = session.Session(s.jobs, s.art)
    assert s.st["objects"] == [] and s.history(1)[0]["label"] == "open new"
    s.op(BOX), s.undo(), s.undo()  # the new project uses the same settings and made the file whole again
    assert [o["name"] for o in s.st["objects"]] == ["Box"]


def test_a_damaged_history_costs_only_the_undo_steps(new_session):
    s = new_session()
    s.op(BOX), s.op({"op": "rotate", "id": "o1", "deg": 30})
    f = s.dir / "history.db"
    s.db.close()
    f.write_bytes(f.read_bytes()[:5000])
    s = session.Session(s.jobs, s.art)
    assert len(s.st["objects"]) == 1 and not s.state()["can_undo"] and (s.dir / "history.db.damaged").exists()
    s.op({"op": "rotate", "id": "o1", "deg": 30}), s.undo()


def test_only_the_current_geometry_stays_in_memory(new_session):
    s = new_session()
    s.op(BOX)
    key = s.geo(s.obj("o1")["gid"])["parts"][0]["key"]
    for i in range(5):
        s.op({"op": "paint", "id": "o1", "part": 0, "set": {"2": [i]}})
    assert len(s.geos) == 1
    s.undo(), s.undo()
    g = s.geo(s.obj("o1")["gid"], [key])["parts"][0]
    assert "pos" not in g and [c for c in s.geos[s.obj("o1")["gid"]]["parts"][0]["paint"] if c] == ["8"] * 3
    s.op({"op": "add_part", "id": "o1", "kind": "modifier"})
    for x in range(30):
        s.op({"op": "move_part", "id": "o1", "part": 1, "x": x})
    assert len(s.geos.shapes) == 21
    s = session.Session(s.jobs, s.art)
    s.undo(), s.undo()  # the body is in memory once, however many steps are read
    assert len({id(shape[0]["verts"]) for shape in s.geos.shapes.values()}) == 1 < len(s.geos.shapes)


# ---------- ids, names, locks
def test_object_ids_are_never_used_twice(new_session, painted):
    s = new_session()
    s.op(BOX)
    s.undo()
    s.op(BOX)
    s.open(painted, "p.3mf")
    s.new()
    s.op(BOX)
    assert [o["id"] for o in s.st["objects"]] == ["o4"]
    s = session.Session(s.jobs, s.art)
    [s.undo() for _ in range(4)]
    s.op(BOX)
    assert s.st["objects"][-1]["id"] == "o5"


def test_save_asks_before_it_replaces_another_project(new_session):
    s = new_session()
    s.op(BOX)
    assert s.save("A") == {"ok": True, "path": "u1web/A.3mf"} == s.save(None) == s.save("A.3mf")
    a = (s.art / "u1web/A.3mf").read_bytes()
    s.op(BOX)
    s.save("B")
    s.op(BOX)
    s.undo()
    s.undo()
    assert s.st["name"] == "B"  # undo is about the plate, not about the file it was saved to
    assert s.save("A") == {"ok": False, "exists": True, "name": "A"} and s.st["name"] == "B"
    s.new()
    assert s.save("B")["exists"] and (s.art / "u1web/A.3mf").read_bytes() == a
    s.undo()
    assert s.st["name"] == "B" and s.save(None)["ok"]
    s.open(a, "A.3mf", "u1web/A.3mf")
    assert s.save("A")["ok"] and s.save("B", overwrite=True)["ok"]


def test_locks_survive_undo_and_projects(new_session):
    s = new_session()
    s.op(BOX)
    c = s.op({"op": "checkout", "id": "o1"})
    assert s.state()["objects"][0]["lock"]["by"] == "MCP"
    s.undo()
    s.redo()  # the object was gone in between
    with pytest.raises(ValueError, match="checked out by MCP"):
        s.op({"op": "del", "id": "o1"})
    s.new()
    s.op(BOX)  # another object, also the first one of its project
    with pytest.raises(KeyError, match="'o1' not found"):
        s.op({"op": "checkin", "id": "o1", "token": c["token"]})
    s.undo()
    s.undo()
    s = session.Session(s.jobs, s.art)
    s.op({"op": "checkin", "id": "o1", "token": c["token"]})
    c2 = s.op({"op": "checkout", "id": "o1"})
    assert c2["path"] != c["path"]  # the first agent's file is still there
    st = json.loads((s.dir / "state.json").read_text())  # as written before 0.6
    st["objects"][0]["lock"] = st.pop("locks")["o1"]
    (s.dir / "state.json").write_text(json.dumps(st))
    s = session.Session(s.jobs, s.art)
    assert s.op({"op": "release", "id": "o1", "token": c2["token"]})["ok"]


def test_old_checkout_files(new_session):
    s = new_session()
    s.op(BOX)
    d = s.dir / "checkout"
    d.mkdir()
    before, stale = d / "Sphere-o1.3mf", d / "Box-o1-0123456789ab.3mf"  # before 0.6 | a forgotten one since then
    for f in (before, stale):
        f.write_bytes(b"x")
        os.utime(f, (0, 0))
    s.op({"op": "checkout", "id": "o1"})
    assert before.exists() and not stale.exists()


def test_whole_scene_ops_leave_checked_out_objects_alone(new_session):
    s = new_session()
    s.op({**BOX, "ext": 3})
    s.op({"op": "add_plate"})
    s.op({**BOX, "plate": 2})
    s.op({"op": "mix_add", "a": 1, "b": 2})
    s.op({"op": "mix_add", "a": 1, "b": 3})
    s.op({"op": "checkout", "id": "o1"})
    fs = [{"colour": f["colour"]} for f in s.st["filaments"]]
    refused(s, "Box, checked out by MCP", op="replace_colour", **{"from": 3, "to": 1})
    refused(s, "Box, checked out by MCP", op="apply_colour_map", filaments=fs, map={"3": {"kind": "phys", "ext": 2}})
    refused(s, "Box, checked out by MCP", op="del_plate", plate=1)
    s.op({"op": "replace_colour", "from": 1, "to": 6})
    s.op({"op": "mix_del", "index": 0})  # does not concern it
    s.op({"op": "arrange", "all": True})
    s.op({"op": "release", "id": "o1", "force": True})
    s.op({"op": "checkout", "id": "o2"})
    refused(s, "Box, checked out by MCP", op="mix_del", index=0)


def test_checkin_keeps_what_was_not_edited(new_session):
    s = new_session()
    s.op(BOX)
    for v in (3, 9):  # two modifiers with the same default name
        i = s.op({"op": "add_part", "id": "o1", "size": [5, 5, 5]})["part"]
        s.op({"op": "set_part", "id": "o1", "part": i, "cfg": {"wall_loops": v}})
    s.op({"op": "set_object", "id": "o1", "z": -3})
    pc = json.dumps(s.pcfg(s.obj("o1")))
    c = s.op({"op": "checkout", "id": "o1"})
    s.op({"op": "checkin", "id": "o1", "token": c["token"]})
    assert json.dumps(s.pcfg(s.obj("o1"))) == pc and abs(s.bbox(s.obj("o1"))[4] + 3) < 1e-6
    s.op({"op": "mix_add", "a": 1, "b": 2})
    s.op({"op": "set_ext", "id": "o1", "part": 0, "ext": 5})
    c = s.op({"op": "checkout", "id": "o1"})
    s.op({"op": "set_ext", "id": "o1", "ext": 1, "token": c["token"]})
    s.op({"op": "mix_del", "index": 0})
    refused(s, "uses filament 5, the project has 1 to 4", op="checkin", id="o1", token=c["token"])


# ---------- profiles, saved roles
def test_saved_profile_is_the_current_one_and_announced(new_session):
    s = new_session()
    got = []
    s.listeners.append(lambda t: got.append(json.loads(t)))
    s.op({"op": "set_global", "settings": {"wall_loops": 6, "wall_filament": 2}})
    s.profile_save("global", "Mine")
    assert s.profile_status() == ("Mine", True) and s.my_changes() == {"wall_filament": "2"}  # not part of a profile
    s.op({"op": "set_global", "settings": {"wall_loops": 7, "wall_filament": None}})
    assert s.profile_status() == ("Mine", True)
    s.profile_save("global", "Mine")
    assert s.profile_status() == ("Mine", False) and got[-1]["profiles_rev"] == 2
    s.profile_delete("global", "Mine")
    assert got[-1]["profiles_rev"] == 3
    assert session.Session(s.jobs, s.art).state()["profiles_rev"] == 3


def test_saving_keeps_a_modifier_object_that_touches_nothing(new_session):
    s = new_session()
    s.op({**BOX, "x": 50, "y": 50})
    s.op({**BOX, "x": 150, "y": 150})
    s.op({"op": "set_role", "id": "o2", "role": "support_blocker"})
    s.op({"op": "set_object_settings", "id": "o2", "settings": {"wall_loops": 4}})
    data = s.build()
    items = re.findall(rb'printable="(\d)"', zipfile.ZipFile(io.BytesIO(data)).read("3D/3dmodel.model"))
    assert items == [b"1", b"0"]  # Orca must not print it
    s.open(data, "p.3mf")
    a, b = s.st["objects"]
    assert "role" not in a and b["role"] == "support_blocker" and b["cfg"] == {"wall_loops": "4"}
    assert s.geos[b["gid"]]["parts"][0]["type"] == "normal_part"
    assert len(threemf.parse(s.build(plate=1))[0]["objects"]) == 1  # what is sliced
