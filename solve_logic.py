#!/usr/bin/env python3
"""python solve_logic.py Content.zip     (needs av_exits.py, gen_map.py, make_logic.py)
Writes logic_auto.csv. Keeps anything you already filled into logic.csv.

Approximations: Trace is 1x2 tiles; enemies, hazards, drone, grapple and
teleport are ignored. 'break-X' = must destroy tiles of damage type X ('break-glitch' = glitch them)."""
import csv, itertools, sys, zipfile
import xml.etree.ElementTree as ET
from collections import Counter, deque
from pathlib import Path
import av_exits as av
import gen_map as gm
import make_logic as ml

JUMP = {False: 4, True: 6}   # whole tiles risen (game values: ~4.5 and 6.5)
DRIFT = 5                    # sideways tiles per jump: a cautious estimate
BODY = 2

# confirmed in-game; these beat whatever the simulation says
KNOWN = {("Room5", "left-0", "right-0"): "nova", ("Room5", "right-0", "left-0"): "nova",
         # boss rooms open once the boss is beaten, which takes a weapon
         ("BossRoom", "left-0", "right-0"): "gun", ("BossRoom", "right-0", "left-0"): "gun"}

def load(raw):
    root = ET.fromstring(raw)
    W = int(root.get("width"))
    grid = [int(v) & 0x0FFFFFFF for v in root.find("layer[@name='Main']/data").text.split(",")]
    props = {}
    for ts in root.findall("tileset"):
        for t in ts.findall("tile"):
            props[int(ts.get("firstgid")) + int(t.get("id"))] = {p.get("name"): p.get("value") for p in t.findall("properties/property")}
    _, _, R, doors = gm.analyse(raw)
    doorway = {(i, j) for _, x, y, w, h in doors for i in range(x, x + w) for j in range(y, y + h)}

    # objects laid over ordinary tiles can make them breakable or glitchable
    overlay = {}
    for group in root.findall("objectgroup"):
        for o in group.findall("object"):
            q = {p.get("name"): p.get("value") for p in o.findall("properties/property")}
            if group.get("name") == "Glitches": kind = "glitch"
            elif q.get("Type") == "Damageable": kind = q.get("DamageableType", "Damageable")
            else: continue
            x, y, w, h = gm.box(o)
            for i in range(round(x), round(x + w)):
                for j in range(round(y), round(y + h)): overlay[i, j] = kind

    def tile(x, y):
        """None = open, 'solid', or the damage type of a breakable tile."""
        if (x, y) in doorway: return None
        if (x, y) in overlay: return overlay[x, y]
        g = grid[y * W + x]; p = props.get(g, {})
        if p.get("DamageableType") == "Gregg": return None
        if p.get("Type") in ("Damageable", "ForceField"):
            return p.get("DamageableType", p["Type"])
        if g == 0 or p.get("Passable") == "True" or p.get("Layer") == "Back": return None
        return "solid"

    items = {}
    def add(x, y, g):
        p = props.get(g, {})
        if p.get("Type") == "Item":
            items.setdefault(p.get("Name", "item"), []).append((int(x), int(y)))
    for i, g in enumerate(grid): add(i % W, i // W, g)
    for o in root.iter("object"):
        if o.get("gid"):
            x, y, w, h = gm.box(o); add(x + w / 2, y + h / 2, int(o.get("gid")) & 0x0FFFFFFF)
    switches = [(i % W, i // W) for i, g in enumerate(grid) if props.get(g, {}).get("Action") == "DisableForceField"]
    return R, tile, items, switches

def in_sight(open_, switch, visited):
    """Can Trace hit the switch with a straight shot in one of 8 directions?"""
    stood = {(v[0], v[1] - 1) for v in visited}     # gun height
    for dx, dy in itertools.product((-1, 0, 1), repeat=2):
        x, y = switch
        while (dx or dy):
            x, y = x + dx, y + dy
            if (x, y) in stood: return True
            if not open_(x, y): break
    return False

def solve(r, tile, start, goals, high, breaks, switches=(), nova=False, ledges=frozenset()):
    x0, y0, x1, y1 = r["x"], r["y"], r["x"] + r["w"], r["y"] + r["h"]
    def open_(x, y):
        if not (x0 <= x < x1): return False
        if not (y0 <= y < y1): return True          # beyond floor/ceiling doors
        t = tile(x, y)
        if t == "ForceField": return off          # only a switch turns these off
        return t is None or t in breaks
    def fits(x, y): return all(open_(x, y - k) for k in range(BODY))
    def floor(x, y): return (x, y + 1) in ledges or (y + 1 < y1 and not open_(x, y + 1))

    off = False
    here = [c for c in switches if x0 <= c[0] < x1 and y0 <= c[1] < y1]
    queue, seen = deque(start), set(start)
    while queue:
        x, y, rise, drift = queue.popleft()
        if any((x, y - k) in goals for k in range(BODY)): return True
        grounded = floor(x, y)
        if grounded: rise, drift = JUMP[high], DRIFT
        moves = []
        for dx in (-1, 1):
            if grounded: moves.append((x + dx, y, rise, drift))          # walk
            if drift: moves.append((x + dx, y, rise, drift - 1))          # air control
        if rise: moves.append((x, y - 1, rise - 1, drift))
        if not grounded: moves.append((x, y + 1, 0, drift))
        for m in moves:
            mx, my = m[0], m[1]
            if m not in seen and y0 <= my < y1 and fits(mx, my):
                seen.add(m); queue.append(m)
        if not queue and not off and here and (nova or any(in_sight(open_, c, seen) for c in here)):
            off = True
            queue.extend(seen)                    # search again with barriers down
    return False

def ends(r, p):
    """Where you appear when entering by door p, and which cells count as reaching it."""
    _, x, y, w, h = p["door"]
    cols = range(max(x, r["x"]), min(x + w, r["x"] + r["w"]))
    rows = range(max(y, r["y"]), min(y + h, r["y"] + r["h"]))
    if p["side"] in "LR":
        edge = r["x"] if p["side"] == "L" else r["x"] + r["w"] - 1
        return [(edge, rows[-1], 0, 0)], {(edge, j) for j in rows}
    if p["side"] == "T":
        return [(i, r["y"] + BODY - 1, 0, DRIFT) for i in cols], {(i, r["y"] + k) for i in cols for k in range(3)}
    # a closed floor door is a ledge: you stand on it, two tiles above the floor
    on_door = {(i, r["y"] + r["h"] - 4) for i in cols}
    return [(i, y, 0, 0) for i, y in on_door], on_door

def main():
    with zipfile.ZipFile(sys.argv[1]) as z:
        R, tile, items, switches = load(z.read(gm.TARGET))
    mine = dict(KNOWN)
    if Path("logic.csv").exists():
        with open("logic.csv", newline="", encoding="utf-8-sig") as f:
            mine.update({(a["room"], a["from"], a["to"]): a["needs"] for a in csv.DictReader(f) if a["needs"].strip()})
    rows, tally = [], Counter()
    for name, r in R.items():
        inside = lambda c: r["x"] <= c[0] < r["x"] + r["w"] and r["y"] <= c[1] < r["y"] + r["h"]
        doors = {ml.label(r, p): ends(r, p) for p in r["ports"]}
        targets = {k: v[1] for k, v in doors.items()}
        for item, cells in items.items():
            here = {c for c in cells if inside(c)}
            if here: targets["item:" + item] = here
        kinds = sorted({tile(x, y) for y in range(r["y"], r["y"] + r["h"]) for x in range(r["x"], r["x"] + r["w"])} - {None, "solid", "ForceField"})
        sets = [c for n in range(len(kinds) + 1) for c in itertools.combinations(kinds, n)]
        trials = [(h, v, s) for _, h, v, s in sorted((h + v + len(s), h, v, s)
                  for h in (False, True) for v in (False, True) for s in sets)]
        ledges = frozenset((i, y + 1) for p in r["ports"] if p["side"] == "B" for i, y in ends(r, p)[1])
        for a, (start, _) in doors.items():
            for b, goals in targets.items():
                if a == b: continue
                need = mine.get((name, a, b))
                if need: tally["yours"] += 1
                else:
                    need = "?"
                    for high, nova, breaks in trials:
                        if solve(r, tile, start, goals, high, breaks, switches, nova, ledges):
                            parts = ["highjump"] * high + ["nova"] * nova + ["break-" + k for k in breaks]
                            need = "+".join(parts) or "none"
                            break
                    tally["?" if need == "?" else "none" if need == "none" else "needs something"] += 1
                rows.append((name, a, b, need))
    with open("logic_auto.csv", "w", newline="", encoding="utf-8") as f:
        out = csv.writer(f); out.writerow(("room", "from", "to", "needs")); out.writerows(rows)
    print(f"wrote {len(rows)} rows:", dict(tally))

if __name__ == "__main__":
    main()
