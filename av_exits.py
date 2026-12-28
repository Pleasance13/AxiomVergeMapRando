#!/usr/bin/env python3
"""Find room-to-room connections in Axiom Verge .tmx areas.

  python av_exits.py SOURCE      # SOURCE = content .zip, folder, or one .tmx
Writes rooms.csv, connections.csv and one <Area>.svg map per area.
"""
import argparse, csv, zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

SW, SH = 30, 17  # tiles per screen

def areas(src):
    p = Path(src)
    if p.is_dir():
        for f in sorted(p.rglob("*.tmx")):
            yield f.stem, f.read_bytes()
    elif p.suffix.lower() == ".zip":
        with zipfile.ZipFile(p) as z:
            for n in sorted(z.namelist()):
                if n.lower().endswith(".tmx"):
                    yield Path(n).stem, z.read(n)
    else:
        yield p.stem, p.read_bytes()

def parse(raw):
    root = ET.fromstring(raw)
    tw = int(root.get("tilewidth"))
    W, H = int(root.get("width")), int(root.get("height"))
    grid = [int(v) & 0x0FFFFFFF for v in root.find("layer[@name='Main']/data").text.split(",") if v.strip()]
    props = {}
    for ts in root.findall("tileset"):
        first = int(ts.get("firstgid"))
        for t in ts.findall("tile"):
            props[first + int(t.get("id"))] = {q.get("name"): q.get("value") for q in t.findall("properties/property")}

    def kind(x, y):
        """0 = open, 1 = solid, 2 = breakable / force field"""
        g = grid[y * W + x]
        q = props.get(g, {})
        if q.get("Type") in ("Damageable", "ForceField"): return 2
        if g == 0 or q.get("Passable") == "True" or q.get("Layer") == "Back": return 0
        return 1

    def boxes(group):
        out = []
        for o in root.findall(f"objectgroup[@name='{group}']/object"):
            x, y, w, h = (float(o.get(k, 0)) / tw for k in ("x", "y", "width", "height"))
            out.append((o.get("name") or o.get("id"), round(x), round(y), round(w), round(h)))
        return out

    doors = boxes("Doors")
    doorway = {(i, j) for _, x, y, w, h in doors for i in range(x, x + w) for j in range(y, y + h)}

    def passage(x, y):
        # door art sits in Main as ordinary tiles, so treat doorways as open
        return 0 if (x, y) in doorway else kind(x, y)

    return W, H, passage, boxes("Rooms"), doors

def connections(W, H, kind, rooms, doors):
    owner = {}
    for name, x, y, w, h in rooms:
        for j in range(y, min(y + h, H)):
            for i in range(x, min(x + w, W)):
                owner[i, j] = name
    found = []
    for name, x, y, w, h in rooms:
        # check only right and bottom edges, so each connection appears once
        for side, line, length in (("right", [(x+w-1, j) for j in range(y, y+h)], h),
                                   ("bottom", [(i, y+h-1) for i in range(x, x+w)], w)):
            dx, dy = (1, 0) if side == "right" else (0, 1)
            run = []
            for k, (i, j) in enumerate(line + [(-1, -1)]):
                other = owner.get((i+dx, j+dy)) if i >= 0 else None
                state = 0
                if other and other != name:
                    a, b = kind(i, j), kind(i+dx, j+dy)
                    if 1 not in (a, b): state = 2 if 2 in (a, b) else 1
                if run and (not state or other != run[0][1]):
                    start = run[0][0]
                    (i0, j0) = line[start]
                    n = len(run)
                    door = any(
                        (dx0 < i0+1+dx and dx0+dw > i0 and dy0 < j0+n and dy0+dh > j0) if side == "right" else
                        (dx0 < i0+n and dx0+dw > i0 and dy0 < j0+1+dy and dy0+dh > j0)
                        for _, dx0, dy0, dw, dh in doors)
                    size = SH if side == "right" else SW
                    found.append(dict(
                        room_a=name, side=side, room_b=run[0][1],
                        screen=start // size, offset=start % size, length=n,
                        type="door" if door else "open",
                        breakable=any(s == 2 for _, _, s in run)))
                    run = []
                if state: run.append((k, other, state))
    return found

def svg(path, W, H, rooms, conns):
    pos = {r[0]: r for r in rooms}
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" style="background:#111">']
    for name, x, y, w, h in rooms:
        s.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="#345" stroke="#9bd" stroke-width="1"/>'
                 f'<text x="{x+2}" y="{y+7}" font-size="5" fill="#fff">{name}</text>')
    for c in conns:
        _, x, y, w, h = pos[c["room_a"]]
        n = c["length"]
        if c["side"] == "right":
            bx, by, bw, bh = x+w-1.5, y+c["screen"]*SH+c["offset"], 3, n
        else:
            bx, by, bw, bh = x+c["screen"]*SW+c["offset"], y+h-1.5, n, 3
        col = "#fa0" if c["type"] == "door" else "#5f7"
        s.append(f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" fill="{col}"/>')
    path.write_text("".join(s) + "</svg>", encoding="utf-8")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    src = ap.parse_args().src
    all_rooms, all_conns = [], []
    for area, raw in areas(src):
        try:
            W, H, kind, rooms, doors = parse(raw)
        except Exception as e:
            print(f"skipped {area}: {e}")
            continue
        if not rooms:
            print(f"skipped {area}: no Rooms objects")
            continue
        conns = connections(W, H, kind, rooms, doors)
        svg(Path(f"{area}.svg"), W, H, rooms, conns)
        all_rooms += [dict(area=area, room=n, screen_x=x/SW, screen_y=y/SH, screens_w=w/SW, screens_h=h/SH)
                      for n, x, y, w, h in rooms]
        all_conns += [dict(area=area, **c) for c in conns]
        print(f"{area}: {len(rooms)} rooms, {len(doors)} doors, {len(conns)} connections")
    for name, rows in (("rooms.csv", all_rooms), ("connections.csv", all_conns)):
        if rows:
            with open(name, "w", newline="", encoding="utf-8") as f:
                out = csv.DictWriter(f, rows[0].keys()); out.writeheader(); out.writerows(rows)
    print("\nMost common shapes (side, offset, length, type):")
    shapes = Counter((c["side"], c["offset"], c["length"], c["type"]) for c in all_conns)
    for shape, n in shapes.most_common(12):
        print(f"{n:5}  {shape}")

if __name__ == "__main__":
    main()
