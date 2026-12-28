#!/usr/bin/env python3
"""python make_logic.py Content.zip   (needs av_exits.py and gen_map.py alongside)
Writes logic.csv: a blank requirements sheet for Area1. Never overwrites one."""
import csv, sys, zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
import av_exits as av
import gen_map as gm

SIDES = dict(L="left", R="right", T="top", B="bottom")

def items_in(raw, R):
    root = ET.fromstring(raw)
    W = int(root.get("width"))
    names = {}
    for ts in root.findall("tileset"):
        for t in ts.findall("tile"):
            p = {q.get("name"): q.get("value") for q in t.findall("properties/property")}
            if p.get("Type") == "Item":
                names[int(ts.get("firstgid")) + int(t.get("id"))] = p.get("Name", "item")
    found = {}
    def add(x, y, gid):
        for n, r in R.items():
            if gid in names and r["x"] <= x < r["x"] + r["w"] and r["y"] <= y < r["y"] + r["h"]:
                found.setdefault(n, []).append(names[gid])
    for i, v in enumerate(root.find("layer[@name='Main']/data").text.split(",")):
        add(i % W, i // W, int(v) & 0x0FFFFFFF)
    for o in root.iter("object"):
        if o.get("gid"):
            x, y, w, h = gm.box(o)
            add(x + w / 2, y + h / 2, int(o.get("gid")) & 0x0FFFFFFF)
    return found

def label(r, p):
    """e.g. left-1: side of the room, then which screen along that side (from 0)."""
    return f"{SIDES[p['side']]}-{p['cell'][1] if p['side'] in 'LR' else p['cell'][0]}"

def main():
    if Path("logic.csv").exists():
        sys.exit("logic.csv already exists; rename it first so your work isn't lost")
    with zipfile.ZipFile(sys.argv[1]) as z:
        raw = z.read(gm.TARGET)
    R = gm.analyse(raw)[2]
    items = items_in(raw, R)
    rows = []
    for name, r in R.items():
        doors = [label(r, p) for p in r["ports"]]
        for a in doors:
            for b in doors:
                if a != b:
                    rows.append((name, a, b, ""))
            for item in sorted(set(items.get(name, []))):
                rows.append((name, a, "item:" + item, ""))
    with open("logic.csv", "w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        out.writerow(("room", "from", "to", "needs"))
        out.writerows(rows)
    print(f"wrote {len(rows)} rows")
    for n, v in items.items():
        print(f"  {n}: {', '.join(v)}")

if __name__ == "__main__":
    main()
