"""The MCP tools against the real HTTP server (stand-in for Orca and the printer), and the protocol around them."""

import importlib
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def mcp(srv, monkeypatch):
    """mcp("tool", arg=...) -> its reply; .bad(...) -> the error text of a call that must fail"""
    sys.modules.pop("mcp_server", None)
    m = importlib.import_module("mcp_server")
    monkeypatch.setattr(m, "API", f"http://127.0.0.1:{srv.port}")
    monkeypatch.setattr(m, "WAIT", 0)

    def call(tool, **args):
        r = m.reply(json.dumps({"id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}))[
            "result"
        ]
        text = r["content"][0]["text"]
        call.failed = r["isError"]
        return json.loads(text) if text[0] in "[{" else text

    def bad(tool, **args):
        r = call(tool, **args)
        assert call.failed, r
        return r["error"]

    call.mod, call.bad = m, bad
    yield call
    sys.modules.pop("mcp_server", None)


# ---------- what is meant, not what Python makes of it
def test_the_text_false_never_means_yes(srv, moonraker, mcp):
    moonraker.files = {"f.gcode": 100}
    srv.box()
    srv.ok("/api/slice", {})
    for k in ("start", "overwrite", "stale_ok"):
        assert mcp.bad("send_to_printer", name="f", **{k: "false"}) == f'{k} must be boolean, not "false"'
        code, r = srv("/api/printer/send", {"name": "f", k: "false"})
        assert code == 400 and r["error"] == f"{k} must be true or false, not 'false'"
    assert not moonraker.sent
    assert mcp("send_to_printer", name="f") == {"exists": True, "file": "f.gcode"} and not mcp.failed
    assert mcp("send_to_printer", name="f", overwrite=True)["started"] is False
    assert mcp("send_to_printer", name="g", start=True)["started"] is True
    assert moonraker.sent == [("f.gcode", False), ("g.gcode", True)]


def test_the_text_false_in_edits(srv, mcp):
    srv.box()
    srv.ok("/api/op", {"op": "add_plate"})
    srv.box(2)
    mcp("save_project", name="x")
    mcp("new_project")
    srv.box()
    token = mcp("checkout_object", object="box")["token"]
    for tool, op in (
        (("arrange", {"all": "false"}), {"op": "arrange", "all": "false"}),
        (("release_object", {"object": "box", "force": "false"}), {"op": "release", "id": "box", "force": "false"}),
        (("save_project", {"name": "x", "overwrite": "false"}), None),
    ):
        assert "must be boolean" in mcp.bad(tool[0], **tool[1])
        code, r = srv("/api/op", op) if op else srv("/api/save", tool[1])
        assert code == 400 and "must be true or false" in r["error"]
    assert mcp("release_object", object="box", token=token)["ok"]


def test_a_wrong_argument_is_named_and_nothing_is_dropped(srv, mcp):
    srv.box()
    assert mcp.bad("delete_object") == "missing argument: object"
    assert mcp.bad("add_mix", a=1) == "missing argument: b"
    assert mcp.bad("delete_object", object="box", plate=2) == "delete_object has no argument 'plate', only object"
    assert mcp.bad("add_part", object="box", kind="blocker").startswith("kind must be one of modifier, negative")
    assert mcp.bad("map_colours", overrides=[1]) == "overrides must be object, not [1]"
    assert mcp("transform_object", object="box", x=50, y=None)["ok"]  # null = left out
    assert mcp.bad("set_settings", settings={"wall_loops": 3}, object="") == "object must not be empty"  # not global
    edits = srv.S.edits
    for tool, args, text in (
        ("transform_object", {"object": "box", "x": "left"}, "must be a number, not 'left'"),
        ("transform_object", {"object": "box", "rotation": [90]}, "rotation must be three numbers [x, y, z], not [90]"),
        ("transform_object", {"object": "box", "scale": ["a", None, 1]}, "scale must be a number, not 'a'"),
        ("add_primitive", {"size": [10, 10]}, "size must be three numbers"),
        ("add_primitive", {"size": [10, 0, 10]}, "every side must be more than 0 mm"),
        ("add_part", {"object": "box", "z": "low"}, "z must be a number, not 'low'"),
        ("add_mix", {"a": 1, "b": "red"}, "a filament of the mix must be a whole number, not 'red'"),
        ("add_mix", {"a": 1, "b": 2, "gradient": [90]}, "a gradient needs 2 filaments and [start, end]"),
        ("arrange", {"gap": "wide"}, "gap must be a number, not 'wide'"),
        ("arrange", {"plate": 0}, "plate 0 does not exist"),
        ("duplicate_object", {"object": "box", "count": 0}, "1 to 100 copies at a time, not 0"),
        ("duplicate_object", {"object": "box", "count": 5000}, "1 to 100 copies at a time, not 5000"),
    ):
        assert text in mcp.bad(tool, **args)
    assert srv.S.edits == edits
    region = {"object": "box", "filament": 2}
    for sel, text in (
        ({"box": {"min": [0, 0, None], "max": [9, 9, 9]}}, "box.min must be a number, not None"),
        ({"box": {"min": None, "max": [9, 9, 9]}}, "box.min must be three numbers [x, y, z], not None"),
        ({"box": {"min": [0, 0, 0]}}, "box needs exactly min, max"),
        ({"sphere": {}}, "sphere needs exactly center, radius"),
        ({"slab": {"normal": [1, 0], "d_min": 0, "d_max": 1}}, "slab.normal must be three numbers"),
        ({"facing": ["a", 0, 1]}, "facing must be a number, not 'a'"),
        ({"z_min": "low"}, "z_min must be a number, not 'low'"),
    ):
        assert text in mcp.bad("paint_region", **region, **sel)
        assert srv("/api/op", {"op": "paint_region", "id": "box", "filament": 2, **sel})[0] == 400
    assert mcp("paint_region", **region, box={"min": [0, 0, 0], "max": [300, 300, 300]})["ok"]


def test_a_malformed_colour_map_is_explained(srv, mcp):
    srv.box()
    edits = srv.S.edits
    for opt in (
        {"kind": "phys"},
        {"kind": "mix", "a": 1},
        {"ext": 1},
        "2",
        None,
        {"kind": "mix", "ids": 5},
        {"kind": "mix", "a": 2, "b": 2},
    ):
        e = mcp.bad("map_colours", source="project", overrides={"1": opt})
        assert "filament 1 can't be mapped to" in e and "{kind: 'phys', ext}" in e
    assert "must be a whole number" in mcp.bad("map_colours", source="project", overrides={"red": {}})
    assert srv.S.edits == edits
    assert mcp("map_colours", source="project", overrides={"1": {"kind": "phys", "ext": 3}})["ok"]
    assert srv.S.st["objects"][0]["ext"] == [3]


# ---------- the tools
def test_the_scene_shows_roles_locks_height_and_the_profile(srv, mcp):
    srv.box()
    srv.box()
    a, b = (o["id"] for o in mcp("get_scene")["objects"])
    srv.ok("/api/op", {"op": "set_role", "id": a, "role": "support_blocker"})
    mcp("transform_object", object=b, z=3, rotation=[90, 0, 0])
    mcp("checkout_object", object=b)
    mcp("apply_profile", name="0.12mm Standard")
    mcp("set_settings", settings={"wall_loops": 5})
    sc = mcp("get_scene")
    a, b = sc["objects"]
    assert a["role"] == "support_blocker" and "locked_by" not in a and a["z_bottom"] == 0 and a["rotation_deg"] == 0
    assert "role" not in b and b["locked_by"] == "MCP" and b["z_bottom"] == 3 and b["rotation_deg"] == [90, 0, 0]
    assert sc["profile"] == "0.12mm Standard" and sc["profile_modified"] and sc["my_changes"] == {"wall_loops": "5"}
    mcp("apply_profile", name="0.20mm Standard", keep=list(sc["my_changes"]))
    assert mcp("get_scene")["my_changes"] == {"wall_loops": "5"}


def test_a_search_with_many_hits_hides_nothing(mcp):
    for word, key in (("wall", "wall_loops"), ("speed", "travel_speed"), ("infill", "sparse_infill_density")):
        r = mcp("find_settings", query=word)
        assert len(r) == 26 and key in [x.get("key") for x in r[:25]] + r[25]["keys"]
        assert r[25]["more"].startswith(f"{len(r[25]['keys'])} more")
    assert mcp("find_settings", query="wall")[3]["level"] == "basic"
    assert mcp("find_settings", query="wall loops")[0]["key"] == "wall_loops"
    assert mcp("find_settings", query="supports")[0]["key"] == "enable_support"  # "Enable support" has no s
    assert mcp("find_settings", query="nonsense word") == "no setting matches 'nonsense word'"


def test_the_tower_of_every_plate_can_be_moved_but_not_off_the_bed(srv, mcp):
    for p in (1, 2):
        srv.ok("/api/op", {"op": "add_plate"}) if p > 1 else None
        for e in (1, 2):
            mcp("add_primitive", size=[10, 10, 10], filament=e, plate=p)
    one, _ = mcp("get_scene")["wipe_tower"]["plates"]
    assert mcp("set_wipe_tower", x=20, y=30, plate=2)["ok"]
    assert mcp("get_scene")["wipe_tower"]["plates"] == [one, [20, 30]]
    for x, y in ((-500, 30), (20, 5000), (0, 30)):  # at 0 the brim hangs off
        e = mcp.bad("set_wipe_tower", x=x, y=y, plate=2)
        assert e.startswith("the prime tower would stand off the bed: on plate 2 x can be 7 to ")
    mcp("set_wipe_tower", x=7, y=8, plate=2)  # right at the edge: the next edit doesn't send it to another corner
    mcp("set_settings", settings={"wall_loops": 3})
    assert mcp("get_scene")["wipe_tower"]["plates"] == [one, [7, 8]]
    mcp("set_wipe_tower", x=20, y=30, plate=2)
    assert "must be a number" in mcp.bad("set_wipe_tower", x="left", y=5)
    assert mcp("get_scene")["wipe_tower"]["plates"] == [one, [20, 30]]


def test_every_plate_is_sent_as_its_own_file(srv, moonraker, mcp):
    srv.box()
    mcp("save_project", name="duo")
    mcp("slice")
    assert mcp("send_to_printer")["file"] == "duo.gcode"
    mcp("add_plate")
    srv.box(2)
    mcp("slice")
    assert [mcp("send_to_printer", plate=p)["file"] for p in (1, 2)] == ["duo_plate1.gcode", "duo_plate2.gcode"]


def test_a_slice_is_waited_for_and_a_failed_plate_is_no_failure(srv, mcp, monkeypatch):
    real, limits = mcp.mod.urllib.request.urlopen, []
    monkeypatch.setattr(
        mcp.mod.urllib.request, "urlopen", lambda r, timeout: (limits.append(timeout), real(r, timeout=timeout))[1]
    )
    srv.box()
    srv.plan.write_text("sleep 0.5")
    first = srv.bg("/api/slice", {})
    srv.wait(lambda: srv.mod.PROC)
    assert mcp("slice")["joined"] and first()[1]["ok"] and limits == [None]
    mcp("get_scene")
    assert limits[-1] == 900
    monkeypatch.setattr(mcp.mod, "http", lambda *a: {"ok": True, "partial": True, "error": "plate 2: too tall"})
    assert mcp("slice")["partial"] and not mcp.failed


def test_a_slice_is_of_the_project_as_it_is_now(srv, mcp):
    """a change and then slice, while the user's slice runs: the reply was the user's old G-code"""
    srv.box()
    srv.plan.write_text("sleep 0.5")
    first = srv.bg("/api/slice", {})
    srv.wait(lambda: srv.mod.PROC)
    mcp("set_settings", settings={"wall_loops": 5})
    r = mcp("slice")
    old = first()[1]
    assert old["stale"] and r["ok"] and not r.get("stale") and "note" not in r and r["job"] != old["job"]
    # changed while its own slice runs: said, not sliced for ever
    r = []
    t = threading.Thread(target=lambda: r.append(mcp("slice", plate=1)))
    t.start()
    srv.wait(lambda: srv.mod.PROC)
    srv.box()
    t.join(20)
    assert r[0]["ok"] and r[0]["stale"] and "OLD G-code" in r[0]["note"]


def test_a_checkout_can_be_found_from_outside_the_container(srv, mcp):
    srv.box()
    r = mcp("checkout_object", object="box")
    assert srv.mod.JOBS / r["data_path"] == Path(r["path"]) and Path(r["path"]).is_file()
    Path(r["path"]).with_name("bad.3mf").write_text("no zip")
    e = mcp.bad("checkin_object", object="box", token=r["token"], path="session/checkout/bad.3mf")
    assert e.startswith("bad.3mf could not be read")
    assert mcp("checkin_object", object="box", token=r["token"], path=r["data_path"])["ok"]


# ---------- the printer
def test_a_file_without_metadata_is_not_overwritten_unasked(srv, moonraker, mcp):
    moonraker.files = {"old.gcode": None}
    srv.box()
    srv.ok("/api/slice", {})
    assert mcp("send_to_printer", name="old")["exists"] and not moonraker.sent


def test_the_time_left_is_that_of_the_file_being_printed(srv, moonraker, monkeypatch, tmp_path):
    pr, asked = srv.mod.printer, []
    real = pr._get
    monkeypatch.setattr(pr, "_get", lambda p, *a: (asked.append(p), real(p, *a))[1])
    moonraker.files = {"a.gcode": None}
    assert pr._remaining("a.gcode", 60, 0) is None  # the printer hasn't read the file yet
    moonraker.files = {"a.gcode": 7200}
    assert [pr._remaining("a.gcode", 60, 0) for _ in range(3)] == [7140] * 3 and len(asked) == 2
    (tmp_path / "g").write_text("G1")
    pr.upload(tmp_path / "g", "a.gcode")  # a new version
    moonraker.files = {"a.gcode": 36000}
    assert pr._remaining("a.gcode", 60, 0) == 35940
    pr.status()  # not printing any more
    assert not pr._est


# ---------- protocol, start, configuration
def test_a_bad_line_does_not_end_the_server():
    def call(params):
        return json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params})

    lines = [
        "{nope",
        "5",
        '[{"id": 1}]',
        call([1]),
        call(None),
        call({"name": "nope"}),
        call({"name": "undo", "arguments": [1]}),
    ]
    lines += [
        '{"id": 1, "method": "x/y"}',
        '{"id": 1, "method": "initialize"}',
        '{"method": "note"}',
        '{"id": 9, "method": "ping"}',
    ]
    r = subprocess.run(
        [sys.executable, "mcp_server.py"],
        cwd=ROOT,
        input="\n".join(lines).encode() + b"\n\xff\n",
        capture_output=True,
        check=True,
    )
    out = [json.loads(x) for x in r.stdout.splitlines()]
    codes = [x.get("error", {}).get("code") for x in out]
    assert codes == [-32700, -32600, -32600, -32600, -32602, -32602, -32602, -32601, None, None, -32700]
    assert out[5]["error"]["message"] == "unknown tool: nope" and out[9] == {"jsonrpc": "2.0", "id": 9, "result": {}}


