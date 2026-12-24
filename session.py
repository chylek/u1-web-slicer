"""Single global slicing session (the server is the source of truth).
Used by server.py (REST + SSE) and, via HTTP, by mcp_server.py.
Object = {id, gid, name, m:[12] (3MF row-vector matrix), ext:[per part], cfg:{per-object overrides}}."""

import collections
import contextlib
import copy
import itertools
import json
import math
import os
import pickle
import re
import sqlite3
import sys
import threading
import traceback
import uuid
from pathlib import Path

import colormix
import gcodeprev
import paintree
import threemf

GAP = 6  # mm: default object spacing; also the least clearance around the prime tower


def own_pattern(row):
    """the hand-made layer pattern of a mix row, or "" """
    rest = [x.strip() for x in row.split(",")][5:]
    pattern = "".join(x for i, x in enumerate(rest) if re.match(r"[\d\[]", x) and (i or x not in ("0", "1")))
    return pattern if re.fullmatch(r"([1-9]|\[[1-9]\d?\])+", pattern) else ""


def parse_mix_row(row, exact=False):
    """Orca mixed_filament_definitions row -> normalized (ids, weights), as MixedFilament.cpp parse_row_definition reads
    it; ValueError for a row that Orca skips. Pairs: 'a,b,en,custom,pctB', printed in whole layers (colormix.layers;
    exact: Subdivide Mix Layer is on, it prints any share); 3+ components carry 'g<ids>' (compact digits or
    '/'-separated) and 'w<w1/w2/..>' tokens; a hand-made layer pattern looks like '1233' (1 = a, 2 = b, [12] = 12)"""
    t = [x.strip() for x in row.split(",")]
    a, b, *more = (int(x) for x in t[:5])
    if len(more) < 2 or min(a, b) < 1 or a == b:
        raise ValueError(f"bad mix '{row}'")
    pct, rest = min(100, max(0, more[-1])), t[5:]
    of = lambda c: next((x[1:] for x in rest if x[:1].lower() == c and len(x) > 1), "")
    if pattern := own_pattern(row):  # ponytail: one share for all walls ("12,13" differs per wall)
        n = collections.Counter(int(x.strip("[]")) for x in re.findall(r"\d|\[\d+\]", pattern))
        n = {{1: a, 2: b}.get(i, i): k for i, k in n.items()}
        n = n if len(n) > 1 else {a: 0, b: 0} | n
        return colormix.norm(list(n), list(n.values()))
    g, w = of("g"), of("w")
    ids = [int(x) for x in (g.strip("/").split("/") if "/" in g else g)] if g else []
    if len(ids) >= 3:
        ws = [int(x) for x in w.split("/")] if re.fullmatch(r"\d+(/\d+)*", w) else []
        return colormix.norm(ids, ws if len(ws) == len(ids) and any(ws) else [1] * len(ids))
    r = re.fullmatch(r"1/(0?\.\d+)/(0?\.\d+)", of("r"))
    if r:  # Z gradient 'r1/<A share at bottom>/<A share at top>' (fractions of the pair a,b)
        s, e = round(100 * float(r[1])), round(100 * float(r[2]))
        if abs(s - e) >= 5:  # less is no gradient for Orca
            return (a, b), (s, 100 - s), (s, e)  # 3rd item: gradient (A% bottom, A% top); ws = bottom split
    ws = (100 - pct, pct)
    return colormix.norm((a, b), ws if exact else colormix.layers(ws))


def encode_mix(ids, weights, grad=None):
    if grad:  # ids stay in given order: A is the bottom-dominant (or start) component
        (a, b), (s, e) = ids, grad
        return f"{a},{b},1,1,{100 - round((s + e) / 2)},0,r1/{s / 100:.4f}/{e / 100:.4f}"
    ids, ws = colormix.norm(ids, weights)
    if len(ids) == 2:
        return f"{ids[0]},{ids[1]},1,1,{ws[1]}"
    pct = round(100 * ws[1] / (ws[0] + ws[1]))
    g = "".join(map(str, ids)) if max(ids) < 10 else "/".join(map(str, ids))
    return f"{ids[0]},{ids[1]},1,1,{pct},0,g{g},w{'/'.join(map(str, ws))},m0"  # m0 = layer cycle (Orca's choice for 3+)


