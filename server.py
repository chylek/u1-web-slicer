#!/usr/bin/env python3
"""U1 web slicer HTTP server: one global session (session.py) over REST + SSE, slicing with the Snapmaker Orca CLI
(normally inside a docker container, see config.py). No authentication: run it on a trusted network or behind an
authenticating reverse proxy. Run: python3 server.py -> http://<host>:3060. mcp_server.py talks to the same API."""

import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import uuid
from concurrent.futures import Future, wait
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import config
import printer
import session as sessmod
import threemf

HERE = config.ROOT
ART = config.MODELS.resolve()
JOBS = config.DATA
ABORT = threading.Event()  # set by stop_slice(); cleared when a slice starts
RUN = {}  # the running slice: {only, fut}. ponytail: one slice at a time (4 cores)
PROC = []  # its Orca process: [(Popen, job)], empty between plates
LIMIT = 900  # s: one plate may take this long
MARK = ".u1web-job"  # file in every job folder made since pruning exists; folders without it are never deleted
KEEP_JOBS = 50
PROGRESS = {"stage": "", "plate": 0, "of": 0, "t0": 0}  # live slice stage for /api/slice_progress
STAGES = [
    ("Slicing volumes", "Slicing layers"),
    ("Generating walls", "Walls"),
    ("Detecting solid", "Solid surfaces"),
    ("Preparing fill", "Infill"),
    ("Processing external", "Top/bottom surfaces"),
    ("Bridge over infill", "Bridges"),
    ("is_support_necessary", "Support check"),
    ("path conflicts", "Collision check"),
    ("Exporting G-code", "Writing G-code"),
]  # substrings of Orca's --debug 3 log
for d in (JOBS, JOBS / ".home", JOBS / ".dd", ART):
    d.mkdir(parents=True, exist_ok=True)
if __name__ == "__main__":  # before anything else: when the port is taken, another server uses this data folder
    try:
        HTTPD = ThreadingHTTPServer(("0.0.0.0", config.PORT), None)  # requests wait until the session is loaded
    except OSError as e:
        sys.exit(f"u1web can't listen on port {config.PORT}: {e}")
S = sessmod.Session(JOBS, ART)


def stats(gcode):
    out = {}
    typ = None
    tw = 0.0
    mm = 0.0
    with open(gcode, errors="ignore") as f:
        for line in f:
            if line.startswith((";TYPE:", "; FEATURE:")):
                typ = line.split(":", 1)[1].strip()
            elif line[:2] in ("G1", "G0") and typ == "Prime tower" and (m := re.search(r" E(-?[\d.]+)", line)):
                tw += float(m[1])  # relative E (M83)
            elif line.startswith("; filament used [mm] = "):
                mm = sum(float(x) for x in line.split("=", 1)[1].split(","))
            if line.startswith("; estimated printing time (normal mode) = "):
                out["time"] = line.split("=", 1)[1].strip()
            elif "time" not in out and (m2 := re.search(r"total estimated time: (.+)", line)):  # Bambu-profile header
                out["time"] = m2[1].strip()
            elif line.startswith("; total filament used [g] = "):
                out["grams"] = line.split("=", 1)[1].strip()
            elif line.startswith("; filament used [g] = "):
                out["grams_each"] = line.split("=", 1)[1].strip()
    g = sum(float(x) for x in out.get("grams_each", "").split(",") if x.strip())
    if mm and g and tw > 0:
        out["tower_g"] = round(tw * g / mm, 1)  # ponytail: net E in tower sections x g/mm; ignores start purge
    return out


def secs(t):
    """'1d 2h 3m 4s' -> seconds"""
    return sum(
        int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u] for n, u in re.findall(r"(\d+)\s*([dhms])", t or "")
    )


