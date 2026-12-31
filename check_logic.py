#!/usr/bin/env python3
"""python check_logic.py Content.zip
Standalone. Keep game_item_logic.csv (and dev_routes.csv, if you have one) alongside.

Builds door-to-door rules for every room (simulation, corrected by your play-testing),
links the whole original map, and compares the result with the game's own item logic.
Writes room_logic.csv (the rules) and test_first.csv (what to walk next).
The simulation is cached in sim_logic.json: delete that file to redo it."""
import csv, itertools, json, re, sys, zipfile
import xml.etree.ElementTree as ET
from collections import deque
from pathlib import Path

T, SW, SH, BODY, DRIFT = 16, 30, 17, 2, 5
JUMP = {False: 4, True: 6}
AREAS = dict(Area1="Eribu", Area2="Absu", Area3="Zi", Area4="Kur", Area5="Indi", Area6="Ukkin-Na",
             Area7="Edin", Area8="E-Kur-Mah", Area9="Mar-Uru")
# item names in dev_routes.csv -> the game's names for abilities
POWER = dict(DataDisruptor="Gun", Nova="Nova", Drill="Drill", Kilver="Kilver", AddressDisruptor1="AddressDisruptor1",
             AddressDisruptor2="AddressDisruptor2", HighJump="HighJump", GlitchTeleport="Trenchcoat", BlackCoat="Labcoat",
             RedCoat="RedCoat", DroneGun="Drone", Grapple="Grapple", GlitchBomb="AddressBombs", DroneTeleport="DroneTeleport",
             EnhancedLaunch="ExtendedDroneLaunch", BreachSuppressor="SudranKey", PasswordTool="Password", FatBeam="FatBeam")
# the game's table spells some rooms differently from the maps
SPELLING = dict(PurpleDiadems1="PurpleDiatoms1", Ducks2="Ducts2", Ducks1Secret3="Ducts1Secret3",
                VerdanCavern="VerdantCavern", MountainSlope="Mountain Slope")
# what gets through each obstacle the simulation knows about
TOOL = {"RedGoo": ["Gun"], "ForceField": ["Gun"], "BreakableStone": ["Drill"], "nova": ["Gun", "Nova"],
        "glitch": ["AddressDisruptor1"]}
KNOWN = {("Area1", "Room5", "left-0", "right-0"): ["Gun", "Nova"], ("Area1", "Room5", "right-0", "left-0"): ["Gun", "Nova"],
         ("Area1", "BossRoom", "left-0", "right-0"): ["Gun"], ("Area1", "BossRoom", "right-0", "left-0"): ["Gun"],
         # Address Disruptor turns the plant's bubbles into solid rising blocks
         ("Area2", "PurpleDiatoms1", "left-2", "left-1"): ["AddressDisruptor1"],
         # only the drone fits out this way, so Trace has to teleport to it
         ("Area3", "Veruska", "right-0", "left-0"): ["Drone", "DroneTeleport"],
         # a list of lists means any one of them will do
         ("Area3", "Area5Entrance", "right-1", "top-0"): [["Drone", "DroneTeleport"], ["RedCoat"], ["Grapple", "HighJump"],
                                                     ["HighJump", "Trenchcoat"]],
         **{("Area5", "Area7Entrance", door, "top-0"): [["HighJump", "Trenchcoat"], ["Grapple", "Trenchcoat"]]
            for door in ("right-1", "bottom-0")},
         ("Area1", "Room13", "right-1", "top-0"): [["HighJump", "Grapple"], ["Trenchcoat", "Grapple"], ["HighJump", "RedCoat"]],
         ("Area6", "Area7Entrance", "left-0", "right-0"): ["Trenchcoat"], ("Area6", "Area7Entrance", "right-0", "left-0"): ["Trenchcoat"],
         ("Area2", "Ducts1", "right-0", "bottom-0"): ["Drill", "Labcoat"],
         ("Area4", "High Jump Room", "left-0", "right-1"): ["Trenchcoat"]}      # secret exit

# Pickups the drone alone can fetch on the original map, from the door it is launched at. Once rooms
# are shuffled, what lies beyond that door changes, so the shuffle must not rely on this list.
DRONE_FETCH = {("Area3", "Veruska", "right-0"): [("Area3", "VeruskaSecret", "PasswordTool"),
                                                ("Area3", "VeruskaBasement", "Lore")]}

