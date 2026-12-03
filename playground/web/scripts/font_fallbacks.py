# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
# Prints the metric overrides for the "… Fallback" faces in src/theme/tokens.css. Rerun when a
# web font changes:  uv run --no-project --with fonttools --with brotli python scripts/font_fallbacks.py
"""Fallback @font-face metrics so a system font takes the same space as each web font.

size-adjust = the web font's average glyph width / the fallback's, weighted by English letter
frequency (the approach of capsize/fontaine); the vertical overrides are the web font's own
ascent/descent/line gap, divided by size-adjust because the overrides apply after it.
"""

from pathlib import Path

from fontTools.ttLib import TTFont

FREQ = {  # relative frequency of characters in English UI text (letters + space), approx.
    " ": 18.0,
    "e": 10.2,
    "t": 7.5,
    "a": 6.7,
    "o": 6.3,
    "i": 5.7,
    "n": 5.7,
    "s": 5.3,
    "h": 5.0,
    "r": 5.0,
    "d": 3.5,
    "l": 3.3,
    "c": 2.3,
    "u": 2.3,
    "m": 2.0,
    "w": 2.0,
    "f": 1.8,
    "g": 1.7,
    "y": 1.7,
    "p": 1.6,
    "b": 1.3,
    "v": 0.8,
    "k": 0.6,
    "j": 0.1,
    "x": 0.1,
    "q": 0.1,
    "z": 0.1,
}


def avg_width(path):
    f = TTFont(path)
    upm = f["head"].unitsPerEm
    cmap, hmtx = f.getBestCmap(), f["hmtx"]
    total = sum(w * hmtx[cmap[ord(c)]][0] for c, w in FREQ.items()) / sum(FREQ.values())
    return total / upm, f


def vertical(f):
    upm = f["head"].unitsPerEm
    hhea = f["hhea"]
    return hhea.ascent / upm, -hhea.descent / upm, hhea.lineGap / upm


def face(target, fallback):
    tw, tf = avg_width(target)
    fw, _ = avg_width(fallback)
    adj = tw / fw
    a, d, g = vertical(tf)
    return adj, a / adj, d / adj, g / adj


F = str(Path(__file__).resolve().parent.parent / "src" / "theme" / "fonts") + "/"
S = "/System/Library/Fonts/Supplemental/"  # macOS Arial / Courier New
for name, target, fallback in [
    ("Poppins 400", F + "poppins-latin-400-normal.woff2", S + "Arial.ttf"),
    ("Poppins 500", F + "poppins-latin-500-normal.woff2", S + "Arial.ttf"),
    ("Poppins 600", F + "poppins-latin-600-normal.woff2", S + "Arial Bold.ttf"),
    ("Poppins 700", F + "poppins-latin-700-normal.woff2", S + "Arial Bold.ttf"),
    ("Inter Tight 700", F + "inter-tight-latin-700-normal.woff2", S + "Arial Bold.ttf"),
    ("JetBrains Mono 400", F + "jetbrains-mono-latin-400-normal.woff2", S + "Courier New.ttf"),
    ("JetBrains Mono 600", F + "jetbrains-mono-latin-600-normal.woff2", S + "Courier New Bold.ttf"),
]:
    adj, a, d, g = face(target, fallback)
    print(
        f"{name:20} size-adjust: {adj * 100:.2f}%; ascent-override: {a * 100:.2f}%; descent-override: {d * 100:.2f}%; line-gap-override: {g * 100:.2f}%;"
    )
