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
#   Purpose:   Draws the page's icon: a house with the first letter of its
#              name, and a small network in the letter. It is a PNG
#              because iPhones take nothing else for the Home Screen.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-28 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import functools, math, re, struct, unicodedata, zlib

SIZE = 180
GREEN, CREAM, AMBER = (47, 107, 82), (247, 241, 227), (244, 184, 96)
HOUSE = [(90, 14), (114, 35), (114, 22), (132, 22), (132, 51), (166, 81), (157, 92), (144, 81)]
HOUSE += [(144, 162), (36, 162), (36, 81), (23, 92), (14, 81)]
# Each letter: its lines, then its dots, in a square from 0 to 1. A point is (x, y). A curve
# is (x, y, width, height, from, to), in degrees, around its middle. 0 is right, 90 is down.
LETTERS = {
    "A": (
        [[(0.04, 1), (0.5, 0), (0.96, 1)], [(0.2, 0.66), (0.8, 0.66)]],
        [(0.04, 1), (0.5, 0), (0.96, 1), (0.2, 0.66), (0.8, 0.66)],
    ),
    "B": (
        [
            [(0.14, 0), (0.14, 1)],
            [(0.14, 0), (0.52, 0), (0.52, 0.25, 0.3, 0.25, -90, 90), (0.14, 0.5)],
            [(0.14, 0.5), (0.56, 0.5), (0.56, 0.75, 0.32, 0.25, -90, 90), (0.14, 1)],
        ],
        [(0.14, 0), (0.14, 0.5), (0.14, 1)],
    ),
    "C": ([[(0.54, 0.5, 0.48, 0.5, -48, -312)]], [(0.861, 0.128), (0.861, 0.872)]),
    "D": (
        [
            [(0.12, 0), (0.12, 1)],
            [(0.12, 0), (0.42, 0), (0.42, 0.5, 0.48, 0.5, -90, 90), (0.12, 1)],
        ],
        [(0.12, 0), (0.12, 1), (0.9, 0.5)],
    ),
    "E": (
        [[(0.86, 0), (0.16, 0), (0.16, 1), (0.86, 1)], [(0.16, 0.5), (0.74, 0.5)]],
        [(0.86, 0), (0.16, 0), (0.16, 1), (0.86, 1), (0.16, 0.5), (0.74, 0.5)],
    ),
    "F": (
        [[(0.86, 0), (0.18, 0), (0.18, 1)], [(0.18, 0.5), (0.74, 0.5)]],
        [(0.86, 0), (0.18, 0), (0.18, 1), (0.18, 0.5), (0.74, 0.5)],
    ),
    "G": ([[(0.5, 0.5, 0.48, 0.5, -48, -360), (0.58, 0.5)]], [(0.821, 0.128), (0.58, 0.5)]),
    "H": (
        [[(0.1, 0), (0.1, 1)], [(0.9, 0), (0.9, 1)], [(0.1, 0.5), (0.9, 0.5)]],
        [(0.1, 0), (0.1, 1), (0.9, 0), (0.9, 1), (0.1, 0.5), (0.9, 0.5)],
    ),
    "I": (
        [[(0.2, 0), (0.8, 0)], [(0.5, 0), (0.5, 1)], [(0.2, 1), (0.8, 1)]],
        [(0.2, 0), (0.8, 0), (0.2, 1), (0.8, 1)],
    ),
    "J": ([[(0.76, 0), (0.76, 0.68), (0.46, 0.68, 0.3, 0.32, 0, 180)]], [(0.76, 0), (0.16, 0.68)]),
    "K": (
        [[(0.14, 0), (0.14, 1)], [(0.88, 0), (0.14, 0.5), (0.88, 1)]],
        [(0.14, 0), (0.14, 1), (0.88, 0), (0.14, 0.5), (0.88, 1)],
    ),
    "L": ([[(0.2, 0), (0.2, 1), (0.84, 1)]], [(0.2, 0), (0.2, 1), (0.84, 1)]),
    "M": (
        [[(-0.04, 1), (-0.04, 0), (0.5, 0.66), (1.04, 0), (1.04, 1)]],
        [(-0.04, 1), (-0.04, 0), (0.5, 0.66), (1.04, 0), (1.04, 1)],
    ),
    "N": (
        [[(0.08, 1), (0.08, 0), (0.92, 1), (0.92, 0)]],
        [(0.08, 1), (0.08, 0), (0.92, 1), (0.92, 0)],
    ),
    "O": ([[(0.5, 0.5, 0.5, 0.5, 0, 360)]], [(0.5, 0), (1, 0.5), (0.5, 1), (0, 0.5)]),
    "P": (
        [
            [(0.16, 0), (0.16, 1)],
            [(0.16, 0), (0.56, 0), (0.56, 0.28, 0.32, 0.28, -90, 90), (0.16, 0.56)],
        ],
        [(0.16, 0), (0.16, 0.56), (0.16, 1)],
    ),
    "Q": (
        [[(0.5, 0.5, 0.5, 0.5, 0, 360)], [(0.64, 0.66), (1, 1.04)]],
        [(0.5, 0), (0, 0.5), (0.5, 1), (1, 0.5), (1, 1.04)],
    ),
    "R": (
        [
            [(0.14, 0), (0.14, 1)],
            [(0.14, 0), (0.54, 0), (0.54, 0.27, 0.32, 0.27, -90, 90), (0.14, 0.54)],
            [(0.46, 0.54), (0.88, 1)],
        ],
        [(0.14, 0), (0.14, 0.54), (0.14, 1), (0.88, 1)],
    ),
    "S": (
        [[(0.5, 0.25, 0.38, 0.25, -25, -270), (0.5, 0.75, 0.38, 0.25, -90, 155)]],
        [(0.844, 0.144), (0.156, 0.856)],
    ),
    "T": (
        [[(0.06, 0), (0.94, 0)], [(0.5, 0), (0.5, 1)]],
        [(0.06, 0), (0.94, 0), (0.5, 0), (0.5, 1)],
    ),
    "U": (
        [[(0.1, 0), (0.1, 0.6), (0.5, 0.6, 0.4, 0.4, 180, 0), (0.9, 0)]],
        [(0.1, 0), (0.9, 0), (0.5, 1)],
    ),
    "V": ([[(0.04, 0), (0.5, 1), (0.96, 0)]], [(0.04, 0), (0.5, 1), (0.96, 0)]),
    "W": (
        [[(-0.08, 0), (0.2, 1), (0.5, 0.3), (0.8, 1), (1.08, 0)]],
        [(-0.08, 0), (0.2, 1), (0.5, 0.3), (0.8, 1), (1.08, 0)],
    ),
    "X": (
        [[(0.08, 0), (0.92, 1)], [(0.92, 0), (0.08, 1)]],
        [(0.08, 0), (0.92, 1), (0.92, 0), (0.08, 1), (0.5, 0.5)],
    ),
    "Y": (
        [[(0.06, 0), (0.5, 0.5), (0.94, 0)], [(0.5, 0.5), (0.5, 1)]],
        [(0.06, 0), (0.94, 0), (0.5, 0.5), (0.5, 1)],
    ),
    "Z": (
        [[(0.12, 0), (0.88, 0), (0.12, 1), (0.88, 1)]],
        [(0.12, 0), (0.88, 0), (0.12, 1), (0.88, 1)],
    ),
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
    place = lambda x, y: (60 + 60 * x, 82 + 62 * y)
    strokes, dots = LETTERS[which]
    lines = []
    for stroke in strokes:
        points = []
        for x, y, *curve in stroke:
            if curve:
                wide, high, start, end = curve
                turns = [math.radians(start + (end - start) * i / 24) for i in range(25)]
                points += [place(x + wide * math.cos(t), y + high * math.sin(t)) for t in turns]
            else:
                points.append(place(x, y))
        lines += [(a, b) for a, b in zip(points, points[1:]) if a != b]
    dots = [place(x, y) for x, y in dots]
    walls = list(zip(HOUSE, HOUSE[1:] + HOUSE[:1]))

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
            px, py = x + 0.5, y + 0.5
            # Inside when a line to the left crosses the walls an odd number of times.
            crossed = [
                a[0] + (py - a[1]) * (b[0] - a[0]) / (b[1] - a[1]) < px
                for a, b in walls
                if (a[1] > py) != (b[1] > py)
            ]
            edge = min(far(px, py, a, b) for a, b in walls)
            color = mix(GREEN, CREAM, edge if sum(crossed) % 2 else -edge)
            if 45 < px < 135 and 72 < py < 156:  # the letter is only here
                color = mix(color, GREEN, 7.5 - min(far(px, py, a, b) for a, b in lines))
                color = mix(color, AMBER, 4.6 - min(math.hypot(px - a, py - b) for a, b in dots))
            rows += bytes(color)

    def part(kind, data):
        check = zlib.crc32(kind + data)
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", check)

    return (
        b"\x89PNG\r\n\x1a\n"
        + part(b"IHDR", struct.pack(">2I5B", SIZE, SIZE, 8, 2, 0, 0, 0))
        + part(b"IDAT", zlib.compress(bytes(rows), 9))
        + part(b"IEND", b"")
    )