def test_a_stopped_server_is_waited_for_and_only_started_when_allowed(srv, mcp, monkeypatch):
    m, started = mcp.mod, []
    with socket.socket() as s:  # a free port where nobody answers yet
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(m, "API", f"http://127.0.0.1:{port}")

    def start():
        started.append(port)
        h = srv.mod.ThreadingHTTPServer(("127.0.0.1", port), srv.mod.H)
        threading.Thread(target=h.serve_forever, args=(0.02,), daemon=True).start()
        started.append(h)

    monkeypatch.setattr(m, "start_server", start)
    assert "is not running: start it" in mcp.bad("get_scene") and not started
    monkeypatch.setattr(m, "WAIT", 10)
    threading.Timer(0.5, start).start()  # systemd brings it back
    assert "objects" in mcp("get_scene") and len(started) == 2
    started.pop().shutdown()
    monkeypatch.setattr(m, "WAIT", 0.5)
    started.clear()
    monkeypatch.setattr(m, "API", "http://localhost:1")
    assert "is not running" in mcp.bad("get_scene") and not started
    monkeypatch.setattr(m.config, "AUTOSTART", True)
    assert "is not running" in mcp.bad("get_scene") and started[:1] == [port]  # once, then it says so
    started.pop().shutdown()


def test_a_second_server_leaves_the_data_folder_alone(tmp_path):
    with socket.socket() as s:
        s.bind(("0.0.0.0", 0))
        s.listen()
        env = dict(os.environ, U1WEB_DATA=str(tmp_path / "d"), U1WEB_PORT=str(s.getsockname()[1]), U1_HOST="")
        r = subprocess.run(
            [sys.executable, "server.py"], cwd=ROOT, env=env, capture_output=True, timeout=20, check=False
        )
    assert r.returncode == 1 and b"can't listen on port" in r.stderr and not (tmp_path / "d" / "session").exists()


def test_the_example_env_file_works_with_its_lines_switched_on(tmp_path):
    shutil.copy(ROOT / "config.py", tmp_path)
    text = (ROOT / "deploy/env.example").read_text().replace("# U1WEB_", "U1WEB_")
    text += "U1WEB_ORCA_USER=me   # like older versions of the example\nU1WEB_ORCA_BIN='/opt/a #1/orca' # quoted\n"
    (tmp_path / ".env").write_text(text)
    env = {k: v for k, v in os.environ.items() if not k.startswith("U1")}
    show = "import config as c; print([c.ORCA_CONTAINER, c.DATA_IN_CONTAINER, c.ORCA_USER, c.ORCA_BIN, c.AUTOSTART])"
    r = subprocess.run([sys.executable, "-c", show], cwd=tmp_path, env=env, capture_output=True, text=True, check=True)
    assert r.stdout.strip() == "['orca-web', '/jobs', 'me', '/opt/a #1/orca', True]"
