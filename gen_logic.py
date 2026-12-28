#!/usr/bin/env python3
"""python gen_logic.py Content.zip [seed]      -> new Area1 rooms + gun/Drill/Nova
   python gen_logic.py Content.zip --check     -> test the logic on the original map
Needs av_exits.py, gen_map.py, make_logic.py and a fresh logic_auto.csv."""
import csv, random, sys, zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
import av_exits as av
import gen_map as gm
import make_logic as ml

# what gets through each obstacle: edit if one is wrong
TOOL = {"break-RedGoo": ["gun"], "break-ForceField": ["gun"], "break-Gregg": ["gun"],
        "break-BreakableStone": ["drill"], "nova": ["gun", "nova"], "break-nova": ["gun", "nova"],
        "highjump": ["highjump"], "break-glitch": ["glitch"]}
PROGRESSION = {"DataDisruptor": "gun", "Drill": "drill", "Nova": "nova"}

def load_logic():
    edges, spots = {}, {}            # spots: door -> [(room with the item, ways to reach it)]
    with open("logic_auto.csv", newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            room, a, b, text = (row[k].strip() for k in ("room", "from", "to", "needs"))
            if text in ("?", "x", ""): continue
            ways = [frozenset(t for p in o.split("+") if p != "none" for t in TOOL.get(p, [p]))
                    for o in text.split("|")]
            if b.startswith("item:"): spots.setdefault((room, a), []).append((room, ways))
            else: edges.setdefault((room, a), []).append(((room, b), ways))
    return edges, spots

def explore(start, inv, placed, edges, spots, link):
    """Doors and item rooms reachable from start, picking up what's there."""
    inv = set(inv)
    while True:
        seen, stack, found, gained = {start}, [start], set(), False
        while stack:
            node = stack.pop()
            for room, ways in spots.get(node, []):
                if any(w <= inv for w in ways):
                    found.add(room)
                    if room in placed and placed[room] not in inv:
                        inv.add(placed[room]); gained = True
            nxt = [n for n, ways in edges.get(node, []) if any(w <= inv for w in ways)]
            if node in link: nxt.append(link[node])
            for n in nxt:
                if n not in seen: seen.add(n); stack.append(n)
        if not gained: return seen, found, inv

def place(home, edges, spots, link, rng):
    """Forward fill: returns {room: item}, or None if this layout can't work."""
    order = ["gun"] + rng.sample(["drill", "nova"], 2)
    placed, first_inv = {}, {}
    for item in order + [None]:
        seen, found, inv = explore(home, set(), placed, edges, spots, link)
        for node in seen:            # everywhere new must lead back home
            first_inv.setdefault(node, frozenset(inv))
            if home not in explore(node, first_inv[node], placed, edges, spots, link)[0]:
                return None
        if item is None:
            return placed if set(order) <= inv else None
        free = sorted(found - set(placed))
        if not free: return None
        placed[rng.choice(free)] = item

def doors_of(R, links):
    link = {}
    for a, p, b, q in links:
        x, y = (a, ml.label(R[a], p)), (b, ml.label(R[b], q))
        link[x], link[y] = y, x
    return link

def home_of(R):   # you start on the left side of the save room
    return (gm.START, next(ml.label(R[gm.START], p) for p in R[gm.START]["ports"] if p["side"] == "L"))

def check_original(raw, R, edges, spots):
    W, H, kind, rooms, doors = av.parse(raw)
    links = []
    for c in av.connections(W, H, kind, rooms, doors):
        links += [(c["room_a"], p, c["room_b"], q) for p in R[c["room_a"]]["ports"]
                  for q in R[c["room_b"]]["ports"] if p["door"][0] == q["door"][0]]
    placed = {room: PROGRESSION[n] for n, room in (("DataDisruptor", "Room2"), ("Drill", "DrillRoom"), ("Nova", "Room10"))}
    link, home = doors_of(R, links), home_of(R)
    seen, _, inv = explore(home, set(), placed, edges, spots, link)
    print("original map: you can get", sorted(inv), "and reach", len({r for r, _ in seen}), "rooms")

def shuffle_items(raw, R, placed):
    """Swap item graphics between rooms so each chosen room holds its new item."""
    root = ET.fromstring(raw)
    W = int(root.get("width"))
    data = root.find("layer[@name='Main']/data")
    cells = [c.strip() for c in data.text.split(",")]
    names = {}
    for ts in root.findall("tileset"):
        for t in ts.findall("tile"):
            p = {q.get("name"): q.get("value") for q in t.findall("properties/property")}
            if p.get("Type") == "Item":
                names[int(ts.get("firstgid")) + int(t.get("id"))] = p.get("Name")

    def room_at(x, y):
        return next((n for n, r in R.items() if r["x"] <= x < r["x"] + r["w"] and r["y"] <= y < r["y"] + r["h"]), None)

    where = {}                      # room -> ("tile", index) or ("obj", element)
    for i, v in enumerate(cells):
        if int(v) in names: where[room_at(i % W, i // W)] = ("tile", i)
    for o in root.iter("object"):
        if o.get("gid") and int(o.get("gid")) in names:
            x, y, w, h = gm.box(o)
            where[room_at(x + w / 2, y + h / 2)] = ("obj", o)

    def get(s):
        return (cells[s[1]], None) if s[0] == "tile" else (s[1].get("gid"), s[1].get("name"))

    def put(s, value):
        gid, name = value
        if s[0] == "tile": cells[s[1]] = gid; return
        s[1].set("gid", gid)
        if name: s[1].set("name", name)
        else: s[1].attrib.pop("name", None)

    for room, item in placed.items():
        wanted = next(n for n, short in PROGRESSION.items() if short == item)
        source = next(r for r, s in where.items() if names[int(get(s)[0])] == wanted)
        a, b = get(where[room]), get(where[source])
        put(where[room], b); put(where[source], a)
    data.text = "\n" + ",\n".join(",".join(cells[k:k + W]) for k in range(0, len(cells), W)) + "\n"
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)

def main():
    with zipfile.ZipFile(sys.argv[1]) as z:
        raw = z.read(gm.TARGET)
    W, H, R, _ = gm.analyse(raw)
    edges, spots = load_logic()
    if "--check" in sys.argv:
        return check_original(raw, R, edges, spots)
    first = int(sys.argv[2]) if len(sys.argv) > 2 else random.randrange(10**6)
    home = home_of(R)
    for seed in range(first, first + 2000):
        try:
            _, links, _ = gm.layout(R, W // gm.SW, H // gm.SH, random.Random(seed), tries=300)
        except SystemExit:
            continue
        link, rng, placed = doors_of(R, links), random.Random(seed), None
        for _ in range(40):
            placed = place(home, edges, spots, link, rng)
            if placed: break
        if placed: break
    else:
        sys.exit("no passing seed found")
    print(f"using seed {seed}")
    for room, item in placed.items(): print(f"  spoiler: {item} is in {room}")
    with zipfile.ZipFile(sys.argv[1]) as src, zipfile.ZipFile("MapRando.zip", "w") as dst:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == gm.TARGET:
                data = gm.build(shuffle_items(data, R, placed), seed)
                w, h, kind, rooms, doors = av.parse(data)
                av.svg(Path("layout.svg"), w, h, rooms, av.connections(w, h, kind, rooms, doors))
            dst.writestr(info, data)
    print("wrote MapRando.zip and layout.svg")

if __name__ == "__main__":
    main()
