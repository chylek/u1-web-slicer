"""Placement, plates, prime tower, modifier objects and rule/brush painting"""

import json
import math

import pytest

import gcodeprev
import paintree
import session
import threemf

BOX = {"op": "add_primitive", "shape": "box", "size": [20, 20, 20]}


def near(a, b, eps=1e-3):
    return all(abs(p - q) < eps for p, q in zip(a, b, strict=True))


def painted_area(s, oid, st, where=lambda c: True, part=0):
    """mm² of the leaves with filament st whose centre passes `where` (world coordinates)"""
    o, total = s.obj(oid), 0
    p, W = s.geos[o["gid"]]["parts"][part], s._world(o)
    for t, code in enumerate(p.get("paint") or []):
        for v, leaf in paintree.leaves(paintree.decode(code), tuple(W(p["verts"][i]) for i in p["tris"][t])):
            if leaf == st and where([sum(q[j] for q in v) / 3 for j in range(3)]):
                u, w = ([v[k][j] - v[0][j] for j in range(3)] for k in (1, 2))
                total += math.hypot(*(u[a] * w[b] - u[b] * w[a] for a, b in ((0, 1), (1, 2), (2, 0)))) / 2
    return total


def side_by_side(s, *exts, size=(20, 20, 20), **kw):
    return [
        s.op({**BOX, "size": list(size), "ext": e, "x": 40 + 40 * i, "y": 60, **kw})["id"] for i, e in enumerate(exts)
    ]


# ---------- prime tower
def test_every_edit_places_the_tower(new_session):
    """painting a 2nd colour used to leave the tower off, where it was, and out of the off-bed check"""
    s = new_session()
    s.op({**BOX, "size": [220, 220, 5]})
    w = lambda: s.st["wipe"]
    s.op({"op": "set_wipe", "x": 100, "y": 100})  # nobody needs it: under the object
    assert w()["need"] == [False] and w()["fps"] == [None]
    brush = {"op": "paint_brush", "id": "o1", "part": 0, "strokes": [{"center": s_top(s), "radius": 6}]}
    r = s.op({**brush, "filament": 2})
    assert w()["need"] == [True] and w()["enabled"] and len(w()["fps"][0]) == 4 and s.wipe_xy(1) != (100, 100), r
    for op in (
        {"op": "paint", "id": "o1", "part": 0, "set": {"3": [0]}},
        {"op": "paint_region", "id": "o1", "filament": 3, "facing": "up"},
        {"op": "add_part", "id": "o1", "kind": "part", "ext": 2},
    ):
        s.undo()
        assert w()["need"] == [False]
        s.op(op)
        assert w()["need"] == [True] and s.wipe_xy(1) != (100, 100), op


def s_top(s, oid="o1"):
    q = s.bbox(s.obj(oid))
    return [(q[0] + q[1]) / 2, (q[2] + q[3]) / 2, q[5]]


def test_need_follows_what_orca_prints(new_session):
    s = new_session()
    s.op({**BOX, "x": 60, "y": 60})
    need = lambda: s.st["wipe"]["need"][0]
    glob = lambda **kw: s.op({"op": "set_global", "settings": kw})
    glob(support_interface_filament="2")
    assert not need()  # supports are off
    glob(enable_support="1")
    assert need()
    glob(enable_prime_tower="0")
    assert not need()
    glob(enable_prime_tower="1", enable_support="0")
    s.op({"op": "set_object_settings", "id": "o1", "settings": {"raft_layers": "2"}})
    assert need()
    s.op({"op": "set_object_settings", "id": "o1", "settings": {"raft_layers": None}})
    for kind, tower in (("negative", False), ("support_blocker", False), ("modifier", True)):
        s.op({"op": "add_part", "id": "o1", "kind": kind, "ext": 3})
        assert need() == tower, kind
        s.undo()
    s.op({"op": "set_part", "id": "o1", "part": 0, "settings": {"sparse_infill_filament": "3"}})
    assert need()
    assert "custom_gcode_per_layer" in str(s.build(plate=1))  # Orca's CLI alone would leave the tower out
    s.undo()
    s.op({"op": "paint", "id": "o1", "part": 0, "set": {"2": list(range(12))}})
    assert not need()  # painted all over: filament 1 is not printed
    # a whole object as modifier counts where it lies in another one
    s.undo()
    s.op({**BOX, "size": [5, 5, 5], "ext": 4, "x": 60, "y": 60})
    s.op({"op": "set_role", "id": "o2", "role": "modifier_part"})
    assert need()
    s.op({"op": "set_object", "id": "o2", "x": 200})
    assert not need()
    s.op({"op": "set_role", "id": "o2", "role": "support_blocker"})
    s.op({"op": "set_object", "id": "o2", "x": 60})
    assert not need()
    # one object after the other, or a vase: no tower
    s.op({"op": "set_role", "id": "o2", "role": None})
    assert need()
    glob(print_sequence="by object")
    assert not need()
    glob(print_sequence=None, spiral_mode="1")
    assert not need()
    s.op({"op": "del", "id": "o2"})
    s.op({"op": "add_part", "id": "o1", "kind": "part", "ext": 2})
    glob(print_sequence="by object", spiral_mode="0")
    assert need()  # a single object gets one all the same


