#!/usr/bin/env python3
"""python foreign_room.py Content.zip [Area2Room]     (needs av_exits.py, gen_map.py)
TEST: replaces Area1's Room2A with a same-shaped Area2 room, writes MapRando.zip."""
import copy, sys, zipfile
from collections import Counter
import xml.etree.ElementTree as ET
import gen_map as gm

DEST_FILE, DEST, SRC_FILE = "Art/TileMaps/Area1.tmx", "Room2A", "Art/TileMaps/Area2.tmx"

def shape(r):
    return (r["cw"], r["ch"], sorted((p["side"], p["cell"], p["off"]) for p in r["ports"]))

def inside(r, o):
    x, y, w, h = gm.box(o)
    return r["x"] <= x + w / 2 < r["x"] + r["w"] and r["y"] <= y + h / 2 < r["y"] + r["h"]

def graft(dest_raw, src_raw, wanted):
    D, S = gm.analyse(dest_raw)[2], gm.analyse(src_raw)[2]
    matches = [n for n, r in S.items() if shape(r) == shape(D[DEST])]
    print("Area2 rooms that fit:", ", ".join(matches))
    pick = wanted or matches[0]
    if pick not in matches: sys.exit(f"{pick} is not the same shape as {DEST}")
    d, s = ET.fromstring(dest_raw), ET.fromstring(src_raw)

    # retheme: swap each Area2 tile for the Area1 tile that does the same job
    def tilesets(root): return {t.get("name"): t for t in root.findall("tileset")}
    def cells(root): return [int(c) for c in root.find("layer[@name='Main']/data").text.split(",")]
    def jobs(root, area):
        ts = tilesets(root)[area]; first = int(ts.get("firstgid"))
        out = {}
        for t in ts.findall("tile"):
            p = {q.get("name"): q.get("value") for q in t.findall("properties/property")}
            out[first + int(t.get("id"))] = tuple(sorted((k, v) for k, v in p.items() if k in ("Type", "DamageableType", "Passable", "Layer", "Shape")))
        return first, first + int(ts.get("tilecount")), out

    def pattern(grid, W, i, j, table):
        """Which of the 8 neighbours are solid terrain (decides edge and corner art)."""
        def solid(x, y):
            if not (0 <= x < W and 0 <= y < len(grid) // W): return True
            g = grid[y * W + x] & 0x0FFFFFFF
            return g != 0 and dict(table.get(g, ())).get("Passable") != "True" and dict(table.get(g, ())).get("Layer") != "Back"
        return tuple(solid(i + dx, j + dy) for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0), (-1, -1), (1, -1), (1, 1), (-1, 1)))

    # learn from Area1 which tile it uses for each job and neighbour pattern
    lo, hi, mine = jobs(d, "Area1")
    grid, W = cells(d), int(d.get("width"))
    seen = {}
    for r in D.values():
        for j in range(r["y"], r["y"] + r["h"]):
            for i in range(r["x"], r["x"] + r["w"]):
                g = grid[j * W + i]; t = g & 0x0FFFFFFF
                if lo <= t < hi:
                    job = mine.get(t, ()); p = pattern(grid, W, i, j, mine)
                    for key in ((job, p), (job, p[:4]), (job, None)):
                        seen.setdefault(key, Counter())[g] += 1

    slo, shi, theirs = jobs(s, "Area2")
    sgrid, SWIDTH = cells(s), int(s.get("width"))
    objects = {"Objects": int(tilesets(d)["Objects"].get("firstgid")) - int(tilesets(s)["Objects"].get("firstgid"))}
    missing = Counter()

    def retile(i, j):
        v = sgrid[j * SWIDTH + i]; g = v & 0x0FFFFFFF
        if g == 0: return 0
        if not slo <= g < shi: return v + objects["Objects"]
        job = theirs.get(g, ()); p = pattern(sgrid, SWIDTH, i, j, theirs)
        for key in ((job, p), (job, p[:4]), (job, None)):
            if key in seen: return seen[key].most_common(1)[0][0]
        missing[job] += 1
        if dict(job).get("Layer") == "Back" or dict(job).get("Passable") == "True":
            return 0               # background detail: leave empty, never wall it up
        return seen[((), None)].most_common(1)[0][0]

    def remap(value):          # object graphics: the Objects set is shared by all areas
        return int(value) + objects["Objects"]

    a, b = D[DEST], S[pick]
    ddata = d.find("layer[@name='Main']/data")
    dg = [c.strip() for c in ddata.text.split(",")]
    dw = int(d.get("width"))
    for j in range(a["h"]):
        for i in range(a["w"]):
            dg[(a["y"] + j) * dw + a["x"] + i] = str(retile(b["x"] + i, b["y"] + j))
    ddata.text = "\n" + ",\n".join(",".join(dg[k:k + dw]) for k in range(0, len(dg), dw)) + "\n"

    next_id = int(d.get("nextobjectid"))
    for group in d.findall("objectgroup"):
        if group.get("name") == "Doors": continue
        for o in list(group):
            if o.get("name") != DEST and o.get("type") != "Room" and inside(a, o):
                group.remove(o)
    moved = 0
    for group in s.findall("objectgroup"):
        name = group.get("name")
        if name in ("Doors", "Rooms"): continue
        for o in group.findall("object"):
            if not inside(b, o): continue
            c = copy.deepcopy(o)
            c.set("id", str(next_id)); next_id += 1; moved += 1
            c.set("x", f"{float(c.get('x')) + (a['x'] - b['x']) * 16:g}")
            c.set("y", f"{float(c.get('y')) + (a['y'] - b['y']) * 16:g}")
            if c.get("gid"): c.set("gid", str(remap(c.get("gid"))))
            d.find(f"objectgroup[@name='{name}']").append(c)
    d.set("nextobjectid", str(next_id))

    for job, n in missing.items():
        print(f"  no Area1 tile does this job ({n} tiles had to be substituted): {dict(job)}")

    # keep the destination's name and its Area1 look
    print(f"put Area2's {pick} into {DEST} with {moved} objects")
    return ET.tostring(d, encoding="utf-8", xml_declaration=True)

if __name__ == "__main__":
    with zipfile.ZipFile(sys.argv[1]) as src, zipfile.ZipFile("MapRando.zip", "w") as dst:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == DEST_FILE:
                data = graft(data, src.read(SRC_FILE), sys.argv[2] if len(sys.argv) > 2 else None)
            dst.writestr(info, data)
    print("wrote MapRando.zip")
