#!/usr/bin/env python3
"""python make_test_mod.py path/to/OuterBeyond.EmbeddedContent.Content.zip
Writes MapRando.zip: the original content plus a solid block in SaveRoom1."""
import re, sys, zipfile

TARGET = "Art/TileMaps/Area1.tmx"

def add_block(tmx):
    m = re.search(r'(<layer [^>]*name="Main"[^>]*>.*?<data encoding="csv">)(.*?)(</data>)', tmx, re.S)
    width = int(re.search(r'<map [^>]*?\swidth="(\d+)"', tmx).group(1))
    cells = m.group(2).split(",")
    for y in range(190, 193):
        for x in range(320, 323):
            i = y * width + x
            cells[i] = cells[i].replace(cells[i].strip(), "3")  # keeps line breaks
    return tmx[:m.start(2)] + ",".join(cells) + tmx[m.end(2):]

with zipfile.ZipFile(sys.argv[1]) as src, zipfile.ZipFile("MapRando.zip", "w") as dst:
    for info in src.infolist():
        data = src.read(info)
        if info.filename == TARGET:
            data = add_block(data.decode("utf-8")).encode("utf-8")
        dst.writestr(info, data)
print("wrote MapRando.zip")