def tower_gcode(path, x, y, size, layers=3):
    """G-code of a square tower at x, y; at the end of each the nozzle loads again somewhere else"""
    out = []
    for i in range(layers):
        out += [f";Z:{0.2 * (i + 1):.1f}", ";HEIGHT:0.2", ";TYPE:Prime tower", f"G0 X{x} Y{y}"]
        out += [f"G1 X{x + a} Y{y + b} E1" for a, b in ((size, 0), (size, size), (0, size), (0, 0))]
        out += ["G0 X20 Y20", "G1 E.8 F1800", ";TYPE:Outer wall", "G1 X30 Y20 E1"]
    path.write_text("\n".join(out) + "\n")
    return path


def test_tower_size_is_measured_per_plate(new_session, tmp_path):
    s = new_session()
    side_by_side(s, 1, 2, 3, 4)
    s.op({"op": "add_plate"})
    side_by_side(s, 1, 2, plate=2)
    guess = [list(f) for f in s.st["wipe"]["fps"]]
    assert guess[0][1] > guess[1][1] + 5  # more filaments, bigger tower
    for p, size in ((1, 47), (2, 33)):
        s.build(plate=p)
        x, y = s.wipe_xy(p)
        g = tower_gcode(tmp_path / "plate_1.gcode", x, y, size)
        assert gcodeprev.parse(g)[0]["tower"] == [x, x + size, y, y + size]  # thin print, no load moves in it
        assert not s.after_slice({"ok": True}, g, store=False, plate=p)
    assert near(s.st["wipe"]["fps"][0], [0, 47, 0, 47]) and near(s.st["wipe"]["fps"][1], [0, 33, 0, 33])
    s.op({"op": "set_ext", "id": "o5", "ext": 3})  # the same number of filaments: still true
    assert near(s.st["wipe"]["fps"][1], [0, 33, 0, 33])
    s.op({"op": "set_plate", "id": "o4", "plate": 2})  # filament 4 goes to plate 2
    assert s.st["wipe"]["fps"][0] != [0, 47, 0, 47] and s.st["wipe"]["fps"][1][1] > 40
    s.op({"op": "del_plate", "plate": 1})
    assert len(s.st["wipe"]["fps"]) == 1


def test_tower_moved_or_project_changed_during_a_slice(new_session, tmp_path):
    s = new_session()
    side_by_side(s, 1, 2)
    s.op({"op": "set_wipe", "x": 200, "y": 200})
    s.build(plate=1)
    g = tower_gcode(tmp_path / "plate_1.gcode", 200, 200, 33)
    s.op({"op": "set_wipe", "x": 60, "y": 150})
    assert not s.after_slice({"ok": True}, g, store=False, plate=1)
    assert s.wipe_xy(1) == (60, 150) and near(s.st["wipe"]["fps"][0], [0, 33, 0, 33])  # as it was sliced
    s.build(plate=1)
    s.new()
    was = s.state()["wipe"]
    s.after_slice({"ok": True}, tower_gcode(tmp_path / "plate_1.gcode", 250, 250, 33), store=False, plate=1)
    assert s.state()["wipe"] == was


