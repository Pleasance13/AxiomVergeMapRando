#!/usr/bin/env python3
"""python all_areas.py Content.zip [seed]        (needs av_exits.py, gen_map.py)
Swaps same-shaped rooms between all areas, then rearranges each area.
NO LOGIC: for exploring with god mode and tp. Writes MapRando.zip, spoiler.txt."""
import contextlib, copy, io, random, sys, zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
import av_exits as av
import gen_map as gm

FILES = {n: f"Art/TileMaps/Area{n}.tmx" for n in range(1, 10)}
FILES[6] = "Art/TileMaps/Area6Normal.tmx"      # what normal mode loads for Area6

def props(o): return {p.get("name"): p.get("value") for p in o.findall("properties/property")}

class Area:
    def __init__(self, n, raw):
        self.n, self.root = n, ET.fromstring(raw)
        if self.root.get("nextobjectid") is None:     # some maps leave this out
            self.root.set("nextobjectid", str(1 + max(int(o.get("id", 0)) for o in self.root.iter("object"))))
            raw = ET.tostring(self.root, encoding="utf-8", xml_declaration=True)
        self.raw = raw
        self.W = int(self.root.get("width"))
        self.cells = [int(c) for c in self.root.find("layer[@name='Main']/data").text.split(",")]
        _, _, _, rooms, doors = av.parse(raw)
        self.R = gm.analyse(raw)[2]
        # some maps omit tilecount, so each set runs up to where the next one starts
        order = sorted(self.root.findall("tileset"), key=lambda t: int(t.get("firstgid")))
        ends = [int(t.get("firstgid")) for t in order[1:]] + [1 << 28]
        self.sets = {t.get("name"): (int(t.get("firstgid")), end - int(t.get("firstgid")), t) for t, end in zip(order, ends)}
        first = self.sets[f"Area{n}"][0]
        self.jobs = {first + int(t.get("id")): tuple(sorted((k, v) for k, v in props(t).items()
                     if k in ("Type", "DamageableType", "Passable", "Layer", "Shape")))
                     for t in self.sets[f"Area{n}"][2].findall("tile")}
        self.doorway = {(i, j) for _, x, y, w, h in doors for i in range(x, x + w) for j in range(y, y + h)}
        # warning rooms and bosses stay together, in their own area
        red = [gm.box(o) for o in self.root.findall("objectgroup[@name='Doors']/object")
               if "RedDoor" in props(o).get("Animation", "")]
        self.pairs = []
        for x, y, w, h in red:
            touch = [m for m, r in self.R.items() if x < r["x"] + r["w"] and x + w > r["x"] and y < r["y"] + r["h"] and y + h > r["y"]]
            if len(touch) == 2 and not any(m in p for p in self.pairs for m in touch):
                self.pairs.append(tuple(touch))
        self.learn()

    def inside(self, r, o):
        x, y, w, h = gm.box(o)
        return r["x"] <= x + w / 2 < r["x"] + r["w"] and r["y"] <= y + h / 2 < r["y"] + r["h"]

    def pattern(self, i, j):
        def solid(x, y):
            if not (0 <= x < self.W and 0 <= y < len(self.cells) // self.W): return True
            g = self.cells[y * self.W + x] & 0x0FFFFFFF
            p = dict(self.jobs.get(g, ()))
            return g != 0 and p.get("Passable") != "True" and p.get("Layer") != "Back"
        return tuple(solid(i + dx, j + dy) for dx, dy in ((0,-1),(1,0),(0,1),(-1,0),(-1,-1),(1,-1),(1,1),(-1,1)))

    def learn(self):
        """Which of this area's tiles does each job, for each arrangement of neighbours."""
        first, count, _ = self.sets[f"Area{self.n}"]
        self.palette = {}
        for r in self.R.values():
            for j in range(r["y"], r["y"] + r["h"]):
                for i in range(r["x"], r["x"] + r["w"]):
                    g = self.cells[j * self.W + i]; t = g & 0x0FFFFFFF
                    if first <= t < first + count and (i, j) not in self.doorway:
                        job, p = self.jobs.get(t, ()), self.pattern(i, j)
                        for key in ((job, p), (job, p[:4]), (job, None)):
                            self.palette.setdefault(key, Counter())[g] += 1
        self.best = {k: c.most_common(1)[0][0] for k, c in self.palette.items()}

    def anchored(self, name):
        """Rooms tied to their area: exits, scripted tile changes, bosses, the start."""
        r = self.R[name]
        if self.n == 1 and name == gm.START: return True
        if any(name in p for p in self.pairs): return True
        if r["x"] % 30 or r["y"] % 17 or r["w"] % 30 or r["h"] % 17 or not r["ports"]: return True
        for o in self.root.iter("object"):
            q = props(o)
            if any(k.startswith(("Destination", "Dest", "Source", "Boss")) for k in q):
                x, y, w, h = gm.box(o)
                if x < r["x"] + r["w"] and x + w > r["x"] and y < r["y"] + r["h"] and y + h > r["y"]: return True
        return False

    def shape(self, name):
        r = self.R[name]
        return (r["w"], r["h"], tuple(sorted((p["side"], p["cell"], p["off"]) for p in r["ports"])))

def convert(value, src, dst, i=None, j=None):
    """A tile number from src's map, expressed in dst's tilesets."""
    g = value & 0x0FFFFFFF
    if g == 0: return 0
    name, (first, count, _) = next((n, s) for n, s in src.sets.items() if s[0] <= g < s[0] + s[1])
    if name != f"Area{src.n}":                     # shared object / reference graphics
        key = name if name in dst.sets else "RefSet"
        return (value & 0xF0000000) | (dst.sets[key][0] + g - first)
    job, p = src.jobs.get(g, ()), src.pattern(i, j)
    for key in ((job, p), (job, p[:4]), (job, None)):
        if key in dst.best: return dst.best[key]
    if dict(job).get("Passable") == "True" or dict(job).get("Layer") == "Back": return 0
    return dst.best[((), None)]

def transplant(dst, slot, src, pick, root, cells, ids):
    a, b = dst.R[slot], src.R[pick]
    for j in range(a["h"]):
        for i in range(a["w"]):
            x, y, sx, sy = a["x"] + i, a["y"] + j, b["x"] + i, b["y"] + j
            if (x, y) in dst.doorway: continue                  # doors keep their own art
            if (sx, sy) in src.doorway: continue
            cells[y * dst.W + x] = convert(src.cells[sy * src.W + sx], src, dst, sx, sy)
    for group in root.findall("objectgroup"):
        if group.get("name") in ("Doors", "Rooms"): continue
        for o in list(group):
            if dst.inside(a, o): group.remove(o)
    for group in src.root.findall("objectgroup"):
        name = group.get("name")
        if name in ("Doors", "Rooms"): continue
        for o in group.findall("object"):
            if not src.inside(b, o): continue
            c = copy.deepcopy(o)
            c.set("id", str(ids[0])); ids[0] += 1
            c.set("x", f"{float(c.get('x')) + (a['x'] - b['x']) * 16:g}")
            c.set("y", f"{float(c.get('y')) + (a['y'] - b['y']) * 16:g}")
            if c.get("gid"): c.set("gid", str(convert(int(c.get("gid")), src, dst)))
            target = root.find(f"objectgroup[@name='{name}']")
            if target is None: target = ET.SubElement(root, "objectgroup", name=name)
            target.append(c)

def rearrange(area, data, seed):
    """New positions for this area's rooms; returns None to keep the original ones."""
    W, H, kind, rooms, doors = av.parse(data)
    if any(c["type"] == "open" for c in av.connections(W, H, kind, rooms, doors)): return None
    R = gm.analyse(data)[2]
    gm.START = gm.START_ROOM if area.n == 1 else max(R, key=lambda m: len(R[m]["ports"]))
    gm.PARTNER = {**dict(area.pairs), **{b: a for a, b in area.pairs}}
    solid = Counter(area.best[k] for k in area.best if k[0] == () and k[1] and all(k[1]))
    gm.WALL = str(solid.most_common(1)[0][0] if solid else area.best[((), None)])
    for attempt in range(12):
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                gm.layout(R, W // 30, H // 17, random.Random(seed + attempt * 1000), tries=600)
                out = gm.build(data, seed + attempt * 1000)
        except (SystemExit, StopIteration, KeyError):
            continue
        if connected(out): return out
    return None

def connected(data):
    """No overlapping rooms, and every room joined to every other."""
    W, H, kind, rooms, doors = av.parse(data)
    taken = [(i, j) for _, x, y, w, h in rooms for i in range(x, x + w) for j in range(y, y + h)]
    if len(taken) != len(set(taken)): return False
    links = av.connections(W, H, kind, rooms, doors)
    seen = {rooms[0][0]}
    for _ in rooms:
        for c in links:
            if c["room_a"] in seen or c["room_b"] in seen: seen |= {c["room_a"], c["room_b"]}
    return len(seen) == len(rooms)

def main():
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else random.randrange(10**6)
    rng = random.Random(seed)
    gm.START_ROOM = gm.START
    with zipfile.ZipFile(sys.argv[1]) as z:
        if all(n.lower().endswith(".tmx") for n in z.namelist()):
            sys.exit("That zip holds only maps; the game needs everything.\n"
                     "Use OuterBeyond.EmbeddedContent.Content.zip instead.")
        areas = {n: Area(n, z.read(f)) for n, f in FILES.items()}

    groups = {}
    for n, a in areas.items():
        for name in a.R:
            if not a.anchored(name): groups.setdefault(a.shape(name), []).append((n, name))
    assign, log = {}, []
    for members in groups.values():
        picks = members[:]; rng.shuffle(picks)
        assign.update(zip(members, picks))

    built = {}
    for n, a in areas.items():
        root, cells, ids = copy.deepcopy(a.root), a.cells[:], [int(a.root.get("nextobjectid"))]
        for (dn, slot), (sn, pick) in assign.items():
            if dn == n and (dn, slot) != (sn, pick):
                transplant(a, slot, areas[sn], pick, root, cells, ids)
                log.append(f"Area{n}.{slot} now holds Area{sn}.{pick}")
        root.find("layer[@name='Main']/data").text = "\n" + ",\n".join(
            ",".join(map(str, cells[k:k + a.W])) for k in range(0, len(cells), a.W)) + "\n"
        root.set("nextobjectid", str(ids[0]))
        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        moved = rearrange(a, data, seed + n)
        print(f"Area{n}: {sum(1 for d, s in assign.items() if d[0] == n and s[0] != n)} rooms from elsewhere, "
              + ("rearranged" if moved else "original positions kept"))
        built[FILES[n]] = moved or data

    with zipfile.ZipFile(sys.argv[1]) as src, zipfile.ZipFile("MapRando.zip", "w", zipfile.ZIP_DEFLATED) as dst:
        done = set()
        for info in src.infolist():
            if info.filename in done: continue
            done.add(info.filename)
            dst.writestr(info, built.get(info.filename) or src.read(info))
    Path("spoiler.txt").write_text(f"seed {seed}\n" + "\n".join(log) + "\n")
    print(f"seed {seed}: wrote MapRando.zip and spoiler.txt")

if __name__ == "__main__":
    main()
