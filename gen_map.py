#!/usr/bin/env python3
"""python gen_map.py Content.zip [seed]      (needs av_exits.py alongside)
Rearranges Area1's rooms on the grid and writes MapRando.zip + layout.svg.
No progression logic: seeds may be unbeatable."""
import copy, random, sys, zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
import av_exits as av

TARGET, SW, SH = "Art/TileMaps/Area1.tmx", 30, 17
START = "SaveRoom1"     # stays where it is
WALL = "3"              # solid tile used to seal unused doorways
PAIRS = [("Room17", "BossRoom")]   # warning room + boss: kept joined, red door and all
PARTNER = {**dict(PAIRS), **{b: a for a, b in PAIRS}}
T = 16

def box(o):
    x, y, w, h = (float(o.get(k, 0)) for k in ("x", "y", "width", "height"))
    if o.get("gid"): y -= h             # tile objects are anchored at the bottom
    return x / T, y / T, w / T, h / T

def analyse(raw):
    W, H, kind, rooms, doors = av.parse(raw)
    R = {n: dict(x=x, y=y, w=w, h=h, sx=round((x - x % SW) / SW), sy=y // SH) for n, x, y, w, h in rooms}
    for r in R.values():
        r.update(cw=max(1, round(r["w"] / SW)), ch=max(1, round(r["h"] / SH)), ports=[])
    used = set()
    for c in av.connections(W, H, kind, rooms, doors):
        a, b = R[c["room_a"]], R[c["room_b"]]
        vert = c["side"] == "bottom"
        along = c["screen"] * (SW if vert else SH) + c["offset"]
        gx, gy = (a["x"] + along, a["y"] + a["h"] - 1) if vert else (a["x"] + a["w"] - 1, a["y"] + along)
        door = next((d for d in doors if d[1] <= gx < d[1] + d[3] and d[2] <= gy < d[2] + d[4]), None)
        if door is None: continue          # open passage with no door
        used.add(door[0])
        for room, side in ((a, "B" if vert else "R"), (b, "T" if vert else "L")):
            if vert:
                lx = gx - room["sx"] * SW
                cell, off = (lx // SW, 0 if side == "T" else room["ch"] - 1), lx % SW
            else:
                ly = gy - room["sy"] * SH
                cell, off = (0 if side == "L" else room["cw"] - 1, ly // SH), ly % SH
            room["ports"].append(dict(side=side, cell=cell, off=off, door=door))
    # doors walled up until a passcode is entered
    for o in ET.fromstring(raw).iter("object"):
        q = {p.get("name"): p.get("value") for p in o.findall("properties/property")}
        if q.get("Action") != "CopyTiles": continue
        dx, dy, w, h = (int(q[k]) for k in ("DestX", "DestY", "Width", "Height"))
        for r in R.values():
            for p in r["ports"]:
                _, x, y, bw, bh = p["door"]
                in_room = r["x"] <= dx < r["x"] + r["w"] and r["y"] <= dy < r["y"] + r["h"]
                if in_room and x < dx + w and x + bw > dx and y < dy + h and y + bh > dy:
                    p["hidden"] = True
    # doors leading out of the area: keep the screen beyond them empty
    for name, x, y, w, h in doors:
        if name in used: continue
        for r in R.values():
            if x < r["x"] + r["w"] and x + w > r["x"] and y < r["y"] + r["h"] and y + h > r["y"]:
                if w > h:       # exit through a side wall
                    dx = 1 if x + w / 2 > r["x"] + r["w"] / 2 else -1
                    cell = (r["cw"] if dx > 0 else -1, (y - r["sy"] * SH) // SH)
                else:           # exit through floor or ceiling
                    dy = 1 if y + h / 2 > r["y"] + r["h"] / 2 else -1
                    cell = ((x - r["sx"] * SW) // SW, r["ch"] if dy > 0 else -1)
                r.setdefault("reserve", []).append(cell)
    return W, H, R, doors

STEP = {"L": (-1, 0, "R"), "R": (1, 0, "L"), "T": (0, -1, "B"), "B": (0, 1, "T")}

def allowed(R, a, p, b, q):
    """A passcode door may only lead to a one-door room, so nobody arrives from behind it."""
    if p.get("hidden") and len(R[b]["ports"]) != 1: return False
    if q.get("hidden") and len(R[a]["ports"]) != 1: return False
    return True

def footprint(r, px, py):
    wide = r["cw"] + (r["x"] % SW > 0)     # PassCodeRoom sits one tile off the grid
    cells = {(px + i, py + j) for i in range(wide) for j in range(r["ch"])}
    return cells, {(px + i, py + j) for i, j in r.get("reserve", [])}

def layout(R, gw, gh, rng, tries=50000):
    """Grow a tree of rooms; on a dead end, pull off one branch and regrow."""
    pos, links = {START: (R[START]["sx"], R[START]["sy"])}, []
    for _ in range(tries):
        taken, reserved = set(), set()
        for n, at in pos.items():
            c, r = footprint(R[n], *at); taken |= c; reserved |= r
        used = {id(x) for l in links for x in (l[1], l[3])}
        open_ports = [(n, p) for n in pos for p in R[n]["ports"] if id(p) not in used]
        while open_ports and len(pos) < len(R):
            name, p = open_ports.pop(rng.randrange(len(open_ports)))
            dx, dy, want = STEP[p["side"]]
            tx, ty = pos[name][0] + p["cell"][0] + dx, pos[name][1] + p["cell"][1] + dy
            options, weights = [], []
            for n, r in R.items():
                if n in pos: continue
                for q in r["ports"]:
                    if q["side"] != want or q["off"] != p["off"]: continue
                    if not allowed(R, name, p, n, q): continue
                    px, py = tx - q["cell"][0], ty - q["cell"][1]
                    cells, res = footprint(r, px, py)
                    group = {n: (px, py)}
                    m = PARTNER.get(n)
                    if m:                  # bring the partner along, in its original spot
                        group[m] = (px + R[m]["sx"] - r["sx"], py + R[m]["sy"] - r["sy"])
                        mc, mr = footprint(R[m], *group[m])
                        if cells & mc: continue
                        cells, res = cells | mc, res | mr
                    if any(not (0 <= i < gw and 0 <= j < gh) for i, j in cells): continue
                    if cells & (taken | reserved) or res & taken: continue
                    options.append((n, q, group, cells, res))
                    weights.append(len(r["ports"]) ** 3)   # hubs early, dead ends late
            if not options: continue
            n, q, group, cells, res = rng.choices(options, weights)[0]
            pos.update(group); taken |= cells; reserved |= res
            links.append((name, p, n, q))
            used = {id(q)}
            m = PARTNER.get(n)
            if m:
                a, b = next((a, b) for a in R[n]["ports"] for b in R[m]["ports"] if a["door"][0] == b["door"][0])
                links.append((n, a, m, b)); used |= {id(a), id(b)}
            open_ports += [(k, o) for k in group for o in R[k]["ports"] if id(o) not in used]
        if len(pos) == len(R):
            # join any other doors that happen to line up, creating loops
            linked = {id(x) for l in links for x in (l[1], l[3])}
            spare = [(n, p) for n in pos for p in R[n]["ports"] if id(p) not in linked]
            for a, p in spare:
                dx, dy, want = STEP[p["side"]]
                t = (pos[a][0] + p["cell"][0] + dx, pos[a][1] + p["cell"][1] + dy)
                for b, q in spare:
                    at = (pos[b][0] + q["cell"][0], pos[b][1] + q["cell"][1])
                    if at == t and q["side"] == want and q["off"] == p["off"] and not {id(p), id(q)} & linked and allowed(R, a, p, b, q):
                        links.append((a, p, b, q)); linked |= {id(p), id(q)}
            return pos, links, linked
        # dead end: remove a random room and everything grown from it
        root = rng.choice([n for n in pos if n != START])
        parent = {l[2]: l[0] for l in links}
        if PARTNER.get(parent.get(root)) == root: root = parent[root]
        gone = {root}
        for l in links:                    # links are in the order they were grown
            if l[0] in gone: gone.add(l[2])
        pos = {n: v for n, v in pos.items() if n not in gone}
        links = [l for l in links if l[2] not in gone]
    sys.exit("no layout found; try another seed")

def build(raw, seed):
    W, H, R, doors = analyse(raw)
    pos, links, linked = layout(R, W // SW, H // SH, random.Random(seed))
    delta = {n: ((pos[n][0] - r["sx"]) * SW, (pos[n][1] - r["sy"]) * SH) for n, r in R.items()}
    root = ET.fromstring(raw)

    def room_at(x, y):
        return next((n for n, r in R.items() if r["x"] <= x < r["x"] + r["w"] and r["y"] <= y < r["y"] + r["h"]), None)

    # tiles
    data = root.find("layer[@name='Main']/data")
    old = [c.strip() for c in data.text.split(",")]
    inside = {(i, j) for r in R.values() for j in range(r["y"], r["y"] + r["h"]) for i in range(r["x"], r["x"] + r["w"])}
    filler = Counter(old[j * W + i] for j in range(H) for i in range(W) if (i, j) not in inside).most_common(1)[0][0]
    new = [filler] * (W * H)
    for n, r in R.items():
        dx, dy = delta[n]
        for j in range(r["y"], r["y"] + r["h"]):
            for i in range(r["x"], r["x"] + r["w"]):
                if 0 <= i + dx < W and 0 <= j + dy < H:
                    new[(j + dy) * W + i + dx] = old[j * W + i]
        for p in r["ports"]:
            if id(p) in linked: continue
            _, x, y, w, h = p["door"]
            for j in range(y, y + h):
                for i in range(x, x + w):
                    if r["x"] <= i < r["x"] + r["w"] and r["y"] <= j < r["y"] + r["h"]:
                        new[(j + dy) * W + i + dx] = WALL
    data.text = "\n" + ",\n".join(",".join(new[k:k + W]) for k in range(0, len(new), W)) + "\n"

    # tile-copy actions store tile coordinates in their properties
    for o in root.iter("object"):
        props = {p.get("name"): p for p in o.findall("properties/property")}
        for kx, ky in (("SourceX", "SourceY"), ("DestX", "DestY")):
            if kx in props and ky in props:
                x, y = int(props[kx].get("value")), int(props[ky].get("value"))
                n = room_at(x, y)
                if n:
                    props[kx].set("value", str(x + delta[n][0])); props[ky].set("value", str(y + delta[n][1]))

    # passcodes copy from spare tiles outside any room: move those somewhere still empty
    used = set()
    for n, r in R.items():
        dx, dy = delta[n]
        used |= {(i + dx, j + dy) for j in range(r["y"], r["y"] + r["h"]) for i in range(r["x"], r["x"] + r["w"])}
    for o in root.iter("object"):
        props = {p.get("name"): p for p in o.findall("properties/property")}
        if "Action" not in props or props["Action"].get("value") != "CopyTiles": continue
        sx, sy, w, h = (int(props[k].get("value")) for k in ("SourceX", "SourceY", "Width", "Height"))
        if room_at(sx, sy): continue
        nx, ny = next((x, y) for y in range(H - h) for x in range(W - w)
                      if not any((x + i, y + j) in used for j in range(h) for i in range(w)))
        for j in range(h):
            for i in range(w):
                new[(ny + j) * W + nx + i] = old[(sy + j) * W + sx + i]
                used.add((nx + i, ny + j))
        props["SourceX"].set("value", str(nx)); props["SourceY"].set("value", str(ny))
    data.text = "\n" + ",\n".join(",".join(new[k:k + W]) for k in range(0, len(new), W)) + "\n"

    def shift(o, n):
        o.set("x", f"{float(o.get('x')) + delta[n][0] * T:g}")
        o.set("y", f"{float(o.get('y')) + delta[n][1] * T:g}")

    door_group = root.find("objectgroup[@name='Doors']")
    for group in root.findall("objectgroup"):
        if group is door_group: continue
        for o in group.findall("object"):
            x, y, w, h = box(o)
            n = o.get("name") if o.get("type") == "Room" else room_at(x + w / 2, y + h / 2)
            if n: shift(o, n)

    # doors: one per new connection, plus the ones leading out of the area
    originals = {o.get("name") or o.get("id"): o for o in door_group.findall("object")}
    paired = {p["door"][0] for r in R.values() for p in r["ports"]}
    for o in list(door_group): door_group.remove(o)
    next_id, taken_names = int(root.get("nextobjectid")), set()
    # boss-pair doors first so they keep their own door; then favor the boss's side
    for a, p, b, q in sorted(links, key=lambda l: l[1]["door"][0] != l[3]["door"][0]):
        ends = sorted([(a, p), (b, q)], key=lambda e: e[0] not in PARTNER)
        n, port = next((e for e in ends if e[1]["door"][0] not in taken_names), ends[0])
        d = copy.deepcopy(originals[port["door"][0]])
        if port["door"][0] in taken_names:
            d.set("id", str(next_id)); d.set("name", f"RandoDoor{next_id}"); next_id += 1
        taken_names.add(port["door"][0])
        shift(d, n)
        door_group.append(d)
    for key, o in originals.items():
        if key not in paired:
            x, y, w, h = box(o)
            n = room_at(x + w / 2, y + h / 2) or next((m for m, r in R.items() if x < r["x"] + r["w"] and x + w > r["x"] and y < r["y"] + r["h"] and y + h > r["y"]), None)
            if n: shift(o, n)
            door_group.append(o)
    root.set("nextobjectid", str(next_id))
    sealed = sum(len(r["ports"]) for r in R.values()) - len(linked)
    print(f"seed {seed}: placed {len(pos)} rooms, {len(links)} connections, {sealed} doorways sealed")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)

if __name__ == "__main__":
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else random.randrange(10**6)
    with zipfile.ZipFile(sys.argv[1]) as src, zipfile.ZipFile("MapRando.zip", "w") as dst:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == TARGET:
                data = build(data, seed)
                W, H, kind, rooms, doors = av.parse(data)
                av.svg(Path("layout.svg"), W, H, rooms, av.connections(W, H, kind, rooms, doors))
            dst.writestr(info, data)
    print("wrote MapRando.zip and layout.svg")