def test_collision_makes_the_next_guess_bigger(new_session):
    s = new_session()
    a, _ = side_by_side(s, 1, 2)
    s.op({"op": "set_wipe", "x": 200, "y": 200})
    f = s.st["wipe"]["fps"][0]
    assert s.tower_hit(1) == [] and s.st["wipe"]["fps"][0][1] > 1.15 * f[1]
    s.op({"op": "set_wipe", "x": 40, "y": 60})  # that explains it
    f = s.st["wipe"]["fps"][0]
    assert s.tower_hit(1) == ["Box", "Box"] and s.st["wipe"]["fps"][0] == f and a


def test_tower_warning_comes_once_and_beside_the_answer(new_session):
    s = new_session()
    s.op({**BOX, "size": [262, 262, 5]})
    r = s.op({"op": "add_part", "id": "o1", "kind": "modifier", "ext": 2})
    assert r["msg"].startswith("Modifier added") and "doesn't fit" in r["msg"] and r["part"] == 1
    r = s.op({"op": "mix_add", "a": 1, "b": 2})
    assert r["msg"] == "mix added as filament 5" and r["id"] == 5


def test_state_from_before_keeps_the_measured_tower(new_session):
    s = new_session()
    side_by_side(s, 1, 2)
    s.op({"op": "set_wipe", "x": 200, "y": 200})
    for k in ("fps", "seen", "stuck"):
        s.st["wipe"].pop(k, None)
    s.st["wipe"]["fp"] = [-5, 34, -5, 34]
    (s.dir / "state.json").write_text(json.dumps(s.st))
    s = session.Session(s.jobs, s.art)
    assert s.state()["wipe"]["fps"] == [[-5, 34, -5, 34]] and s.summary()["wipe_tower"]["needed"] == [True]
    s.op({"op": "set_ext", "id": "o1", "ext": 3})
    assert s.st["wipe"]["fps"] == [[-5, 34, -5, 34]] and s.wipe_xy(1) == (200, 200)


# ---------- plates and placement
def test_every_copy_gets_its_own_free_spot(new_session):
    s = new_session()
    s.op({**BOX, "x": 255, "y": 60})  # at the right edge
    for _ in range(3):
        r = s.op({"op": "dup", "id": "o1", "arrange": False})
        assert not r["off_bed"] and r["msg"] is None
    s.op({"op": "dup", "id": "o1", "count": 3, "arrange": False})
    assert len(s.st["objects"]) == 7 and not s.overlaps() and not s.off_bed()
    q = s.bbox(s.obj("o2"))
    assert abs(q[0] - 245) < 60 and abs(q[2] - 50) < 60  # near the original
    for n in (0.5, 101, -1):
        with pytest.raises(ValueError):
            s.op({"op": "dup", "id": "o1", "count": n})


def test_no_free_space_is_said(new_session):
    s = new_session()
    s.op({**BOX, "size": [250, 250, 5]})
    assert "no free space for Box on plate 1" in s.op(BOX)["msg"]
    assert "no free space" in s.op({"op": "dup", "id": "o1", "arrange": False})["msg"]
    s.op({"op": "add_plate"})
    s.op({**BOX, "size": [200, 200, 5], "plate": 2})
    assert "on plate 2" in s.op({"op": "set_plate", "id": "o1", "plate": 2})["msg"]
    s.op({"op": "add_plate"})
    assert "no free" not in s.op({**BOX, "size": [270, 270, 5], "plate": 3})["msg"]  # as big as the bed, alone on it


def test_modifier_objects_travel_with_their_object(new_session):
    s = new_session()
    s.op({**BOX, "x": 60, "y": 60})
    s.op({**BOX, "size": [5, 5, 30], "x": 65, "y": 55})
    s.op({"op": "set_role", "id": "o2", "role": "negative_part"})
    for op in ({"op": "set_plate", "id": "o1", "plate": 2}, {"op": "move", "id": "o1", "plate": 1}):
        if op["op"] == "move":
            op["m"] = [*s.obj("o1")["m"][:9], 100, 100, 0]
        s.op(op)
        a, b = s.bbox(s.obj("o1")), s.bbox(s.obj("o2"))
        assert s.obj("o2")["plate"] == op["plate"] and near((b[0] - a[0], b[2] - a[2]), (12.5, 2.5)), op
    # a copy, the pieces of a split and a part taken out of it act the same way
    s.op({"op": "dup", "id": "o2", "arrange": False})
    assert s.st["objects"][-1]["role"] == "negative_part"
    s.op({"op": "add_part", "id": "o2", "kind": "part", "size": [2, 2, 2], "z": 40})
    s.op({"op": "extract_part", "id": "o2", "part": 1})
    assert s.st["objects"][-1]["role"] == "negative_part" and s.bbox(s.st["objects"][-1])[4] == 40
    s.undo()
    s.op({"op": "split", "id": "o2"})
    assert [o.get("role") for o in s.st["objects"]].count("negative_part") == 3


