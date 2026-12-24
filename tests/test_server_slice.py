"""The slice path converts a foreign-printer project to U1 settings and says so (Orca would answer -51)."""

import importlib
import sys

import pytest


def test_slice_converts_foreign_printer_and_warns(tmp_path, monkeypatch):
    monkeypatch.setenv("U1WEB_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("U1WEB_MODELS", str(tmp_path / "models"))
    for m in ("config", "server"):
        sys.modules.pop(m, None)
    server = importlib.import_module("server")
    try:
        S = server.S
        S.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
        S.cfg = dict(S.cfg, printer_model="Bambu Lab A1 mini")
        monkeypatch.setattr(
            server, "slice_plate", lambda p: ({"plate": p, "ok": True, "seconds": 1, "time": "1m 0s"}, None)
        )
        res = server._do_slice()
        assert S.cfg["printer_model"] == "Snapmaker U1"
        assert "converted from Bambu Lab A1 mini" in (res.get("warning") or ""), res
        assert "converted from" in (S.st["result"].get("warning") or "")
        # refused after the conversion: the next slice would not tell any more
        S.cfg = dict(S.cfg, printer_model="Bambu Lab A1 mini")
        S.op({"op": "move", "id": "o1", "m": [1, 0, 0, 0, 1, 0, 0, 0, 1, 900, 100, 0]})
        with pytest.raises(ValueError, match="outside the bed.*converted from Bambu Lab A1 mini"):
            server._do_slice()
    finally:
        for m in ("config", "server"):
            sys.modules.pop(m, None)


def test_repeated_slice_of_unchanged_plate_reuses_result(tmp_path, monkeypatch):
    """Android Chrome re-sends the slice POST when the app returns from the background: don't slice twice"""
    monkeypatch.setenv("U1WEB_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("U1WEB_MODELS", str(tmp_path / "models"))
    for m in ("config", "server"):
        sys.modules.pop(m, None)
    server = importlib.import_module("server")
    try:
        S = server.S
        S.op({"op": "add_primitive", "shape": "box", "size": [10, 10, 10]})
        runs = []

        def fake(p):
            runs.append(p)
            d = server.JOBS / f"{len(runs):012x}"
            d.mkdir()
            (d / "plate_1.gcode").touch()
            return {"plate": p, "ok": True, "seconds": 1, "time": "1m 0s", "job": d.name}, None

        monkeypatch.setattr(server, "slice_plate", fake)
        assert server.do_slice()["ok"] and len(runs) == 1
        again = server.do_slice()
        assert again.get("reused") and len(runs) == 1  # same plate: the finished result, no new slice
        S.op({"op": "add_primitive", "shape": "box", "size": [5, 5, 5]})  # an edit marks the result stale
        assert not server.do_slice().get("reused") and len(runs) == 2
    finally:
        for m in ("config", "server"):
            sys.modules.pop(m, None)