def fmt_secs(s):
    d, s = divmod(int(s), 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return " ".join(f"{v}{u}" for v, u in ((d, "d"), (h, "h"), (m, "m"), (s, "s")) if v) or "0s"


def kill_orca(job="[0-9a-f]{12}"):
    """stop the CLI inside the container: one job, or any job of this data folder (never the container's GUI)"""
    if config.ORCA_CONTAINER:
        pat = f"snapmaker-orca.*--slice.*{config.in_container(JOBS)}/{job}/in.3mf"
        try:
            subprocess.run(
                ["docker", "exec", config.ORCA_CONTAINER, "pkill", "-f", pat],
                capture_output=True,
                timeout=20,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            print("could not stop Orca in the container:", e, file=sys.stderr)


def kill_cli(po, job):
    """stop one CLI run: killing `docker exec` alone leaves Orca running inside the container (it kept the CPU busy
    and held up the next slice)"""
    po.kill()
    kill_orca(job)


def stop_slice():
    ABORT.set()
    for po, job in list(PROC):
        kill_cli(po, job)


def orca_reason(lines):
    """what is wrong with the settings, from Orca's log ("": it does not say)"""
    lines = [ln.strip() for ln in lines]
    for i, ln in enumerate(lines):
        if ln.startswith("Param values in 3mf/config error"):  # then one line per setting: "key: 150% not in range ..."
            bad = []
            for x in lines[i + 1 :]:
                key, sep, why = x.partition(": ")
                if not sep or key not in threemf.SETTINGS:
                    break
                bad.append(f"{threemf.SCHEMA[key]['label']} ({key}): {why}")
            if bad:
                return "; ".join(bad)
        if "got error when validate: " in ln:
            return ln.split("got error when validate: ", 1)[1]
    return ""


def job_file(x, name="plate_1.gcode"):
    return JOBS / str(x.get("job")) / name


def mtime(p):
    """0 when it is gone (or a dangling link)"""
    try:
        return p.stat().st_mtime
    except OSError:
        return 0


def prune_jobs():
    """delete old job folders, except the newest KEEP_JOBS and those of the current result"""
    with S.lock:
        res = S.st.get("result") or {}
        keep = {x.get("job") for x in [res, *(res.get("plates") or [])]}
    marks = [m for m in JOBS.glob(f"*/{MARK}") if re.fullmatch(r"[0-9a-f]{12}", m.parent.name)]
    for m in sorted(marks, key=mtime, reverse=True)[KEEP_JOBS:]:
        if m.parent.name not in keep:
            shutil.rmtree(m.parent, ignore_errors=True)


def gcode_name(p):
    """each plate is its own file"""
    return (S.st["name"] or "project") + (f"_plate{p}" if S.nplates() > 1 else "")


def slice_plate(p):
    """one plate -> its own 3MF, CLI run, G-code (+ thumbnails); returns the plate result"""
    job = uuid.uuid4().hex[:12]
    d = JOBS / job
    d.mkdir()
    (d / MARK).touch()
    with S.lock:
        (d / "in.3mf").write_bytes(S.build(plate=p))
        fades = S.flat_fades(p)
        (d / "name.txt").write_text(gcode_name(p))
    cj = config.in_container
    cmd = config.orca_command(
        [
            "--datadir",
            cj(JOBS / ".dd"),
            "--allow-newer-file",
            "--debug",
            "3",
            "--slice",
            "0",
            "--outputdir",
            cj(d),
            cj(d / "in.3mf"),
        ]
    )
    res, g, rj = {"plate": p, "seconds": 0, "job": job}, d / "plate_1.gcode", d / "result.json"
    if ABORT.is_set():
        return dict(res, ok=False, error="aborted"), g
    t = time.time()
    PROGRESS["t0"] = t
    with open(d / "orca.err", "wb") as err:  # not into the log: docker mixes the two streams in the middle of a message
        po = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True, errors="replace")
    PROC[:] = [(po, job)]
    if ABORT.is_set():
        kill_cli(po, job)
    late = threading.Event()

    def expire():
        if po.poll() is None:
            late.set()
            kill_cli(po, job)

    timer = threading.Timer(LIMIT, expire)
    timer.daemon = True
    timer.start()
    lines = []
    for ln in po.stdout:
        lines.append(ln)
        for k, v in STAGES:
            if k in ln:
                PROGRESS["stage"] = v
    po.wait()
    timer.cancel()
    PROC.clear()
    res["seconds"] = round(time.time() - t, 1)
    if ABORT.is_set():
        return dict(res, ok=False, error="aborted"), g
    if late.is_set():
        return dict(res, ok=False, error=f"stopped: the plate took longer than {LIMIT // 60} minutes to slice"), g
    err = json.loads(rj.read_text()).get("error_string", "") if rj.exists() else ""
    err = "" if err.strip(". ") == "Success" else err
    if g.exists() and not err:
        try:  # the CLI can't render: add the plate thumbnails the U1 screen shows
            import thumbs

            with S.lock:
                tris = S.thumb_tris(p)
            png = thumbs.inject(g, tris)
            if png:
                (d / "thumb.png").write_bytes(png)
                res["thumb"] = f"/job/{job}/thumb.png"
        except Exception as e:
            print("thumbnail failed:", e, file=sys.stderr)
        res.update(ok=True, gcode=f"/job/{job}/plate_1.gcode", **stats(g))
        plates = json.loads(rj.read_text()).get("sliced_plates", []) if rj.exists() else []
        # e.g. Orca's support-necessity check ("... has floating cantilever ...")
        warn = [x.get("warning_message") for x in plates if x.get("warning_message")][:1] + fades
        if warn:
            res["warning"] = " · ".join(warn)
    else:
        log = [*(d / "orca.err").read_text(errors="replace").splitlines(), *lines]
        last = [ln.strip()[-200:] for ln in log if "error" in ln.lower()][-1:]
        # Orca's own text for wrong settings only says that there are some
        res.update(ok=False, error=orca_reason(log) or " | ".join([(err or "slicing failed").strip(), *last]))
        try:  # Orca's real reason sits in result.json's per-plate warning_message, not in error_string
            why = [x.get("warning_message") for x in json.loads(rj.read_text()).get("sliced_plates", [])]
        except (OSError, ValueError):
            why = []
        why = next((w.strip().replace("\n", " ") for w in why if w), "")
        if why:
            hint = ""
            if "empty layer" in why:
                hint = (
                    " Hint: a part has a gap or a too-thin section at that height. Check the part is solid there "
                    "(look at the Z range in the 3D view), scale it up, or lower layer height / raise wall count."
                )
            res["error"] = f"{why}{hint} ({res['error']})"
        if "conflict" in res["error"].lower():
            with S.lock:
                ov = S.overlaps(p)
                on = [] if ov else S.tower_hit(p)
            why = (
                f"Objects overlap: {', '.join(dict.fromkeys(f'{a} + {b}' for a, b in ov))} — use Arrange"
                if ov
                else f"The prime tower stands on {', '.join(on)} — move the tower or use Arrange"
                if on
                else "Toolpaths collide (often the prime tower) — move the tower or use Arrange"
            )
            res["error"] = why  # Orca only adds that there was a conflict
    return res, g


UPLOADS = ART / "uploads"
MODEL_EXT = (".stl", ".3mf")


def unzip_models(data, name):
    """zip -> STL/3MF files saved flat into <models>/uploads/<zip name>/ (the zip itself is never kept).
    Returns (saved paths, ignored [(entry, reason)]). Guards: no path traversal (names are flattened),
    max 2000 entries / 1 GB uncompressed."""
    import io
    import zipfile

    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ValueError(f"{name} is not a valid zip file") from e
    infos = [i for i in z.infolist() if not i.is_dir()]
    if len(infos) > 2000 or sum(i.file_size for i in infos) > 1 << 30:
        raise ValueError(f"{name} is too big (max 2000 files / 1 GB unpacked)")
    stem = re.sub(r"[^\w.() -]+", "_", Path(name).stem)[:80].strip(" .") or "upload"
    dest = UPLOADS / stem
    k = 1
    while dest.exists():
        k += 1
        dest = UPLOADS / f"{stem}-{k}"
    saved, ignored = [], []
    for i in infos:
        parts = [p for p in re.split(r"[\\/]", i.filename) if p not in ("", ".", "..")]
        if not parts:
            continue
        if parts[0] == "__MACOSX" or parts[-1].startswith("."):
            ignored.append((i.filename, "system file"))
            continue
        if Path(parts[-1]).suffix.lower() not in MODEL_EXT:
            ignored.append((i.filename, "unsupported type (only STL and 3MF)"))
            continue
        try:
            data = z.read(i)
        except Exception:
            ignored.append((i.filename, "could not be unpacked (damaged or password-protected)"))
            continue
        fn = re.sub(r"[^\w.() -]+", "_", "_".join(parts))[-80:].strip(" .")  # flat: a/b.stl -> a_b.stl
        dest.mkdir(parents=True, exist_ok=True)
        p, k = dest / fn, 1
        while p.exists():  # a#.stl and a+.stl both become a_.stl
            k += 1
            p = dest / f"{Path(fn).stem}-{k}{Path(fn).suffix}"
        p.write_bytes(data)
        saved.append(p)
    return saved, ignored


def add_files(files, name, plate):
    """add [(bytes, filename)] (zips are unpacked first) in one undo step -> API reply incl. what was ignored"""
    todo, ignored, folder, paths = [], [], None, {}
    for d, n in files:
        if n.lower().endswith(".zip"):
            saved, ig = unzip_models(d, n)
            ignored += ig
            if saved:
                folder = str(saved[0].parent.relative_to(ART))
            todo += [(p.read_bytes(), p.name) for p in saved]
            paths.update({p.name: p for p in saved})
        elif Path(n).suffix.lower() in MODEL_EXT:
            todo.append((d, n))
        else:
            raise ValueError(f"{n}: only STL, 3MF and ZIP files can be added")
    if not todo:
        return {
            "ok": False,
            "error": f"no STL or 3MF in {name}",
            "ignored": [{"file": f, "why": w} for f, w in ignored],
        }
    try:
        ids = S.add(None, name, plate, files=todo)
    except Exception:
        for p in {p.parent for p in paths.values()}:  # the folders just unpacked
            shutil.rmtree(p, ignore_errors=True)
        raise
    for n, _ in S.add_skipped:  # unreadable -> don't keep it in uploads/
        if n in paths:
            paths[n].unlink(missing_ok=True)
    ignored += S.add_skipped
    return {
        "ok": True,
        "ids": ids,
        "msg": S.add_msg,
        "added": len(ids),
        "folder": folder,
        "ignored": [{"file": f, "why": w} for f, w in ignored],
        "warnings": S.add_warnings,
    }


def printable():
    """plates with something to print (not just modifier objects)"""
    return [p for p in range(1, S.nplates() + 1) if any(not o.get("role") for o in S.on_plate(p))]


def fresh_plates():
    """{plate: entry} of the stored result that still belong to the plates as they are now (every edit marks the
    result stale) and have their G-code on disk"""
    res = S.st.get("result") or {}
    if res.get("stale"):
        return {}
    return {x["plate"]: x for x in res.get("plates") or [] if x.get("ok") and job_file(x).is_file()}


def do_slice(only=None):
    """Slice every plate that has no fresh G-code, or just plate `only`. Nothing changed: the finished slice comes back.
    A second request while the same slice runs waits for it: Android Chrome re-sends the slice POST when the app comes
    back from the background"""
    while True:
        with S.lock:  # check and start in one step
            run, stopping = dict(RUN), ABORT.is_set()
            if not run:
                if only is not None and only not in printable():
                    raise ValueError(f"plate {only} " + ("is empty" if 1 <= only <= S.nplates() else "does not exist"))
                if only is None and fresh_plates() and not set(printable()) - set(fresh_plates()):
                    return dict(S.st["result"], reused=True)
                ABORT.clear()
                fut = Future()
                RUN.update(only=only, fut=fut)
                S.set_slicing(True)
                break
        if stopping:  # it was aborted, or another project was opened: this is a new slice
            wait([run["fut"]])
            continue
        if run["only"] != only:
            raise ValueError("another slice is running: wait until it is done, or abort it")
        return dict(run["fut"].result(), joined=True)
    out = err = None
    try:
        out = _do_slice(only)
    except Exception as e:
        err = e
    finally:
        PROGRESS["stage"] = ""  # idle: the UI ignores an empty stage
        with S.lock:
            RUN.clear()
            S.set_slicing(False)
        fut.set_exception(err) if err else fut.set_result(out)
        prune_jobs()
    return fut.result()


def check_plate(p):
    """what has to be right before plate p can be sliced; ValueError when it isn't"""
    if bad := S.unprintable(p):
        raise ValueError("; ".join(f"{name} {why}" for name, why in bad))
    if many := S.too_many(p):
        raise ValueError("; ".join(many) + " — the U1 has 4: use Map colours, or choose one of filament 1 to 4")
    S.flat_fades(p)  # finds a layer height of 0


def _do_slice(only=None):
    """slice the plates that need it; the result keeps one entry per plate + totals.
    Each plate is its own G-code: send and print them one after another."""
    with S.lock:
        todo = printable() if only is None else [only]
        foreign = S.cfg.get("printer_model") != "Snapmaker U1"
    if not todo:
        raise ValueError("nothing to slice — the plates are empty")
    if foreign:  # e.g. a Bambu project: Orca would stop with -51 ("incorrect slicing parameters")
        conv = S.op({"op": "rebase_u1"})["msg"]
    bad, merged = {}, []  # plate -> why it can't be sliced; the others are sliced all the same
    with S.lock:
        for p in todo:
            try:
                check_plate(p)
            except ValueError as e:
                bad[p] = str(e)
        good = [p for p in todo if p not in bad]
        merge = lambda plates: S.op({"op": "merge_floating", "plates": plates})["merged"]
        try:
            merged = merge(good)  # one undo step for all plates
        except ValueError:  # not possible on one of them: plate by plate
            for p in good:
                try:
                    merged += merge([p])
                except ValueError as e:
                    bad[p] = str(e)
        if len(bad) == len(todo):
            why = "; ".join(f"plate {p}: {w}" if S.nplates() > 1 else w for p, w in sorted(bad.items()))
            # the next slice finds a U1 project and wouldn't tell
            raise ValueError(why + (f". The project was {conv}" if foreign else ""))
        done = fresh_plates()  # plate -> entry; the ones sliced before stay in the result
        proj, edits = S.st.get("proj"), S.edits
    aborted = {"ok": False, "aborted": True, "error": "Slicing aborted"}
    todo = [p for p in todo if p not in bad and (only or p not in done)]
    done |= {p: {"plate": p, "ok": False, "error": why, "seconds": 0} for p, why in bad.items()}
    for i, p in enumerate(todo):
        PROGRESS.update(stage="Starting", plate=i + 1, of=len(todo), t0=time.time())
        res, g = slice_plate(p)
        if res.get("ok") and S.after_slice(res, g, store=False, plate=p):  # preview data + real tower footprint
            # the tower's brim stuck out of the bed: it was moved inside (not a user edit), slice again
            res, g = slice_plate(p)
            if res.get("ok") and S.after_slice(res, g, store=False, plate=p):
                res.update(ok=False, error="The prime tower still sticks out of the bed: move it inward, slice again")
        done[p] = res
        if ABORT.is_set() or S.st.get("proj") != proj:
            return aborted
    plates = [done[p] for p in sorted(done)]
    ok = [x for x in plates if x.get("ok")]
    first = ok[0] if ok else plates[0]
    total = {
        "ok": bool(ok),
        "partial": len(ok) < len(plates),
        "merged": merged,
        "plates": plates,
        "job": first.get("job"),
        "gcode": first.get("gcode"),
        "thumb": first.get("thumb"),
        "time": fmt_secs(sum(secs(x.get("time")) for x in ok)),
        "grams": f"{sum(float(x.get('grams') or 0) for x in ok):.2f}",
        "grams_each": ",".join(
            f"{sum(float(((x.get('grams_each') or '').split(',') + [''] * 4)[i] or 0) for x in ok):.2f}"
            for i in range(4)
        ),
        "seconds": round(sum(x["seconds"] for x in plates), 1),
    }
    if any(x.get("tower_g") for x in ok):  # every plate has its own tower: add them up
        total["tower_g"] = round(sum(x.get("tower_g") or 0 for x in ok), 1)
    errs = {}
    for x in plates:
        if not x.get("ok"):
            errs.setdefault(x["error"], []).append(str(x["plate"]))
    if errs:  # the same on every plate (a print setting) is said once
        total["error"] = " · ".join(
            f"plate {' + '.join(p)}: {why}" if len(plates) > 1 else why for why, p in errs.items()
        )
    warns = ([conv] if foreign else []) + [
        f"plate {x['plate']}: {x['warning']}" if len(plates) > 1 else x["warning"] for x in plates if x.get("warning")
    ]
    if warns:
        total["warning"] = " · ".join(warns)
    with S.lock:  # an edit that waits for the lock marks the stored result itself
        if S.st.get("proj") != proj:
            return aborted
        if S.edits != edits:
            total["stale"] = True  # edited while slicing: the fresh result is already old
        S.after_slice(total, None)
    return total


def replace_project(load):
    """open/new/undo/redo: a slice of a project that is no longer open is of no use. -> what load() returns"""
    with S.lock:
        proj = S.st.get("proj")
        out = load()
        gone = S.slicing and S.st.get("proj") != proj
    if gone:
        stop_slice()
    return out


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _reply(self, handler):
        """run a request handler; whatever goes wrong in it, the client gets {"error": ...} as JSON"""
        try:
            handler()
        except ConnectionError:
            pass  # the client is gone
        except printer.PrinterError as e:
            self._json({"error": str(e)}, 502)
        except (KeyError, ValueError, FileNotFoundError) as e:
            msg = str(e.args[0]) if isinstance(e, KeyError) and e.args else str(e)  # str(KeyError) adds quotes
            if isinstance(e, KeyError) and " " not in msg:
                msg = f"missing or unknown: {msg}"
            if isinstance(e, FileNotFoundError) and e.filename:
                msg = f"file not found: {Path(e.filename).name}"
            self._json({"error": msg}, 400)
        except Exception as e:
            traceback.print_exc()
            self._json({"error": f"internal error ({type(e).__name__}: {e})"}, 500)

    def do_GET(self):
        self._reply(self._get)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        origin, host = self.headers.get("Origin"), urlparse("//" + self.headers.get("Host", "")).hostname
        if origin and urlparse(origin).hostname != host:  # some other web page is using the user's browser
            return self._json({"error": f"refused: the request comes from another site ({origin})"}, 403)
        self._reply(lambda: self._post(body))

    def _send(self, code, body, ctype, extra=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, o, code=200):
        self._send(code, json.dumps(o).encode(), "application/json")

    def _locked(self, fn):
        """reply with fn(), made under the session lock; sent after it, a slow phone must not hold up the edits"""
        with S.lock:
            b = json.dumps(fn()).encode()
        self._send(200, b, "application/json")

    def _file(self, p, ctype=None, name=None):
        if not p.is_file():
            return self._json({"error": "not found"}, 404)
        ct = ctype or {
            ".html": "text/html",
            ".js": "text/javascript",
            ".css": "text/css",
            ".json": "application/json",
            ".webmanifest": "application/manifest+json",
            ".png": "image/png",
        }.get(p.suffix, "application/octet-stream")
        plain = re.sub(r"[^\w.() -]", "_", name or "", flags=re.ASCII)  # headers are latin-1; this is for old browsers
        self._send(
            200,
            p.read_bytes(),
            ct,
            [("Content-Disposition", f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}")]
            if name
            else [("Cache-Control", "no-cache")],
        )

    def _art(self, rel, exts):
        p = (ART / rel).resolve()
        if ART not in p.parents or p.suffix.lower() not in exts:
            raise ValueError("path must be a file under the models folder with extension " + "/".join(exts))
        return p

    def _get(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/api/slice_progress":
            return self._json(dict(PROGRESS, elapsed=round(time.time() - PROGRESS["t0"], 1)))
        if u.path == "/api/printer":
            return self._json(printer.status())
        if u.path == "/api/printer/camera.jpg":  # stock camera needs a keepalive; wake at most every 8 s
            try:
                if time.time() - printer._last_wake > 8:
                    printer.camera_wake()
                    printer._last_wake = time.time()  # only now: without a wake-up the picture is an old one
                return self._send(200, printer.camera_frame(), "image/jpeg", [("Cache-Control", "no-store")])
            except (OSError, RuntimeError) as e:
                return self._json({"error": str(e)}, 502)
        if u.path == "/api/colours/plan":  # model colours -> printer (or current) palette, ranked options
            fs = printer.status()["filaments"] if q.get("source", ["printer"])[0] == "printer" else None

            def plan():
                new = dict(colour="", type="", vendor="", sub_type="")
                fils = [  # a project from another printer may have more filaments than the U1 can load
                    {k: f.get(k, d) for k, d in (new | {"loaded": i < 4}).items()}
                    for i, f in enumerate(S.st["filaments"] if fs is None else fs)
                ]
                return {
                    "physical": [f["colour"] for f in fils],
                    "filaments": fils,
                    "targets": S.colour_plan(fils),
                }

            return self._locked(plan)
        if u.path == "/api/colours/used":  # filament ids used by one object (parts + paint)
            return self._locked(lambda: sorted(S.used_ids([S.obj(q["id"][0])])))
        if u.path == "/api/colours/palette":  # quick-add mixable colours from the current filaments
            import colormix

            fils = S.st["filaments"][:4]
            return self._json(colormix.palette([f["colour"] for f in fils], sessmod.may_mix(fils)))
        if u.path == "/api/profiles":
            return self._locked(S.profiles)
        if u.path == "/api/filaments":  # built-in + user filament presets {name: {key: [values]}}
            u_ = set(S.fil_presets()) - set(sessmod.FILAMENTS)
            return self._json({n: dict(v, user=n in u_) for n, v in S.fil_presets().items()})
        if u.path == "/api/summary":
            return self._locked(S.summary)
        if u.path == "/api/state":
            return self._locked(S.state)
        if u.path.startswith("/api/paint/"):
            return self._locked(lambda: S.paint(u.path.rsplit("/", 1)[1]))
        if u.path == "/api/history":
            return self._locked(lambda: S.history(int(q.get("n", ["30"])[0])))
        if u.path.startswith("/api/geo/"):
            have = set(filter(None, q.get("have", [""])[0].split(",")))
            return self._json(S.geo(u.path.rsplit("/", 1)[1], have))
        if u.path == "/api/events":
            return self._events()
        if u.path == "/api/files":
            fs = [
                p
                for p in [*ART.glob("*/*"), *UPLOADS.glob("*/*")]
                if p.suffix.lower() in MODEL_EXT and p.is_file()  # not a dangling link
            ]
            return self._json([str(p.relative_to(ART)) for p in sorted(fs, key=mtime, reverse=True)])
        m = re.match(r"/job/([0-9a-f]{12})/", u.path)
        if m and not (JOBS / m[1]).is_dir():
            return self._json({"error": "this slice is no longer on the server: slice again"}, 404)
        m = re.fullmatch(r"/job/([0-9a-f]{12})/preview\.(json|bin)", u.path)
        if m:
            d = JOBS / m[1]
            if m[2] == "json":
                return self._file(d / "preview.json")
            return self._send(
                200, (d / "preview.bin.gz").read_bytes(), "application/octet-stream", [("Content-Encoding", "gzip")]
            )
        m = re.fullmatch(r"/job/([0-9a-f]{12})/thumb\.png", u.path)
        if m:
            return self._file(JOBS / m[1] / "thumb.png", "image/png")
        m = re.fullmatch(r"/job/([0-9a-f]{12})/plate_1\.gcode", u.path)
        if m:
            return self._file(
                JOBS / m[1] / "plate_1.gcode", "text/plain", f"{(JOBS / m[1] / 'name.txt').read_text()}.gcode"
            )
        s = (HERE / "static" / (u.path.lstrip("/") or "index.html")).resolve()
        if HERE / "static" not in s.parents:
            return self._json({"error": "not found"}, 404)
        self._file(s)

    def _events(self):
        q_ = queue.Queue()
        with S.lock:  # the first state and everything after it, in order
            st = json.dumps(S.state())
            S.listeners.append(q_.put)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            while True:
                self.wfile.write(f"event: state\ndata: {st}\n\n".encode() if st else b"event: ping\ndata: 1\n\n")
                self.wfile.flush()
                try:
                    st = q_.get(timeout=15)
                except queue.Empty:
                    st = None
        finally:
            S.listeners.remove(q_.put)

    def _post(self, body):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/api/upload":  # binary 3MF -> replaces the session
            warn = replace_project(lambda: S.open(body, q.get("name", ["upload.3mf"])[0]))
            return self._json({"ok": True, "warnings": warn})
        if u.path == "/api/add":  # binary STL/3MF -> added to the session
            n = q.get("name", ["part.stl"])[0]
            res = add_files([(body, n)], n, q.get("plate", [1])[0])
            return self._json(res, 200 if res["ok"] else 400)
        r = json.loads(body or b"{}")
        if b"\\ud" in body.lower():  # half an emoji, from a cut-off name: neither the history nor a file can hold it
            r = json.loads(json.dumps(r, ensure_ascii=False).encode(errors="replace"))
        if u.path == "/api/open":
            p = self._art(r["path"], (".3mf",))
            warn = replace_project(lambda: S.open(p.read_bytes(), p.name, str(p.relative_to(ART))))
            return self._json({"ok": True, "warnings": warn})
        if u.path == "/api/add_path":
            p = Path(r["path"]) if Path(r["path"]).is_absolute() else self._art(r["path"], (".3mf", ".stl", ".zip"))
            res = add_files([(p.read_bytes(), p.name)], p.name, r.get("plate"))
            if p.suffix.lower() == ".zip" and res.get("folder") and ART in p.resolve().parents:
                p.unlink()  # extracted -> the zip is no longer needed
            return self._json(res, 200 if res["ok"] else 400)
        if u.path == "/api/new":
            replace_project(S.new)
            return self._json({"ok": True})
        if u.path == "/api/printer/sync":  # RFID colours from the U1 -> project filaments
            return self._json(S.op({"op": "set_filaments", "filaments": printer.status()["filaments"]}))
        if u.path == "/api/printer/send":  # last sliced G-code -> printer; start only on explicit request
            res = S.st.get("result") or {}
            pls = res.get("plates") or ([dict(res, plate=1)] if res.get("ok") else [])
            start, overwrite, stale_ok = (sessmod.flag(r, k) for k in ("start", "overwrite", "stale_ok"))
            want = S._int(r["plate"], "plate") if r.get("plate") is not None else pls[0]["plate"] if pls else 1
            pr_ = next((x for x in pls if x.get("plate") == want), None)
            if not pr_ or not pr_.get("ok"):
                raise ValueError("slice first" if not pls else f"plate {want} has no G-code")
            if res.get("stale") and not stale_ok:
                return self._json(
                    {
                        "stale": True,
                        "error": "the plate changed since slicing — slice again (or confirm sending the old G-code)",
                    }
                )
            g = job_file(pr_)
            if not g.is_file():
                raise ValueError("the G-code is no longer on the server: slice again")
            name = re.sub(r"[^\w.() -]+", "_", (r.get("name") or gcode_name(want)).strip()).strip(" .") or "u1web"
            name = name if name.lower().endswith(".gcode") else name + ".gcode"
            if not overwrite and printer.exists(name):
                return self._json({"exists": True, "file": name})
            return self._json(printer.upload(g, name, start=start))
        if u.path == "/api/profiles/save":
            return self._json(S.profile_save(r.get("kind", "global"), r.get("name"), r.get("id"), r.get("part")))
        if u.path == "/api/filaments/save":
            return self._json(S.filament_save(r["filament"], r.get("name")))
        if u.path == "/api/filaments/delete":
            return self._json(S.filament_delete(r["name"]))
        if u.path == "/api/profiles/delete":
            return self._json(S.profile_delete(r.get("kind", "global"), r["name"]))
        if u.path == "/api/undo":
            return self._json(replace_project(S.undo))
        if u.path == "/api/redo":
            return self._json(replace_project(S.redo))
        if u.path == "/api/op":
            return self._json(S.op(r))
        if u.path == "/api/slice_abort":
            stop_slice()
            return self._json({"ok": True})
        if u.path == "/api/slice":
            return self._json(do_slice(None if r.get("plate") is None else S._int(r["plate"], "plate")))
        if u.path == "/api/save":
            return self._json(S.save(r.get("name"), sessmod.flag(r, "overwrite")))
        self._json({"error": "not found"}, 404)

    def log_message(self, *a):
        pass


def shutdown(*_):
    """SIGTERM/SIGINT: stop Orca too (in its container it would go on alone) and don't cut a commit or save in half"""
    stop_slice()
    kill_orca()  # systemd ends the docker client together with us: then PROC may be empty already
    S.lock.acquire(timeout=5)
    os._exit(0)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, shutdown)  # as PID 1 in a container Python ignores it without a handler
    signal.signal(signal.SIGINT, shutdown)
    kill_orca()  # left over from a server that crashed or was killed while slicing
    print(f"u1web {config.VERSION} on http://0.0.0.0:{config.PORT}  data={JOBS}  models={ART}", file=sys.stderr)
    HTTPD.RequestHandlerClass = H
    HTTPD.serve_forever()
