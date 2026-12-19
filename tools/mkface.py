#!/usr/bin/env python3
"""Turn a face drawing into shard/faceart.h, the character tiles facey draws it with.

    python3 tools/mkface.py [art/face.png] [faceart.h]     (run from shard/ or give paths)

Draw the face on a 128 x 128 pixel grid (16 x 16 of the C64's 8 x 8 character cells),
black background, with three other colours:
  the most common one is the head, the next the cheeks, the third the forehead panel.
Every 8 x 8 cell may use black and ONE other colour (a C64 text-mode rule); the tool
tells you which cell breaks it. A picture that is not exactly 128 x 128 is cropped to
what is drawn and scaled to that, which only works if the face fills its picture.

Some cells are redrawn while facey runs, so what you draw in them is only a first
look (the code supplies the moving parts): the two light squares in the eyes with the
pupils, the 2 x 4 cell panel on the forehead, the mouth corners (2 cells each side) and a
column of cheek under each eye for tears. Their places are fixed below.
Pillow is needed to run this; it is not needed to build facey.
"""
import sys
from collections import Counter
from pathlib import Path

from PIL import Image

# the characters the rain of facey77 uses, shown in reverse (codes 128 and up), and
# the ones it uses to fill solid areas: tiles must keep away from these codes
RAIN = [48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 1, 5, 11, 14, 18, 20, 23, 24, 25, 26,
        64, 66, 81, 87, 90, 91, 93, 102, 107, 115, 42, 61]
RESERVED = {128 + g for g in RAIN} | set(range(160, 168))
FREE = [c for c in range(128, 256) if c not in RESERVED]

# cell regions that move: (name, role, [(cx, cy), ...]) role 1 head, 2 cheek, 3 panel
REGIONS = [
    ("eye_l", 1, [(2, 5), (3, 5), (2, 6), (3, 6)]),
    ("eye_r", 1, [(12, 5), (13, 5), (12, 6), (13, 6)]),
    ("panel", 3, [(7, 1), (8, 1), (7, 2), (8, 2), (7, 3), (8, 3), (7, 4), (8, 4)]),
    ("mouth_l", 1, [(4, 12), (5, 12)]),
    ("mouth_r", 1, [(10, 12), (11, 12)]),
    ("tear_l", 2, [(2, 9), (2, 10), (2, 11)]),
    ("tear_r", 2, [(13, 9), (13, 10), (13, 11)]),
]


def load(path):
    im = Image.open(path).convert("RGB")
    if im.size != (128, 128):
        box = im.getbbox()
        sys.stderr.write(f"{path}: {im.size}, not 128x128: cropping to {box} and scaling\n")
        im = im.crop(box)
        w, h = im.size
        small = Image.new("RGB", (128, 128))
        for y in range(128):
            for x in range(128):
                small.putpixel((x, y), im.getpixel((min(w - 1, int((x + .5) * w / 128)),
                                                      min(h - 1, int((y + .5) * h / 128)))))
        im = small
    px = [[im.getpixel((x, y)) for x in range(128)] for y in range(128)]
    count = Counter(c for r in px for c in r if c != (0, 0, 0))
    colours = [c for c, _ in count.most_common()]
    if len(colours) > 3:
        sys.exit(f"more than three colours besides black: {colours}")
    return px, colours


def main():
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "art/face.png")
    dst = Path(sys.argv[2] if len(sys.argv) > 2 else "faceart.h")
    px, colours = load(src)
    role_of = {c: i + 1 for i, c in enumerate(colours)}       # head, cheek, panel
    dyn = {}
    for r, (name, role, cells) in enumerate(REGIONS):
        for i, cell in enumerate(cells):
            dyn[cell] = (r, i, role)
    tiles, tile_of, code_of, role_cell = [], {}, {}, {}
    bad = []
    free = iter(FREE)
    for cy in range(16):
        for cx in range(16):
            rows, roles = [], set()
            for j in range(8):
                b = 0
                for i in range(8):
                    c = px[cy * 8 + j][cx * 8 + i]
                    if c != (0, 0, 0):
                        b |= 0x80 >> i
                        roles.add(role_of[c])
                rows.append(b)
            if len(roles) > 1:
                bad.append((cx, cy))
            role = min(roles) if roles else 0
            if (cx, cy) in dyn:
                role_cell[(cx, cy)] = dyn[(cx, cy)][2]
                continue
            role_cell[(cx, cy)] = role
            if not any(rows):
                code_of[(cx, cy)] = 32
            elif all(r == 255 for r in rows):
                code_of[(cx, cy)] = 160
            else:
                key = tuple(rows)
                if key not in tile_of:
                    tile_of[key] = len(tiles)
                    tiles.append(key)
                code_of[(cx, cy)] = ("tile", tile_of[key])
    if bad:
        sys.exit("cells with more than one colour besides black (the C64 allows one): %s" % bad)
    if len(tiles) + sum(len(c) for _, _, c in REGIONS) > len(FREE):
        sys.exit("too many different tiles: %d" % len(tiles))
    tile_codes = [next(free) for _ in tiles]
    dyn_codes, dyn_base = [], []
    for r, (name, role, cells) in enumerate(REGIONS):
        for cell in cells:
            code = next(free)
            dyn_codes.append(code)
            code_of[cell] = code
            cx, cy = cell
            dyn_base.append([sum((px[cy * 8 + j][cx * 8 + i] != (0, 0, 0)) << (7 - i) for i in range(8))
                             for j in range(8)])
    out = ["/* Generated by tools/mkface.py from art/face.png: do not edit by hand. */",
           f"#define FACE_TILES {len(tiles)}",
           "static const uint8_t face_code[256] = {"]
    for cy in range(16):
        out.append("    " + ", ".join(str(tile_codes[c[1]] if isinstance(c, tuple) else c)
                                      for c in (code_of[(cx, cy)] for cx in range(16))) + ",")
    out += ["};", "/* 0 nothing, 1 head, 2 cheeks, 3 forehead panel */",
            "static const uint8_t face_role[256] = {"]
    for cy in range(16):
        out.append("    " + ", ".join(str(role_cell[(cx, cy)]) for cx in range(16)) + ",")
    out += ["};", "static const uint8_t face_tile_code[FACE_TILES] = {",
            "    " + ", ".join(map(str, tile_codes)) + "", "};",
            "static const uint8_t face_tile[FACE_TILES][8] = {"]
    for t in tiles:
        out.append("    { " + ", ".join("0x%02x" % b for b in t) + " },")
    out += ["};", "/* the cells that move: eye_l 4, eye_r 4, panel 8, mouth_l 2, mouth_r 2, tear_l 3, tear_r 3 */",
            f"static const uint8_t face_dyn_code[{len(dyn_codes)}] = {{",
            "    " + ", ".join(map(str, dyn_codes)), "};",
            f"static const uint8_t face_dyn_base[{len(dyn_codes)}][8] = {{"]
    for t in dyn_base:
        out.append("    { " + ", ".join("0x%02x" % b for b in t) + " },")
    out.append("};")
    dst.write_text("\n".join(out) + "\n")
    sys.stderr.write(f"{len(tiles)} tiles, {len(dyn_codes)} moving cells, head/cheek/panel {colours}\n")


if __name__ == "__main__":
    main()
