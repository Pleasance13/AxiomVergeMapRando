#!/usr/bin/env python3
"""python swap_rooms.py Content.zip [RoomA RoomB]   (default: Room2A Room5)
Swaps two same-sized Area1 rooms and writes MapRando.zip."""
import re, sys, zipfile

TARGET = "Art/TileMaps/Area1.tmx"
T = 16  # pixels per tile

def attr(tag, name, default=0.0):
    m = re.search(rf'\s{name}="([^"]*)"', tag)
    return float(m.group(1)) if m else default

def swap(tmx, name_a, name_b):
    def rect(name):
        for tag in re.findall(r"<object [^>]*>", tmx):
            if f'name="{name}"' in tag and 'type="Room"' in tag:
                return [attr(tag, k) for k in ("x", "y", "width", "height")]
        sys.exit(f"no room called {name}")

    a, b = rect(name_a), rect(name_b)
    if a[2:] != b[2:]:
        sys.exit("rooms are different sizes")

    # tiles
    m = re.search(r'<layer [^>]*name="Main".*?<data encoding="csv">(.*?)</data>', tmx, re.S)
    width = int(re.search(r'<map [^>]*?\swidth="(\d+)"', tmx).group(1))
    cells = [c.strip() for c in m.group(1).split(",")]
    for dy in range(int(a[3] // T)):
        i = int(a[1] // T + dy) * width + int(a[0] // T)
        j = int(b[1] // T + dy) * width + int(b[0] // T)
        n = int(a[2] // T)
        cells[i:i+n], cells[j:j+n] = cells[j:j+n], cells[i:i+n]
    rows = [",".join(cells[k:k+width]) for k in range(0, len(cells), width)]
    tmx = tmx[:m.start(1)] + "\n" + ",\n".join(rows) + "\n" + tmx[m.end(1):]

    # objects move with their room; doors stay where they are
    moved = []
    def move(match):
        tag = match.group(0)
        x, y, w, h = (attr(tag, k) for k in ("x", "y", "width", "height"))
        cx = x + w / 2
        cy = y - h / 2 if " gid=" in tag else y + h / 2  # tile objects anchor at bottom
        for src, dst in ((a, b), (b, a)):
            if src[0] <= cx < src[0] + src[2] and src[1] <= cy < src[1] + src[3]:
                moved.append(tag)
                for key, old, delta in (("x", x, dst[0]-src[0]), ("y", y, dst[1]-src[1])):
                    tag = re.sub(rf'(\s{key}=")[^"]*"', rf'\g<1>{old+delta:g}"', tag)
        return tag

    parts = re.split(r'(<objectgroup [^>]*name="Doors".*?</objectgroup>)', tmx, flags=re.S)
    tmx = "".join(p if i % 2 else re.sub(r"<object [^>]*>", move, p) for i, p in enumerate(parts))
    print(f"moved {len(moved)} objects")
    for tag in moved:
        print("  ", tag[:110])
    return tmx

if __name__ == "__main__":
    names = sys.argv[2:4] if len(sys.argv) >= 4 else ["Room2A", "Room5"]
    with zipfile.ZipFile(sys.argv[1]) as src, zipfile.ZipFile("MapRando.zip", "w") as dst:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == TARGET:
                data = swap(data.decode("utf-8"), *names).encode("utf-8")
            dst.writestr(info, data)
    print("wrote MapRando.zip")