def layer_pattern(ids, weights):
    """row of a mix as a hand-made layer pattern: whole layers in turn, also where Orca splits the layers. In it 1 and 2
    are the row's a and b, any other number is the filament itself, so a and b are the two lowest"""
    parts, seq, total = sorted(zip(ids, weights)), [], sum(weights)
    left = [0] * len(parts)
    for _ in range(total // math.gcd(*weights)):
        left = [x + w for x, (_, w) in zip(left, parts)]
        k = left.index(max(left))
        left[k] -= total
        seq.append(k + 1 if k < 2 else parts[k][0])
    return f"{parts[0][0]},{parts[1][0]},1,1,50,0,{''.join(str(i) if i < 10 else f'[{i}]' for i in seq)}"


def enabled_mixes(mix):
    """the rows that have a filament number: not the switched off or deleted ones"""
    return [x for x in mix.split(";") if x and x.split(",")[2:3] != ["0"] and "d1" not in x.split(",")]


def known_mixes(mix, n):
    """a project's mixed_filament_definitions without the rows that Orca skips with n filaments. Orca's own automatic
    rows (custom = 0) become custom: its CLI has no automatic ones, a part on such a mix came out in filament 1"""
    out = []
    for t in (x.split(",") for x in mix.split(";") if x):
        try:
            if max(*parse_mix_row(",".join(t))[0], int(t[0]), int(t[1])) > n:
                continue
        except ValueError:
            continue
        out.append(",".join(t[:3] + ["1"] + t[4:] if len(t) > 4 else t))
    return ";".join(out)


def opt_recipe(o):
    """mix option (ids/weights or a/b/pct, gradient) -> normalized recipe"""
    if o.get("gradient"):
        s, e = o["gradient"]
        return tuple(o["ids"]), (s, 100 - s), (s, e)
    if o.get("ids"):
        return colormix.norm(o["ids"], o["weights"])
    return colormix.norm((int(o["a"]), int(o["b"])), (100 - int(o.get("pct", 50)), int(o.get("pct", 50))))


def flag(r, k, default=False):
    """a yes/no field of a request. Only a real true or false counts: the text "false" would mean yes to Python"""
    if r.get(k) is None:
        return default
    if not isinstance(r[k], bool):
        raise ValueError(f"{k} must be true or false, not {r[k]!r}")
    return r[k]


def may_mix(fils):
    """the slots of filaments [{type, loaded?}] that may be mixed with each other: loaded, of one material"""
    by = {}
    for i, f in enumerate(fils, 1):
        if f.get("loaded") is not False:
            by.setdefault(f.get("type"), []).append(i)
    return list(by.values())


def write_file(p, data):
    """write p whole or not at all: a full disk or a power cut never leaves half a file"""
    tmp = p.with_name(p.name + ".tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def mesh_key(p):
    """id of a part's mesh for browser caching: mesh edits always assign new verts/tris lists (never mutate),
    so the key lives as long as both lists are the same objects; copies made by own_geo share it"""
    k = p.get("_k")
    if not k or k[0] is not p["verts"] or k[1] is not p["tris"]:
        k = p["_k"] = (p["verts"], p["tris"], uuid.uuid4().hex[:12])
    return k[2]


class GeoStore(dict):
    """Immutable geometries by gid, lazily loaded. A gid = shape (verts/tris/types, stored once per shape id) + per-gid
    names and paint. Paint strokes / renames make a new gid that shares the shape, so undo snapshots stay cheap.
    Only the current objects stay in memory (keep)."""

    def __init__(self, d: Path):
        super().__init__()
        self.d = d
        d.mkdir(parents=True, exist_ok=True)
        self.shapes = {}

    def __missing__(self, gid):
        g = pickle.loads((self.d / f"g-{gid}.pkl").read_bytes())
        sid = g["shape"]
        shape = self.shapes.get(sid)
        if shape is None:  # list(): /api/geo reads without the lock
            shape = pickle.loads((self.d / f"s-{sid}.pkl").read_bytes())
            for p in shape:  # a step mostly changes one part: the others are the same lists again, not one more copy
                same = lambda q: q["verts"] == p["verts"] and q["tris"] == p["tris"]
                if q := next((q for s in list(self.shapes.values()) for q in s if same(q)), None):
                    p.update(verts=q["verts"], tris=q["tris"], _k=q["_k"])
                mesh_key(p)
            self.shapes[sid] = shape
        parts = [dict(sp, name=n, paint=pa) for sp, n, pa in zip(shape, g["names"], g["paint"])]
        geo = {"name": g["name"], "shape": sid, "parts": parts}
        self[gid] = geo
        return geo

    def keep(self, gids, shapes=20):
        """forget the other geometries; they load again when an undo needs them. shapes: how many meshes stay besides,
        an undo of the last steps must not send a big model to the browsers again"""
        for gid in list(self):
            if gid not in gids:
                self.pop(gid, None)
        used = {g.get("shape") for g in list(self.values())}
        spare = [sid for sid in list(self.shapes) if sid not in used]
        for sid in spare[: max(0, len(spare) - shapes)]:
            self.shapes.pop(sid, None)

    def persist(self, gid):
        geo = self[gid]
        if not geo.get("shape"):
            geo["shape"] = uuid.uuid4().hex[:10]
        sid = geo["shape"]
        shape = [
            {"verts": p["verts"], "tris": p["tris"], "type": p.get("type", "normal_part")}
            | ({"marks": p["marks"]} if p.get("marks") else {})
            for p in geo["parts"]
        ]
        sp = self.d / f"s-{sid}.pkl"
        if not sp.exists():
            write_file(sp, pickle.dumps(shape))
        if sid not in self.shapes:
            for s, p in zip(shape, geo["parts"]):
                mesh_key(p)
                s["_k"] = p["_k"]
            self.shapes[sid] = shape
        write_file(
            self.d / f"g-{gid}.pkl",
            pickle.dumps(
                {
                    "name": geo["name"],
                    "shape": sid,
                    "names": [p["name"] for p in geo["parts"]],
                    "paint": [p.get("paint") for p in geo["parts"]],
                }
            ),
        )


# Orca U1 0.4 process presets (gen_presets.py). They leave out what they don't change; that has the value of the U1 base
# project, a plain "0.20mm Standard", or a setting of the user would survive the switch to a profile
_BASE = json.loads(threemf.BASE)
PRESETS = {
    n: {k: threemf.scalar(_BASE[k]) for k in sorted(threemf.SETTINGS)} | v
    for n, v in json.loads((Path(__file__).parent / "static/presets.json").read_text()).items()
}
NO_PROFILE = {
    k for k in threemf.SETTINGS if k.endswith("_filament")
}  # filament/colour assignments stay with the project


FILAMENTS, FLOW_KEYS = threemf.FILAMENTS, threemf.FLOW_KEYS


def filament_preset(cfg, i, preset):  # preset = name of a built-in or a {key: [values]} dict
    """cfg with Orca filament preset `preset` in slot i (0-based). Flow-variant keys are stored interleaved:
    filament i owns filament_flow_step_size[i] entries starting at the sum of the preceding sizes."""
    p = FILAMENTS[preset] if isinstance(preset, str) else preset
    cfg = dict(cfg)
    n = len(cfg["filament_type"])
    step = [int(x) for x in cfg.get("filament_flow_step_size") or ["1"] * n]
    a, b, L = sum(step[:i]), sum(step[: i + 1]), len(p.get("filament_flow_support", ["standard"]))
    pad = lambda v: (list(v) + [v[-1]] * L)[:L]
    base = json.loads(threemf.BASE)
    for k in p:  # an older project may lack some: with the wrong flow support Orca takes a neighbour's temperature
        if k not in cfg and k in base:
            cfg[k] = threemf.base_value(k, base, step)
    for k, v in cfg.items():
        if not isinstance(v, list):
            continue
        if k in FLOW_KEYS and len(v) == sum(step):
            cfg[k] = v[:a] + pad(p.get(k) or v[a:b]) + v[b:]
        elif k in p and len(v) == n:
            cfg[k] = v[:i] + [p[k][0]] + v[i + 1 :]
    step[i] = L
    cfg["filament_flow_step_size"] = [str(x) for x in step]
    return cfg


FIL_KEYS = set(threemf.FIL_SCHEMA)


def check_settings(new, keys, cur, what):
    """settings {key: value|null} from a client -> the same, checked and as Orca writes them. A value that is set
    already passes: an older project may hold one that is refused today"""
    out = {}
    for k, v in (new or {}).items():
        if k not in keys:
            raise KeyError(f"'{k}' is not {what}")
        out[k] = v if v is None or v == cur.get(k) else threemf.clean(k, v, threemf.SCHEMA[k])
    return out


def merge_settings(cur, new):
    """in place; null takes a setting off"""
    for k, v in new.items():
        if v is None:
            cur.pop(k, None)
        else:
            cur[k] = v


def same_value(a, b):
    try:
        return float(a) == float(b)
    except ValueError:
        return str(a) == str(b)


def set_filament_values(cfg, i, vals):
    """slot i (0-based): every flow variant of a key gets the same value"""
    cfg = dict(cfg)
    n = len(cfg["filament_type"])
    step = [int(x) for x in cfg.get("filament_flow_step_size") or ["1"] * n]
    a, b = sum(step[:i]), sum(step[: i + 1])
    for k, v in vals.items():
        if k not in FIL_KEYS or not isinstance(cfg.get(k), list):
            raise ValueError(f"'{k}' is not a filament setting")
        v = threemf.clean(k, v, threemf.FIL_SCHEMA[k])
        old = cfg[k]
        cfg[k] = (
            old[:a] + [v] * (b - a) + old[b:]
            if k in FLOW_KEYS and len(old) == sum(step)
            else old[:i] + [v] + old[i + 1 :]
        )
    return cfg


def slot_values(cfg, i):
    """slot i as a preset dict (inverse of filament_preset)"""
    n = len(cfg["filament_type"])
    step = [int(x) for x in cfg.get("filament_flow_step_size") or ["1"] * n]
    a, b = sum(step[:i]), sum(step[: i + 1])
    out = {}
    for k in FIL_KEYS | {"filament_flow_support", "filament_ids"}:
        v = cfg.get(k)
        if isinstance(v, list):
            out[k] = v[a:b] if k in FLOW_KEYS and len(v) == sum(step) else [v[i]]
    return out


def match_preset(type_, vendor="", sub=""):
    """best U1 preset for what the printer reports (type PLA/TPU..., vendor, sub_type) or None"""

    def rank(n, v):
        mine = v["filament_vendor"][0] == vendor
        word = sub or ("Basic" if mine else "")  # a Snapmaker PLA without a name of its own is no "PLA Wood"
        return 2 * mine + bool(word and word.lower() in n.lower()), -len(n), n

    return max((rank(n, v) for n, v in FILAMENTS.items() if v["filament_type"][0] == type_), default=[None])[-1]


class Session:
    HISTORY = 2000  # undo depth (snapshots are a few KB; geometry is shared)

    def __init__(self, jobs: Path, art: Path):
        self.jobs, self.art = jobs, art
        self.dir = jobs / os.environ.get("U1WEB_SESSION", "session")  # a 2nd instance (tests) uses its own
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.listeners = []  # callables(state as JSON text) for SSE
        self.edits = 0  # grows with every change of the plate, not with save/gap/lock: tells if a slice is outdated
        self.rev, self.st, self.cfg = 0, None, None
        self.geos = GeoStore(self.dir / "blobs")
        self.dirty = set()
        self._boxes = {}  # bbox(): (mesh keys, matrix) -> box
        self._sliced = {}  # plate -> what build() put into the 3MF that is being sliced, for after_slice()
        f = self.dir / "history.db"
        try:
            self.db = self._open_db(f)
        except sqlite3.DatabaseError as e:
            if type(e) is not sqlite3.DatabaseError:  # locked, full disk...: nothing is wrong with the file
                raise
            f.replace(f.with_name("history.db.damaged"))
            print(f"u1web: history.db is damaged ({e}), kept as history.db.damaged", file=sys.stderr)
            self.db = self._open_db(f)
        if (self.dir / "geos.pkl").exists():  # migrate the pre-history format (one pickle of everything)
            st = json.loads((self.dir / "state.json").read_text())
            old, cfg = pickle.loads((self.dir / "geos.pkl").read_bytes())
            for gid, g in old.items():
                self.geos[gid] = g
                self.geos.persist(gid)
            st["cfg_id"] = self._put_cfg(cfg)
            write_file(self.dir / "state.json", json.dumps(st).encode())
            (self.dir / "geos.pkl").rename(self.dir / "geos.pkl.migrated")
        self._start()

    @staticmethod
    def _open_db(f):
        db = sqlite3.connect(f, check_same_thread=False)
        db.executescript(
            "create table if not exists hist(id integer primary key, state text, label text, ts real);"
            "create table if not exists meta(k text primary key, v text);"
        )
        if (found := db.execute("pragma quick_check(1)").fetchone()[0]) != "ok":
            raise sqlite3.DatabaseError(found)
        return db

    def _start(self):
        """go on with the last state, or with the newest undo step whose files can all be read"""
        f = self.dir / "state.json"
        hist = self.db.execute("select id, state from hist where id <= ? order by id desc", (self._cursor(),))
        for i, text in itertools.chain([(None, f.read_bytes())] if f.exists() else [], hist):
            try:
                self.st, self.cfg = self._load(text)
                self.rev = self.st.get("rev", 0)
                self._wipe_state()  # a state from before 0.6 has no fps
                self.state()
            except Exception:
                print(f"u1web: {'state.json' if i is None else f'undo step {i}'} can't be used:", file=sys.stderr)
                traceback.print_exc()
                self.st = None
                continue
            # ids of deleted objects and of other projects are not used again (steps from before 0.6 start at o1 each)
            rows = self.db.execute("select state from hist")
            self.st["next"] = max([self.st["next"], *(json.loads(s)["next"] for (s,) in rows)])
            if i is not None:
                self.db.execute("insert or replace into meta values ('cursor', ?)", (str(i),))
                self._commit(record=False)
            elif not self._cursor():  # no history yet
                self._commit(label="start")
            try:
                self._gc()
            except Exception:  # only costs disk space
                traceback.print_exc()
            return
        self.new()

    def _load(self, text):
        """(state, config) of a stored state; raises when one of its files is missing or damaged"""
        st = json.loads(text)
        cfg = self._get_cfg(st["cfg_id"])
        st["bed"] = threemf.bed(cfg)
        st["mix"] = known_mixes(st["mix"], len(st["filaments"]))
        st.setdefault("locks", {})
        for f in st["filaments"]:
            f["colour"] = threemf.hex_colour(f["colour"])
        w = st["wipe"]
        if "fps" not in w and st.get("plates", 1) == 1:  # before 0.6 one measured footprint served every plate
            w["seen"] = [[None, w["fp"]]]
        for o in st["objects"]:
            self.geos[o["gid"]]
            o.setdefault("plate", 1)
            if o.get("lock"):  # before 0.6 a lock was kept in its object
                st["locks"][o["id"]] = o.pop("lock")
        return st, cfg

    # ---------- persistence / history / broadcast
    @contextlib.contextmanager
    def _edit(self):
        """all or nothing: when anything inside fails, the session is as it was before (may be nested)"""
        with self.lock:
            old, dirty = (copy.deepcopy(self.st), self.cfg, self.rev, self.edits), set(self.dirty)
            try:
                yield
            except BaseException:
                self.db.rollback()
                self.st, self.cfg, self.rev, self.edits = old
                for gid in self.dirty - dirty:
                    self.geos.pop(gid, None)
                self.dirty = dirty
                raise

    def _put_cfg(self, cfg):
        import hashlib

        b = json.dumps(cfg, sort_keys=True).encode()
        cid = hashlib.sha1(b).hexdigest()[:12]
        p = self.geos.d / f"c-{cid}.json"
        if not p.exists() or p.read_bytes() != b:  # a damaged one is made whole again
            write_file(p, b)
        return cid

    def _get_cfg(self, cid):
        return threemf.repair(json.loads((self.geos.d / f"c-{cid}.json").read_bytes()))

    def _user_file(self, name, new=None):
        """read (or write) one of the user's own preset files. An unreadable one is set aside, not written over"""
        p = self.dir / name
        if new is not None:
            return write_file(p, json.dumps(new, indent=1).encode())
        with self.lock:
            try:
                return json.loads(p.read_bytes()) if p.exists() else {}
            except ValueError:
                p.replace(p.with_name(name + ".damaged"))
                print(f"u1web: {name} is damaged, kept as {name}.damaged", file=sys.stderr)
                return {}

    def _cursor(self):
        r = self.db.execute("select v from meta where k='cursor'").fetchone()
        return int(r[0]) if r else 0

    def _commit(self, label=None, record=True):
        """store the state as it is now and send it to every window. Call it last in an op, inside _edit: a state that
        can't be written or shown fails here, before anything is kept"""
        import time

        label = label or getattr(self, "_label", None)
        for gid in list(self.dirty):
            if gid in self.geos:
                self.geos.persist(gid)
        if record and self.st.get("result") and not str(label or "").startswith("open "):
            self.st["result"] = dict(self.st["result"], stale=True)  # the plate changed since slicing
        self._wipe_state()
        self.rev += 1
        self.edits += record
        self.st["rev"] = self.rev
        cur, snap = self._cursor(), json.dumps(dict(self.st, result=None, locks={}))  # locks aren't undoable
        if record:  # new edit after an undo drops the redo branch
            self.db.execute("delete from hist where id > ?", (cur,))
            new = self.db.execute(
                "insert into hist(state, label, ts) values (?, ?, ?)", (snap, label or "edit", time.time())
            ).lastrowid
            self.db.execute("insert or replace into meta values ('cursor', ?)", (str(new),))
            self.db.execute("delete from hist where id <= ?", (new - self.HISTORY,))
        else:  # no step of its own (saved under a new name, tower measured...): coming back to this step keeps it
            self.db.execute("update hist set state = ? where id = ?", (snap, cur))
        for o in self.st["objects"]:
            if not any(p["verts"] for p in self.geos[o["gid"]]["parts"]):
                raise ValueError(f"{o['name']} is empty: it has no triangles")
        text = json.dumps(self.state(), allow_nan=False)
        write_file(self.dir / "state.json", json.dumps(self.st).encode())
        self.db.commit()
        self.dirty.clear()
        gids = {o["gid"] for o in self.st["objects"]}
        self.geos.keep(gids)
        self._push(text)

    def _push(self, s=None):
        """send the state to every window. When it can't be built they keep their connection and get the next one"""
        try:
            s = s or json.dumps(self.state())  # text, made under the lock: the lists inside keep changing later
        except Exception:
            return traceback.print_exc()
        for f in list(self.listeners):
            f(s)

    def _step(self, direction):
        with self._edit():
            cur = self._cursor()
            q = (
                "select id, state, label from hist where id < ? order by id desc"
                if direction < 0
                else "select id, state, label from hist where id > ? order by id"
            )
            for row in self.db.execute(q, (cur,)):
                try:
                    st, cfg = self._load(row[1])
                    break
                except Exception:  # one of its files is damaged: take the next step
                    traceback.print_exc()
            else:
                raise ValueError("nothing to " + ("undo" if direction < 0 else "redo"))
            undone = self.db.execute("select label from hist where id = ?", (cur,)).fetchone()
            crossed = (undone[0] if undone else "") if direction < 0 else row[2]
            now = self.st
            st.update(result=None, gap=self.gap(), locks=now["locks"], next=max(st["next"], now["next"]))
            if st.get("proj") == now.get("proj") and not crossed.startswith("open "):  # the same project
                st.update(name=now["name"], file=now.get("file"))
                if now.get("result"):
                    st["result"] = dict(now["result"], stale=True)  # undo/redo changes the plate too
            if st["cfg_id"] != now["cfg_id"]:
                self.cfg = cfg
            self.st = st
            self.db.execute("insert or replace into meta values ('cursor', ?)", (str(row[0]),))
            self.edits += 1
            self._commit(record=False)
            return {"ok": True, "rev": self.rev, "msg": ("undo: " if direction < 0 else "redo: ") + crossed}

    def undo(self):
        return self._step(-1)

    def redo(self):
        return self._step(+1)

    def history(self, n=20):
        cur = self._cursor()
        return [
            {"id": i, "label": lab, "current": i == cur, "undone": i > cur}
            for i, lab in self.db.execute("select id, label from hist order by id desc limit ?", (n,)).fetchall()
        ]

    def _gc(self):
        """drop blobs no snapshot references any more"""
        gids, cids = set(), set()
        for (st,) in self.db.execute("select state from hist"):
            st = json.loads(st)
            cids.add(st.get("cfg_id"))
            gids |= {o["gid"] for o in st["objects"]}
        gids |= {o["gid"] for o in self.st["objects"]}
        cids.add(self.st.get("cfg_id"))
        shapes = set()
        for p in self.geos.d.glob("g-*.pkl"):
            if p.stem[2:] not in gids:
                p.unlink()
                continue
            try:
                shapes.add(pickle.loads(p.read_bytes())["shape"])
            except Exception as e:  # undo skips the steps that need it
                print(f"u1web: {p.name} is damaged ({e})", file=sys.stderr)
        for p in self.geos.d.glob("s-*.pkl"):
            if p.stem[2:] not in shapes:
                p.unlink()
        for p in self.geos.d.glob("c-*.json"):
            if p.stem[2:] not in cids:
                p.unlink()
        for p in self.geos.d.glob("*.tmp"):  # a write that was cut off
            p.unlink()

    def _rebase_u1(self):
        """A project imported from another slicer/printer (e.g. Bambu X1C) keeps that machine's settings: a U1 profile
        layered on top shows everything as modified and Orca rejects the mix (-51). Swap in the U1 base config,
        keeping the filament count, colours and materials (re-matched to U1 presets) and what the user has set here
        since. -> materials that have no preset here, as messages"""
        if self.cfg.get("printer_model") == "Snapmaker U1":
            return []
        fils, known, mine, notes = self.st["filaments"], self.fil_presets(), self.my_changes(), []
        self.cfg = threemf.fit_flush(threemf.resize_slots(json.loads(threemf.BASE), len(fils)))
        self._put_colours([])
        for i, f in enumerate(fils):
            own, t = f.get("own") or {}, f["type"]
            # ABS-GF without a preset of its own is closer to ABS than to the PLA of the base project
            p = f.get("preset") if f.get("preset") in known else match_preset(t) or match_preset(t.split("-")[0])
            if p:
                self._put_preset(i, p)
            if own:
                self._put_values(i, own)
            f.update(type=self.cfg["filament_type"][i], preset=self.cfg["filament_settings_id"][i])
            if f["type"] != t:
                notes.append(f"filament {i + 1}: there is no U1 preset for {t}, it has {f['preset']} now")
        self.st["bed"] = threemf.bed(self.cfg)
        base = self.st["settings"] = {k: threemf.scalar(self.cfg[k]) for k in threemf.SETTINGS if k in self.cfg}
        self.st["overrides"] = {k: v for k, v in mine.items() if k in base and v != str(base[k])}
        return notes

    def my_changes(self):
        """{key: value} the user changed on top of the applied profile (or of the project, with no profile): edits,
        the supports button, and values set back to the project's. These survive a profile switch (keep=[keys])."""
        ref = self.st.get("profile_ov", self.st["overrides"]) if self.st.get("profile") else {}
        ov = self.st["overrides"]
        mine = {k: v for k, v in ov.items() if v != ref.get(k)}
        mine.update({k: str(self.st["settings"].get(k)) for k in ref if k not in ov})
        return mine

    def profile_status(self):
        """(name, modified) for the profile dropdown: the applied profile, else the project's own process preset
        (print_settings_id minus its "@Snapmaker U1 ..." suffix) when that is one of ours. modified = the overrides
        differ from what applying the profile produced (none, for the project default)"""
        name = self.st.get("profile") or str(self.cfg.get("print_settings_id") or "").split(" @")[0]
        ref = (
            self.st.get("profile_ov", self.st["overrides"]) if self.st.get("profile") else {}
        )  # no ref (old state) = unmodified
        if name not in PRESETS and name not in self._profiles()["global"]:
            return None, bool(self.st["overrides"])
        return name, self.st["overrides"] != ref

    slicing = False  # a slice is running (shared by every window via the state push)

    def set_slicing(self, v):
        with self.lock:
            self.slicing = v
            self._push()

    def state(self):
        with self.lock:  # the undo cursor is read through the one shared database connection
            s = dict(self.st)
            s["slicing"] = self.slicing
            s["gap"] = self.gap()
            s["profile"], s["profile_modified"] = self.profile_status()
            s["my_changes"] = self.my_changes()
            s["profiles_rev"] = self._profiles()["rev"]
            locks = s.pop("locks")
            s["objects"] = [
                dict(
                    o,
                    **({"lock": locks[o["id"]]} if o["id"] in locks else {}),
                    parts=[
                        {"name": p["name"], "type": p.get("type", "normal_part")} for p in self.geos[o["gid"]]["parts"]
                    ],
                    pcfg=self.pcfg(o),
                    shape=self.geos[o["gid"]].get("shape"),
                )
                for o in self.st["objects"]
            ]
            s["filaments"] = self.fil_info()
            s["mix"] = ";".join(encode_mix(*r) for r in self.mix_rows())  # with the shares they print with
            s["mix_colours"] = self.mix_colours()
            cur = self._cursor()
            s["can_undo"] = bool(self.db.execute("select 1 from hist where id < ?", (cur,)).fetchone())
            s["can_redo"] = bool(self.db.execute("select 1 from hist where id > ?", (cur,)).fetchone())
            return s

    def geo(self, gid, have=()):
        """have = mesh keys the browser already holds: those parts come without "pos" (moving a modifier inside a
        1.8M-triangle model must not resend the 88 MB model)"""
        g = self.geos[gid]
        out = []
        for p in g["parts"]:
            k = mesh_key(p)
            d = {"name": p["name"], "type": p.get("type", "normal_part"), "key": k, "paint": self._paint_b64(p)}
            if k not in have:
                d["pos"] = threemf.pos_b64(p["verts"], p["tris"])
            out.append(d)
        return {"gid": gid, "shape": g.get("shape"), "parts": out}

    def _tree_paint(self, o, parts, region, st, detail):
        """paint the region with filament st in Orca paint trees. region(part) -> (triangle index, its corners in world
        mm, classifier) of the triangles to look at, so a stretched object gets a round spot too.
        Returns (triangles changed, any triangle in the region at all)"""
        tree = lambda code, v, cl, st: paintree.paint(paintree.decode(code), v, cl, st, detail)
        old, new, n = self.geos[o["gid"]]["parts"], {}, 0
        for i in parts:
            paint_ = list(old[i].get("paint") or [None] * len(old[i]["tris"]))
            for t, v, cl in region(old[i]):
                if cl(v) and (code := paintree.encode(tree(paint_[t], v, cl, st))) != paint_[t]:
                    paint_[t] = code
                    new[i] = paint_
                    n += 1
        if not n:  # nothing there, or all of it has that filament already: a filament that doesn't exist would tell
            was = lambda i, t: (old[i].get("paint") or {t: None})[t]
            return 0, any(
                cl(v) and tree(was(i, t), v, cl, -1) != paintree.decode(was(i, t))
                for i in parts
                for t, v, cl in region(old[i])
            )
        g = self.own_geo(o)
        for i, paint_ in new.items():
            g["parts"][i]["paint"] = paint_ if any(paint_) else None
        return n, True

    def paint(self, gid):
        return {"gid": gid, "parts": [self._paint_b64(p) for p in self.geos[gid]["parts"]]}

    @staticmethod
    def _paint_b64(p):
        """{s: state per base triangle (255 = split, drawn by its leaves), lp: leaf triangles (float32 xyz, "
        "local), ls: leaf states}"""
        import base64
        import struct

        if not p.get("paint"):
            return None
        st, lp, ls = bytearray(), [], bytearray()
        for t, code in enumerate(p["paint"]):
            if not code:
                st.append(0)
                continue
            nd = paintree.decode(code)
            s = paintree.state_of(nd)
            st.append(min(s, 255))
            if s == 255:
                v = tuple(p["verts"][i] for i in p["tris"][t])
                for tri, ls_ in paintree.leaves(nd, v):
                    lp += [c for q in tri for c in q]
                    ls.append(min(ls_, 254))
        e = lambda b: base64.b64encode(bytes(b)).decode()
        return {"s": e(st), "lp": e(struct.pack(f"<{len(lp)}f", *lp)), "ls": e(ls)}

    def _put_geo(self, gid, geo):
        geo.setdefault("shape", None)
        self.geos[gid] = geo
        self.dirty.add(gid)

    # ---------- loading
    def load_scene(self, ui, geos, name, path=None):
        """path = the project's own file in the models folder: Save may write it without asking. -> warnings"""
        tag = uuid.uuid4().hex[:6]  # gids must be unique across loads: browsers cache geometry by gid
        for g, v in geos.items():
            self._put_geo(f"{tag}{g}", v)
        for o in ui["objects"]:
            o["gid"] = f"{tag}{o['gid']}"
        self.cfg = ui.pop("cfg")
        n = self.st["next"] if self.st else 0  # object ids are never used again, not even in another project
        objs = []
        for o in ui["objects"]:
            n += 1
            objs.append(
                {
                    "id": f"o{n}",
                    "gid": o["gid"],
                    "name": o["name"],
                    "m": o["m"],
                    "ext": [p["extruder"] for p in o["parts"]],
                    "cfg": o.get("cfg", {}),
                    "pcfg": o.get("pcfg") or [{} for _ in o["parts"]],
                    "plate": o.get("plate", 1),
                    **({"role": o["role"]} if o.get("role") else {}),
                }
            )
        w, warn = ui["wipe"], ui.get("warnings", [])
        w["fp"] = [-6, 37, -6, 37]  # shown until a plate needs a tower, see tower()
        self.st = {
            "gap": self.gap() if self.st else GAP,
            "rev": self.rev,
            "proj": tag,  # which project a slice belongs to
            "name": Path(name).stem if name != "new" else "",
            "file": path,
            "locks": self.st["locks"] if self.st else {},  # an undo may bring the locked object back
            "bed": ui["bed"],
            "filaments": ui["filaments"],
            "wipe": w,
            "mix": known_mixes(ui.get("mix", ""), len(ui["filaments"])),
            "settings": ui["settings"],
            "overrides": {},
            "objects": objs,
            "next": n,
            "result": None,
            "plates": max([ui.get("plates", 1)] + [o["plate"] for o in objs]),
            "cfg_id": self._put_cfg(self.cfg),
        }
        self._find_changes()
        top = len(ui["filaments"]) + len(self.mixes())
        named = {v for *_, v in self._filament_settings(objs, project=True)}
        if none := sorted(i for i in self.used_filaments() | named if i > top):
            self._remap(objs, lambda e: e if e <= top else 1)
            warn.append(
                f"Filament {', '.join(map(str, none))} does not exist in this file: what used it has filament 1"
            )
        self.fix_wipe()
        self._commit(label=f"open {name}")
        self.geos.keep({o["gid"] for o in objs}, shapes=0)
        return warn

    def _find_changes(self):
        """a U1 project that names one of our profiles: what differs from the profile are the user's own changes, to be
        shown as such and to go away when the profile is applied again"""
        st, cfg, name = self.st, dict(self.cfg), self.profile_status()[0]
        vals = PRESETS.get(name) or self._profiles()["global"].get(name)
        if not vals or cfg.get("printer_model") != "Snapmaker U1":
            return
        one = lambda k: not isinstance(cfg[k], list) or len(set(cfg[k])) == 1  # not a value of its own per nozzle
        now = {k: str(v) for k, v in st["settings"].items() if k not in NO_PROFILE and one(k)}
        differ = lambda vals: {k: str(v) for k, v in vals.items() if k in now and not same_value(now[k], v)}
        new = differ(vals)
        if name in PRESETS and len(new) >= 10:  # until 2026-12 a save named the profile the project came with
            near = min(PRESETS, key=lambda n: len(differ(PRESETS[n])))
            if 2 * len(differ(PRESETS[near])) <= len(new):
                new = differ(PRESETS[near])
                st.update(profile=near, profile_ov={})
        for k, v in new.items():
            st["overrides"][k], st["settings"][k] = now[k], v
            cfg[k] = [v] * len(cfg[k]) if isinstance(cfg[k], list) else v
        self._use_cfg(cfg)

    def open(self, data, name, path=None):
        """-> warnings: what of the file could not be kept"""
        with self._edit():
            try:
                ui, geos = threemf.parse(data)
            except Exception as e:
                raise ValueError(f"{name} could not be opened ({str(e) or type(e).__name__})") from e
            return self.load_scene(ui, geos, name, path)

    def new(self):
        with self._edit():
            self.load_scene(threemf.new_scene(), {}, "new")

    def add(self, data, name, plate=None, files=None):
        """STL or 3MF (or `files` = [(data, name), ...] in one undo step) -> new objects, then arrange.
        A file that fails to parse is skipped and listed in self.add_skipped as (name, reason) when there are
        several. self.add_warnings: what of the files could not be kept"""
        with self._edit():
            files = files or [(data, name)]
            plate = self._plate(plate, new=True, default=1)
            ids, notes, self.add_skipped, self.add_warnings = [], [], [], []
            for d, n in files:
                try:
                    with self._edit():
                        a, note, warn = self._add_one(d, n, plate)
                except Exception as e:
                    if len(files) == 1:
                        raise ValueError(f"{n} could not be read ({str(e) or type(e).__name__})") from e
                    self.add_skipped.append((n, "broken or empty model, could not be read"))
                    continue
                self.add_warnings += warn if len(files) == 1 else [f"{n}: {w}" for w in warn]
                ids += [o["id"] for o in a]
                if note:
                    notes.append(note if len(files) == 1 else f"{n}: {note}")
            if not ids:
                raise ValueError("; ".join(["nothing could be added", *self.add_warnings]))
            self.arrange(plate)
            self.fix_wipe()
            on = sorted({o["plate"] for o in self.st["objects"] if o["id"] in ids})
            notes = ["colours: " + "; ".join(notes)] if notes else []
            if on != [plate]:
                notes.append(f"added on plate {', '.join(map(str, on))}")
            self.add_msg = "; ".join(notes) or None
            self._label = f"add {name}"
            self._commit()
            return ids

    def _add_one(self, data, name, plate):
        """-> (new objects, how the file's colours were mapped, warnings)"""
        if name.lower().endswith(".stl"):
            gid = "x" + uuid.uuid4().hex[:6]
            self._put_geo(gid, threemf.load_stl(data, Path(name).stem))
            o = self._new_obj(gid, Path(name).stem, [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0], [1], {})
            o["plate"] = plate
            self.drop(o)
            return [o], None, []
        ui, geos = threemf.parse(data)
        ren = {g: "x" + uuid.uuid4().hex[:6] for g in geos}
        for g, v in geos.items():
            self._put_geo(ren[g], v)
        added = []
        for q in ui["objects"]:
            o = self._new_obj(ren[q["gid"]], q["name"], q["m"], [p["extruder"] for p in q["parts"]], q["cfg"])
            o.update(plate=plate, pcfg=q["pcfg"], **({"role": q["role"]} if q["role"] else {}))
            self.drop(o)
            added.append(o)
        # map the file's own colours onto this project's filaments (+ mixes)
        new, notes = {}, []
        if ui["colours"]:
            exact = str(ui["settings"].get("dithering_local_z_mode")) == "1"
            mixes = enabled_mixes(known_mixes(ui["mix"], len(ui["filaments"])))
            rows = [parse_mix_row(x, exact) for x in mixes]
            pal = [f["colour"] for f in ui["filaments"]] + self.mix_colours(ui["filaments"], rows)
            for i in sorted({*self.used_ids(added), *(v for *_, v in self._filament_settings(added))}):
                if i <= len(pal):
                    best = self._options(pal, rows, i, self.st["filaments"])[0]
                    new[i] = self._option_id(best)
                    notes.append(f"{pal[i - 1]}→{new[i]} (ΔE {best['de']})")
        else:  # our own generators' files say only which filament a part has
            new = {i: i for i in range(1, len(self.st["filaments"]) + 1)}
        self._remap(added, lambda e: new.get(e, 1))
        return added, ", ".join(notes), ui["warnings"]

    def _new_obj(self, gid, name, m, ext, cfg):
        self.st["next"] += 1
        o = {
            "id": f"o{self.st['next']}",
            "gid": gid,
            "name": name,
            "m": list(m),
            "ext": list(ext),
            "cfg": dict(cfg),
            "pcfg": [{} for _ in ext],
            "plate": 1,
        }
        self.st["objects"].append(o)
        return o

    def _copy(self, src, gid, name, ext, pcfg):
        """new object like src (place, plate, role, settings) with another geometry"""
        o = self._new_obj(gid, name, src["m"], ext, src["cfg"])
        o.update(pcfg=[dict(c) for c in pcfg], plate=src["plate"], **({"role": src["role"]} if src.get("role") else {}))
        return o

    # ---------- profiles (a library outside the undo history; applying one is an undoable edit)
    def _profiles(self):
        """rev counts the changes: the windows reload the list when it grows"""
        return {"global": {}, "object": {}, "rev": 0} | self._user_file("profiles.json")

    def _put_profiles(self, u):
        u["rev"] += 1
        self._user_file("profiles.json", u)
        self._push()

    def profiles(self):
        u = self._profiles()
        return {
            "global": [{"name": n, "builtin": True, "count": len(v)} for n, v in PRESETS.items()]
            + [{"name": n, "builtin": False, "count": len(v)} for n, v in u["global"].items()],
            "object": [{"name": n, "builtin": False, "count": len(v), "settings": v} for n, v in u["object"].items()],
            "active": self.profile_status()[0],
        }

    def profile_save(self, kind, name, oid=None, part=None):
        """global: every effective print setting (minus filament assignments); object: the object's overrides"""
        with self.lock:
            name = (name or "").strip()
            if not name:
                raise ValueError("profile needs a name")
            if kind == "global" and name in PRESETS:
                raise ValueError(f"'{name}' is a built-in Orca preset — pick another name")
            if kind == "global":
                vals = {
                    k: str(v)
                    for k, v in {**self.st["settings"], **self.st["overrides"]}.items()
                    if k in threemf.SETTINGS and k not in NO_PROFILE
                }
            else:
                o = self.obj(oid)
                src = o["cfg"] if part is None else self.pcfg(o)[self.part_index(o, part)]
                vals = {k: v for k, v in src.items() if k not in NO_PROFILE}
                if not vals:
                    raise ValueError(f"this {'object' if part is None else 'part'} has no own settings to save")
            u = self._profiles()
            u.setdefault(kind, {})[name] = vals
            self._put_profiles(u)
            if kind == "global":  # it is the profile in use now, and nothing differs from it
                with self._edit():
                    ov = {k: v for k, v in self.st["overrides"].items() if k not in NO_PROFILE}
                    self.st.update(profile=name, profile_ov=ov)
                    self._commit(record=False)
            return {"ok": True, "msg": f"saved {kind} profile '{name}' ({len(vals)} settings)"}

    def fil_presets(self):
        """built-in Orca filament presets + the user's own (filaments.user.json)"""
        u = self._user_file("filaments.user.json")
        return {**FILAMENTS, **{n: v for n, v in u.items() if v.get("filament_type")}}  # empty: saved from "slot 0"

    def filament_save(self, i, name):
        """save project filament slot i (1-based) as the user's preset `name` and label the slot with it"""
        with self.lock:
            name = (name or "").strip()
            if not name:
                raise ValueError("preset needs a name")
            if name in FILAMENTS:
                raise ValueError(f"'{name}' is a built-in preset — pick another name")
            i = self._filament(i, mixes=False)
            v = slot_values(self.cfg, i - 1)
            v["filament_settings_id"] = [name]
            self._user_file("filaments.user.json", {**self._user_file("filaments.user.json"), name: v})
            return self.op({"op": "set_filament_preset", "filament": i, "preset": name})

    def filament_delete(self, name):
        with self.lock:
            u = self._user_file("filaments.user.json")
            u.pop(name, None)
            self._user_file("filaments.user.json", u)
            return {"ok": True, "msg": f"deleted '{name}'"}

    def profile_delete(self, kind, name):
        with self.lock:
            u = self._profiles()
            u.get(kind, {}).pop(name, None)
            self._put_profiles(u)
            return {"ok": True, "msg": f"deleted '{name}'"}

    # ---------- numbers from outside: every op checks them here
    @staticmethod
    def _int(v, what):
        try:
            if isinstance(v, bool) or float(v) % 1:
                raise ValueError
            return int(float(v))
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"{what} must be a whole number, not {v!r}") from None

    @staticmethod
    def _num(v, what):
        try:
            if isinstance(v, bool) or not math.isfinite(float(v)):
                raise ValueError
            return float(v)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"{what} must be a number, not {v!r}") from None

    def _xyz(self, v, what, none=False):
        """[x, y, z]; none: an axis may be null"""
        if not isinstance(v, (list, tuple)) or len(v) != 3:
            raise ValueError(f"{what} must be three numbers [x, y, z], not {v!r}")
        return [None if none and c is None else self._num(c, what) for c in v]

    def _size(self, v):
        if min(size := self._xyz(v, "size")) <= 0:
            raise ValueError("every side must be more than 0 mm")
        return size

    def _filament(self, v, mixes=True, none=False):
        """a filament number: 1-based, the mixes follow the physical ones; none: 0 = no filament is allowed too"""
        i, n = self._int(v, "filament"), len(self.st["filaments"])
        top = n + (len(self.mixes()) if mixes else 0)
        if not (0 if none else 1) <= i <= top:
            raise ValueError(f"filament {i} does not exist (the project has 1 to {top})")
        return i

    def _plate(self, v, new=False, default=None):
        """a plate number, 1-based; new: the one after the last is allowed too; default: when it is left out"""
        p = default if v is None and default else self._int(v, "plate")
        if not 1 <= p <= self.nplates() + new:
            raise ValueError(f"plate {p} does not exist")
        return p

    def part_index(self, o, part):
        """index (0-based) or name of a part of o -> its index"""
        parts = self.geos[o["gid"]]["parts"]
        if isinstance(part, str) and not part.isdigit():
            hit = [i for i, p in enumerate(parts) if p["name"].lower() == part.lower()]
            if not hit:
                raise KeyError(f"part '{part}' not found in {o['name']}")
            return hit[0]
        i = self._int(part, "part")
        if not 0 <= i < len(parts):
            raise ValueError(f"{o['name']} has no part {i} (its parts are 0 to {len(parts) - 1})")
        return i

    @staticmethod
    def _colour(v):
        m = re.fullmatch(r"(#[0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?", str(v))
        if not m:
            raise ValueError(f"bad colour '{v}': #RRGGBB expected")
        return m[1].upper()

    # ---------- geometry helpers
    def obj(self, ref):
        for o in self.st["objects"]:
            if o["id"] == ref:
                return o
        hits = [o for o in self.st["objects"] if o["name"].lower() == str(ref).lower()]
        if len(hits) == 1:
            return hits[0]
        raise KeyError(f"object '{ref}' not found" if not hits else f"name '{ref}' is ambiguous, use id")

    def bbox(self, o):
        parts = self.geos[o["gid"]]["parts"]
        # modifiers etc. don't count for size/placement
        solid = [p for p in parts if p.get("type", "normal_part") == "normal_part"] or parts
        m = o["m"]
        key = (*map(mesh_key, solid), *m)
        if key not in self._boxes:
            if len(self._boxes) > 5000:
                self._boxes.clear()
            box = []
            for j in range(3):
                a, b, c, d = m[j], m[3 + j], m[6 + j], m[9 + j]
                q = [x * a + y * b + z * c for p in solid for x, y, z in p["verts"]]
                box += [min(q) + d, max(q) + d]
            self._boxes[key] = box
        return list(self._boxes[key])

    @staticmethod
    def _world(o):
        """point of object o -> where it is on the plate (mm)"""
        m = o["m"]
        return lambda v: (
            v[0] * m[0] + v[1] * m[3] + v[2] * m[6] + m[9],
            v[0] * m[1] + v[1] * m[4] + v[2] * m[7] + m[10],
            v[0] * m[2] + v[1] * m[5] + v[2] * m[8] + m[11],
        )

    def translate(self, o, dx=0, dy=0, dz=0):
        o["m"][9] += dx
        o["m"][10] += dy
        o["m"][11] += dz

    def drop(self, o):
        self.translate(o, dz=-self.bbox(o)[4])

    def rotate(self, o, deg):
        """about the bbox centre, counter-clockwise seen from above"""
        b = self.bbox(o)
        cx, cy = (b[0] + b[1]) / 2, (b[2] + b[3]) / 2
        a = math.radians(deg)
        c, s = math.cos(a), math.sin(a)
        m = o["m"]
        for r in (0, 3, 6):  # R' = R * Rz  (row vectors)
            x, y = m[r], m[r + 1]
            m[r], m[r + 1] = x * c - y * s, x * s + y * c
        tx, ty = m[9] - cx, m[10] - cy
        m[9], m[10] = tx * c - ty * s + cx, tx * s + ty * c + cy

    @staticmethod
    def decompose(o):
        """m[0:3]/m[3:6]/m[6:9] = images of the local X/Y/Z axes (per-axis scale, then rotation) ->
        ([rx, ry, rz] degrees with R = Rz·Ry·Rx, so turning about the bed's Z only changes rz; [sx, sy, sz] factors).
        A mirrored object has a negative sx (as in three.js); of a skewed one the rotation is that of its X axis and
        XY plane"""
        X, Y, Z = (o["m"][i : i + 3] for i in (0, 3, 6))
        dot = lambda a, b: sum(p * q for p, q in zip(a, b))
        cross = lambda a, b: [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
        s = [math.hypot(*v) or 1 for v in (X, Y, Z)]
        if dot(cross(X, Y), Z) < 0:
            s[0] = -s[0]
        x = [v / s[0] for v in X]
        y = [q - dot(Y, x) * p for p, q in zip(x, Y)]
        n = math.hypot(*y) or 1
        y = [v / n for v in y]
        z = cross(x, y)
        ry = math.asin(-max(-1.0, min(1.0, x[2])))
        if abs(x[2]) < 0.9999999:
            rx, rz = math.atan2(y[2], z[2]), math.atan2(x[1], x[0])
        else:
            rx, rz = 0.0, math.atan2(-y[0], y[1])  # gimbal lock: fold X into Z
        return [math.degrees(a) for a in (rx, ry, rz)], s

    @staticmethod
    def compose(rot):
        """[rx, ry, rz] degrees -> the images of the X, Y and Z axis"""
        a, b, c = (math.radians(v) for v in rot)
        ca, sa, cb, sb, cc, sc = math.cos(a), math.sin(a), math.cos(b), math.sin(b), math.cos(c), math.sin(c)
        return [
            [cc * cb, sc * cb, -sb],
            [cc * sb * sa - sc * ca, sc * sb * sa + cc * ca, cb * sa],
            [cc * sb * ca + sc * sa, sc * sb * ca - cc * sa, cb * ca],
        ]

    def set_transform(self, o, x=None, y=None, rot=None, scale=None, z=None):
        """absolute placement: x/y = bbox centre, z = bottom height (None keeps it);
        rot = degrees about Z or [rx, ry, rz];
        scale = uniform % or [sx, sy, sz] % (negative = mirrored); None inside a list keeps that axis.
        What isn't given stays exactly as is"""
        x, y, z = self._xyz([x, y, z], "a position", none=True)
        many = lambda v: isinstance(v, (list, tuple))
        if scale is not None:
            scale = self._xyz(scale, "scale", none=True) if many(scale) else self._num(scale, "scale")
        if rot is not None:
            rot = self._xyz(rot, "rotation", none=True) if many(rot) else self._num(rot, "rotation")
        b, m = self.bbox(o), o["m"]
        cx, cy, z0 = (b[0] + b[1]) / 2, (b[2] + b[3]) / 2, b[4]
        r0, s0 = self.decompose(o)
        # both change the matrix as it is instead of building a new one: a mirrored or skewed object stays that way
        if scale is not None:
            if not many(scale) and scale <= 0:
                raise ValueError(f"the scale must be more than 0 %, not {scale:g}")
            for i, w in enumerate(scale if many(scale) else [math.copysign(scale, v) for v in s0]):
                if w is not None:
                    if not w:
                        raise ValueError("the scale of an axis can't be 0 %")
                    f = w / 100 / s0[i]
                    m[3 * i : 3 * i + 3] = [v * f for v in m[3 * i : 3 * i + 3]]
        if rot is not None:
            r1 = [v if w is None else w for v, w in zip(r0, rot)] if many(rot) else [*r0[:2], rot]
            if r1 != r0:  # turn back by r0, then by r1
                A, B = self.compose(r0), self.compose(r1)
                for i in (0, 3, 6):
                    q = [sum(m[i + j] * a[j] for j in range(3)) for a in A]
                    m[i : i + 3] = [sum(q[k] * B[k][j] for k in range(3)) for j in range(3)]
        b = self.bbox(o)
        self.translate(
            o,
            (cx if x is None else x) - (b[0] + b[1]) / 2,
            (cy if y is None else y) - (b[2] + b[3]) / 2,
            (z0 if z is None else z) - b[4],
        )

    def pcfg(self, o):
        n = len(self.geos[o["gid"]]["parts"])
        p = o.setdefault("pcfg", [])
        p += [{} for _ in range(n - len(p))]
        return p[:n]

    def own_geo(self, o, fresh=False, new_shape=False):
        """copy-on-write. Geometries are immutable once committed (undo snapshots point at them), so every edit gets a
        new gid: paint/rename keep the shape (no mesh copy), part add/remove/subdivide get a new shape."""
        g = self.geos[o["gid"]]
        gid = "c" + uuid.uuid4().hex[:10]
        self._put_geo(
            gid,
            {"name": g["name"], "shape": None if new_shape else g.get("shape"), "parts": [dict(p) for p in g["parts"]]},
        )
        o["gid"] = gid
        return self.geos[gid]

    def to_local(self, o, pts):
        m = o["m"]
        R = [m[0:3], m[3:6], m[6:9]]
        t = m[9:12]
        a, b, c = R[0]
        d, e, f = R[1]
        g, h, i = R[2]
        det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
        inv = [
            [(e * i - f * h) / det, (c * h - b * i) / det, (b * f - c * e) / det],
            [(f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det],
            [(d * h - e * g) / det, (b * g - a * h) / det, (a * e - b * d) / det],
        ]
        out = []
        for x, y, z in pts:  # v = (w - t) · R^-1   (row vectors)
            x, y, z = x - t[0], y - t[1], z - t[2]
            out.append(tuple(x * inv[0][j] + y * inv[1][j] + z * inv[2][j] for j in range(3)))
        return out

    FACING = {
        "up": (0, 0, 1),
        "down": (0, 0, -1),
        "+x": (1, 0, 0),
        "-x": (-1, 0, 0),
        "+y": (0, 1, 0),
        "-y": (0, -1, 0),
    }

    def _region(self, o, r):
        """paint_region selectors (world mm, all must match) -> region(part) for _tree_paint"""
        W, INF = self._world(o), 1e9
        num = lambda k, d: d if r.get(k) is None else self._num(r[k], k)

        def fields(k, **kinds):
            """the fields of selector k, checked; None when it isn't given"""
            v = r.get(k)
            if v is not None and (not isinstance(v, dict) or {*v} != {*kinds}):
                raise ValueError(f"{k} needs exactly {', '.join(kinds)}, not {v!r}")
            return v and [check(v[f], f"{k}.{f}") for f, check in kinds.items()]

        cls = [paintree.box([num(f"{a}_min", -INF) for a in "xyz"], [num(f"{a}_max", INF) for a in "xyz"])]
        if s := fields("sphere", center=self._xyz, radius=self._num):
            cls.append(paintree.sphere(tuple(s[0]), s[1]))
        if s := fields("box", min=self._xyz, max=self._xyz):
            cls.append(paintree.box(*s))
        if s := fields("slab", normal=self._xyz, d_min=self._num, d_max=self._num):
            if not (ln := math.hypot(*s[0])):
                raise ValueError("slab.normal needs a direction, not [0, 0, 0]")
            # diagonal stripe: world mm between two parallel planes, d = dot(p, normal)
            cls.append(paintree.slab([c / ln for c in s[0]], *s[1:]))
        if r.get("inside_part") is not None:  # its bounding box in the object, which may be turned: 3 pairs of planes
            pv = self.geos[o["gid"]]["parts"][self.part_index(o, r["inside_part"])]["verts"]
            o0, *axes = self.to_local(o, [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)])
            for j in range(3):
                lo, hi = min(v[j] for v in pv) - o0[j], max(v[j] for v in pv) - o0[j]
                cls.append(paintree.slab([a[j] - o0[j] for a in axes], lo, hi))
        classify = paintree.both(*cls)
        face, ang = r.get("facing"), math.radians(num("max_angle", 45))
        if isinstance(face, str) and face != "side":
            if face not in self.FACING:
                raise ValueError(f"facing must be side, {', '.join(self.FACING)} or [x, y, z], not '{face}'")
            face = self.FACING[face]
        if face and face != "side":
            if not (ln := math.hypot(*self._xyz(face, "facing"))):
                raise ValueError("facing needs a direction, not [0, 0, 0]")
            face = [c / ln for c in face]
        m = o["m"]
        mirrored = (
            m[0] * (m[4] * m[8] - m[5] * m[7]) - m[1] * (m[3] * m[8] - m[5] * m[6]) + m[2] * (m[3] * m[7] - m[4] * m[6])
        ) < 0

        def faces(v, turned):
            a, b, c = v if not turned else (v[0], v[2], v[1])
            u, w = [b[j] - a[j] for j in range(3)], [c[j] - a[j] for j in range(3)]
            n = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]]
            ln = math.hypot(*n) or 1
            if face == "side":
                return abs(n[2] / ln) <= math.sin(ang) + 1e-6
            return sum(p * q for p, q in zip(n, face)) / ln >= math.cos(ang) - 1e-6

        def region(p):
            V = [W(v) for v in p["verts"]]
            turned = face and mirrored != (threemf.volume(p) < 0)  # its triangles run the other way round
            for t, (a, b, c) in enumerate(p["tris"]):
                v = (V[a], V[b], V[c])
                if not face or faces(v, turned):
                    yield t, v, classify

        return region

    def _brush(self, o, strokes):
        """brush strokes [{center: plate mm, radius}] -> region(part) for _tree_paint. From each centre the brush only
        reaches the surface connected to the touched point, like Orca's TriangleSelector::select_patch: the other side
        of a thin wall stays clean. ponytail: connected = sharing a corner, so it stops where a broken mesh has long
        triangles beside short ones"""
        W = self._world(o)
        balls = [(tuple(float(c) for c in b["center"]), float(b["radius"])) for b in strokes]
        # what lies beyond one side of a box around them (in the object's coordinates) is skipped without a closer look
        ends = [[f(c[j] + k * r for c, r in balls) for j in range(3)] for f, k in ((min, -1), (max, 1))]
        L = self.to_local(o, itertools.product(*zip(*ends)))
        (x0, y0, z0), (x1, y1, z1) = ([f(p[j] for p in L) for j in range(3)] for f in (min, max))

        def region(p):
            V, reach = p["verts"], {}
            side = [
                (x < x0) | (x > x1) << 1 | (y < y0) << 2 | (y > y1) << 3 | (z < z0) << 4 | (z > z1) << 5
                for x, y, z in V
            ]
            near = {
                t: (W(V[a]), W(V[b]), W(V[c]))
                for t, (a, b, c) in enumerate(p["tris"])
                if not side[a] & side[b] & side[c]
            }
            for c, r in balls:
                cl, todo, at = paintree.sphere(c, r), {}, {}
                for t, v in near.items():
                    if any(min(q[j] for q in v) > c[j] + r or max(q[j] for q in v) < c[j] - r for j in range(3)):
                        continue
                    d = math.dist(paintree.closest_point_on_triangle(c, *v), c)
                    if d <= r:
                        todo[t] = d
                        for q in v:
                            at.setdefault(tuple(round(x, 4) for x in q), []).append(t)
                first = min(todo.values(), default=0) + 0.01
                front = [t for t, d in todo.items() if d <= first]
                while front:
                    t = front.pop()
                    if todo.pop(t, None) is None:
                        continue
                    reach.setdefault(t, []).append(cl)
                    front += [n for q in near[t] for n in at[tuple(round(x, 4) for x in q)] if n in todo]
            return [(t, near[t], paintree.either(*cls)) for t, cls in reach.items()]

        return region

    # ---------- layout
    @staticmethod
    def _local_box(p):
        return [f(v[j] for v in p["verts"]) for j in range(3) for f in (min, max)]

    def _reach(self, p, boxes):
        """which of the solid parts (their _local_box) of an object its modifier, negative volume... p overlaps"""
        q = self._local_box(p)
        return [n for n, b in enumerate(boxes) if all(q[j] < b[j + 1] and b[j] < q[j + 1] for j in (0, 2, 4))]

    def _merge_into(self, o, so):
        """so's volumes (paint, filament, own settings and world position kept) become parts of o; so is removed. An
        object that acts as a modifier, negative volume... goes in as such a volume. -> what gets lost: settings Orca
        only knows for whole objects"""
        role = so.get("role")
        if o.get("role") and o["role"] != role:
            raise ValueError(f"{o['name']} acts as a {self._role_name(o['role'])}: make it a normal object first")
        role = None if o.get("role") else role
        W = self._world(so)
        # a filament for one feature counts only when a part has it, so on an object it did nothing
        own = {k: v for k, v in so["cfg"].items() if k in threemf.PART_SETTINGS and k not in NO_PROFILE}
        new = []
        for p, e, c in zip(self.geos[so["gid"]]["parts"], so["ext"], self.pcfg(so)):
            solid = p.get("type", "normal_part") == "normal_part"
            if role and not solid:  # has no effect there, see _merged
                continue
            q = dict(p, verts=self.to_local(o, map(W, p["verts"])), type=role if role else p.get("type", "normal_part"))
            new.append((dict(q, paint=None) if role else q, int(e), own | c if solid else dict(c)))
        pc = self.pcfg(o)
        g = self.own_geo(o, new_shape=True)
        for p, e, c in new:
            g["parts"].append(p)
            o["ext"].append(e)
            pc.append(c)
        o["pcfg"] = pc
        self.st["objects"].remove(so)
        old, now = self._settings(so), self._settings(o)
        return [k for k in so["cfg"] if k not in threemf.PART_SETTINGS and str(old[k]) != str(now.get(k)) and not role]

    @staticmethod
    def _role_name(role):
        return role.replace("_part", " volume" if role == "negative_part" else "").replace("_", " ")

    def _lost(self, keys):
        labels = ", ".join(threemf.SCHEMA[k]["label"] for k in keys)
        return f"; its own {labels} no longer apply (only a whole object can have them)" if keys else ""

    def _merge_floating(self, plates):
        """An object above the bed that touches another one (a hat on a model) becomes part of it, so it prints with it
        instead of in mid-air. One that touches nothing is refused. -> what was merged, as messages"""
        out = []
        while True:
            objs = sorted(
                (o for p in plates for o in self.on_plate(p) if not o.get("role")), key=lambda o: self.bbox(o)[4]
            )
            up = [(o, self.bbox(o)) for o in objs if self.bbox(o)[4] > 0.05]
            touch = lambda a, b: all(a[i] <= b[i + 1] and b[i] <= a[i + 1] for i in (0, 2, 4))
            hit = next(
                (
                    (o, g)
                    for o, q in up
                    for g in objs
                    if g is not o and g["plate"] == o["plate"] and touch(q, self.bbox(g))
                ),
                None,
            )
            if not hit:
                break
            o, g = hit
            text = f"{o['name']} ({self.bbox(o)[4]:.1f} mm above the bed) merged into {g['name']}"
            out.append(text + self._lost(self._merge_into(g, o)))
        if up:  # Orca refuses an empty first layer
            names = ", ".join(f"{o['name']} ({q[4]:.1f} mm)" for o, q in up)
            raise ValueError(f"Floating above the bed: {names} — use Drop onto the bed")
        return out

    def nplates(self):
        return max([self.st.get("plates", 1)] + [o.get("plate", 1) for o in self.st["objects"]])

    def on_plate(self, p):
        return [o for o in self.st["objects"] if o.get("plate", 1) == p]

    def drop_empty_plates(self):
        """renumber so plates without objects disappear (the last plate stays even if empty)"""
        used = sorted({o.get("plate", 1) for o in self.st["objects"]}) or [1]
        new = {p: i + 1 for i, p in enumerate(used)}
        for o in self.st["objects"]:
            o["plate"] = new[o.get("plate", 1)]
        self.st["plates"] = len(used)
        self._renumber_wipe(used)

    def _renumber_wipe(self, old_plates):
        """towers follow their plates: new plate i+1 was old_plates[i]"""
        w = self.st["wipe"]
        pos = w.get("pos")
        if pos:
            w["pos"] = [pos[p - 1] if p <= len(pos) else [w["x"], w["y"]] for p in old_plates]
            w["x"], w["y"] = w["pos"][0]
        seen = w.get("seen") or []
        w["seen"] = [seen[p - 1] if p <= len(seen) else None for p in old_plates]

    def gap(self):
        """space between objects that Arrange leaves (mm): a user setting, kept across projects and undo"""
        return self.st.get("gap", GAP)

    def set_gap(self, v):
        v = self._num(v, "gap")
        if not 1 <= v <= 50:
            raise ValueError("gap must be 1 to 50 mm")
        self.st["gap"] = v

    @staticmethod
    def _fill(items, w, h, gap, block=None):
        """MaxRects, front-left first: put (o, bbox) items into a w x h area, gap apart and clear of the `block`
        rectangle; gaps beside and behind big objects get used too. Returns (placed [(o, q, x, y)], leftover)"""
        free = [(0, 0, w + gap, h + gap)]  # every item carries its gap on the right/back side

        def cut(x0, y0, x1, y1):
            out = set()
            for a0, b0, a1, b1 in free:
                if x0 >= a1 or x1 <= a0 or y0 >= b1 or y1 <= b0:
                    out.add((a0, b0, a1, b1))
                    continue
                parts = (a0, b0, x0, b1), (x1, b0, a1, b1), (a0, b0, a1, y0), (a0, y1, a1, b1)
                out.update(r for r in parts if r[2] - r[0] > gap and r[3] - r[1] > gap)
            inside = lambda r, s: r != s and r[0] >= s[0] and r[1] >= s[1] and r[2] <= s[2] and r[3] <= s[3]
            return [r for r in out if not any(inside(r, s) for s in out)]

        if block:
            free = cut(block[0], block[1], block[2] + gap, block[3] + gap)  # items bring the gap on its left and front
        place, left = [], []
        for o, q in items:
            sx, sy = q[1] - q[0] + gap, q[3] - q[2] + gap
            spots = [(r[1], r[0]) for r in free if r[2] - r[0] >= sx - 1e-6 and r[3] - r[1] >= sy - 1e-6]
            if not spots:
                left.append((o, q))
                continue
            y, x = min(spots, key=lambda s: (round(s[0], 2), round(s[1], 2)))  # rounded: same input, same layout
            place.append((o, q, x, y))
            free = cut(x, y, x + sx, y + sy)
        return place, left

    def _pack(self, items, p, crew):
        """Lay (o, bbox) items out on one plate: the smallest roughly square block that holds them all, else as much
        as the whole bed takes. The prime tower of plate p only blocks its own footprint at the back edge.
        crew(objects) = these and what rides along with them.
        Returns (placed [(o, q, x, y)] in bed coordinates, tower (x, y) or None, leftover)"""
        b, gap = self.st["bed"], self.gap()
        f = self.tower(p, crew([o for o, _ in items]))
        tower, f = bool(f), f or [0, 0, 0, 0]
        tgap = max(gap, GAP)  # around the tower: its real footprint is only known after slicing
        bw, bh = b["x1"] - b["x0"], b["y1"] - b["y0"]
        sizes = [(q[1] - q[0], q[3] - q[2]) for _, q in items]
        widest, deepest = max(s[0] for s in sizes), max(s[1] for s in sizes)
        edge = min(max(gap, 3), GAP)  # margin to the bed edge, unless an object needs that space
        maxw, maxh = min(bw, max(bw - 2 * edge, widest)), min(bh, max(bh - 2 * edge, deepest))
        mx, my = (bw - maxw) / 2, (bh - maxh) / 2
        m = 3.01  # fix_wipe wants 3 mm to the bed edge
        txs, ty = (b["x0"] + m - f[0], b["x1"] - m - f[1]), b["y1"] - m - f[3]  # back edge = away from the door
        block = None
        if tower:  # back-right corner, relative to the packing area
            tx, by, e = txs[1] - b["x0"] - mx, ty - b["y0"] - my, tgap - gap  # _fill itself adds `gap`
            block = (tx + f[0] - e, by + f[2] - e, tx + f[1] + e, by + f[3] + e)
        orders = [
            sorted(items, key=lambda t: key(round(t[1][1] - t[1][0], 2), round(t[1][3] - t[1][2], 2)))
            for key in (lambda w, h: (-h, -w), lambda w, h: -w * h, lambda w, h: (-w, -h))
        ]
        side = math.sqrt(sum((w + gap) * (h + gap) for w, h in sizes))
        best, area, w, h = None, -1, 0, 0
        while (w, h) != (maxw, maxh) and not (best and not best[1]):
            w, h = min(maxw, max(widest, side)), min(maxh, max(deepest, side))
            side *= 1.08
            for order in orders:
                place, left = self._fill(order, w, h, gap, block)
                a = sum((q[1] - q[0]) * (q[3] - q[2]) for _, q, *_ in place)
                if a > area:
                    best, area = (place, left), a
                if not left:
                    break
        place, left = best
        if not place:  # bigger than the bed (or than what the tower leaves): alone on the plate, centred
            (o, q), *left = orders[1]
            place = [(o, q, (maxw - q[1] + q[0]) / 2, (maxh - q[3] + q[2]) / 2)]
        tower = tower and bool(self.tower(p, crew([o for o, *_ in place])))
        # centre the block; with a tower only as far as the tower still finds room at the back edge
        W, H = max(x + q[1] - q[0] for _, q, x, _ in place), max(y + q[3] - q[2] for _, q, _, y in place)
        dx, dy = (maxw - W) / 2, (maxh - H) / 2
        for sx, sy in ((dx, dy), (dx, 0), (0, dy), (0, 0)):
            ox, oy = b["x0"] + mx + sx, b["y0"] + my + sy
            put = [(o, q, x + ox, y + oy) for o, q, x, y in place]
            if not tower:
                return put, None, left
            behind = [
                (x - tgap - f[1], x + q[1] - q[0] + tgap - f[0])
                for _, q, x, y in put
                if y + q[3] - q[2] + tgap > ty + f[2] + 1e-6
            ]
            mid = min(max(ox + W / 2 - (f[0] + f[1]) / 2, txs[0]), txs[1])
            spots = [
                t
                for t in (mid, *txs, *(e for r in behind for e in r))
                if txs[0] <= t <= txs[1] and all(t <= lo + 1e-6 or t >= hi - 1e-6 for lo, hi in behind)
            ]
            if spots:
                return put, (min(spots, key=lambda t: abs(t - mid)), ty), left
        return put, (txs[1], ty), left  # an oversized object leaves no room: fix_wipe has the last word

    def _hosts(self, of=None):
        """{id: (object, its bbox)}: which object a modifier-role object belongs to = the first one it overlaps. of:
        only those that belong to this one"""
        hosts = {}
        for mo in self.st["objects"]:
            if not mo.get("role"):
                continue
            q = self.bbox(mo)
            for o in self.on_plate(mo["plate"]):
                b = self.bbox(o)
                if not o.get("role") and q[0] < b[1] and q[1] > b[0] and q[2] < b[3] and q[3] > b[2]:
                    if of is None or of is o:
                        hosts[mo["id"]] = (o, b)
                    break
        return hosts

    def _ride(self, hosts):
        """the modifier-role objects go where the objects they belong to went"""
        for mo in self.st["objects"]:
            if mo["id"] in hosts:
                o, b = hosts[mo["id"]]
                n = self.bbox(o)
                self.translate(mo, n[0] - b[0], n[2] - b[2])
                mo["plate"] = o.get("plate", 1)

    def arrange(self, plate=1, all_plates=False):
        """pack a plate's objects into a compact block around the bed centre, prime tower at the back edge (_pack).
        Objects that don't fit spill onto the next plate (new plates are added as needed). all_plates=True repacks
        everything from plate 1. Modifier-role objects ride along. ponytail: bbox-only, no rotation/nesting"""
        todo = [o for o in (self.st["objects"] if all_plates else self.on_plate(plate)) if not o.get("role")]
        if not todo:  # nothing to pack, just tidy up
            return self.drop_empty_plates()
        hosts, items = self._hosts(), [(o, self.bbox(o)) for o in todo]
        riders = [(mo, hosts[mo["id"]][0]) for mo in self.st["objects"] if mo["id"] in hosts]
        crew = lambda objs: [*objs, *(mo for mo, host in riders if any(host is o for o in objs))]
        p, spill_to = (1, None) if all_plates else (plate, self.nplates() + 1)
        used = set()
        while items:
            place, tower, items = self._pack(items, p, crew)
            for o, q, x, y in place:
                o["plate"] = p
                self.translate(o, x - q[0], y - q[2])
            if tower:
                self._set_wipe_xy(p, *tower)
            used.add(p)
            p = (p + 1) if spill_to is None else spill_to
            spill_to = None if spill_to is None else spill_to + 1
        self._ride(hosts)
        self.st["plates"] = max(used) if all_plates else max(self.nplates(), *used)
        self.drop_empty_plates()

    def place_free(self, o, near=None):
        """move o to the free spot nearest the bed centre, or nearest `near` (x, y); other objects and the prime tower
        are obstacles. No free spot: o stays where it is, and the return value says so"""
        b, gap, p = self.st["bed"], self.gap(), o.get("plate", 1)
        q = self.bbox(o)
        sx, sy = q[1] - q[0], q[3] - q[2]
        boxes = [self.bbox(x) for x in self.on_plate(p) if x is not o]
        if f := self.tower(p):
            wx, wy = self.wipe_xy(p)
            boxes.append([wx + f[0], wx + f[1], wy + f[2], wy + f[3]])
        cx, cy = near or ((b["x0"] + b["x1"]) / 2, (b["y0"] + b["y1"]) / 2)
        best, bd = None, float("inf")
        x = b["x0"] + 2
        while x + sx <= b["x1"] - 2:
            y = b["y0"] + 2
            while y + sy <= b["y1"] - 2:
                if all(
                    x + sx + gap <= p[0] or x - gap >= p[1] or y + sy + gap <= p[2] or y - gap >= p[3] for p in boxes
                ):
                    d = (x + sx / 2 - cx) ** 2 + (y + sy / 2 - cy) ** 2
                    if d < bd:
                        bd, best = d, (x, y)
                y += 4
            x += 4
        if not best:
            # alone on the plate and nearly as big as the bed: Arrange would not find a better place
            return f"no free space for {o['name']} on plate {p} — use Arrange" if boxes else None
        self.translate(o, best[0] - q[0], best[1] - q[2])
        return None

    def overlaps(self, plate=None):
        """pairs of objects whose footprints overlap (Orca then fails with 'G-code conflicts')"""
        bs = [(o, self.bbox(o)) for o in self._printed(plate)]
        return [
            (a["name"], b["name"])
            for i, (a, p) in enumerate(bs)
            for b, q in bs[i + 1 :]
            if a["plate"] == b["plate"] and p[0] < q[1] and q[0] < p[1] and p[2] < q[3] and q[2] < p[3]
        ]

    def _printed(self, plate=None):
        """the objects (of one plate) that are printed themselves, not just modify others"""
        return [o for o in self.st["objects"] if not o.get("role") and plate in (None, o.get("plate", 1))]

    def unprintable(self, plate=None):
        """[(object name, why)]: what sticks out of the print volume. Orca leaves an object that is outside altogether
        out of the G-code without a word"""
        b, e, out = self.st["bed"], 0.01, []
        for o in self._printed(plate):
            q = self.bbox(o)
            if q[0] < b["x0"] - e or q[1] > b["x1"] + e or q[2] < b["y0"] - e or q[3] > b["y1"] + e:
                out.append((o["name"], "is outside the bed: move it or use Arrange"))
            elif q[5] <= e:
                out.append((o["name"], "is below the bed: use Drop onto the bed"))
            elif q[5] > b["h"] + e:
                out.append((o["name"], f"is too tall: it reaches {q[5]:.1f} mm, the printer {b['h']:.0f} mm"))
        return out

    def off_bed(self):
        return [name for name, _ in self.unprintable()]

    def _settings(self, o=None):
        """the settings Orca prints (object o) with: project < print settings < the object's own"""
        return {**self.cfg, **self.st["overrides"], **(o["cfg"] if o else {})}

    def used_filaments(self, objs=None):
        """filament numbers (physical and mix) that the objects' parts and paint refer to"""
        used = set()
        for o in self.st["objects"] if objs is None else objs:
            used.update(e for e in o["ext"] if e)
            for p in self.geos[o["gid"]]["parts"]:
                for c in p.get("paint") or ():
                    if c:
                        used |= paintree.used_states(c)
        return used

    def _inside(self, o, mods):
        """which of the modifier-role objects `mods` act on o: those whose bbox it overlaps (all three axes)"""
        b = self.bbox(o)
        hit = lambda q: all(q[i] < b[i + 1] and q[i + 1] > b[i] for i in (0, 2, 4))
        return [mo for mo in mods if mo.get("plate", 1) == o.get("plate", 1) and hit(self.bbox(mo))]

    def _features(self, o):
        """the filaments that object o, or else the project, sets for walls or infill -> {key: filament}. Orca reads
        them from the part: the filament we write with every part beats the same setting of the object or the project"""
        out = {}
        for k in ("wall_filament", "sparse_infill_filament", "solid_infill_filament"):
            own, all_ = int(o["cfg"].get(k) or 0), int(threemf.scalar(self._settings().get(k)) or 0)
            if own or all_ > 1:  # the project's 1 is Orca's default: the part's own filament
                out[k] = str(own or all_)
        return out

    def printed_filaments(self, objs):
        """the filaments (physical and mix) that Orca prints these objects with -> (all of them, those its CLI counts).
        ponytail: a modifier or a support filament counts even when the model leaves it nothing to print"""
        n, used, counted = len(self.st["filaments"]), set(), set()
        mods = [o for o in objs if o.get("role") == "modifier_part"]
        for o in objs:
            if o.get("role"):
                continue
            of, solid = self._features(o), o["ext"][0]
            vols = [*zip(self.geos[o["gid"]]["parts"], o["ext"], self.pcfg(o))]
            for mo in self._inside(o, mods):
                vols += [(dict(p, paint=None), e, mo["cfg"]) for p, e in zip(self.geos[mo["gid"]]["parts"], mo["ext"])]
            for p, e, c in vols:
                if p.get("type", "normal_part") not in ("normal_part", "modifier_part"):
                    continue
                e = e or solid or 1  # a modifier without a filament of its own
                states = set().union(*(paintree.leaf_states(x) if x else {0} for x in set(p.get("paint") or [None])))
                counted |= states - {0}
                if 0 in states:  # not painted all over
                    counted.add(e)
                    # each feature can have a filament of its own, see _merged
                    c = {**of, **c} if e == solid or p.get("type", "normal_part") == "normal_part" else c
                    used |= {int(c.get(f"{x}_filament") or 0) or e for x in ("wall", "sparse_infill", "solid_infill")}
            v = self._settings(o)
            if any(float(v.get(k) or 0) > 0 for k in ("enable_support", "raft_layers", "enforce_support_layers")):
                sup = {int(v.get(k) or 0) for k in ("support_filament", "support_interface_filament")}
                counted |= {i for i in sup if 0 < i <= n}
        return used | counted, counted

    def too_many(self, p):
        """the objects of plate p that print with a filament the U1 has no tool for, as messages"""
        n, rows, out = len(self.st["filaments"]), self.mix_rows(), []
        mods = [o for o in self.on_plate(p) if o.get("role")]
        for o in self._printed(p):
            used, _ = self.printed_filaments([o, *mods])
            used = {x for e in used for x in (rows[e - n - 1][0] if n < e <= n + len(rows) else (e,))}
            if used := sorted(e for e in used if e > 4):
                out.append(f"{o['name']} uses filament {', '.join(map(str, used))}")
        return out

    def tower(self, p, objs=None):
        """will Orca print a prime tower on plate p (with `objs` on it)? None, or where it ends up around its position:
        [x0, x1, y0, y1], brim included: as measured in the plate's last G-code, or a guess on the safe side"""
        v, n = self._settings(), len(self.st["filaments"])
        objs = self.on_plate(p) if objs is None else objs
        used, _ = self.printed_filaments(objs)
        if str(v.get("enable_prime_tower", "1")) != "1" or (len(used) < 2 and max(used, default=0) <= n):
            return None
        one_by_one = v.get("print_sequence") == "by object" and sum(not o.get("role") for o in objs) > 1
        if one_by_one or str(v.get("spiral_mode")) == "1":
            return None
        rows = self.mix_rows()
        mixes = [rows[e - n - 1] for e in used if n < e <= n + len(rows)]
        phys = {e for e in used if e <= n}.union(*(r[0] for r in mixes))
        num = lambda k, d, v=v: float(threemf.scalar(v.get(k)) or d)
        # Real towers (2026-12): 365 mm² per filament change in a layer of 0.2 mm (thinner: more) at prime volume 45,
        # 330 more per extra material; a gradient changes 2 times more. Rib walls make it square and add 9.6 mm
        swaps = len(phys) - 1 + 2 * sum(len(r) > 2 for r in mixes)
        lh = max(0.04, min((num("layer_height", 0.2, self._settings(o)) for o in objs), default=0.2))
        kinds = {self.st["filaments"][e - 1]["type"] for e in phys if e <= n}
        area = 400 * swaps * max(1, 0.2 / lh) * num("prime_volume", 45) / 45 + 330 * (len(kinds) - 1)
        x, brim = max(5, num("prime_tower_width", 30)), max(0, num("prime_tower_brim_width", 5)) + 1
        y = area / x
        if v.get("wipe_tower_wall_type", "rib") == "rib":
            x = y = math.sqrt(area) + 0.7 * num("wipe_tower_extra_rib_length", 8) + 5
        guess = [round(a, 1) for a in (-brim, x + brim, -brim, y + brim)]
        seen = ((self.st["wipe"].get("seen") or []) + [None] * p)[p - 1]  # [guess at that time, footprint]
        return seen[1] if seen and seen[0] in (None, guess) else guess

    def _measured(self, p, fp):
        """remember the real footprint of plate p's tower, for as long as the guess for it stays the same"""
        n = self.nplates()
        seen = self.st["wipe"]["seen"] = [*(self.st["wipe"].get("seen") or []), *[None] * n][:n]
        seen[p - 1] = None
        if (guess := self.tower(p)) and fp:
            seen[p - 1] = [guess, fp]

    def tower_hit(self, p):
        """Orca found toolpaths of plate p in each other's way -> the objects its prime tower stands on. None: the tower
        may be bigger than we think. Count on that until a slice shows the real size, or Arrange would put it back"""
        with self._edit():
            if self._sliced.get(p, [self.st.get("proj")])[0] != self.st.get("proj"):  # another one was opened meanwhile
                return []
            f, (x, y) = self.tower(p), self.wipe_xy(p)
            if not f:
                return []
            on = lambda q: q[0] < x + f[1] and x + f[0] < q[1] and q[2] < y + f[3] and y + f[2] < q[3]
            names = [o["name"] for o in self._printed(p) if on(self.bbox(o))]
            if not names:
                self._measured(p, [f[0], round(f[1] * 1.2, 1), f[2], round(f[3] * 1.2, 1)])
                self._commit(record=False)
            return names

    def wipe_xy(self, p):
        """prime tower position on plate p (every plate has its own; plates not listed yet start at plate 1's spot)"""
        w = self.st["wipe"]
        pos = w.get("pos") or []
        return tuple(pos[p - 1]) if p <= len(pos) else (w["x"], w["y"])

    def _set_wipe_xy(self, p, x, y):
        w = self.st["wipe"]
        pos = w.setdefault("pos", [])
        while len(pos) < max(p, self.nplates()):
            pos.append([w["x"], w["y"]])
        pos[p - 1] = [x, y]
        w["x"], w["y"] = pos[0]  # x/y mirror plate 1

    def _wipe_state(self):
        """what the windows draw the towers from: need (does plate i+1 print one), fps (its footprint)"""
        w, fps = self.st["wipe"], [self.tower(p) for p in range(1, self.nplates() + 1)]
        w["need"] = [f is not None for f in fps]
        w["enabled"] = any(w["need"])
        w["fps"] = fps
        w["fp"] = next((f for f in fps if f), w["fp"])

    def fix_wipe(self):
        """after an edit, per plate: a tower that appears (or is in the way) goes to the first free corner, else the
        nearest free spot on a 5 mm grid - objects never move. No room: corner anyway.
        Returns "" | "moved" | "conflict" (worst over the plates; a conflict is only reported when it is new)."""
        self._wipe_state()
        w, out = self.st["wipe"], []
        was, w["stuck"] = w.get("stuck") or [], []
        for p, need in enumerate(w["need"], 1):
            r = self._fix_wipe_plate(p) if need else ""
            if r == "conflict":
                w["stuck"].append(p)
            out.append("" if p in was and r == "conflict" else r)
        return "conflict" if "conflict" in out else max(out)

    def _fix_wipe_plate(self, p):
        w, b = self.st["wipe"], self.st["bed"]
        known = p <= len(w.get("pos") or [])
        wx, wy = self.wipe_xy(p)
        f, gap = self.tower(p), 4
        if not f:
            return ""
        boxes = [self.bbox(o) for o in self.on_plate(p)]
        # m: bed margin; Orca shifts the real tower ~2 mm with its position
        free = lambda x, y, m=3: (
            (
                x + f[0] >= b["x0"] + m
                and x + f[1] <= b["x1"] - m
                and y + f[2] >= b["y0"] + m
                and y + f[3] <= b["y1"] - m
            )
            and all(
                x + f[1] + gap <= q[0] or x + f[0] - gap >= q[1] or y + f[3] + gap <= q[2] or y + f[2] - gap >= q[3]
                for q in boxes
            )
        )
        if known and free(wx, wy, 0):  # set by the user right at the edge: it stays (after_slice() checks the real one)
            return ""
        xs, ys = (b["x0"] + 3 - f[0], b["x1"] - 3 - f[1]), (b["y0"] + 3 - f[2], b["y1"] - 3 - f[3])
        corners = [(x, y) for y in ys[::-1] for x in xs[::-1]]  # back-right, back-left, front-right, front-left
        best = next((c for c in corners if free(*c)), None)
        if not best:
            bd, x = float("inf"), xs[0]
            while x <= xs[1]:
                y = ys[0]
                while y <= ys[1]:
                    d = (x - wx) ** 2 + (y - wy) ** 2
                    if d < bd and free(x, y):
                        bd, best = d, (x, y)
                    y += 5
                x += 5
        res = "moved"
        if not best:
            best, res = corners[0], "conflict"
        if (wx, wy) == best and known:
            return "conflict" if res == "conflict" else ""
        self._set_wipe_xy(p, *best)
        return res

    # ---------- operations (all mutations go through here)
    LABELS = {
        "set_ext": "filament",
        "move": "move",
        "drop": "drop to bed",
        "set_object": "object settings",
        "set_object_settings": "object settings",
        "rotate": "rotate",
        "dup": "duplicate",
        "del": "delete",
        "arrange": "arrange",
        "set_wipe": "prime tower",
        "set_global": "print settings",
        "mix_add": "add mix",
        "mix_del": "remove mix",
        "add_primitive": "add primitive",
        "add_part": "add volume",
        "merge_object": "merge objects",
        "merge_floating": "merge objects",
        "split": "split",
        "extract_part": "move part",
        "del_part": "remove volume",
        "set_part": "part settings",
        "move_part": "move volume",
        "xform_part": "transform volume",
        "set_role": "object role",
        "set_filaments": "filament colours",
        "set_filament_colour": "filament colour",
        "rebase_u1": "convert to U1 settings",
        "set_filament_count": "filament count",
        "set_filament": "filament settings",
        "set_filament_preset": "filament preset",
        "set_filament_temps": "filament temperatures",
        "set_filament_values": "filament settings",
        "dedupe_mixes": "merge duplicate mixes",
        "apply_colour_map": "map colours",
        "replace_colour": "replace colour",
        "paint": "paint",
        "paint_brush": "paint",
        "paint_region": "paint",
        "subdivide": "refine mesh",
        "checkin": "check-in",
    }

    def _check_lock(self, r):
        """objects checked out (MCP) can only be changed with the checkout token"""
        if r["op"] in ("arrange", "release"):
            return
        for ref in [r[k] for k in ("id", "src", "into") if r.get(k)]:
            o = self.obj(ref)
            lk = self.st["locks"].get(o["id"])
            if lk and r.get("token") != lk["token"]:
                raise ValueError(
                    f"{o['name']} is checked out by {lk['by']} — check it in or release it (tap its lock) first"
                )

    def _held(self, r):
        """the objects that op r must leave as they are, because someone else has them checked out: {(name, by, all but
        its place)}. An op on the whole scene is refused when it changes one of them"""
        return {
            (o["name"], lk["by"], json.dumps({k: v for k, v in o.items() if k not in ("m", "plate")}, sort_keys=True))
            for o in self.st["objects"]
            if (lk := self.st["locks"].get(o["id"])) and r.get("token") != lk["token"]
        }

    def _check_settings(self, new, keys, cur, what):
        out = check_settings(new, keys, cur, what)
        for k in NO_PROFILE & {*out}:  # a filament that has to exist; supports print with a real one only
            if out[k] not in (None, cur.get(k)):
                self._filament(out[k], mixes=not k.startswith("support"), none=True)
        return out

    def _put_obj_settings(self, cur, r):
        """r["settings"] = changes to the object's or part's own settings `cur` (null takes one off), r["cfg"] = all"""
        new = self._check_settings(r.get("cfg"), threemf.OBJ_SETTINGS, cur, "a per-object setting")
        new |= self._check_settings(r.get("settings"), threemf.OBJ_SETTINGS, cur, "a per-object setting")
        if "cfg" in r:
            cur.clear()
        merge_settings(cur, new)

    def _use_cfg(self, cfg):
        self.cfg = cfg
        self.st["cfg_id"] = self._put_cfg(cfg)

    # one filament slot (i is 0-based); used by the ops of the filament dialog and by the colour sync
    def _put_colours(self, colours):
        """colours of the first slots; None keeps a slot's"""
        for f, c in zip(self.st["filaments"], colours):
            if c:
                f["colour"] = self._colour(c)
        self._use_cfg(dict(self.cfg, filament_colour=[f["colour"] for f in self.st["filaments"]]))

    def _put_preset(self, i, name):
        fp = self.fil_presets()
        if name not in fp:
            raise ValueError(f"unknown filament preset '{name}'")
        cfg = filament_preset(self.cfg, i, fp[name])
        self._use_cfg(cfg)
        self.st["filaments"][i].update(type=cfg["filament_type"][i], preset=name, own={})
        first = sum(map(int, cfg["filament_flow_step_size"][:i]))  # flow variants are interleaved
        return f"{name} ({cfg['nozzle_temperature'][first]} °C)"

    def _put_values(self, i, vals):
        """a bed temperature counts for every plate type and the first layer, unless vals says otherwise"""
        if vals.get("hot_plate_temp") is not None:
            beds = [k for k in self.cfg if k.endswith(("plate_temp", "plate_temp_initial_layer"))]
            vals = {k: vals["hot_plate_temp"] for k in beds} | vals
        cfg = set_filament_values(self.cfg, i, vals)
        self._use_cfg(cfg)
        f, now = self.st["filaments"][i], slot_values(cfg, i)
        f["type"] = cfg["filament_type"][i]
        f["own"] = (f.get("own") or {}) | {k: now[k][0] for k in vals}  # kept by _rebase_u1
        return ", ".join(f"{k} = {now[k][0]}" for k in vals if "plate_temp" not in k or k == "hot_plate_temp")

    def _put_spools(self, fs):
        """the printer's spools [{colour, type?, vendor?, sub_type?, loaded?}] into the first slots; an empty head
        changes nothing. Another material loads its preset, and so does a spool that says which one it is (RFID:
        Snapmaker, PLA Silk); a preset of the user's own for the right material stays. -> what changed"""
        out, stem = [], lambda n: (n or "").split(" @")[0]
        own = {stem(n): v["filament_vendor"][0] for n, v in FILAMENTS.items()}
        self._put_colours([f.get("colour") if f.get("loaded") is not False else None for f in fs])
        for i, f in enumerate(fs):
            t, vendor, sub = f.get("type"), f.get("vendor") or "", f.get("sub_type") or ""
            if not t or f.get("loaded") is False:
                continue
            p, cur = match_preset(t, vendor, sub), self.st["filaments"][i]
            if t == cur["type"]:
                was = own.get(stem(cur.get("preset")))
                told = sub and sub.lower() in (p or "").lower() or own.get(stem(p)) == vendor not in ("Generic", was)
                if not was or not told or stem(p) == stem(cur["preset"]):
                    continue
            if p:
                self._put_preset(i, p)
            out.append(f"{i + 1} → {p}" if p else f"{i + 1}: no U1 preset for {t}")
        return out

    def op(self, r):
        """one edit = one undo step; when it raises, nothing at all has changed"""
        with self._edit():
            k = r["op"]
            msg, out = None, {}  # out = more fields for the reply
            self._check_lock(r)
            held = self._held(r)
            name = self.obj(r["id"])["name"] if r.get("id") else ""
            self._label = f"{self.LABELS.get(k, k)}{' · ' + name if name else ''}"
            if k == "clear_result":  # discard the last slice (not undoable, it isn't plate state)
                self.st["result"] = None
                self._commit(record=False)
                return {"ok": True, "rev": self.rev}
            if k == "set_gap":  # for the next arrange; objects stay put, so the slice stays valid
                self.set_gap(r["gap"])
                self._commit(record=False)
                return {"ok": True, "rev": self.rev, "msg": f"Arrange leaves {self.gap():g} mm between objects"}
            if k == "checkout":  # lock + export the object for external editing
                import secrets
                import time

                o, locks = self.obj(r["id"]), self.st["locks"]
                if o["id"] in locks:
                    raise ValueError(f"'{o['name']}' is already checked out by {locks[o['id']]['by']}")
                token = secrets.token_hex(6)
                d = self.dir / "checkout"
                d.mkdir(exist_ok=True)
                used = {lk["path"] for lk in locks.values()}
                # every checkout has its own file: an agent's work is never written over. Files without a token in the
                # name are from before 0.6 and stay, like the slices without a marker
                for f in d.glob(f"*-o*-{'[0-9a-f]' * 12}.3mf"):
                    if str(f) not in used and time.time() - f.stat().st_mtime > 30 * 86400:
                        f.unlink()
                safe = re.sub(r"[^\w.-]+", "_", o["name"])
                path = d / f"{safe}-{o['id']}-{token}.3mf"
                below = str(path.relative_to(self.jobs))  # in docker the data folder has another path on the host
                write_file(path, threemf.build(self.cfg, self.geos, [self._build_obj(o)]))
                locks[o["id"]] = {"token": token, "by": r.get("by", "MCP"), "since": time.time(), "path": str(path)}
                self._commit(record=False)
                return {"ok": True, "token": token, "path": str(path), "data_path": below, "object": o["id"]}
            if k == "release":  # unlock without changes (token, or force)
                o = self.obj(r["id"])
                lk = self.st["locks"].pop(o["id"], None)
                if lk and not flag(r, "force") and r.get("token") != lk["token"]:
                    raise ValueError("wrong token (use force to break the lock)")
                self._commit(record=False)
                return {"ok": True, "rev": self.rev, "msg": f"{o['name']} released"}
            if k == "checkin":  # replace geometry/paint from the edited 3MF, keep transform + settings
                o = self.obj(r["id"])
                lk = self.st["locks"].pop(o["id"], None)
                if not lk or r.get("token") != lk["token"]:
                    raise ValueError("object is not checked out with this token")
                path = self.jobs / (r.get("path") or lk["path"])
                data = path.read_bytes()
                try:
                    ui, geos = threemf.parse(data)
                except Exception as e:
                    raise ValueError(f"{path.name} could not be read ({str(e) or type(e).__name__})") from e
                if len(ui["objects"]) != 1:
                    raise ValueError(f"expected exactly 1 object in the 3MF, found {len(ui['objects'])}")
                no = ui["objects"][0]
                ng = geos[no["gid"]]
                if not any(p.get("type", "normal_part") == "normal_part" for p in ng["parts"]):
                    raise ValueError("no solid part in the checked-in object")
                old_pc, bottom = {}, self.bbox(o)[4]
                for p, c in zip(self.geos[o["gid"]]["parts"], self.pcfg(o)):
                    old_pc.setdefault(p["name"], []).append(c)  # parts of the same name go by their order
                gid = "k" + uuid.uuid4().hex[:10]
                ng["name"] = o["name"]
                ng["shape"] = None
                self._put_geo(gid, ng)
                o["gid"] = gid
                o["ext"] = [p["extruder"] for p in no["parts"]]
                o["pcfg"] = [
                    (old_pc[p["name"]].pop(0) if old_pc.get(p["name"]) else None) or c
                    for p, c in zip(ng["parts"], no.get("pcfg") or [{} for _ in ng["parts"]])
                ]
                top = len(self.st["filaments"]) + len(self.mixes())
                bad = sorted(i for i in self.used_filaments([o]) if i > top)
                if bad:  # e.g. the mix was removed in the meantime
                    raise ValueError(
                        f"the file uses filament {bad[0]}, the project has 1 to {top}: correct the file (extruder, "
                        "paint_color) or add the mix again, then check it in"
                    )
                if flag(r, "use_file_transform"):
                    o["m"] = no["m"]
                self.translate(o, dz=bottom - self.bbox(o)[4])
                msg = (
                    f"{o['name']} checked in: {len(ng['parts'])} parts, {sum(len(p['tris']) for p in ng['parts'])} "
                    "triangles"
                )
            elif k == "apply_profile":  # {kind: global|object, name, id?}
                kind, name = r.get("kind", "global"), r["name"]
                mine = self.my_changes() if kind == "global" else {}
                u = self._profiles()
                vals = (
                    PRESETS.get(name)
                    if kind == "global" and name in PRESETS and not flag(r, "user")
                    else u.get(kind, {}).get(name)
                )
                if vals is None:
                    raise KeyError(f"no {kind} profile '{name}'")
                vals = {k: str(v) for k, v in vals.items() if k not in NO_PROFILE}
                if kind == "global":  # replaces the project-level overrides
                    notes = self._rebase_u1()
                    self.st["overrides"] = {
                        k: v for k, v in vals.items() if k in threemf.SETTINGS and v != str(self.st["settings"].get(k))
                    }
                    self.st["profile"] = name
                    self.st["profile_ov"] = dict(self.st["overrides"])
                    for a in r.get("keep") or []:  # the user's own changes ride on top of the new profile
                        if a in mine:
                            if mine[a] == str(self.st["settings"].get(a)):
                                self.st["overrides"].pop(a, None)
                            else:
                                self.st["overrides"][a] = mine[a]
                    self._label = f"profile · {name}"
                    kept = len([a for a in r.get("keep") or [] if a in mine])
                    msg = f"profile '{name}' applied" + (f", {kept} of your changes kept" if kept else "")
                    msg = "; ".join([msg, *notes])
                else:  # merges into the object's own settings
                    o = self.obj(r["id"])
                    vals = {k: v for k, v in vals.items() if k in threemf.OBJ_SETTINGS}
                    if r.get("part") is not None:  # one volume (e.g. the TPU body of a PLA+TPU object)
                        pi = self.part_index(o, r["part"])
                        pc = self.pcfg(o)
                        pc[pi] = {**pc[pi], **vals}
                        o["pcfg"] = pc
                        pn = self.geos[o["gid"]]["parts"][pi]["name"]
                        self._label = f"profile {name} · {pn}"
                        msg = f"'{name}' applied to {o['name']} · {pn}"
                    else:
                        o["cfg"].update(vals)
                        self._label = f"profile {name} · {o['name']}"
                        msg = f"'{name}' applied to {o['name']}"
            elif (
                k == "apply_colour_map"
            ):  # recolour the scene onto a palette: {filaments: [{colour, type}], map: {old_id: option}}
                n = old = len(self.st["filaments"])
                fs = r["filaments"]
                if len(fs) > n:  # e.g. a 2-colour project mapped onto the printer's 4 slots: add slots first
                    if self.mixes():  # mix ids sit after the physical ids and would shift
                        raise ValueError(f"project has {n} filaments and mixes, got {len(fs)}")
                    self.cfg = threemf.resize_slots(self.cfg, len(fs))
                    self.st["filaments"] += [dict(self.st["filaments"][-1]) for _ in range(len(fs) - n)]
                    n = len(fs)
                pal, faded = self.palette_colours(), {n + 1 + i for i, x in enumerate(self.mix_rows()) if len(x) > 2}
                opts = {self._int(i, "a filament in map"): opt for i, opt in r["map"].items()}
                heads = [x for i, opt in opts.items() for x in self._heads(i, opt)]
                changed = self._put_spools(fs)  # fewer than the project has: its other slots stay as they are
                also = [v for *_, v in self._filament_settings(self.st["objects"], project=True)]
                for i in {*also} - {*opts}:  # e.g. a filament that only prints the supports
                    if i <= len(pal):
                        opts[i] = self._options(pal, (), i, fs)[0]
                self._put_mixes([])
                for x in heads:
                    if self._filament(x, mixes=False) <= len(fs) and fs[int(x) - 1].get("loaded") is False:
                        raise ValueError(f"filament {x} is not loaded in the printer")
                new = {i: self._option_id(opt) for i, opt in opts.items()}
                self._remap(self.st["objects"], lambda e: new.get(e, e if e <= old else 1))
                flat = [str(i) for i in faded & {*new} if not opts[i].get("gradient")]
                msg = f"colours mapped: {len(r['map'])} model colours → {n} filaments" + (
                    f" + {len(self.mixes())} mixes" if self.mixes() else ""
                )
                msg += f"; the colour fade of filament {', '.join(flat)} became one flat colour" if flat else ""
                msg += "; material changed: " + "; ".join(changed) if changed else ""
            elif k == "set_filaments":  # synced from the printer's RFID: [{colour, type?, vendor?, sub_type?, loaded?}]
                fs = r["filaments"]
                n = len(self.st["filaments"])
                if len(fs) != n:
                    raise ValueError(f"project has {n} filaments, got {len(fs)}")
                changed = self._put_spools(fs)
                msg = "colours synced" + (" — material changed: " + "; ".join(changed) if changed else "")
                if empty := [str(i) for i, f in enumerate(fs, 1) if f.get("loaded") is False]:
                    msg += f"; nothing loaded in head {', '.join(empty)}: not changed"
            elif k == "rebase_u1":  # project from another printer (Bambu...): Orca rejects it with -51 on the U1
                was, notes = self.cfg.get("printer_model"), self._rebase_u1()
                kept = len(self.st["overrides"])
                kept = f", except the {kept} you have changed here" if kept else ""
                msg = (
                    f"converted from {was} to U1 settings (print settings reset to the U1 defaults{kept}, colours kept)"
                )
                msg = "; ".join([msg, *notes]) if was != self.cfg.get("printer_model") else "already U1"
            elif k == "set_filament_count":  # {count: 1-4, or fewer than now}; new slots clone the last one
                m, n = self._int(r["count"], "count"), len(self.st["filaments"])
                if not 1 <= m <= max(4, n):  # a Bambu project may have more: they can be taken off one by one
                    raise ValueError("the U1 has 1-4 filament slots")
                if m != n:
                    if self.mixes():
                        raise ValueError("remove the mixed colours first (their ids sit after the filaments)")
                    self.cfg = threemf.resize_slots(self.cfg, m)
                    if m > n:
                        self.st["filaments"] += [dict(self.st["filaments"][-1]) for _ in range(m - n)]
                    else:
                        del self.st["filaments"][m:]
                        for d, key, v in self._filament_settings(self.st["objects"], project=True):
                            if v > m:  # back to the model's own filament
                                d.pop(key, None)
                                if d is self.st["overrides"]:
                                    d[key] = "0" if key.startswith("support") else "1"
                        self._remap(self.st["objects"], lambda e: e if e <= m else 1)
                    self._put_colours([])
                msg = f"{m} filaments"
            elif k == "set_filament":  # the whole filament dialog: {filament: 1-based, preset?, colour?, values?}
                i = self._filament(r["filament"], mixes=False) - 1
                done = []
                if r.get("preset"):
                    done.append(self._put_preset(i, r["preset"]))
                if r.get("colour"):
                    self._put_colours([None] * i + [r["colour"]])
                    done.append(f"colour {self.st['filaments'][i]['colour']}")
                if r.get("values"):
                    done.append(self._put_values(i, r["values"]))
                if not done:
                    raise ValueError("nothing to change: give colour, preset or values")
                msg = f"filament {i + 1}: " + ", ".join(done)
            elif k == "set_filament_colour":  # {filament: 1-based, colour: '#rrggbb'}
                i = self._filament(r["filament"], mixes=False) - 1
                self._put_colours([None] * i + [self._colour(r["colour"])])
                msg = f"filament {i + 1} colour {self.st['filaments'][i]['colour']}"
            elif k == "set_filament_preset":  # {filament: 1-based, preset: Orca filament preset name}
                i = self._filament(r["filament"], mixes=False) - 1
                msg = f"filament {i + 1}: {self._put_preset(i, r['preset'])}"
            elif k in (
                "set_filament_values",
                "set_filament_temps",
            ):  # {filament, values: {key: v}} | {filament, nozzle?, bed?} °C
                i = self._filament(r["filament"], mixes=False) - 1
                vals = dict(r.get("values") or {})
                if r.get("nozzle") is not None:
                    vals.update(nozzle_temperature=r["nozzle"], nozzle_temperature_initial_layer=r["nozzle"])
                if r.get("bed") is not None:
                    vals.update(
                        {x: r["bed"] for x in self.cfg if x.endswith(("plate_temp", "plate_temp_initial_layer"))}
                    )
                msg = f"filament {i + 1}: {self._put_values(i, vals)}"
            elif (
                k == "replace_colour"
            ):  # every use of filament `from` (parts + paint) -> `to`; scoped to object `id` if given
                a, b = self._int(r["from"], "from"), self._filament(r["to"])
                objs = [self.obj(r["id"])] if r.get("id") else self.st["objects"]
                if a not in self.used_ids(objs):
                    raise ValueError(f"filament {a} is not used" + (" by this object" if r.get("id") else ""))
                self._remap(objs, lambda e: b if e == a else e, settings=False)
                msg = f"colour {a} → {b}"
            elif k == "set_ext":
                o = self.obj(r["id"])
                e = self._filament(r["ext"])
                if r.get("part") is None:
                    o["ext"] = [e] * len(o["ext"])
                else:
                    o["ext"][self.part_index(o, r["part"])] = e
            elif k == "move":  # raw matrix from a drag in the browser (+ plate when dropped on another one)
                o = self.obj(r["id"])
                hosts = self._hosts(o)
                o["m"] = [float(v) for v in r["m"]]
                if len(o["m"]) != 12:
                    raise ValueError("m must be 12 numbers")
                if r.get("plate"):
                    o["plate"], was = self._plate(r["plate"], new=True), o["plate"]
                    if o["plate"] != was:
                        self._ride(hosts)
                    self.st["plates"] = self.nplates()
                if flag(r, "drop"):
                    self.drop(o)  # lay on face: the face goes onto the bed
            elif k == "drop":  # back onto the bed after a Z lift / sink
                self.drop(self.obj(r["id"]))
            elif k == "set_object":
                o = self.obj(r["id"])
                if r.get("name"):
                    o["name"] = r["name"]
                self._put_obj_settings(o["cfg"], r)
                if any(r.get(a) is not None for a in ("x", "y", "z", "rot", "scale")):
                    self.set_transform(o, r.get("x"), r.get("y"), r.get("rot"), r.get("scale"), r.get("z"))
            elif k == "set_object_settings":  # merge; value None removes the override
                self._put_obj_settings(self.obj(r["id"])["cfg"], {"settings": r["settings"]})
            elif k == "add_primitive":  # new object: box / cylinder / sphere
                gid = "p" + uuid.uuid4().hex[:8]
                self._put_geo(
                    gid,
                    threemf.primitive(r.get("shape", "box"), self._size(r.get("size", [20, 20, 20])), r.get("name")),
                )
                o = self._new_obj(
                    gid,
                    self.geos[gid]["name"],
                    [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0],
                    [self._filament(r.get("ext", 1))],
                    {},
                )
                o["plate"] = self._plate(r.get("plate"), new=True, default=1)
                b, (x, y) = self.st["bed"], (r.get("x"), r.get("y"))
                self.translate(
                    o,
                    (b["x0"] + b["x1"]) / 2 if x is None else self._num(x, "x"),
                    (b["y0"] + b["y1"]) / 2 if y is None else self._num(y, "y"),
                )
                full = self.place_free(o) if x is None and y is None else None
                msg = f"{o['name']} added" + (f"; {full}" if full else "")
                out["id"] = o["id"]
            elif k == "add_part":  # modifier / negative volume / support blocker|enforcer / extra part inside an object
                kinds = {
                    "part": "normal_part",
                    "modifier": "modifier_part",
                    "negative": "negative_part",
                    "support_blocker": "support_blocker",
                    "support_enforcer": "support_enforcer",
                }
                o = self.obj(r["id"])
                kind = kinds[r.get("kind", "modifier")]
                q = self.bbox(o)
                auto = [round((q[2 * j + 1] - q[2 * j]) * f, 1) or 0.1 for j, f in enumerate((0.6, 0.6, 0.5))]
                size = self._size(r.get("size") or auto)
                at = [(q[0] + q[1]) / 2, (q[2] + q[3]) / 2]
                at.append(q[4] if kind == "normal_part" else (q[4] + q[5]) / 2 - size[2] / 2)
                cx, cy, z0 = (v if r.get(a) is None else self._num(r[a], a) for a, v in zip("xyz", at))
                prim = threemf.primitive(r.get("shape", "box"), size)["parts"][0]
                prim["verts"] = self.to_local(o, [(x + cx, y + cy, z + z0) for x, y, z in prim["verts"]])
                label = {
                    "normal_part": "Part",
                    "modifier_part": "Modifier",
                    "negative_part": "Negative",
                    "support_blocker": "Support blocker",
                    "support_enforcer": "Support enforcer",
                }[kind]
                prim.update(type=kind, name=r.get("name") or f"{label} {r.get('shape', 'box')}")
                pc = self.pcfg(o)
                g = self.own_geo(o, new_shape=True)
                g["parts"].append(prim)
                o["ext"].append(self._filament(r["ext"]) if "ext" in r else o["ext"][0])
                pc.append({})
                o["pcfg"] = pc
                out["part"] = len(g["parts"]) - 1
                msg = f"{label} added to {o['name']}"
            elif k == "move_part":  # {id, part, x?, y?, z?} world centre of the volume (omitted axis stays)
                o = self.obj(r["id"])
                i = self.part_index(o, r["part"])
                g = self.own_geo(o, new_shape=True)
                p = g["parts"][i]
                m = o["m"]
                V = p["verts"]
                # local bbox centre: the same point the part dialog shows (a vertex mean differs for irregular parts)
                c = [(min(v[j] for v in V) + max(v[j] for v in V)) / 2 for j in range(3)] if V else [0, 0, 0]
                w = [
                    c[0] * m[0] + c[1] * m[3] + c[2] * m[6] + m[9],
                    c[0] * m[1] + c[1] * m[4] + c[2] * m[7] + m[10],
                    c[0] * m[2] + c[1] * m[5] + c[2] * m[8] + m[11],
                ]
                w2 = [w[j] if r.get(a) is None else self._num(r[a], a) for j, a in enumerate("xyz")]
                c2 = self.to_local(o, [tuple(w2)])[0]
                p["verts"] = [(x + c2[0] - c[0], y + c2[1] - c[1], z + c2[2] - c[2]) for x, y, z in V]
                o["pv"] = o.get("pv", 0) + 1
                out["gid"], msg = o["gid"], f"{p['name']} moved"
            elif k == "xform_part":  # {id, part, d: 4x4 column-major} gizmo move/rotate/scale of a volume, plate coords
                o = self.obj(r["id"])
                i = self.part_index(o, r["part"])
                d = [self._num(v, "d") for v in r["d"]]
                if len(d) != 16:
                    raise ValueError("d must be 16 numbers")
                g = self.own_geo(o, new_shape=True)
                p = g["parts"][i]
                m = o["m"]
                W = []
                for x, y, z in p["verts"]:
                    w = [x * m[j] + y * m[3 + j] + z * m[6 + j] + m[9 + j] for j in range(3)]
                    W.append(tuple(d[j] * w[0] + d[4 + j] * w[1] + d[8 + j] * w[2] + d[12 + j] for j in range(3)))
                p["verts"] = self.to_local(o, W)
                o["pv"] = o.get("pv", 0) + 1
                out["gid"], msg = o["gid"], f"{p['name']} transformed"
            elif (
                k == "set_role"
            ):  # the whole object acts as a modifier/negative/blocker/enforcer for objects it overlaps (null = normal)
                o = self.obj(r["id"])
                role = r.get("role") or None
                if role not in (None, "modifier_part", "negative_part", "support_blocker", "support_enforcer"):
                    raise ValueError("bad role")
                if role:
                    o["role"] = role
                else:
                    o.pop("role", None)
                msg = f"{o['name']}: " + (
                    "normal object" if not role else self._role_name(role) + " — applies to objects it overlaps"
                )
            elif k == "del_part":
                o = self.obj(r["id"])
                i = self.part_index(o, r["part"])
                pc = self.pcfg(o)
                g = self.own_geo(o, new_shape=True)
                if (
                    len([p for p in g["parts"] if p.get("type", "normal_part") == "normal_part"]) == 1
                    and g["parts"][i].get("type", "normal_part") == "normal_part"
                ):
                    raise ValueError("cannot delete the last solid part — delete the object instead")
                g["parts"].pop(i)
                o["ext"].pop(i)
                pc.pop(i)
                o["pcfg"] = pc
                msg = "part removed"
            elif k == "set_part":  # per-part (modifier) settings / name / filament
                o = self.obj(r["id"])
                i = self.part_index(o, r["part"])
                pc = self.pcfg(o)
                self._put_obj_settings(pc[i], r)
                if r.get("ext") is not None:
                    o["ext"][i] = self._filament(r["ext"])
                if r.get("name") and r["name"] != self.geos[o["gid"]]["parts"][i]["name"]:
                    self.own_geo(o)["parts"][i]["name"] = r["name"]
                o["pcfg"] = pc
            elif k == "paint":  # {id, part, set: {"<filament>": [triangle indices]}}  (0 = erase)
                o = self.obj(r["id"])
                i = self.part_index(o, r["part"])
                g = self.own_geo(o)
                p = g["parts"][i]
                n = len(p["tris"])
                p["paint"] = list(p["paint"]) if p.get("paint") else [None] * n  # copy: older snapshots keep theirs
                for st, idx in r["set"].items():
                    code = threemf.paint_code(self._filament(st, none=True))
                    for t in idx:
                        if 0 <= t < n:
                            p["paint"][t] = code
                if not any(p["paint"]):
                    p["paint"] = None
                o["pv"] = o.get("pv", 0) + 1
                out.update(pv=o["pv"], gid=o["gid"])
            elif (
                k == "paint_brush"
            ):  # adaptive brush: strokes = [{center: world xyz, radius: mm}]; triangles split only at the edge
                o = self.obj(r["id"])
                st = self._filament(r.get("filament", 0), none=True)
                i = self.part_index(o, r["part"])
                detail = float(r.get("detail") or max(0.15, min(1.0, min(b["radius"] for b in r["strokes"]) / 5)))
                n, _ = self._tree_paint(o, [i], self._brush(o, r["strokes"]), st, detail)
                out["gid"] = o["gid"]
                msg = f"{n} triangles touched"
                if not n:  # no undo step for nothing
                    return {"ok": True, "rev": self.rev, "msg": msg, **out}
            elif k == "paint_region":  # rule-based painting (MCP): all given selectors must match (AND)
                o = self.obj(r["id"])
                g = self.geos[o["gid"]]
                st = self._filament(r.get("filament", 0), none=True)
                solid = [i for i, p in enumerate(g["parts"]) if p.get("type", "normal_part") == "normal_part"]
                parts = [self.part_index(o, r["part"])] if r.get("part") is not None else solid
                # adaptive like Orca: geometry stays, border triangles get split trees down to `detail` mm (default 0.5)
                detail = self._num(r.get("detail") or r.get("refine") or 0.5, "detail")
                n, there = self._tree_paint(o, parts, self._region(o, r), st, detail)
                if not there:
                    raise ValueError(
                        "no triangles match the region (check coordinates; get_scene gives object centre/size)"
                    )
                if not n:
                    was = f"has filament {st} already" if st else "isn't painted"
                    return {"ok": True, "rev": self.rev, "msg": f"nothing changed: the region {was}"}
                msg = f"painted {n} triangles with filament {st}" + (" (erased)" if st == 0 else "")
            elif k == "subdivide":  # finer triangles for painting
                o = self.obj(r["id"])
                i = self.part_index(o, r["part"])
                g = self.own_geo(o, new_shape=True)
                p = g["parts"][i]
                before = len(p["tris"])
                passes = threemf.subdivide(p, float(r.get("max_edge", 1.5)), int(r.get("max_tris", 300000)))
                msg = f"{before} → {len(p['tris'])} triangles" + (
                    "" if passes else " (already fine enough or over budget)"
                )
            elif k == "rotate":
                self.rotate(self.obj(r["id"]), self._num(r["deg"], "deg"))
            elif k == "dup":
                src, n, full = self.obj(r["id"]), self._int(1 if r.get("count") is None else r["count"], "count"), None
                arrange = flag(r, "arrange", True)
                if not 1 <= n <= 100:
                    raise ValueError(f"1 to 100 copies at a time, not {n}")
                q, hosts = self.bbox(src), self._hosts(src)
                riders = [mo for mo in self.st["objects"] if mo["id"] in hosts]  # its hole objects get copies too
                for i in range(n):
                    o = self._copy(src, src["gid"], src["name"], src["ext"], self.pcfg(src))
                    if not arrange and not full:  # beside the original, as near as there is room
                        full = self.place_free(o, ((q[0] + q[1]) / 2, (q[2] + q[3]) / 2))
                    if full:
                        self.translate(o, (i + 1) * (q[1] - q[0] + self.gap()))
                    elif arrange and riders:  # far apart until then: Arrange has to see which hole is whose
                        self.translate(o, dy=1000 * (i + 1))
                    b = self.bbox(o)
                    for mo in riders:
                        no = self._copy(mo, mo["gid"], mo["name"], mo["ext"], self.pcfg(mo))
                        self.translate(no, b[0] - q[0], b[2] - q[2])
                if arrange:
                    self.arrange(src["plate"])
                msg = full
            elif k == "del":
                o = self.obj(r["id"])
                self.st["objects"].remove(o)
            elif k == "merge_object":  # {id: target, src}: the src object's volumes (paint kept) become parts of target
                o, so = self.obj(r["id"]), self.obj(r["src"])
                if o is so:
                    raise ValueError("cannot merge an object into itself")
                role = so.get("role") if so.get("role") != o.get("role") else None
                lost = self._merge_into(o, so)
                msg = f"{so['name']} merged into {o['name']}" + (f" as a {self._role_name(role)}" if role else "")
                msg += self._lost(lost)
            elif k == "merge_floating":  # before slicing: {plates: [...]}
                out["merged"] = self._merge_floating(r["plates"])
                if not out["merged"]:
                    return {"ok": True, "rev": self.rev, **out}
            elif k == "extract_part":  # {id, part, into?}: a solid part leaves its object -> own object (same
                # place, dropped to the bed) or, with `into`, a part of that object
                o = self.obj(r["id"])
                i = self.part_index(o, r["part"])
                parts = self.geos[o["gid"]]["parts"]
                p, stood = parts[i], self.bbox(o)[4] <= 0.05
                if p.get("type", "normal_part") != "normal_part":
                    raise ValueError("only solid parts can leave their object (modifiers: use Move volume)")
                if sum(q.get("type", "normal_part") == "normal_part" for q in parts) < 2:
                    raise ValueError(f"{p['name']} is the only solid part — merge the whole object instead")
                # its holes, modifiers... go along; one that also reaches another part, or none, stays there as well
                solid = [n for n, q in enumerate(parts) if q.get("type", "normal_part") == "normal_part"]
                boxes = [self._local_box(parts[n]) for n in solid]
                to = [[n] if n in solid else [solid[x] for x in self._reach(q, boxes)] for n, q in enumerate(parts)]
                vols = [*zip(parts, o["ext"] + [1] * (len(parts) - len(o["ext"])), self.pcfg(o))]
                mine = [vols[i]] + [v for n, v in enumerate(vols) if n != i and i in to[n]]
                left = [v for n, v in enumerate(vols) if to[n] != [i]]
                self.own_geo(o, new_shape=True)["parts"] = [dict(q) for q, _, _ in left]
                o["ext"], o["pcfg"] = [e for _, e, _ in left], [c for _, _, c in left]
                gid = "s" + uuid.uuid4().hex[:10]
                self._put_geo(gid, {"name": p["name"], "parts": [dict(q) for q, _, _ in mine]})
                no = self._copy(o, gid, p["name"], [e for _, e, _ in mine], [c for _, _, c in mine])
                if stood and not o.get("role"):  # what stood on the part that left comes down
                    self.drop(o)
                if r.get("into"):
                    t = self.obj(r["into"])
                    if t is o:
                        raise ValueError("the part is already in that object")
                    lost = self._merge_into(t, no)
                    msg = f"{p['name']} moved to {t['name']}" + self._lost(lost)
                else:
                    if not o.get("role"):
                        self.drop(no)
                    msg = f"{p['name']} is now its own object"
                    a, b = self.bbox(o), self.bbox(no)
                    if all(a[j] < b[j + 1] and b[j] < a[j + 1] for j in (0, 2)):
                        msg += f"; it overlaps {o['name']}: move it or use Arrange"
            elif k == "split":  # {id, to: objects|parts}: each solid part's disconnected shells -> own objects/parts
                o = self.obj(r["id"])
                pc = self.pcfg(o)
                solid, other = [], []  # (part, filament, part cfg)
                for i, p in enumerate(self.geos[o["gid"]]["parts"]):
                    e = o["ext"][i] if i < len(o["ext"]) else 1
                    if p.get("type", "normal_part") == "normal_part":
                        solid += [(q, e, pc[i]) for q in threemf.shells(p)]
                    else:
                        other.append((p, e, pc[i]))
                if len(solid) < 2:
                    raise ValueError(f"{o['name']} is one connected piece, nothing to split")
                if r.get("to", "objects") == "parts":
                    g = self.own_geo(o, new_shape=True)
                    g["parts"] = [p for p, _, _ in solid + other]
                    o["ext"] = [e for _, e, _ in solid + other]
                    o["pcfg"] = [dict(c) for _, _, c in solid + other]
                    msg = f"{o['name']} split into {len(solid)} parts"
                else:  # a modifier, negative volume... goes to every piece it reaches, else to the largest
                    i0 = self.st["objects"].index(o)
                    self.st["objects"].remove(o)
                    size = lambda q: (q[1] - q[0]) * (q[3] - q[2]) * (q[5] - q[4])
                    boxes = [self._local_box(p) for p, _, _ in solid]
                    largest = max(range(len(solid)), key=lambda n: size(boxes[n]))
                    goes = [self._reach(p, boxes) or [largest] for p, _, _ in other]
                    for n, (p, e, c) in enumerate(solid):
                        mine = [(p, e, c)] + [x for x, to in zip(other, goes) if n in to]
                        gid = "s" + uuid.uuid4().hex[:10]
                        self._put_geo(gid, {"name": p["name"], "parts": [dict(q) for q, _, _ in mine]})
                        no = self._copy(o, gid, p["name"], [x for _, x, _ in mine], [x for _, _, x in mine])
                        self.st["objects"].insert(i0 + n, self.st["objects"].pop())
                        if not o.get("role"):
                            self.drop(no)
                    msg = f"{o['name']} split into {len(solid)} objects"
            elif k == "arrange":  # {plate?} one plate (spills to new plates) | {all: true} repack everything; {gap?} mm
                if r.get("gap") is not None:
                    self.set_gap(r["gap"])
                self.arrange(self._plate(r.get("plate"), default=1), flag(r, "all"))
                msg = f"arranged on {self.nplates()} plate(s)" if self.st["objects"] else "nothing to arrange"
            elif k == "set_plate":  # move an object to another plate (plates+1 = new plate)
                o = self.obj(r["id"])
                hosts = self._hosts(o)
                o["plate"] = self._plate(r["plate"], new=True)
                self.st["plates"] = self.nplates()
                msg = self.place_free(o)
                self._ride(hosts)
            elif k == "add_plate":
                self.st["plates"] = self.nplates() + 1
                msg = f"plate {self.st['plates']} added"
            elif k == "del_plate":  # removes the plate AND its objects (like Orca); later plates shift down
                p = self._plate(r["plate"])
                n_ = self.nplates()
                if n_ <= 1:
                    raise ValueError("the last plate can't be deleted")
                gone = self.on_plate(p)
                self.st["objects"] = [o for o in self.st["objects"] if o not in gone]
                for o in self.st["objects"]:
                    if o.get("plate", 1) > p:
                        o["plate"] -= 1
                self.st["plates"] = n_ - 1
                self._renumber_wipe([q for q in range(1, n_ + 1) if q != p])
                msg = f"plate {p} deleted" + (f" with {len(gone)} object{'s' * (len(gone) > 1)}" if gone else "")
            elif k == "set_wipe":
                p, b, x, y = self._plate(r.get("plate"), default=1), self.st["bed"], *(self._num(r[a], a) for a in "xy")
                f = self.tower(p) or self.st["wipe"]["fp"]
                x0, x1 = math.ceil(b["x0"] - f[0]), math.floor(b["x1"] - f[1])
                y0, y1 = math.ceil(b["y0"] - f[2]), math.floor(b["y1"] - f[3])
                if not (x0 <= x <= x1 and y0 <= y <= y1):
                    raise ValueError(
                        f"the prime tower would stand off the bed: on plate {p} x can be {x0} to {x1}, y {y0} to {y1}"
                    )
                self._set_wipe_xy(p, x, y)
            elif k == "set_global":  # value None = back to the project value (the profile stays, shown as modified)
                base, ov = self.st["settings"], self.st["overrides"]
                new = self._check_settings(
                    r["settings"], threemf.SETTINGS, base | ov, "a print setting (see find_settings)"
                )
                merge_settings(ov, {a: None if v == str(base.get(a)) else v for a, v in new.items()})
            elif k == "dedupe_mixes":
                msg = self.dedupe_mixes()
            elif k == "mix_add":  # {a, b, pct} or {ids:[..], weights:[..]} (2-4 physical filaments)
                n = len(self.st["filaments"])
                pct = self._int(r.get("pct", 50), "the share of b")
                ids = [self._int(x, "a filament of the mix") for x in r.get("ids") or [r["a"], r["b"]]]
                ws = [self._int(x, "a weight") for x in r.get("weights") or [100 - pct, pct]]
                if (
                    len(set(ids)) != len(ids)
                    or not 2 <= len(ids) <= 4
                    or not all(1 <= x <= n for x in ids)
                    or len(ws) != len(ids)
                    or min(ws) <= 0
                ):
                    raise ValueError("a mix needs 2-4 different physical filaments with positive weights")
                asked = colormix.norm(ids, ws)
                if r.get("gradient"):  # [A% at bottom, A% at top]; A = ids[0]
                    gs, *ge = (self._int(x, "a gradient's share") for x in r["gradient"])
                    if (
                        len(ids) != 2
                        or len(ge) != 1
                        or not 1 <= gs <= 99
                        or not 1 <= ge[0] <= 99
                        or abs(gs - ge[0]) < 5
                    ):
                        raise ValueError("a gradient needs 2 filaments and [start, end] A% in 1-99, at least 5 apart")
                    ge = ge[0]
                    asked = ((ids[0], ids[1]), (gs, 100 - gs), (gs, ge))
                rec, note = self._as_printed(asked), ""
                if rec != asked:
                    note = (
                        f" (prints {rec[1][0]}/{rec[1][1]} %: two filaments alternate in whole layers, 1:1, 2:1, 3:1 …)"
                    )
                if rec in self.mix_rows():
                    out["id"] = self._mix_id(rec)
                    return {"ok": True, "rev": self.rev, "msg": f"already there as filament {out['id']}{note}", **out}
                out["id"] = self._mix_id(rec)
                if r.get("gradient"):
                    this = f"The fade of filament {out['id']} "
                    note += "".join(f"; {x}" for x in self.flat_fades() if x.startswith(this))
                msg = f"mix added as filament {out['id']}{note}"
            elif k == "mix_del":  # parts/paint on the removed mix fall back to its main component
                n = len(self.st["filaments"])
                rows = self.mix_rows()
                i = self._int(r["index"], "index")
                if not 0 <= i < len(rows):
                    raise ValueError(f"mix {i} does not exist (the project has {len(rows)}, counted from 0)")
                vid = n + 1 + i
                first = rows[i][0][0]
                self._put_mixes([x for j, x in enumerate(self.mixes()) if j != i])
                self._remap(self.st["objects"], lambda e: first if e == vid else e - 1 if e > vid else e)
            else:
                raise KeyError(f"unknown op '{k}'")
            for name, by, _ in held - self._held(r):
                raise ValueError(f"this would change {name}, checked out by {by} — check it in or release it first")
            if k != "set_wipe":
                fw = self.fix_wipe()
                if fw == "conflict":
                    msg = (f"{msg}; " if msg else "") + (
                        "the prime tower doesn't fit — placed in the corner, it overlaps objects"
                    )
                elif fw and not msg:
                    msg = "prime tower moved clear of the objects"
            self._commit()
            return {"ok": True, "rev": self.rev, "msg": msg, "off_bed": self.off_bed(), **out}

    def fil_info(self):
        """filaments + their preset and main temperatures (from the project config)"""
        c = self.cfg
        n = len(self.st["filaments"])
        step = [int(x) for x in c.get("filament_flow_step_size") or ["1"] * n]
        g = lambda k, i: (c.get(k) or [""] * n)[i]
        keys = (
            "nozzle_temperature",
            "hot_plate_temp",
            "filament_max_volumetric_speed",
            "filament_flow_ratio",
            "filament_retraction_length",
            "filament_retraction_speed",
            "fan_min_speed",
            "fan_max_speed",
        )
        return [
            dict(
                {k: v for k, v in f.items() if k != "own"},
                preset=g("filament_settings_id", i),
                nozzle=c["nozzle_temperature"][sum(step[:i])],
                bed=g("hot_plate_temp", i),
                vals={k: v[0] for k, v in slot_values(c, i).items() if k in keys},
            )
            for i, f in enumerate(self.st["filaments"])
        ]

    def summary(self):
        """compact, model-friendly view of the session (for MCP)"""
        st = self.st
        n = len(st["filaments"])
        objs = []
        for o in st["objects"]:
            q = self.bbox(o)
            rot, scale = self.decompose(o)
            axes, rot = [round(v * 100, 1) for v in scale], [round(v, 1) or 0 for v in rot]
            objs.append(
                {
                    "id": o["id"],
                    "name": o["name"],
                    "plate": o.get("plate", 1),
                    **({"role": o["role"].replace("_part", "")} if o.get("role") else {}),  # not printed itself
                    **({"locked_by": st["locks"][o["id"]]["by"]} if o["id"] in st["locks"] else {}),
                    "parts": [
                        {
                            "index": i,
                            "name": p["name"],
                            "type": p.get("type", "normal_part").replace("_part", ""),
                            "filament": e,
                            "overrides": pc,
                        }
                        for i, (p, e, pc) in enumerate(zip(self.geos[o["gid"]]["parts"], o["ext"], self.pcfg(o)))
                    ],
                    "center_xy": [round((q[0] + q[1]) / 2, 1), round((q[2] + q[3]) / 2, 1)],
                    "size_xyz": [round(q[1] - q[0], 1), round(q[3] - q[2], 1), round(q[5] - q[4], 1)],
                    "z_bottom": round(q[4], 1) or 0,
                    "rotation_deg": rot if rot[0] or rot[1] else rot[2],  # about Z, or [x, y, z], as transform takes it
                    "scale_pct": axes[0] if len(set(axes)) == 1 else axes,  # per axis; negative = mirrored
                    "overrides": o["cfg"],
                }
            )
        mixes = []
        for i, ((ids, ws, *g), c) in enumerate(zip(self.mix_rows(), self.mix_colours())):
            mixes.append(
                {"index": i, "filament": n + 1 + i, "components": list(ids), "weights": list(ws), "colour": c}
                | ({"gradient": list(g[0])} if g else {})
            )
        w, (profile, modified) = st["wipe"], self.profile_status()
        return {
            "project": st["name"] or "(unsaved)",
            "bed": st["bed"],
            "plates": self.nplates(),
            "arrange_gap": self.gap(),
            "filaments": [{"filament": i + 1, **f} for i, f in enumerate(self.fil_info())],
            "mixes": mixes,
            "objects": objs,
            "off_bed": self.off_bed(),
            "wipe_tower": {
                "enabled": w["enabled"],
                "x": round(w["x"], 1),
                "y": round(w["y"], 1),
                "plates": [[round(v, 1) for v in self.wipe_xy(p)] for p in range(1, self.nplates() + 1)],
                "footprint": [round(v, 1) for v in w["fp"]],
                "needed": w["need"],  # per plate, like the two lists around it
                "footprints": [f and [round(v, 1) for v in f] for f in w["fps"]],
            },
            "profile": profile or self.cfg.get("print_settings_id"),
            "profile_modified": modified,
            "my_changes": self.my_changes(),
            "global_overrides": st["overrides"],
            "last_slice": st["result"],
        }

    def _any_share(self):
        """does Orca print a mix of two in any share (Subdivide Mix Layer), and not only in whole layers"""
        return str(self._settings().get("dithering_local_z_mode")) == "1"

    def mix_rows(self):
        """enabled mixes as normalized (ids, weights), the weights as they print"""
        return [parse_mix_row(r, self._any_share()) for r in self.mixes()]

    def mix_colours(self, filaments=None, rows=None):
        fc = [f["colour"] for f in (filaments or self.st["filaments"])]
        return [
            colormix.recipe_colour(
                fc, ids, (g[0][0] + g[0][1], 200 - g[0][0] - g[0][1]) if g else ws
            )  # gradient: mid blend
            for ids, ws, *g in (rows if rows is not None else self.mix_rows())
        ]

    def palette_colours(self):
        """colour of every filament id in the project: physical then mixes (1-based ids -> list index id-1)"""
        return [f["colour"] for f in self.st["filaments"]] + self.mix_colours()

    def used_ids(self, objs=None):
        """filament ids used by parts or paint -> {id: {"parts": n, "painted": bool}}"""
        used = {}
        for o in objs if objs is not None else self.st["objects"]:
            g = self.geos[o["gid"]]
            for p, e in zip(g["parts"], o["ext"]):
                if e and p.get("type", "normal_part") in ("normal_part", "modifier_part"):  # 0: that of the body
                    used.setdefault(e, {"parts": 0, "painted": False})["parts"] += 1
                for code in p.get("paint") or []:
                    if code:
                        for s_ in paintree.used_states(code):
                            used.setdefault(s_, {"parts": 0, "painted": False})["painted"] = True
        return used

    def _options(self, pal, rows, i, fils):
        """how filament i of a palette (colours `pal`: the filaments, then the mixes `rows`) can be printed with the
        filaments fils [{colour, type, loaded?}] -> options, the best one first. A colour fade stays one, between the
        two filaments that come closest to its own"""
        phys, groups = [f["colour"] for f in fils], may_mix(fils)
        if not groups:
            raise ValueError("no filament is loaded")
        k = i - 1 - (len(pal) - len(rows))
        out = colormix.candidates(pal[i - 1], phys, groups)
        out.insert(0, colormix.best(pal[i - 1], phys, groups))
        if k >= 0 and len(rows[k]) > 2:
            (a, b), _, (s, e) = rows[k]
            de = lambda x, c: colormix.de2000(pal[c - 1], phys[x - 1])
            pairs = [(max(de(x, a), de(y, b)), (x, y)) for g in groups for x, y in itertools.permutations(g, 2)]
            if pairs:
                d, xy = min(pairs)
                mid = colormix.recipe_colour(phys, xy, (s + e, 200 - s - e))
                out.insert(0, colormix.option(xy, (s, 100 - s), mid, round(d, 1)) | {"gradient": [s, e]})
        return out

    @staticmethod
    def _heads(i, o):
        """the filaments that option o for filament i of a colour map prints with"""
        try:
            ids, ws, *g = ([o["ext"]], [1]) if o["kind"] == "phys" else opt_recipe(o)
            if len({*ids}) < len(ids) or min(ws) <= 0 or not all(1 <= x <= 99 for p in g for x in p):
                raise ValueError
            return ids
        except (LookupError, TypeError, ValueError, AttributeError):
            raise ValueError(
                f"filament {i} can't be mapped to {o!r}: give an option of the colour plan, "
                "{kind: 'phys', ext} or {kind: 'mix', a, b, pct}"
            ) from None

    def _option_id(self, o):
        """filament number of an option; a mix that isn't there yet is added"""
        return self._filament(o["ext"], mixes=False) if o["kind"] == "phys" else self._mix_id(opt_recipe(o))

    def colour_plan(self, fils):
        """for every used model colour: ranked options on the target filaments [{colour, type, loaded?}]"""
        pal, rows, used, out = self.palette_colours(), self.mix_rows(), self.used_ids(), []
        for i in sorted(used):
            if i > len(pal):
                continue
            best, *opts = self._options(pal, rows, i, fils)
            fades = [o for o in (best, *opts) if o.get("gradient")]
            mixes = [o for o in opts if o["kind"] == "mix" and not o.get("gradient")][:6]
            opts = [*fades, *(o for o in opts if o["kind"] == "phys"), *mixes]
            opts = [o for n, o in enumerate(opts) if o not in opts[:n]]
            out.append({"id": i, "colour": pal[i - 1].upper(), **used[i], "best": best, "options": opts})
        return out

    def _filament_settings(self, objs, project=False):
        """the settings of objs (and of the project) that name a filament, e.g. for supports -> [(the dict it is in,
        key, filament)]. 0, for the project's walls and infill 1, means the filament of the model"""
        out = [(d, k, int(d.get(k) or 0)) for o in objs for d in (o["cfg"], *self.pcfg(o)) for k in sorted(NO_PROFILE)]
        if project:
            v, ov = self._settings(), self.st["overrides"]
            v = {k: int(threemf.scalar(v.get(k)) or 0) for k in sorted(NO_PROFILE)}
            out += [(ov, k, x) for k, x in v.items() if x > 1 or k.startswith("support")]
        return [x for x in out if x[2]]

    def _remap(self, objs, f, settings=True):
        """apply id mapping f to ext + paint of objs (new gids where paint changes) and, unless settings is False, to
        the settings that name a filament (with all objects also those of the project). 0 = none of its own stays"""
        named = self._filament_settings(objs, project=objs is self.st["objects"]) if settings else ()
        for d, k, v in named:
            e, n = f(v), len(self.st["filaments"])
            if k.startswith("support") and e > n:  # Orca prints supports with a real filament only
                e = self.mix_rows()[e - n - 1][0][0]
            if e != v:
                d[k] = str(e)
        for o in objs:
            o["ext"] = [f(e) if e else 0 for e in o["ext"]]
            codes = {c for p in self.geos[o["gid"]]["parts"] for c in p.get("paint") or () if c}
            new = {c: paintree.remap(c, f) for c in codes}
            if any(a != b for a, b in new.items()):
                for p in self.own_geo(o)["parts"]:
                    if p.get("paint"):
                        p["paint"] = [new.get(c, c) for c in p["paint"]]

    def dedupe_mixes(self):
        """merge identical mixes (same components + weights) and remap parts/paint to the first one"""
        n = len(self.st["filaments"])
        rows = self.mix_rows()
        keep = [i for i, rec in enumerate(rows) if rec not in rows[:i]]
        if len(keep) == len(rows):
            return "no duplicate mixes"
        new = {n + 1 + i: n + 1 + keep.index(rows.index(rec)) for i, rec in enumerate(rows)}
        self._put_mixes([self.mixes()[i] for i in keep])
        self._remap(self.st["objects"], lambda e: new.get(e, e))
        return f"merged {len(rows) - len(keep)} duplicate mixes ({len(keep)} left)"

    def _as_printed(self, rec):
        """recipe rec with the shares that Orca prints it with"""
        return rec if len(rec) > 2 or self._any_share() else colormix.norm(rec[0], colormix.layers(rec[1]))

    def _mix_id(self, rec):
        """id of recipe `rec`; a new one is added to the project"""
        rec, rows = self._as_printed(rec), self.mix_rows()
        if rec not in rows:
            rows.append(rec)
            self._put_mixes([*self.mixes(), encode_mix(*rec)])
        return len(self.st["filaments"]) + 1 + rows.index(rec)

    def mixes(self):
        return enabled_mixes(self.st["mix"])

    def _put_mixes(self, rows):
        """replace the enabled mixes. A row keeps its text: it may hold more than we show (pattern, surface offsets)"""
        on = self.mixes()
        self.st["mix"] = ";".join([*rows, *(x for x in self.st["mix"].split(";") if x and x not in on)])

    def thumb_tris(self, plate=None):
        """every visible solid triangle of the plate in world mm with its printed colour (paint leaves included)"""
        pal = self.palette_colours()
        col = lambda i: pal[i - 1] if 1 <= i <= len(pal) else "#888888"
        out = []
        for o in self._printed(plate):
            W = self._world(o)
            for p, e in zip(self.geos[o["gid"]]["parts"], o["ext"]):
                if p.get("type", "normal_part") != "normal_part":
                    continue
                V = [W(v) for v in p["verts"]]
                paint = p.get("paint") or []
                for t, (a, b, c) in enumerate(p["tris"]):
                    code = paint[t] if t < len(paint) else None
                    if code:
                        for tri, st in paintree.leaves(paintree.decode(code), (V[a], V[b], V[c])):
                            out.append((*tri, col(st or e)))
                    else:
                        out.append((V[a], V[b], V[c], col(e)))
        return out

    # ---------- outputs
    def _build_obj(self, o):
        return {
            "gid": o["gid"],
            "name": o["name"],
            "m": o["m"],
            "ext": o["ext"],
            "cfg": o["cfg"],
            "pcfg": self.pcfg(o),
            "plate": o.get("plate", 1),
        }

    def _merged(self, olist, rest=False):
        """objects flagged with a role stop being printed objects: each becomes a modifier/negative/... volume inside
        every other object
        (same plate, bbox overlap). -> (geos, build objects). rest = for a project file, not for slicing: the ones that
        touch nothing come as objects of their own, not printable and without a solid part (threemf.parse makes a role
        of that again), and what only Orca needs stays out"""
        geos = {o["gid"]: self.geos[o["gid"]] for o in olist}  # loads what isn't in memory yet
        out = []
        n = len(self.st["filaments"])
        grads = {n + 1 + i for i, rec in enumerate(self.mix_rows()) if len(rec) > 2 or self._any_share()}
        mods = [o for o in olist if o.get("role")]
        used = set()
        for o in olist:
            if o.get("role"):
                continue
            extra = self._inside(o, mods)
            used |= {mo["id"] for mo in extra}
            bo = self._build_obj(o)
            if extra:
                g = self.geos[o["gid"]]
                parts = [dict(p) for p in g["parts"]]
                ext = list(o["ext"])
                pc = list(self.pcfg(o))
                for mo in extra:
                    mg = self.geos[mo["gid"]]
                    for p, e in zip(mg["parts"], mo["ext"]):
                        if p.get("type", "normal_part") != "normal_part":
                            continue
                        W = map(self._world(mo), p["verts"])
                        parts.append(dict(p, verts=self.to_local(o, W), type=mo["role"], name=mo["name"], paint=None))
                        ext.append(e)
                        pc.append({a: v for a, v in mo["cfg"].items() if a in threemf.OBJ_SETTINGS})
                gid = f"m{o['id']}"
                geos[gid] = dict(g, parts=parts)
                bo.update(gid=gid, ext=ext, pcfg=pc)
            if not rest and (of := self._features(o)):
                # also into a modifier with the object's own filament: it is there for other settings, not for a colour
                own = {"normal_part": {*bo["ext"]}, "modifier_part": {bo["ext"][0]}}
                has = [
                    e in own.get(p.get("type", "normal_part"), ()) for p, e in zip(geos[bo["gid"]]["parts"], bo["ext"])
                ]
                bo["pcfg"] = [{**of, **c} if h else c for h, c in zip(has, bo["pcfg"])]
            # Orca only splits layers (a fade, or any mix with Subdivide Mix Layer) where the mix is *painted*: paint a
            # part that simply uses one
            if grads and not rest:
                g = geos[bo["gid"]]
                parts = [dict(p) for p in g["parts"]]
                for p, e in zip(parts, bo["ext"]):
                    if e in grads and p.get("type", "normal_part") == "normal_part":
                        code = threemf.paint_code(e)
                        p["paint"] = [c or code for c in p["paint"]] if p.get("paint") else [code] * len(p["tris"])
                geos[f"p{o['id']}"] = dict(g, parts=parts)
                bo["gid"] = f"p{o['id']}"
            out.append(bo)
        for mo in mods if rest else ():
            if mo["id"] in used:
                continue
            g = self.geos[mo["gid"]]
            solid = [i for i, p in enumerate(g["parts"]) if p.get("type", "normal_part") == "normal_part"]
            geos[f"r{mo['id']}"] = dict(g, parts=[dict(g["parts"][i], type=mo["role"]) for i in solid])
            pc = self.pcfg(mo)
            ext, pc = [mo["ext"][i] for i in solid], [pc[i] for i in solid]
            out.append(dict(self._build_obj(mo), gid=f"r{mo['id']}", ext=ext, pcfg=pc, printable=False))
        return geos, out

    def _ov(self, olist):
        """global overrides + what Orca needs for a gradient mix to fade the walls and infill too (Subdivide Mix Layer,
        full domain, infill) — only when a gradient mix is in use and the user hasn't set those themselves"""
        ov = self.st["overrides"]
        n = len(self.st["filaments"])
        grads = {n + 1 + i for i, rec in enumerate(self.mix_rows()) if len(rec) > 2}
        if grads and any(e in grads for o in olist for e in o["ext"]):
            ov = {
                "dithering_local_z_mode": "1",
                "dithering_local_z_infill": "1",
                "dithering_local_z_whole_objects": "1",
            } | ov
        return ov

    def _mix_printable(self, objs):
        """gradient rows squeezed into the swing Orca can print: each sublayer is kept between the height bounds
        (0.04-0.16 mm), so at 0.1 mm layers 90->10 can only be 60->40. Orca would clamp the ends instead, leaving the
        bottom and top flat and the whole change in the middle; squeezing spreads it over the full height. The thinnest
        layers of the objects (of objs) that use the mix count.
        For a fade Orca splits the layers of the whole plate, and a filament gets no less than such a sublayer of each:
        90/10 beside it came out as 80/20. The other mixes go as patterns of whole layers there.
        -> (the rows, {filament number: (layer height, shares)} of the fades too small for Orca: it prints them flat)"""
        rows, flat = self.mixes(), {}
        f = lambda v, k, d: float(str(threemf.scalar(v.get(k)) or d).split(",")[0])
        for o in (None, *objs):
            if f(self._settings(o), "layer_height", 0.2) <= 0:
                raise ValueError(f"the layer height{' of ' + o['name'] if o else ''} must be more than 0 mm")
        shares = self._any_share()
        fade = not shares and "dithering_local_z_mode" in self._ov(objs)
        whole = lambda row, rec: row if own_pattern(row) else layer_pattern(*rec)
        for n, rec in enumerate(self.mix_rows()):
            if len(rec) < 3 and not shares:
                rows[n] = whole(rows[n], rec) if fade else rows[n]
                continue
            i = len(self.st["filaments"]) + 1 + n
            vs = [self._settings(o) for o in objs if i in self.used_filaments([o])] or [self._settings()]
            lh = min(f(v, "layer_height", 0.2) for v in vs)
            lo = min(0.5, f(vs[0], "mixed_filament_height_lower_bound", 0.04) / lh)
            if len(rec) < 3:
                rows[n] = whole(rows[n], rec) if min(rec[1]) < 100 * lo else rows[n]
                continue
            hi = max(0.5, min(1 - lo, f(vs[0], "mixed_filament_height_upper_bound", 0.16) / lh))
            s, e = (lo + (hi - lo) * a / 100 for a in rec[2])
            rows[n] = re.sub(r"(?i)\br1/[\d.]+/[\d.]+", f"r1/{s:.4f}/{e:.4f}", rows[n])
            if abs(s - e) < 0.05:
                flat[i] = (lh, rec[2])
        return ";".join(rows), flat

    def flat_fades(self, plate=None):
        """the fades (of a plate) that print as one flat blend, as messages"""
        objs = self.st["objects"] if plate is None else self._printed(plate)
        used = self.used_filaments(objs)
        return [
            f"The fade of filament {i} ({s} → {e} %) is too small for {lh:g} mm layers: it prints as one flat blend"
            for i, (lh, (s, e)) in self._mix_printable(objs)[1].items()
            if plate is None or i in used
        ]

    def build(self, plate=None):
        """plate=None: the whole project as a multi-plate Orca 3MF (save); plate=p: just that plate, "
        "plate-local (slicing)"""
        if plate is not None:
            geos, objs = self._merged(self.on_plate(plate))
            x, y = self.wipe_xy(plate)
            tower = self.tower(plate)
            self._sliced[plate] = (self.st.get("proj"), (x, y), tower)
            # Orca's CLI silently drops the prime tower when it counts one filament: it takes a mix for one, and doesn't
            # see that a part has its infill or walls printed with another one
            ghost, (used, counted) = None, self.printed_filaments(self.on_plate(plate))
            if tower and len(counted) == 1:
                rows, n = self.mix_rows(), len(self.st["filaments"])
                phys = {i for e in used for i in (rows[e - n - 1][0] if e > n else (e,))}
                ghost = min(phys - counted)
            return threemf.build(
                self.cfg,
                geos,
                objs,
                {"x": x, "y": y},  # also when no tower is expected: should Orca make one, it is where we think it is
                self._mix_printable(self.on_plate(plate))[0],
                self._ov(self.on_plate(plate)),
                ghost_tool=ghost,
            )
        geos, objs = self._merged(self.st["objects"], rest=True)
        cfg = self.cfg
        if self.st.get("profile"):  # reopening shows the applied profile, not the base/imported one
            cfg = dict(cfg, print_settings_id=f"{self.st['profile']} @Snapmaker U1 (0.4 nozzle)")
        return threemf.build(
            cfg,
            geos,
            objs,
            {"pos": [self.wipe_xy(p) for p in range(1, self.nplates() + 1)]},
            self.st["mix"],
            self.st["overrides"],
            plates=self.nplates(),
        )

    def save(self, name, overwrite=False):
        """<models>/u1web/<name>.3mf; a file that isn't this project's own is only replaced with overwrite"""
        with self._edit():
            name = re.sub(r"\.3mf$", "", name or self.st["name"] or "project", flags=re.I)
            name = re.sub(r"[^\w.-]+", "_", name).strip("._") or "project"
            dst = self.art / "u1web" / f"{name}.3mf"
            path = str(dst.relative_to(self.art))
            if dst.exists() and not overwrite and self.st.get("file") != path:
                return {"ok": False, "exists": True, "name": name}
            dst.parent.mkdir(parents=True, exist_ok=True)
            write_file(dst, self.build())
            self.st.update(name=name, file=path)
            self._commit(record=False)
            return {"ok": True, "path": path}

    def after_slice(self, res, gcode, store=True, plate=1):
        """per plate (store=False): preview data + learn the real wipe tower footprint from the G-code; "
        "store=True: keep the result. Returns True when the tower (brim included) stuck out of the bed and was
        moved back inside: Orca doesn't flag that, the printer fails mid-print -> slice that plate again"""
        moved, meta = False, None
        if gcode is not None and res.get("ok"):  # before taking the lock: it takes seconds, edits must not wait for it
            import gzip

            meta, b = gcodeprev.parse(gcode)
            if not meta["count"]:  # never show an empty Layers screen as a success
                res.update(
                    ok=False, error="Sliced, but the G-code has no toolpaths to preview (wrong printer profile?)"
                )
            (gcode.parent / "preview.json").write_text(json.dumps(meta))
            (gcode.parent / "preview.bin.gz").write_bytes(gzip.compress(b, 5))
        with self._edit():
            proj, xy, guess = self._sliced.get(plate) or (self.st.get("proj"), self.wipe_xy(plate), self.tower(plate))
            if meta and meta.get("tower") and proj == self.st.get("proj") and plate <= self.nplates():
                t, b = meta["tower"], self.st["bed"]
                if guess == self.tower(plate):  # else the plate changed meanwhile: measure the next one
                    self._measured(plate, [t[0] - xy[0], t[1] - xy[0], t[2] - xy[1], t[3] - xy[1]])
                if t[0] < b["x0"] or t[1] > b["x1"] or t[2] < b["y0"] or t[3] > b["y1"]:
                    moved = self._fix_wipe_plate(plate) != "" or self.wipe_xy(plate) != xy
                self._commit(record=False)
            if store:
                self.st["result"] = res
                self._commit(record=False)
        return moved
