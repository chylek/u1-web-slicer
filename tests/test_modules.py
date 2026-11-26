"""Runs each module's own `python3 module.py` self-check (they double as examples) and the 3MF round trip."""

import subprocess
import sys
from pathlib import Path

import pytest
from conftest import project_bytes

ROOT = Path(__file__).resolve().parents[1]


def run(*args, env=None):
    r = subprocess.run(
        [sys.executable, *args], cwd=ROOT, capture_output=True, text=True, env=env, timeout=120, check=False
    )
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


@pytest.mark.parametrize("module", ["paintree.py", "colormix.py", "thumbs.py"])
def test_selfcheck(module):
    assert "ok" in run(module)


def test_threemf_roundtrip(tmp_path):
    f = tmp_path / "project.3mf"
    f.write_bytes(project_bytes())
    assert "roundtrip ok 6 objects" in run("threemf.py", str(f))


def test_gcodeprev(tmp_path):
    g = tmp_path / "t.gcode"
    g.write_text(
        ";Z:0.2\n;TYPE:Outer wall\nM83\nG1 X10 Y10 E1\nG1 X20 Y10 E1\nG2 X30 Y20 I10 J0 E2\n;Z:0.4\nG1 X0 Y0 E1\n"
    )
    out = run("gcodeprev.py", str(g))
    assert "segments 2 layers" in out and not out.startswith("0 ")


def test_printer_eta_blend():
    import os

    env = dict(os.environ, U1_HOST="")
    out = subprocess.run(
        [sys.executable, "printer.py"], cwd=ROOT, capture_output=True, text=True, env=env, timeout=60, check=False
    )
    assert "eta ok" in out.stdout or "U1_HOST is not set" in out.stderr  # the blend asserts run before the live call


def test_fit_flush_fills_missing_base_keys():
    import json

    import threemf

    cfg = json.loads(threemf.BASE)
    del cfg["filament_adhesiveness_category"]
    assert threemf.fit_flush(cfg)["filament_adhesiveness_category"] == ["100"] * len(cfg["filament_colour"])


def test_gcodeprev_sublayer_z_and_height(tmp_path):
    """gradient mixes print two thinner sublayers under one ;Z: marker: the preview needs each one's real Z/height"""
    import struct

    import gcodeprev

    g = tmp_path / "t.gcode"
    g.write_text(
        ";Z:10\n;HEIGHT:0.1\nM83\nT0\nG1 Z9.94\n;HEIGHT:0.04\nG1 X1 Y0 E1\nT1\nG1 Z10\n;HEIGHT:0.06\nG1 X2 Y0 E1\n"
    )
    meta, b = gcodeprev.parse(g)
    recs = [struct.unpack_from("<4hHBBHH", b, i * meta["rec"]) for i in range(meta["count"])]
    assert [(r[5], r[7], r[8]) for r in recs] == [(0, 994, 40), (1, 1000, 60)], recs
