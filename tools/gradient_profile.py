"""Side view of a gradient mix from real G-code: per layer, the thickness of each filament's sublayer on the outer
wall (Orca prints a gradient as two thinner sublayers per layer). Zoomed panels at bottom / middle / top plus the
whole height blended as the eye sees it from a distance.
usage: python3 tools/gradient_profile.py plate_1.gcode out.png [layer_height=0.2] [#col0 #col1 #col2 #col3]"""

import re
import sys

from PIL import Image, ImageDraw


def sublayers(path, lh):
    """{layer z: {tool: sublayer height}} for outer-wall sublayers thinner than a full layer (= the mix part)"""
    lz = t = h = None
    ty, out = "", {}
    for line in open(path, errors="ignore"):
        if line.startswith(";Z:"):
            lz = float(line[3:])
        elif line.startswith(";HEIGHT:"):
            h = float(line[8:])
        elif line.startswith(";TYPE:"):
            ty = line[6:].strip()
        elif re.match(r"T\d\b", line):
            t = int(line[1])
        elif line.startswith("G1") and " E" in line and ty == "Outer wall" and h and h < lh - 1e-3 and lz:
            out.setdefault(round(lz, 3), {})[t] = h
    return {z: d for z, d in out.items() if len(d) == 2}


def main(path, dst, lh=0.2, cols=("#E2DEDB", "#080A0D", "#F4C032", "#E72F1D")):
    L = sublayers(path, lh)
    zs = sorted(L)
    assert zs, "no gradient sublayers found"
    rgb = lambda c: tuple(int(c[i : i + 2], 16) for i in (1, 3, 5))
    W, PX, PANEL = 170, 220, 1.0  # panel width, px per mm, mm of height per zoomed panel
    img = Image.new("RGB", (W * 4 + 50, int(PX * PANEL) + 60), (24, 26, 29))
    d = ImageDraw.Draw(img)
    picks = [("bottom", zs[0]), ("middle", zs[len(zs) // 2]), ("top", zs[-1] - PANEL + lh)]
    for i, (name, z0) in enumerate(picks):
        x0 = 10 + i * (W + 10)
        for z in [q for q in zs if z0 - 1e-6 <= q < z0 + PANEL]:
            y = 40 + PX * (z0 + PANEL - z)  # top of the layer
            parts = sorted(L[z].items())  # lower tool number prints first = sits lower
            acc = 0.0
            for tool, hh in parts:
                d.rectangle([x0, y + PX * acc, x0 + W, y + PX * (acc + hh) - 1], fill=rgb(cols[tool]))
                acc += hh
        d.text((x0, 8), f"{name}  z {z0:.1f}-{z0 + PANEL:.1f} mm", fill=(230, 230, 230))
    # whole height, each layer blended by thickness (what the eye mixes from a distance)
    x0, top, bot = 10 + 3 * (W + 10), 40, 40 + PX * PANEL
    span = zs[-1] - zs[0] or 1
    for z in zs:
        tot = sum(L[z].values())
        c = [sum(rgb(cols[t])[k] * hh for t, hh in L[z].items()) / tot for k in range(3)]
        y = bot - (z - zs[0]) / span * (bot - top)
        d.rectangle([x0, y - (bot - top) / len(zs) - 1, x0 + W, y], fill=tuple(int(v) for v in c))
    d.text((x0, 8), f"whole part {zs[0]:.1f}-{zs[-1]:.1f} mm", fill=(230, 230, 230))
    img.save(dst)
    return len(zs)


if __name__ == "__main__":
    a = sys.argv[1:]
    print(main(a[0], a[1], float(a[2]) if len(a) > 2 else 0.2, *([tuple(a[3:7])] if len(a) > 6 else [])), "layers")
