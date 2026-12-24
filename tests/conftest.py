"""Shared fixtures: synthetic multi-object / multi-filament 3MF projects built with threemf, so the tests need no
external model files. The filament palette (white, yellow, black, red) matches the colour-mapping expectations."""

import http.client
import importlib
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# a developer's .env must not point the tests at a real slicer container or printer (config.py keeps what is set)
os.environ.update(U1WEB_ORCA_CONTAINER="", U1WEB_DATA_IN_CONTAINER="", U1_HOST="")

import session  # noqa: E402
import threemf  # noqa: E402

PALETTE = ["#E2DEDB", "#F4C032", "#080A0D", "#E72F1D"]  # filament 1-4 of the synthetic project
IDENTITY = [1, 0, 0, 0, 1, 0, 0, 0, 1]


def _at(x, y):
    return [*IDENTITY, x, y, 0]


def project_bytes():
    """6 objects on one plate: Perch (box 100 x 35 x 8), three eggs, Body (4 solid parts, one per filament) and
    Roof_Front, with the wipe tower deliberately placed on top of Roof_Front."""
    scene = threemf.new_scene()
    cfg = scene["cfg"]
    cfg["filament_colour"] = list(PALETTE)
    body = threemf.primitive("box", [20, 20, 20], "Body")
    base = body["parts"][0]
    body["parts"] = [
        {**base, "name": f"Body{i}", "verts": [(x + 22 * i, y, z) for x, y, z in base["verts"]]} for i in range(4)
    ]
    geos = {
        "g1": threemf.primitive("box", [100, 35, 8], "Perch"),
        "g2": threemf.primitive("sphere", [30, 30, 40], "Egg"),
        "g3": body,
        "g4": threemf.primitive("box", [80, 60, 20], "Roof_Front"),
    }
    objs = [
        {"gid": "g1", "name": "Perch", "m": _at(60, 30), "ext": [1]},
        {"gid": "g2", "name": "Egg1", "m": _at(150, 40), "ext": [2]},
        {"gid": "g2", "name": "Egg2", "m": _at(190, 40), "ext": [2]},
        {"gid": "g2", "name": "Egg3", "m": _at(230, 40), "ext": [3]},
        {"gid": "g3", "name": "Body", "m": _at(60, 120), "ext": [1, 2, 3, 4]},
        {"gid": "g4", "name": "Roof_Front", "m": _at(180, 150), "ext": [3]},
    ]
    return threemf.build(cfg, geos, objs, wipe={"x": 170, "y": 140})


def painted_bytes(tmp_path):
    """one yellow box (filament 2) whose top is painted black (filament 3) with Orca paint trees"""
    s = session.Session(tmp_path / "painted", tmp_path / "models")
    s.op({"op": "set_filaments", "filaments": [{"colour": c} for c in PALETTE]})
    s.op({"op": "add_primitive", "shape": "box", "size": [20, 20, 20], "ext": 2})
    s.op({"op": "paint_region", "id": "o1", "filament": 3, "facing": "up", "max_angle": 10})
    return s.build()


@pytest.fixture
def project():
    return project_bytes()


@pytest.fixture
def painted(tmp_path):
    return painted_bytes(tmp_path)


@pytest.fixture
def new_session(tmp_path):
    """factory: a fresh Session with its own data dir"""
    n = [0]

    def make():
        n[0] += 1
        return session.Session(tmp_path / f"s{n[0]}", tmp_path / "models")

    return make


# ---------- the server, with a stand-in for the Orca CLI
ORCA = """#!{python}
# FAKE: "sleep s", "say text" (a log line), "err text" (on stderr) or "fail"
import pathlib, sys, time
out = pathlib.Path(sys.argv[sys.argv.index("--outputdir") + 1])
for ln in pathlib.Path({plan!r}).read_text().splitlines():
    k, _, v = ln.partition(" ")
    if k == "sleep":
        time.sleep(float(v))
    elif k == "say":
        print(v, flush=True)
    elif k == "err":
        print(v, file=sys.stderr, flush=True)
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


@pytest.fixture
def moonraker(srv, monkeypatch):
    """a printer on localhost; .fail = (path part, HTTP code, message), .spools = its print_task_config, .files = {name:
    estimated time, None = no metadata}, .sent = [(name, started)]"""

    class M(BaseHTTPRequestHandler):
        fail = ("", 0, "")
        spools = {"filament_type": ["PLA"]}
        files, sent = {}, []

        def log_message(self, *a):
            pass

        def do_GET(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            part, code, msg = M.fail
            if code and part in self.path:
                o, c = {"error": {"code": code, "message": msg}}, code
            elif "metadata" in self.path:
                t = M.files.get(urllib.parse.unquote(self.path.partition("filename=")[2]))
                o = {"result": {"estimated_time": t}} if t else {"error": {"code": 404, "message": "no metadata"}}
                c = 200 if t else 404
            elif "files/list" in self.path:
                o, c = {"result": [{"path": n} for n in M.files]}, 200
            elif "upload" in self.path:
                n = re.search(rb'filename="([^"]*)"', body)[1].decode()
                M.sent.append((n, b'name="print"' in body))
                M.files[n] = None
                o, c = {"item": {"path": n}, "print_started": M.sent[-1][1]}, 201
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