def test_copies_of_an_object_have_its_modifier_objects(new_session):
    s = new_session()
    s.op({**BOX, "x": 60, "y": 60})
    s.op({**BOX, "size": [5, 5, 30], "x": 65, "y": 55})
    s.op({"op": "set_role", "id": "o2", "role": "negative_part"})
    s.op({**BOX, "x": 100, "y": 60})  # has no hole
    for arrange in (False, True):
        s.op({"op": "dup", "id": "o1", "count": 2, "arrange": arrange})
        boxes = [(s.bbox(o), s.bbox(h)) for h in s.st["objects"] if h.get("role") for o in s._inside(h, s._printed())]
        assert len(boxes) == (3 if not arrange else 5) and not s.overlaps() and not s.off_bed()
        assert all(near((h[0] - o[0], h[2] - o[2]), (12.5, 2.5)) for o, h in boxes)
    assert len(s.st["objects"]) == 11
    s.op({"op": "dup", "id": "o2", "arrange": False})  # the hole alone
    assert len(s.st["objects"]) == 12


def test_arrange_leaves_room_for_the_tower_of_a_modifier_object(new_session):
    s = new_session()
    for i in range(4):
        s.op({**BOX, "size": [115, 115, 5], "x": 66 + 130 * (i % 2), "y": 66 + 130 * (i // 2)})
    s.op({**BOX, "size": [30, 30, 30], "ext": 2, "x": 60, "y": 60})
    s.op({"op": "set_role", "id": "o5", "role": "modifier_part"})
    r = s.op({"op": "arrange"})
    assert s.nplates() == 2 and "doesn't fit" not in (r["msg"] or "")


def test_arrange_without_objects(new_session):
    s = new_session()
    side_by_side(s, 1, 2)
    for i in ("o1", "o2"):
        s.op({"op": "del", "id": i})
    assert s.op({"op": "arrange"})["msg"] == "nothing to arrange" and s.nplates() == 1


def test_position_and_plate_of_a_new_object(new_session, project):
    s = new_session()
    b, mid = s.st["bed"], lambda i: [sum(s.bbox(s.obj(i))[a : a + 2]) / 2 for a in (0, 2)]
    c = [(b["x0"] + b["x1"]) / 2, (b["y0"] + b["y1"]) / 2]
    s.op({**BOX, "x": 100, "y": None})
    s.op({**BOX, "y": 30})
    assert near(mid("o1"), [100, c[1]]) and near(mid("o2"), [c[0], 30])
    s.op({**BOX, "plate": 2})
    assert s.obj("o3")["plate"] == 2 and s.nplates() == 2
    s.op({"op": "set_object", "id": "o1", "x": 50, "y": 50})
    ids = s.add(project, "p.3mf", 3)
    assert {s.obj(i)["plate"] for i in ids} == {3} and s.add_msg.startswith("colours: ")
    assert near(mid("o1"), [50, 50])  # plate 1 was not touched
    with pytest.raises(ValueError, match="plate 9 does not exist"):
        s.add(project, "p.3mf", 9)
    s.new()
    s.add(project, "p.3mf", 2)  # plate 1 is empty and goes away
    assert s.nplates() == 1 and "added on plate 1" in s.add_msg


def test_mirrored_and_skewed_objects_stay_as_they_are(new_session):
    s = new_session()
    s.op({**BOX, "size": [40, 20, 5]})
    o = s.obj("o1")
    dot = lambda a, b: sum(p * q for p, q in zip(a, b, strict=True))

    def shape(m):  # angles between the axes and which way round they are: what neither a turn nor a scale changes
        x, y, z = ([v / math.hypot(*m[i : i + 3]) for v in m[i : i + 3]] for i in (0, 3, 6))
        return (
            dot(x, y),
            dot(y, z),
            dot(z, x),
            dot([x[1] * y[2] - x[2] * y[1], x[2] * y[0] - x[0] * y[2]], z[:2]) + (x[0] * y[1] - x[1] * y[0]) * z[2],
        )

    mirrored, skewed = [-1, 0, 0, 0, 1, 0, 0, 0, 1], [1, 1, 0, -0.5, 1, 0, 0, 0, 1]
    for start in (mirrored, skewed):
        o["m"][:9] = start
        s.op({"op": "set_object", "id": "o1", "x": 100, "z": 3})
        assert o["m"][:9] == start
        s.op({"op": "set_object", "id": "o1", "rot": [None, None, 30]})
        s.op({"op": "set_object", "id": "o1", "rot": [20, 10, 50], "scale": 200})
        assert near(shape(o["m"]), shape(start)) and near(s.decompose(o)[0], [20, 10, 50])
        assert near([abs(v) for v in s.decompose(o)[1]], [2, 2, 2])
    o["m"][:9] = [1, 0, 0, 0, 1, 0, 0, 0, 1]
    s.op({"op": "set_object", "id": "o1", "scale": [-100, None, None]})
    assert o["m"][0] == -1 and s.summary()["objects"][0]["scale_pct"] == [-100, 100, 100]
    for bad in (0, -50, [100, 0, 100]):
        with pytest.raises(ValueError, match="scale"):
            s.op({"op": "set_object", "id": "o1", "scale": bad})


def test_what_can_not_be_printed_where_it_is(new_session):
    s = new_session()
    side_by_side(s, 1, 1, 1, 1)
    s.op({"op": "set_object", "id": "o1", "x": -40, "name": "Aside"})
    s.op({"op": "set_object", "id": "o2", "z": -20, "name": "Sunk"})
    s.op({"op": "set_object", "id": "o3", "scale": [100, 100, 1375], "name": "Tall"})
    r = s.op({"op": "set_object", "id": "o4", "z": -5})  # partly below the bed is fine
    assert r["off_bed"] == ["Aside", "Sunk", "Tall"]
    why = dict(s.unprintable(1))
    assert "outside the bed" in why["Aside"] and "below the bed" in why["Sunk"] and "275.0 mm" in why["Tall"]
    for i in ("o1", "o2", "o3"):
        s.op({"op": "set_role", "id": i, "role": "support_blocker"})
    assert not s.unprintable()


def test_overlaps_ignore_modifier_objects_and_other_plates(new_session):
    s = new_session()
    s.op({**BOX, "x": 60, "y": 60})
    s.op({**BOX, "size": [5, 5, 5], "x": 60, "y": 60})
    assert s.overlaps(1) == [("Box", "Box")] and not s.overlaps(2)
    s.op({"op": "set_role", "id": "o2", "role": "negative_part"})
    assert not s.overlaps()


# ---------- parts
def test_split_gives_a_hole_to_the_piece_it_cuts(new_session):
    s = new_session()
    s.op({**BOX, "size": [10, 10, 10], "x": 40, "y": 60})
    s.op({"op": "add_part", "id": "o1", "kind": "part", "size": [30, 30, 10], "x": 90, "y": 60, "z": 0})
    s.op({"op": "add_part", "id": "o1", "kind": "negative", "size": [5, 5, 20], "x": 90, "y": 60, "z": 0})
    s.op({"op": "add_part", "id": "o1", "kind": "modifier", "size": [100, 50, 20], "x": 70, "y": 60, "z": 0})
    s.op({"op": "add_part", "id": "o1", "kind": "support_blocker", "size": [5, 5, 5], "x": 90, "y": 200, "z": 0})
    s.op({"op": "split", "id": "o1"})
    kinds = {
        round(s.bbox(o)[1] - s.bbox(o)[0]): [p["type"] for p in s.geos[o["gid"]]["parts"]] for o in s.st["objects"]
    }
    assert kinds == {
        10: ["normal_part", "modifier_part"],
        30: ["normal_part", "negative_part", "modifier_part", "support_blocker"],
    }


def test_the_rest_comes_down_when_its_base_leaves(new_session):
    s = new_session()
    s.op({**BOX, "size": [30, 30, 10], "x": 60, "y": 60})
    s.op({"op": "add_part", "id": "o1", "kind": "part", "size": [10, 10, 10], "x": 60, "y": 60, "z": 10})
    r = s.op({"op": "extract_part", "id": "o1", "part": 0})
    assert "it overlaps Box" in r["msg"] and [s.bbox(o)[4] for o in s.st["objects"]] == [0, 0]
    s.undo()
    s.op({"op": "set_object", "id": "o1", "z": 5})  # held up on purpose
    s.op({"op": "extract_part", "id": "o1", "part": 0})
    assert abs(s.bbox(s.obj("o1"))[4] - 15) < 1e-6


def test_a_part_that_leaves_takes_its_hole_along(new_session):
    s = new_session()
    s.op({**BOX, "size": [30, 30, 10], "x": 60, "y": 60, "ext": 2})
    s.op({"op": "add_part", "id": "o1", "kind": "negative", "size": [5, 5, 10], "x": 60, "y": 60, "z": 0, "ext": 1})
    s.op({"op": "add_part", "id": "o1", "kind": "part", "size": [10, 10, 10], "x": 60, "y": 60, "z": 10, "ext": 3})
    s.op({"op": "add_part", "id": "o1", "kind": "modifier", "size": [8, 8, 20], "x": 60, "y": 60, "z": 0, "ext": 4})
    s.op({"op": "set_part", "id": "o1", "part": 3, "settings": {"wall_loops": 5}})
    s.op({"op": "add_part", "id": "o1", "kind": "support_blocker", "size": [5, 5, 5], "x": 90, "y": 200, "z": 0})
    look = lambda o: [
        (p.get("type", "normal_part"), e, c) for p, e, c in zip(s.geos[o["gid"]]["parts"], o["ext"], s.pcfg(o))
    ]
    before, hole, zone = look(s.obj("o1")), ("negative_part", 1, {}), ("modifier_part", 4, {"wall_loops": "5"})
    s.op({"op": "extract_part", "id": "o1", "part": 0})
    assert look(s.obj("o2")) == [("normal_part", 2, {}), hole, zone]
    assert look(s.obj("o1")) == [("normal_part", 3, {}), zone, ("support_blocker", 2, {})]
    s.undo()
    assert look(s.obj("o1")) == before
    s.op({**BOX, "x": 200, "y": 200})
    s.op({"op": "extract_part", "id": "o1", "part": 0, "into": s.st["objects"][-1]["id"]})
    assert look(s.st["objects"][-1]) == [("normal_part", 1, {}), ("normal_part", 2, {}), hole, zone]


def test_grouping_keeps_holes_settings_and_roles(new_session):
    s = new_session()
    s.op({**BOX, "size": [40, 40, 20], "x": 60, "y": 60})
    s.op({**BOX, "size": [20, 20, 10], "x": 60, "y": 60, "name": "Hat"})
    s.op({"op": "add_part", "id": "o2", "kind": "negative", "size": [5, 5, 30], "x": 60, "y": 60, "z": 0})
    cfg = {"sparse_infill_density": "100%", "wall_loops": "4", "enable_support": "1", "wall_filament": "3"}
    s.op({"op": "set_object_settings", "id": "o2", "settings": cfg})
    s.op({"op": "set_part", "id": "o2", "part": 0, "settings": {"wall_loops": "6"}})
    s.op({"op": "set_object", "id": "o2", "z": 20})
    r = s.op({"op": "merge_object", "id": "o1", "src": "o2"})
    assert r["msg"].startswith("Hat merged into Box; its own Enable support no longer"), r
    o = s.obj("o1")
    parts = s.geos[o["gid"]]["parts"]
    assert [p["type"] for p in parts] == ["normal_part", "normal_part", "negative_part"]
    assert s.pcfg(o)[1:] == [{"sparse_infill_density": "100%", "wall_loops": "6"}, {}]
    assert not s.st["wipe"]["need"][0]  # wall_filament did nothing on the object, so it must not start to now
    s.op({**BOX, "size": [5, 5, 30], "x": 70, "y": 70, "name": "Hole"})
    s.op({"op": "set_role", "id": "o3", "role": "negative_part"})
    with pytest.raises(ValueError, match="Hole acts as a negative volume"):
        s.op({"op": "merge_object", "id": "o3", "src": "o1"})
    r = s.op({"op": "merge_object", "id": "o1", "src": "o3"})
    assert "as a negative volume" in r["msg"]
    assert s.geos[o["gid"]]["parts"][-1]["type"] == "negative_part"


def test_only_printed_objects_are_merged_before_slicing(new_session):
    s = new_session()
    s.op({**BOX, "size": [40, 40, 20], "x": 60, "y": 60, "name": "Body"})
    s.op({**BOX, "size": [10, 10, 5], "x": 60, "y": 60, "name": "Cavity"})
    s.op({"op": "set_role", "id": "o2", "role": "negative_part"})
    s.op({"op": "set_object", "id": "o2", "z": 8})
    merge = lambda: s.op({"op": "merge_floating", "plates": [1]})["merged"]
    n = len(s.history(100))
    assert merge() == [] and len(s.history(100)) == n
    for i, (name, z) in enumerate((("Hat", 20), ("Bobble", 40)), 3):
        s.op({**BOX, "x": 60, "y": 60, "name": name})
        s.op({"op": "set_object", "id": f"o{i}", "z": z})
    assert merge() == [
        "Hat (20.0 mm above the bed) merged into Body",
        "Bobble (40.0 mm above the bed) merged into Body",
    ]
    assert [o["name"] for o in s.st["objects"]] == ["Body", "Cavity"] and s.obj("o2")["role"] == "negative_part"
    s.undo()  # one step
    assert len(s.st["objects"]) == 4
    s.op({**BOX, "x": 200, "y": 60, "name": "Balloon"})
    s.op({"op": "set_object", "id": "o5", "z": 3})
    s.op({**BOX, "x": 200, "y": 60, "plate": 2})
    with pytest.raises(ValueError, match=r"Floating above the bed: Balloon \(3.0 mm\)"):  # plate 2 doesn't hold it
        s.op({"op": "merge_floating", "plates": [1, 2]})
    assert len(s.st["objects"]) == 6  # nothing was merged


def test_modifier_objects_are_not_in_the_thumbnail(new_session):
    s = new_session()
    side_by_side(s, 1, 2)
    assert len(s.thumb_tris(1)) == 24
    s.op({"op": "set_role", "id": "o2", "role": "support_blocker"})
    assert len(s.thumb_tris(1)) == 12


# ---------- painting
def test_brush_stays_on_the_touched_surface(new_session):
    s = new_session()
    s.op({**BOX, "size": [40, 40, 2], "x": 60, "y": 60})
    c = [60, 60, 2]
    stroke = lambda *cs, r=4: {
        "op": "paint_brush", "id": "o1", "part": 0, "filament": 2, "strokes": [{"center": x, "radius": r} for x in cs]
    }  # fmt: skip
    s.op(stroke(c, [64, 60, 2]))
    top, below = painted_area(s, "o1", 2, lambda c: c[2] > 1.99), painted_area(s, "o1", 2, lambda c: c[2] < 1)
    assert below == 0 and abs(top - 82) < 5  # two discs of 4 mm, 4 mm apart
    n = len(s.history(100))
    r = s.op(stroke(c))
    assert r["gid"] == s.obj("o1")["gid"] and len(s.history(100)) == n  # nothing new: no undo step
    s.op(stroke([79.9, 60, 1], r=3))  # the edge: reaches round it, as far as the surface goes on
    assert painted_area(s, "o1", 2, lambda c: c[0] > 79.9) > 5


def test_painting_a_stretched_or_turned_object(new_session):
    s = new_session()
    s.op({**BOX, "size": [30, 60, 20]})
    s.op({"op": "set_object", "id": "o1", "scale": [200, 100, 100], "rot": [0, 0, 25], "x": 130, "y": 130})
    brush = {"op": "paint_brush", "id": "o1", "part": 0, "filament": 2, "detail": 0.4}
    s.op({**brush, "strokes": [{"center": [130, 130, 20], "radius": 6}]})
    far = lambda c: math.dist(c[:2], (130, 130))
    assert abs(painted_area(s, "o1", 2) - math.pi * 36) < 4 and not painted_area(s, "o1", 2, lambda c: far(c) > 6.3)
    s.op({"op": "paint_region", "id": "o1", "filament": 3, "x_min": 130, "detail": 1})
    all_ = painted_area(s, "o1", 3) + painted_area(s, "o1", 2)
    assert not painted_area(s, "o1", 3, lambda c: c[0] < 129.5) and all_ > 0.45 * 2 * (60 * 60 + 120 * 20)
    # normals: a steep wall of a stretched ball is no top
    s.op({**BOX, "shape": "sphere", "x": 40, "y": 40})
    s.op({"op": "set_object", "id": "o2", "scale": [100, 100, 400]})
    s.op({"op": "paint_region", "id": "o2", "filament": 2, "facing": "up"})
    o = s.obj("o2")
    p, W, steep = s.geos[o["gid"]]["parts"][0], s._world(o), []
    for t, code in enumerate(p["paint"]):
        if code:
            v = [W(p["verts"][i]) for i in p["tris"][t]]
            u, w = ([v[k][j] - v[0][j] for j in range(3)] for k in (1, 2))
            n = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]]
            steep.append(math.degrees(math.acos(n[2] / math.hypot(*n))))
    assert steep and max(steep) < 45.1
    s.op({**BOX, "x": 220, "y": 40})  # mirrored: up is still up
    s.op({"op": "set_object", "id": "o3", "scale": [-100, 100, 100]})
    s.op({"op": "paint_region", "id": "o3", "filament": 2, "facing": "up"})
    assert abs(painted_area(s, "o3", 2, lambda c: c[2] > 19.9) - 400) < 1 and painted_area(s, "o3", 2) < 401


def test_paint_region_answers(new_session):
    s = new_session()
    s.op(BOX)
    # side walls that lean 30 degrees
    m = s.obj("o1")["m"]
    s.op({"op": "move", "id": "o1", "m": [1, 0, 0, 0, 1, 0, 0, math.tan(math.pi / 6), 1, *m[9:]]})
    side = {"op": "paint_region", "id": "o1", "filament": 2, "facing": "side"}
    assert s.op({**side, "max_angle": 20})["msg"].startswith("painted 4 ")
    assert s.op(side)["msg"].startswith("painted 4 ")  # the two leaning walls, up to 45 degrees
    n = len(s.history(100))
    assert "has filament 2 already" in s.op(side)["msg"] and len(s.history(100)) == n
    assert "isn't painted" in s.op({**side, "facing": "up", "filament": 0})["msg"]
    with pytest.raises(ValueError, match="no triangles match"):
        s.op({**side, "z_min": 500})
    with pytest.raises(ValueError, match="facing must be side, up, "):
        s.op({**side, "facing": "top"})
    with pytest.raises(ValueError, match="needs a direction"):  # it was the whole object
        s.op({**side, "slab": {"normal": [0, 0, 0], "d_min": 0, "d_max": 5}})


def test_modifier_volume_is_a_region_in_a_turned_object(new_session):
    s = new_session()
    s.op({**BOX, "size": [60, 60, 10], "x": 130, "y": 130})
    s.op({"op": "add_part", "id": "o1", "kind": "modifier", "size": [30, 10, 30], "x": 130, "y": 130, "z": 5})
    s.op({"op": "set_object", "id": "o1", "rot": 45})
    s.op({"op": "paint_region", "id": "o1", "part": 0, "filament": 2, "inside_part": 1, "facing": "up", "detail": 0.3})
    assert abs(painted_area(s, "o1", 2) - 300) < 10


def test_part_settings_are_known():
    assert "wall_loops" in threemf.PART_SETTINGS and "enable_support" not in threemf.PART_SETTINGS
    assert threemf.PART_SETTINGS < threemf.OBJ_SETTINGS


def test_a_collision_of_a_closed_project_leaves_the_open_one_alone(new_session):
    s = new_session()
    for e in (1, 2):
        s.op({"op": "add_primitive", "size": [20, 20, 20], "ext": e})
    s.build(plate=1)
    before = json.dumps(s.st["wipe"])
    s._sliced[1] = ("another project", *s._sliced[1][1:])
    assert s.tower_hit(1) == [] and json.dumps(s.st["wipe"]) == before
