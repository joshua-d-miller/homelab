# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   icon.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-28
#   Updated:   2026-12-28
#
#   Purpose:   Draws the page's icon: the first letter of its name, as a
#              small network. It is a PNG because iPhones take nothing else
#              for the Home Screen.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-28 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import functools, math, re, struct, unicodedata, zlib

SIZE = 180
BACK, LINE, DOT = (29, 37, 64), (244, 184, 96), (255, 255, 255)
# Each letter as lines between nine points, numbered like the keys of a phone.
LETTERS = {
    "A": "74269 46",
    "B": "1359741 45",
    "C": "3179",
    "D": "126871",
    "E": "31479 45",
    "F": "3147 45",
    "G": "317965",
    "H": "147 369 46",
    "I": "123 789 28",
    "J": "3974",
    "K": "147 349",
    "L": "179",
    "M": "71539",
    "N": "7193",
    "O": "26842",
    "P": "74136 46",
    "Q": "26842 59",
    "R": "741364 49",
    "S": "314697",
    "T": "123 28",
    "U": "1793",
    "V": "183",
    "W": "17593",
    "X": "159 357",
    "Y": "153 58",
    "Z": "1379",
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | letter | ###
### ---------- ###
# The first letter of a name, without its accent. H, for Homelab, when it
# has none that can be drawn.
def letter(name):
    plain = unicodedata.normalize("NFKD", name).upper()
    return (re.findall("[A-Z]", plain) or ["H"])[0]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | png | ###
### ------- ###
# The icon with one letter, as a PNG. Drawn once, then remembered.
@functools.lru_cache(maxsize=4)
def png(which):
    spot = lambda key: (46 + 44 * ((int(key) - 1) % 3), 48 + 42 * ((int(key) - 1) // 3))
    strokes = LETTERS[which].split()
    lines = [(spot(a), spot(b)) for s in strokes for a, b in zip(s, s[1:])]
    dots = [spot(key) for key in sorted(set("".join(strokes)))]

    def far(x, y, a, b):  # from a point to a line
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = max(0, min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy)))
        return math.hypot(x - a[0] - t * dx, y - a[1] - t * dy)

    def mix(under, over, edge):  # edge: how far inside the shape, for soft borders
        share = max(0, min(1, edge + 0.5))
        return tuple(round(u + (o - u) * share) for u, o in zip(under, over))

    rows = bytearray()
    for y in range(SIZE):
        rows.append(0)  # no filter
        for x in range(SIZE):
            dot = min(math.hypot(x - a, y - b) for a, b in dots)
            color = mix(BACK, LINE, 5.5 - min(far(x, y, a, b) for a, b in lines))
            rows += bytes(mix(mix(color, DOT, 16 - dot), BACK, 8 - dot))

    def part(kind, data):
        check = zlib.crc32(kind + data)
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", check)

    return (
        b"\x89PNG\r\n\x1a\n"
        + part(b"IHDR", struct.pack(">2I5B", SIZE, SIZE, 8, 2, 0, 0, 0))
        + part(b"IDAT", zlib.compress(bytes(rows), 9))
        + part(b"IEND", b"")
    )
