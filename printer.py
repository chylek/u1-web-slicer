"""Snapmaker U1 over Moonraker (LAN, no API key): status, loaded filaments (RFID), G-code upload / start, camera.
Host: env U1_HOST (config.py). Every failed call raises PrinterError with a text for the user."""

import http.client
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid

import config

HOST = config.PRINTER_HOST
BUSY = ("printing", "paused")


class PrinterError(OSError):
    pass


def _http(path, timeout=5, **req):
    """bytes of the reply"""
    if not HOST:
        raise PrinterError("U1_HOST is not set (printer address, e.g. 192.168.1.10:7125)")
    try:
        with urllib.request.urlopen(urllib.request.Request(f"http://{HOST}{path}", **req), timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        try:  # Moonraker says why
            why = json.loads(e.read())["error"]["message"]
        except (OSError, ValueError, LookupError, TypeError):
            why = f"HTTP {e.code} {e.reason}"
        raise PrinterError(f"the printer answered: {why}") from e
    except (OSError, http.client.HTTPException) as e:
        raise PrinterError(f"printer unreachable ({HOST}): {getattr(e, 'reason', e)}") from e


def _get(path, timeout=5):
    try:
        return json.loads(_http(path, timeout))["result"]
    except (ValueError, LookupError, TypeError) as e:
        raise PrinterError(f"the printer ({HOST}) sent an unexpected reply") from e


def status():
    q = _get(
        "/printer/objects/query?print_stats&virtual_sdcard&print_task_config&extruder&extruder1&extruder2&extruder3&heater_bed&temperature_sensor%20cavity"
    )["status"]
    ps, ptc = q.get("print_stats", {}), q.get("print_task_config", {})
    n, rgba = len(ptc.get("filament_type") or []), ptc.get("filament_color_rgba") or []
    fil = [
        {
            "filament": i + 1,
            "type": ptc["filament_type"][i],
            "sub_type": (ptc.get("filament_sub_type") or [""] * n)[i],
            "vendor": (ptc.get("filament_vendor") or [""] * n)[i],
            "colour": "#" + (rgba[i] if i < len(rgba) and rgba[i] else "FFFFFF")[:6].upper(),
            "loaded": (ptc.get("filament_exist") or [True] * n)[i],
        }
        for i in range(n)
    ]
    info = ps.get("info") or {}
    temps = {
        k: round(q[k]["temperature"])
        for k in ("extruder", "extruder1", "extruder2", "extruder3", "heater_bed")
        if (q.get(k) or {}).get("temperature") is not None
    }
    cav = (q.get("temperature_sensor cavity") or {}).get("temperature")
    if cav is not None:
        temps["chamber"] = round(cav)
    prog = (q.get("virtual_sdcard") or {}).get("progress", 0)
    remaining = None
    if ps.get("state") in BUSY:
        remaining = _remaining(ps.get("filename"), ps.get("print_duration") or 0, prog)
    else:
        _est.clear()
    return {
        "host": HOST,
        "remaining_s": remaining,
        "state": ps.get("state", "unknown"),
        "file": ps.get("filename") or None,
        "progress": round(100 * (q.get("virtual_sdcard") or {}).get("progress", 0), 1),
        "layer": [info.get("current_layer"), info.get("total_layer")],
        "temps": temps,
        "filaments": fil,
    }


_est = {}  # filename -> slicer estimate (s) of the running print


def _remaining(fn, done, prog):
    """seconds left: slicer estimate early on, file-progress extrapolation later (it's skewed by slow/fast sections).
    ponytail: linear blend by progress, like Mainsail; per-layer times from the G-code would be more exact."""
    est = _est.get(fn)
    if fn and est is None:
        try:  # early in a print the printer may not have read the file yet: ask again next time
            est = _get("/server/files/metadata?filename=" + urllib.parse.quote(fn)).get("estimated_time")
        except OSError:
            pass
        _est.clear()
        if est:
            _est[fn] = est
    by_slicer = max(est - done, 0) if est else None
    by_file = done / prog - done if prog > 0.01 else None
    if by_slicer is None:
        return None if by_file is None else round(by_file)
    if by_file is None:
        return round(by_slicer)
    return round((1 - prog) * by_slicer + prog * by_file)


def exists(name):
    """from the file list: the metadata (404) may be missing although the file is there"""
    return any(f["path"] == name for f in _get("/server/files/list?root=gcodes"))


def upload(path, name, start=False):
    """multipart POST /server/files/upload; start=True asks Moonraker to print it right away"""
    if start:
        st = status()["state"]
        if st in BUSY:
            raise ValueError(f"printer is {st} — not starting a new print (upload without start, or wait)")
    b = uuid.uuid4().hex
    body = (
        (
            f'--{b}\r\nContent-Disposition: form-data; name="root"\r\n\r\ngcodes\r\n'
            + (f'--{b}\r\nContent-Disposition: form-data; name="print"\r\n\r\ntrue\r\n' if start else "")
            + f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
            + "Content-Type: application/octet-stream\r\n\r\n"
        ).encode()
        + open(path, "rb").read()
        + f"\r\n--{b}--\r\n".encode()
    )
    head = {"Content-Type": f"multipart/form-data; boundary={b}"}
    res = json.loads(_http("/server/files/upload", 300, data=body, method="POST", headers=head))
    _est.clear()  # the name may be that of the running print's file
    return {
        "ok": True,
        "file": res.get("item", {}).get("path", name),
        "started": bool(res.get("print_started")),
        "queued": bool(res.get("print_queued")),
    }


def _ws_send(path, text, timeout=5):
    """minimal stdlib WebSocket client: handshake, send one masked text frame, close"""
    import base64
    import socket

    host, _, port = HOST.partition(":")
    s = socket.create_connection((host, int(port or 80)), timeout=timeout)
    try:
        s.sendall(
            (
                f"GET {path} HTTP/1.1\r\nHost: {HOST}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode()
        )
        head = s.recv(4096)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise RuntimeError("websocket refused: " + head.split(b"\r\n")[0].decode())
        d = text.encode()
        mask = os.urandom(4)
        assert len(d) < 126
        s.sendall(bytes([0x81, 0x80 | len(d)]) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(d)))
        s.settimeout(1)
        try:
            s.recv(4096)  # let the printer process it
            s.sendall(b"\x88\x80" + os.urandom(4))
        except OSError:  # no answer, or it hung up first: the text was sent
            pass
    finally:
        s.close()


_last_wake = 0


def camera_wake():
    """The stock camera only refreshes monitor.jpg while a client keeps calling camera.start_monitor
    (what the Snapmaker app does). Call every <=10 s."""
    tok = _get("/access/oneshot_token")
    _ws_send(
        f"/websocket?token={tok}",
        json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": "camera.start_monitor", "params": {"domain": "lan", "interval": 0}}
        ),
    )


def camera_frame():
    return _http("/server/files/camera/monitor.jpg")


if __name__ == "__main__":  # self-check of the ETA blend
    _est["t"] = 1000
    assert _remaining("t", 0, 0) == 1000  # nothing printed: slicer estimate
    assert _remaining("t", 500, 0.5) == 500  # on schedule: both agree
    assert _remaining("t", 900, 0.9) == round(0.1 * 100 + 0.9 * 100)
    assert _remaining("t", 200, 0.1) == round(0.9 * 800 + 0.1 * 1800)  # slower than sliced: drifts later
    _est["n"] = None
    assert _remaining("n", 100, 0.5) == 100 and _remaining("n", 0, 0) is None
    print("eta ok", status().get("remaining_s"))