# Each coat does everything the ones before it do.
COATS = ["Labcoat", "Trenchcoat", "RedCoat"]
def wear(have):
    best = max((i for i, c in enumerate(COATS) if c in have), default=0)
    return frozenset(have) | (set(COATS[:best]) if best else set())

def coat_jumps(ways):
    """The Trenchcoat can stand in for High Jump. Not where a way already needs both."""
    for w in list(ways):
        if "HighJump" in w and not w & {"Trenchcoat", "RedCoat"}: add_way(ways, w - {"HighJump"} | {"Trenchcoat"})

def props(o): return {p.get("name"): p.get("value") for p in o.findall("properties/property")}
def box(o):
    x, y, w, h = (float(o.get(k, 0)) for k in ("x", "y", "width", "height"))
    if o.get("gid"): y -= h
    return x / T, y / T, w / T, h / T
def base(name):
    """The name the maps use: every note is "Lore" and nodes are unnumbered."""
    if re.match(r"Note\d+$", name): return "Lore"
    return re.sub(r"^((Health|Power)Node(Fragment)?|SizeNode|RangeNode)\d+$", r"\1", name)

def load(raw):
    root = ET.fromstring(raw)
    W, H = int(root.get("width")), int(root.get("height"))
    grid = [int(v) & 0x0FFFFFFF for v in root.find("layer[@name='Main']/data").text.split(",") if v.strip()]
    tiles = {}
    for ts in root.findall("tileset"):
        for t in ts.findall("tile"):
            tiles[int(ts.get("firstgid")) + int(t.get("id"))] = props(t)
    objects = lambda g: root.findall(f"objectgroup[@name='{g}']/object")
    rooms = {o.get("name"): tuple(round(v) for v in box(o)) for o in objects("Rooms")}
    doors = [(o.get("name") or o.get("id"), tuple(round(v) for v in box(o)), props(o)) for o in objects("Doors")]
    doorway = {(i, j) for _, (x, y, w, h), _ in doors for i in range(x, x + w) for j in range(y, y + h)}
    overlay = {}
    for group in root.findall("objectgroup"):
        for o in group.findall("object"):
            q = props(o)
            if group.get("name") == "Glitches": kind = "glitch"
            elif q.get("Type") == "Damageable": kind = q.get("DamageableType", "Damageable")
            else: continue
            x, y, w, h = box(o)
            for i in range(round(x), round(x + w)):
                for j in range(round(y), round(y + h)): overlay[i, j] = kind
    def tile(x, y):
        if (x, y) in doorway or not (0 <= x < W and 0 <= y < H): return None
        if (x, y) in overlay: return overlay[x, y]
        p = tiles.get(grid[y * W + x], {})
        if p.get("DamageableType") == "Gregg": return None
        if p.get("Type") in ("Damageable", "ForceField"): return p.get("DamageableType", p["Type"])
        if grid[y * W + x] == 0 or p.get("Passable") == "True" or p.get("Layer") == "Back": return None
        return "solid"
    items, switches = {}, []
    def add(x, y, g):
        p = tiles.get(g, {})
        if p.get("Type") == "Item": items.setdefault(p.get("Name", "item"), set()).add((int(x), int(y)))
    for i, g in enumerate(grid):
        add(i % W, i // W, g)
        if tiles.get(g, {}).get("Action") == "DisableForceField": switches.append((i % W, i // W))
    for o in root.iter("object"):
        if o.get("gid"):
            x, y, w, h = box(o); add(x + w / 2, y + h / 2, int(o.get("gid")) & 0x0FFFFFFF)
    return rooms, doors, tile, items, switches

def port(room, door):
    """Same naming as dev mode: nearest side of the room, then which screen along it."""
    rx, ry, rw, rh = room; x, y, w, h = door
    cx, cy = x + w / 2, y + h / 2
    side = min((abs(cx - rx), "left"), (abs(rx + rw - cx), "right"), (abs(cy - ry), "top"), (abs(ry + rh - cy), "bottom"),
               key=lambda s: s[0])[1]
    across = side in ("top", "bottom")
    along = (cx - rx) / SW if across else (cy - ry) / SH
    return f"{side}-{int(max(0, min((rw / SW if across else rh / SH) - 1, along)))}"

def overlaps(a, b): return a[0] < b[0] + b[2] and a[0] + a[2] > b[0] and a[1] < b[1] + b[3] and a[1] + a[3] > b[1]

def ends(room, side, door):
    """Where you appear entering by this door, and which cells count as reaching it."""
    rx, ry, rw, rh = room; x, y, w, h = door
    cols = range(max(x, rx), min(x + w, rx + rw)); rows = range(max(y, ry), min(y + h, ry + rh))
    if side in ("left", "right"):
        edge = rx if side == "left" else rx + rw - 1
        return [(edge, rows[-1], 0, 0)], {(edge, j) for j in rows}
    if side == "top":
        return [(i, ry + BODY - 1, 0, DRIFT) for i in cols], {(i, ry + k) for i in cols for k in range(3)}
    cells = {(i, ry + rh - 4) for i in cols}
    return [(i, j, 0, 0) for i, j in cells], cells

def explore(room, tile, start, high, breaks, switches, nova, ledges):
    """Every cell Trace can get to from start."""
    x0, y0, w, h = room; x1, y1 = x0 + w, y0 + h
    off = False
    def open_(x, y):
        if not x0 <= x < x1: return False
        if not y0 <= y < y1: return True
        t = tile(x, y)
        if t == "ForceField": return off
        return t is None or t in breaks
    def fits(x, y): return all(open_(x, y - k) for k in range(BODY))
    def floor(x, y): return (x, y + 1) in ledges or (y + 1 < y1 and not open_(x, y + 1))
    def in_sight(switch, stood):
        for dx, dy in itertools.product((-1, 0, 1), repeat=2):
            x, y = switch
            while dx or dy:
                x, y = x + dx, y + dy
                if (x, y) in stood: return True
                if not open_(x, y): break
        return False
    here = [c for c in switches if x0 <= c[0] < x1 and y0 <= c[1] < y1]
    queue, seen = deque(start), set(start)
    while queue:
        x, y, rise, drift = queue.popleft()
        if floor(x, y): rise, drift, grounded = JUMP[high], DRIFT, True
        else: grounded = False
        moves = []
        for dx in (-1, 1):
            if grounded: moves.append((x + dx, y, rise, drift))
            if drift: moves.append((x + dx, y, rise, drift - 1))
        if rise: moves.append((x, y - 1, rise - 1, drift))
        if not grounded: moves.append((x, y + 1, 0, drift))
        for m in moves:
            if m not in seen and y0 <= m[1] < y1 and fits(m[0], m[1]):
                seen.add(m); queue.append(m)
        if not queue and not off and here:
            stood = {(v[0], v[1] - 1) for v in seen}
            if nova or any(in_sight(c, stood) for c in here):
                off = True; queue.extend(seen)
    return {(m[0], m[1] - k) for m in seen for k in range(BODY)} | {(m[0], m[1]) for m in seen}

def add_way(ways, new):
    """Keep only the smallest sets of abilities that work."""
    if any(w <= new for w in ways): return
    ways[:] = [w for w in ways if not new <= w] + [new]

def simulate(area, rooms, doors, tile, items, switches):
    out = {}
    for name, room in rooms.items():
        x, y, w, h = room
        inside = lambda c: x <= c[0] < x + w and y <= c[1] < y + h
        ports = {port(room, d): ends(room, port(room, d).split("-")[0], d) for _, d, _ in doors if overlaps(room, d)}
        targets = {k: v[1] for k, v in ports.items()}
        for item, cells in items.items():
            here = {c for c in cells if inside(c)}
            if here: targets["item:" + base(item)] = here
        kinds = {tile(i, j) for j in range(y, y + h) for i in range(x, x + w)} & set(TOOL)
        sets = [c for n in range(len(kinds) + 1) for c in itertools.combinations(sorted(kinds), n)]
        trials = []
        for high, nova, breaks in itertools.product((False, True), (False, True), sets):
            need = frozenset(p for b in breaks for p in TOOL[b]) | ({"HighJump"} if high else set()) | ({"Gun", "Nova"} if nova else set())
            trials.append((len(need), sorted(need), high, nova, set(breaks), need))
        trials.sort(key=lambda t: t[:4])
        ledges = frozenset((i, j + 1) for k, v in ports.items() if k.startswith("bottom") for i, j in v[1])
        for a, (start, _) in ports.items():
            found = {b: [] for b in targets if b != a}
            for _, _, high, nova, breaks, need in trials:
                todo = [b for b in found if not any(s <= need for s in found[b])]
                if not todo: continue
                cells = explore(room, tile, start, high, breaks, switches, nova, ledges)
                for b in todo:
                    if cells & targets[b]: add_way(found[b], need)
            for b, ways in found.items(): out[area, name, a, b] = ways
        print(f"  {area} {name}", flush=True)
    return out

def build(path):
    links, rules, cached = {}, {}, Path("sim_logic.json")
    data, byname = {}, {}
    with zipfile.ZipFile(path) as z:
        for area in AREAS:
            data[area] = load(z.read(f"Art/TileMaps/{area}{'Normal' if area == 'Area6' else ''}.tmx"))
    for area, (rooms, doors, *_) in data.items():
        for name, d, q in doors:
            sides = [(area, r, port(room, d)) for r, room in rooms.items() if overlaps(room, d)]
            byname[area, name] = sides
            if len(sides) == 2: links[sides[0]], links[sides[1]] = sides[1], sides[0]
    for area, (rooms, doors, *_) in data.items():
        for name, d, q in doors:
            if "DestinationArea" not in q: continue
            there = [s for s in byname.get((q["DestinationArea"], q.get("DestinationDoor")), [])
                     if s[1] == q.get("DestinationRoom")]
            for s in byname[area, name]:
                if there: links[s] = there[0]
    if cached.exists():
        rules = {tuple(k): [frozenset(w) for w in v] for k, v in json.loads(cached.read_text())}
    else:
        print("simulating every room (first run only, this takes a while)")
        for area, parts in data.items(): rules.update(simulate(area, *parts))
        cached.write_text(json.dumps([[list(k), [sorted(w) for w in v]] for k, v in rules.items()]))
    return links, rules

def play_testing(rules):
    """Your reports beat the simulation: 'blocked' removes rules, 'ok' adds them."""
    source = {k: "simulation" for k in rules}
    for key, need in KNOWN.items():
        ways = need if isinstance(need[0], list) else [need]
        rules[key], source[key] = [frozenset(w) for w in ways], "known"
    for ways in rules.values(): coat_jumps(ways)
    if not Path("dev_routes.csv").exists(): return source, 0
    with open("dev_routes.csv", newline="", encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if r["result"] in ("ok", "blocked") and r["from"]]
    used = 0
    for row in sorted(rows, key=lambda r: r["result"] != "blocked"):      # blocked first
        to = "item:" + base(row["to"][5:]) if row["to"].startswith("item:") else row["to"]
        key = (row["area"], row["room"], row["from"], to)
        if to == "item:?" or to == row["from"]: continue
        have = wear(frozenset(POWER[i] for i in row["items"].split() if i in POWER))
        ways = rules.setdefault(key, [])
        if row["result"] == "blocked": ways[:] = [w for w in ways if not w <= have]
        else:
            add_way(ways, have)
            coat_jumps(ways)
        source[key] = "played"; used += 1
    return source, used

def reach(start, have, exits, links):
    have = wear(have)
    seen, stack, got = {start}, [start], set()
    while stack:
        area, room, at = stack.pop()
        nxt = [links[area, room, at]] if (area, room, at) in links else []
        if "Drone" in have: got.update(DRONE_FETCH.get((area, room, at), []))
        for to, ways in exits.get((area, room, at), []):
            if any(w <= have for w in ways):
                if to.startswith("item:"): got.add((area, room, to[5:]))
                else: nxt.append((area, room, to))
        for n in nxt:
            if n not in seen: seen.add(n); stack.append(n)
    return seen, got

def main():
    links, rules = build(sys.argv[1])
    source, used = play_testing(rules)
    with open("room_logic.csv", "w", newline="", encoding="utf-8") as f:
        out = csv.writer(f); out.writerow("area room from to needs source".split())
        for key, ways in rules.items():
            text = " | ".join("+".join(sorted(w)) or "none" for w in ways) if ways else "?"
            out.writerow((*key, text, source[key]))
    exits = {}
    for (area, room, a, b), ways in rules.items(): exits.setdefault((area, room, a), []).append((b, ways))
    start = ("Area1", "SaveRoom1", next(k[2] for k in rules if k[:2] == ("Area1", "SaveRoom1") and k[2].startswith("left")))

    ids = {v: k for k, v in AREAS.items()}
    def parse(text):
        return [frozenset(o.split("+")) - {"none"} for o in text.split(" | ")] if text else []
    with open("game_item_logic.csv", newline="", encoding="utf-8") as f:
        table = [((ids[r["area"]], SPELLING.get(r["room"], r["room"]), base(r["item"])), r["item"], parse(r["normal"]),
                  parse(r["normal"]) + parse(r["advanced_extra"]) + parse(r["masochist_extra"])) for r in csv.DictReader(f)]
    known_spots = {(k[0], k[1], k[3][5:]) for k in rules if k[3].startswith("item:")}
    unmatched = [f"{t[0][0]} {t[0][1]} {t[1]}" for t in table if t[0] not in known_spots]

    everything = frozenset().union(*(s for t in table for s in t[3]), {"Gun"})
    cache = {}
    def got(have):
        if have not in cache: cache[have] = reach(start, have, exits, links)[1]
        return cache[have]
    agree = sum(all(spot in got(s | {"Gun"}) for s in normal) for spot, _, normal, _ in table)
    lenient = []
    for p in sorted(everything - {"Gun"}):
        # leaving out a coat means leaving out the better ones too
        without = everything - set(COATS[COATS.index(p):] if p in COATS else [p])
        lenient += [(f"{spot[0]} {spot[1]} {item}", p) for spot, item, _, any_ in table
                    if spot in got(without) and not any(s <= without for s in any_)]

    # with every ability, which missing rule would open up the most? Add it, repeat.
    spots = {t[0] for t in table}

    # What the normal game expects you to carry: the game's table runs in progression order, so
    # take the earliest item spot nearest a room and list the abilities that come before it.
    with open("game_item_logic.csv", newline="", encoding="utf-8") as f:
        progression = [(int(r["id"]), ids[r["area"]], SPELLING.get(r["room"], r["room"]), r["item"]) for r in csv.DictReader(f)]
    first = {}
    for number, area, room, _ in progression:
        first[area, room] = min(number, first.get((area, room), number))
    nearby = {}
    for a, b in links.items(): nearby.setdefault(a[:2], set()).add(b[:2])
    def expected(room):
        seen, ring = {room}, [room]
        while ring:
            numbers = [first[r] for r in ring if r in first]
            if numbers:
                return " ".join(POWER[i] for n, _, _, i in sorted(progression) if n < min(numbers) and i in POWER)
            ring = [n for r in ring for n in sorted(nearby.get(r, ())) if n not in seen and not seen.add(n)]
        return "?"
    trial = {k: list(v) for k, v in exits.items()}
    order = []
    while len(order) < 40:
        seen, found = reach(start, everything, trial, links)
        best = None
        for node in seen:
            for i, (to, ways) in enumerate(trial.get(node, [])):
                if any(w <= everything for w in ways): continue
                if (to.startswith("item:") and (node[0], node[1], to[5:]) in found) or (node[0], node[1], to) in seen: continue
                trial[node][i] = (to, [frozenset()])
                s2, f2 = reach(start, everything, trial, links)
                trial[node][i] = (to, ways)
                gain = (len((f2 - found) & spots), len({n[:2] for n in s2} - {n[:2] for n in seen}))
                if gain > (0, 0) and (best is None or gain > best[0]): best = (gain, node, i, to)
        if not best: break
        gain, node, i, to = best
        trial[node][i] = (to, [frozenset()])
        order.append((*node, to, *gain))
    with open("test_first.csv", "w", newline="", encoding="utf-8") as f:
        out = csv.writer(f); out.writerow("area room from to item_spots_opened rooms_opened expected_items".split())
        out.writerows((*row, expected(row[:2])) for row in order)

    have_all = got(everything)
    print(f"\n{len(rules)} door-to-door rules ({used} play-test reports applied)")
    print(f"item spots in the game's table: {len(table)}, not found on the map: {len(unmatched)}")
    for u in unmatched: print("   ", u)
    print(f"reachable with every ability under our rules: {sum(t[0] in have_all for t in table)}")
    print(f"reachable with each of the game's own requirement sets: {agree}")
    print(f"cases where our rules seem too generous: {len(lenient)}")
    for spot, p in lenient[:15]: print(f"    {spot}: we get there without {p}")
    print(f"wrote room_logic.csv, and test_first.csv with {len(order)} routes to walk, most useful first")

if __name__ == "__main__":
    main()
