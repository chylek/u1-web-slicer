"""The HTTP server with a stand-in for the Orca CLI: what gets sliced, reused, marked stale, aborted and cleaned up, and
that every request gets a readable JSON reply."""

import http.client
import importlib
import io
import json
import socket
import sys
import threading
import time
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from test_colour_3mf import foreign

import threemf

ORCA = """#!{python}
# FAKE: "sleep s", "say text" (a log line) or "fail"
import pathlib, sys, time
out = pathlib.Path(sys.argv[sys.argv.index("--outputdir") + 1])
for ln in pathlib.Path({plan!r}).read_text().splitlines():
    k, _, v = ln.partition(" ")
    if k == "sleep":
        time.sleep(float(v))
    elif k == "say":
        print(v, flush=True)
    elif k == "fail":
        sys.exit(1)
g = ";TYPE:Outer wall\\n;Z:0.2\\n;HEIGHT:0.2\\nG1 Z0.2\\nG1 X10 Y10 F600\\nG1 X20 Y10 E1\\nG1 X20 Y20 E1\\n"
(out / "plate_1.gcode").write_text("M83\\n" + g + "; estimated printing time (normal mode) = 1m 0s\\n")
"""


class Client:
    """the server module + requests to it"""

    def __init__(self, server, port, plan):
        self.mod, self.S, self.port, self.plan = server, server.S, port, plan

    def raw(self, path, body=None, **head):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request("GET" if body is None else "POST", path, body, head)
        r = c.getresponse()
        return r.status, r.read(), r

    def __call__(self, path, body=None, **head):
        code, b, _ = self.raw(path, body if body is None or isinstance(body, bytes) else json.dumps(body), **head)
        return code, json.loads(b)

    def ok(self, path, body=None):
        code, r = self(path, body)
        assert code == 200, r
        return r

    def box(self, plate=1):
        return self.ok("/api/op", {"op": "add_primitive", "shape": "box", "size": [10, 10, 10], "plate": plate})

    def bg(self, path, body):
        """run a request in the background -> function that waits for its reply"""
        out = []
        t = threading.Thread(target=lambda: out.append(self(path, body)))
        t.start()
        return lambda: (t.join(20), out[0])[1]

    def wait(self, cond, what="condition"):
        end = time.time() + 10
        while not cond():
            assert time.time() < end, f"timeout: {what}"
            time.sleep(0.01)


@pytest.fixture
def srv(tmp_path, monkeypatch):
    plan, orca = tmp_path / "plan", tmp_path / "orca"
    plan.write_text("")
    orca.write_text(ORCA.format(python=sys.executable, plan=str(plan)))
    orca.chmod(0o755)
    monkeypatch.setenv("U1WEB_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("U1WEB_MODELS", str(tmp_path / "models"))
    monkeypatch.setenv("U1WEB_ORCA_BIN", str(orca))
    monkeypatch.setenv("U1WEB_ORCA_CONTAINER", "")
    monkeypatch.setenv("U1_HOST", "")
    mods = ("config", "printer", "server")
    for m in mods:
        sys.modules.pop(m, None)
    server = importlib.import_module("server")
    h = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
    threading.Thread(target=h.serve_forever, args=(0.02,), daemon=True).start()
    try:
        yield Client(server, h.server_port, plan)
    finally:
        server.stop_slice()
        h.shutdown()
        h.server_close()
        for m in mods:
            sys.modules.pop(m, None)


# ---------- slicing
def test_slice_runs_only_the_plates_that_need_it(srv):
    srv.box()
    srv.ok("/api/op", {"op": "add_plate"})
    srv.box(2)
    a = srv.ok("/api/slice", {"plate": 2})
    assert [x["plate"] for x in a["plates"]] == [2]
    b = srv.ok("/api/slice", {})  # plate 1 is missing in the result: not "nothing changed"
    assert not b.get("reused") and [x["plate"] for x in b["plates"]] == [1, 2] and not b["partial"]
    assert b["plates"][1]["job"] == a["job"]  # plate 2 was still good
    assert srv.ok("/api/slice", {})["reused"]
    # a plate that is empty or does not exist: refused, the finished slice stays
    srv.ok("/api/op", {"op": "add_plate"})
    before = srv.S.st["result"]
    assert srv("/api/slice", {"plate": 3}) == (400, {"error": "plate 3 is empty"})
    assert srv("/api/slice", {"plate": 9}) == (400, {"error": "plate 9 does not exist"})
    assert srv.S.st["result"] == before


def test_second_slice_request_joins_the_running_one(srv):
    srv.box()
    srv.plan.write_text("sleep 0.6")
    first = srv.bg("/api/slice", {})
    srv.wait(lambda: srv.mod.PROC)
    code, r = srv("/api/slice", {})
    assert code == 200 and r["ok"] and r["joined"] and r["job"] == first()[1]["job"]
    assert len(list(srv.mod.JOBS.glob("*/in.3mf"))) == 1 and not srv.S.slicing


def test_two_requests_behind_a_slow_edit_slice_once(srv):
    srv.box()
    with srv.S.lock:
        both = [srv.bg("/api/slice", {}) for _ in range(2)]
        time.sleep(0.2)
    assert all(b()[1]["ok"] for b in both)
    assert len(list(srv.mod.JOBS.glob("*/in.3mf"))) == 1


def test_edit_while_the_preview_is_made_marks_the_result_stale(srv, monkeypatch):
    srv.box()
    real, edit = srv.mod.sessmod.gcodeprev.parse, []

    def parse(g):  # the edit arrives here and must neither wait for the parser nor get lost
        edit.append(srv("/api/op", {"op": "set_global", "settings": {"wall_loops": "3"}})[0])
        return real(g)

    monkeypatch.setattr(srv.mod.sessmod.gcodeprev, "parse", parse)
    assert srv.ok("/api/slice", {})["stale"] and edit == [200]
    monkeypatch.setattr(srv.mod.sessmod.gcodeprev, "parse", real)
    assert not srv.ok("/api/slice", {}).get("reused")


def test_save_and_gap_during_a_slice_keep_it_valid(srv):
    srv.box()
    srv.plan.write_text("sleep 0.5")
    done = srv.bg("/api/slice", {})
    srv.wait(lambda: srv.mod.PROC)
    srv.ok("/api/save", {"name": "x"})
    srv.ok("/api/op", {"op": "set_gap", "gap": 8})
    assert not done()[1].get("stale") and not srv.S.st["result"].get("stale")


def test_new_project_during_a_slice_drops_it(srv):
    srv.box()
    srv.plan.write_text("sleep 20")
    done = srv.bg("/api/slice", {})
    srv.wait(lambda: srv.mod.PROC)
    srv.ok("/api/new", {})
    assert done()[1]["aborted"] and srv.S.st["result"] is None


def test_abort_right_after_the_start_counts(srv, monkeypatch):
    srv.box()
    real, busy, go = srv.S.unprintable, threading.Event(), threading.Event()
    monkeypatch.setattr(srv.S, "unprintable", lambda p: (busy.set(), go.wait(10), real(p))[2])  # a big model
    done = srv.bg("/api/slice", {})
    busy.wait(10)
    srv.ok("/api/slice_abort", {})
    go.set()
    assert done()[1]["aborted"]
    assert srv.ok("/api/slice", {})["ok"]  # the abort is used up


def test_time_limit_hits_only_its_own_plate_and_says_so(srv, monkeypatch):
    srv.box()
    monkeypatch.setattr(srv.mod, "LIMIT", 0.6)
    killed = []
    real = srv.mod.kill_cli
    monkeypatch.setattr(srv.mod, "kill_cli", lambda po, job: (killed.append(job), real(po, job)))
    first = srv.ok("/api/slice", {})
    srv.box()
    time.sleep(0.4)
    srv.plan.write_text("sleep 0.4")  # runs while the first timer would go off
    assert first["ok"] and srv.ok("/api/slice", {})["ok"] and not killed
    srv.box()
    srv.plan.write_text("say [error] calc_exclude_triangles:Unable to create exclude triangles\nsleep 20")
    r = srv.ok("/api/slice", {})
    assert not r["ok"] and "took longer than" in r["error"] and "triangles" not in r["error"] and len(killed) == 1


def test_orca_names_the_bad_setting(srv):
    srv.box()
    srv.plan.write_text(
        "say Param values in 3mf/config error: \nsay sparse_infill_density: 150% not in range [0,100]\n"
        "say [error] run found error, return -18, exit...\nfail"
    )
    assert "(sparse_infill_density): 150% not in range [0,100]" in srv.ok("/api/slice", {})["error"]
    srv.plan.write_text("say [error] got error when validate: Layer height cannot exceed nozzle diameter.\nfail")
    assert "Layer height cannot exceed nozzle diameter." in srv.ok("/api/slice", {})["error"]


def test_failed_start_leaves_the_server_idle(srv):
    srv.box()
    srv.S.st["overrides"]["layer_height"] = "0"
    srv.ok("/api/op", {"op": "mix_add", "a": 1, "b": 2})
    code, r = srv("/api/slice", {})
    assert code == 400 and "layer height" in r["error"]
    assert not srv.S.slicing and srv.ok("/api/slice_progress")["stage"] == ""


def test_old_jobs_are_deleted_but_never_unmarked_or_current_ones(srv, monkeypatch):
    monkeypatch.setattr(srv.mod, "KEEP_JOBS", 2)
    legacy = srv.mod.JOBS / "0123456789ab"  # made before there were marks
    legacy.mkdir()
    srv.box()
    srv.ok("/api/op", {"op": "add_plate"})
    srv.box(2)
    first = srv.ok("/api/slice", {"plate": 1})["job"]
    jobs = [srv.ok("/api/slice", {"plate": 2})["job"] and srv.S.st["result"]["plates"][1]["job"] for _ in range(4)]
    left = {p.parent.name for p in srv.mod.JOBS.glob("*/in.3mf")}
    assert left == {first, *jobs[-2:]} and legacy.is_dir()
    # the files of the current result are gone (deleted by hand): slice again instead of "nothing changed"
    (srv.mod.JOBS / first / "plate_1.gcode").unlink()
    code, r = srv("/api/printer/send", {"plate": 1})
    assert code == 400 and "slice again" in r["error"]
    r = srv.ok("/api/slice", {})
    assert not r.get("reused") and r["plates"][0]["job"] != first and r["plates"][1]["job"] == jobs[-1]


def test_container_run_is_stopped_at_start_and_by_job(srv, monkeypatch):
    calls = []
    monkeypatch.setattr(srv.mod.config, "ORCA_CONTAINER", "box")
    monkeypatch.setattr(srv.mod.config, "DATA_IN_CONTAINER", "/jobs/mine")
    monkeypatch.setattr(srv.mod.subprocess, "run", lambda cmd, **_: calls.append(cmd[-1]))
    srv.mod.kill_orca()
    srv.mod.kill_orca("aaaaaaaaaaaa")
    import re

    run = "/opt/orca/bin/snapmaker-orca --datadir /x --slice 0 --outputdir /o %s/in.3mf"
    hits = [
        [bool(re.search(c, run % d)) for c in calls] for d in ("/jobs/mine/aaaaaaaaaaaa", "/jobs/mine/bbbbbbbbbbbb")
    ]
    assert hits == [[True, True], [True, False]]
    assert not any(re.search(c, run % "/jobs/aaaaaaaaaaaa") for c in calls)  # another instance's run


# ---------- replies
def test_gcode_download_with_a_czech_name(srv):
    srv.box()
    srv.S.st["name"] = "Kočka"
    r = srv.ok("/api/slice", {})
    code, b, h = srv.raw(r["gcode"])
    cd = h.getheader("Content-Disposition")
    assert code == 200 and b"M83" in b
    assert 'filename="Ko_ka.gcode"' in cd and urllib.parse.unquote(cd.split("UTF-8''")[1]) == "Kočka.gcode"


def test_damaged_files_get_an_answer_and_leave_nothing_behind(srv, project):
    def zipped(*files):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            for n, d in files:
                z.writestr(n, d)
        return b.getvalue()

    bad = {
        "/api/upload?name=a.3mf": project[: len(project) // 2],
        "/api/add?name=a.3mf": project[: len(project) // 2],
        "/api/add?name=a.stl": b"garbage",
        "/api/add?name=a.obj": b"v 0 0 0",
        "/api/add?name=a.zip": zipped(("bad.3mf", b"PK not really")),
        "/api/add?name=b.zip": zipped(("bad.3mf", b"PK not really"), ("bad.stl", b"")),
        "/api/op": b"{not json",
    }
    for path, data in bad.items():
        code, r = srv(path, data)
        assert code == 400 and r["error"], path
    assert srv.ok("/api/files") == [] and not srv.S.st["objects"]
    flipped = bytearray(zipped(("long/" * 60 + "ž.stl", tetra(5)), ("x.stl", tetra(7))))
    flipped[flipped.index(tetra(7)) + 100] ^= 255  # one entry with a wrong checksum
    r = srv.ok("/api/add?name=c.zip", bytes(flipped))
    assert r["added"] == 1 and len(r["ignored"]) == 1


def tetra(size):
    """a tetrahedron as binary STL"""
    import struct

    v = [(0, 0, 0), (size, 0, 0), (0, size, 0), (0, 0, size)]
    f = [(0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)]
    return (
        b"\0" * 80
        + struct.pack("<I", 4)
        + b"".join(struct.pack("<12fH", 0, 0, 0, *v[a], *v[b], *v[c], 0) for a, b, c in f)
    )


def test_zip_entries_with_the_same_clean_name_are_both_added(srv):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("a#.stl", tetra(10))
        z.writestr("a+.stl", tetra(20))
    assert srv.ok("/api/add?name=two.zip", b.getvalue())["added"] == 2
    assert sorted(round(srv.S.bbox(o)[5]) for o in srv.S.st["objects"]) == [10, 20]


def test_dangling_link_does_not_break_the_file_list(srv, project):
    d = srv.mod.ART / "a"
    d.mkdir()
    (d / "good.3mf").write_bytes(project)
    (d / "gone.3mf").symlink_to(d / "nowhere.3mf")
    assert srv.ok("/api/files") == ["a/good.3mf"]


def test_posts_of_other_web_sites_are_refused(srv):
    srv.box()
    for origin in ("http://evil.example", "null"):
        assert srv("/api/new", {}, Origin=origin)[0] == 403
    assert len(srv.S.st["objects"]) == 1
    # behind the proxy: https and no port in Host
    assert srv("/api/new", {}, Origin="https://slicer.lan", Host="slicer.lan")[0] == 200


def test_first_request_after_a_restart_may_be_a_save(srv):
    srv.box()
    srv.mod.S = srv.mod.sessmod.Session(srv.mod.JOBS, srv.mod.ART)  # restarted: no geometry in memory
    assert srv.ok("/api/save", {"name": "x"})["path"] == "u1web/x.3mf"
    assert threemf.parse((srv.mod.ART / "u1web/x.3mf").read_bytes())[0]["objects"]


def test_internal_error_is_reported(srv, monkeypatch):
    monkeypatch.setattr(srv.S, "summary", lambda: 1 / 0)
    code, r = srv("/api/summary")
    assert code == 500 and "ZeroDivisionError" in r["error"]


# ---------- live updates
def events(srv):
    s = socket.create_connection(("127.0.0.1", srv.port), timeout=10)
    s.sendall(b"GET /api/events HTTP/1.1\r\nHost: x\r\n\r\n")
    f = s.makefile("rb")
    return lambda: json.loads(next(ln for ln in f if ln.startswith(b"data: "))[6:])


def test_a_window_survives_an_error_while_the_state_is_built(srv, monkeypatch):
    srv.box()
    get = events(srv)
    assert len(get()["objects"]) == 1
    monkeypatch.setattr(srv.S, "state", lambda: 1 / 0)
    assert srv("/api/op", {"op": "add_primitive"})[0] == 500  # an edit that can't be shown is not kept
    srv.S.set_slicing(False)  # a push without an edit
    monkeypatch.undo()
    srv.box()
    assert len(get()["objects"]) == 2


def test_state_is_not_read_in_the_middle_of_an_edit(srv):
    """state() shares the database connection with _commit: read beside it, the undo cursor came back empty now and
    then and the commit deleted the whole history"""
    srv.box()
    done = []
    with srv.S.lock:  # an edit is being written
        ts = [
            threading.Thread(target=lambda f=f: (f(), done.append(1)))
            for f in (srv.S.state, lambda: srv.S.set_slicing(False), lambda: srv("/api/state"), events(srv))
        ]
        [t.start() for t in ts]
        time.sleep(0.2)
        assert not done
    [t.join(10) for t in ts]
    assert len(done) == 4


# ---------- printer
@pytest.fixture
def moonraker(srv, monkeypatch):
    """a printer on localhost; .fail = (path part, HTTP code, message), .spools = its print_task_config"""

    class M(BaseHTTPRequestHandler):
        fail = ("", 0, "")
        spools = {"filament_type": ["PLA"]}

        def log_message(self, *a):
            pass

        def do_GET(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            part, code, msg = M.fail
            if code and part in self.path:
                o, c = {"error": {"code": code, "message": msg}}, code
            elif "metadata" in self.path:
                o, c = {"error": {"code": 404, "message": "no metadata"}}, 404
            else:
                o, c = {"result": {"status": {"print_stats": {}, "print_task_config": M.spools}}}, 200
            b = json.dumps(o).encode()
            self.send_response(c)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        do_POST = do_GET

    h = ThreadingHTTPServer(("127.0.0.1", 0), M)
    threading.Thread(target=h.serve_forever, args=(0.02,), daemon=True).start()
    monkeypatch.setattr(srv.mod.printer, "HOST", f"127.0.0.1:{h.server_port}")
    yield M
    h.shutdown()
    h.server_close()


def test_unreachable_printer_is_said_everywhere(srv, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))  # bound but not listening: refused
        monkeypatch.setattr(srv.mod.printer, "HOST", f"127.0.0.1:{s.getsockname()[1]}")
        for path, body in (("/api/printer", None), ("/api/colours/plan", None), ("/api/printer/sync", {})):
            code, r = srv(path, body)
            assert code == 502 and "printer unreachable" in r["error"], path
    assert srv("/api/colours/plan?source=project")[0] == 200


def test_a_colour_plan_brings_the_spools_it_was_made_for(srv, moonraker):
    """another spool may be in the printer by the time the plan is applied"""
    moonraker.spools = {
        "filament_type": ["PETG", "PLA"],
        "filament_vendor": ["Snapmaker", "Snapmaker"],
        "filament_sub_type": ["", "Silk"],
        "filament_color_rgba": ["112233FF", "FF0000FF"],
        "filament_exist": [True, False],
    }
    srv.box()
    plan = srv.ok("/api/colours/plan")
    assert plan["filaments"] == [
        {"colour": "#112233", "type": "PETG", "vendor": "Snapmaker", "sub_type": "", "loaded": True},
        {"colour": "#FF0000", "type": "PLA", "vendor": "Snapmaker", "sub_type": "Silk", "loaded": False},
    ]
    assert plan["physical"] == ["#112233", "#FF0000"] and len(plan["targets"][0]["options"]) == 1
    best = {str(t["id"]): t["best"] for t in plan["targets"]}
    srv.ok("/api/op", {"op": "apply_colour_map", "filaments": plan["filaments"], "map": best})
    assert [(f["type"], f["nozzle"]) for f in srv.ok("/api/state")["filaments"][:2]] == [
        ("PETG", "245"),
        ("PLA", "220"),
    ]
    moonraker.spools = {}  # then not onto the project's own filaments either
    assert srv("/api/colours/plan") == (400, {"error": "no filament is loaded"})


def test_filaments_the_u1_has_no_tool_for(srv):
    assert srv.ok("/api/upload?name=bambu6.3mf", foreign(6, (1, 6))) == {"ok": True, "warnings": []}
    code, r = srv("/api/slice", {})
    assert code == 400 and "Box uses filament 6" in r["error"] and "Map colours" in r["error"]
    plan = srv.ok("/api/colours/plan?source=project")  # the way out, also without the printer
    assert [f["loaded"] for f in plan["filaments"]] == [True] * 4 + [False] * 2
    best = {str(t["id"]): t["best"] for t in plan["targets"]}
    srv.ok("/api/op", {"op": "apply_colour_map", "filaments": plan["filaments"], "map": best})
    assert srv.ok("/api/slice", {})["ok"] is True


def test_the_printers_own_reason_is_shown(srv, moonraker):
    srv.box()
    srv.ok("/api/slice", {})
    moonraker.fail = ("upload", 403, "File is loaded, upload not permitted")
    code, r = srv("/api/printer/send", {})
    assert code == 502 and "File is loaded" in r["error"] and "unreachable" not in r["error"]


def test_camera_shows_no_old_picture_while_the_wake_up_fails(srv, moonraker):
    moonraker.fail = ("oneshot_token", 500, "no")
    assert [srv("/api/printer/camera.jpg")[0] for _ in range(3)] == [502] * 3
