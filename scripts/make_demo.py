#!/usr/bin/env python3
"""Make docs/demo.gif, the README's animated demo, from the real output of
the deoptfuscator command on the 2buntu fixture: an obfuscated method, the
deobfuscation, the same method after it, and a recorded name.

Each command shown is run (python -m deopt, from this checkout) in a
temporary copy of the fixture; the output is drawn as printed. Two
changes are made for display only: the temporary directory is shown as
".", and lines wider than the terminal are cut with "…". `| head -4`
keeps the first four lines, as the shell would. A line starting with "#"
is a shell comment and is not run.

Needs redex-all (on PATH or $REDEX), Pillow, fontTools, and the fonts
JetBrains Mono, DejaVu Sans (Mono) and FreeFont (Debian/Ubuntu:
fonts-jetbrains-mono fonts-dejavu-core fonts-freefont-ttf), which between
them have every character of the obfuscated names.

Run: python3 scripts/make_demo.py [--out docs/demo.gif]
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile

from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "2buntu", "obfuscated.apk")

# First font with the glyph wins; the others cover the obfuscated names.
FONTS = ["JetBrains Mono", "DejaVu Sans Mono", "FreeMono", "DejaVu Sans",
         "FreeSans"]
SIZE = 13
COLS, ROWS = 100, 40
CELL_W, CELL_H = 8, 16
PAD, BAR = 16, 30

BG, BAR_BG = (13, 17, 23), (22, 27, 34)
FG, DIM = (201, 209, 217), (139, 148, 158)
CMD = (240, 246, 252)
COUNTER, NAME = (210, 153, 34), (86, 211, 100)
DOTS = [(255, 95, 86), (255, 189, 46), (39, 201, 63)]

# (command as shown, argv for `python -m deopt` or None for a comment,
#  clear the screen first, seconds to hold the output, colour rules)
SCENES = [
    ("deoptfuscator show app.apk m331",
     ["show", "app.apk", "m331"], True, 4.0, "counters"),
    ("deoptfuscator deobfuscate app.apk | head -4",
     ["deobfuscate", "app.apk"], True, 2.0, None),
    ("deoptfuscator show app_deobfuscated.apk m331",
     ["show", "app_deobfuscated.apk", "m331"], False, 3.0, None),
    (('deoptfuscator rename app.apk c75 com.twobuntu.db.ArticleHelper '
      '--note "SQLiteOpenHelper of the twobuntu database"'),
     ["rename", "app.apk", "c75", "com.twobuntu.db.ArticleHelper",
      "--note", "SQLiteOpenHelper of the twobuntu database"], False, 1.5,
     None),
    ("deoptfuscator show app_deobfuscated.apk m331",
     ["show", "app_deobfuscated.apk", "m331"], False, 2.5, "names"),
    ("# agents get the same tools over MCP: deoptfuscator mcp",
     None, False, 4.0, None),
]


def font_file(family):
    out = subprocess.run(["fc-match", "-f", "%{file}",
                          f"{family}:style=Regular"],
                         capture_output=True, text=True, check=True).stdout
    if family.replace(" ", "").lower() not in \
            os.path.basename(out).replace("-", "").lower():
        sys.exit(f"font {family!r} not found (fc-match gave {out})")
    return out


class Glyphs:
    def __init__(self):
        self.fonts = []
        for family in FONTS:
            path = font_file(family)
            self.fonts.append((ImageFont.truetype(path, SIZE),
                               set(TTFont(path).getBestCmap())))
        self.cache = {}

    def font(self, ch):
        if ch not in self.cache:
            self.cache[ch] = next(
                (f for f, cmap in self.fonts if ord(ch) in cmap), None)
            if self.cache[ch] is None:
                sys.exit(f"no font has U+{ord(ch):04X}")
        return self.cache[ch]


def run(argv, work, env):
    out = subprocess.run([sys.executable, "-m", "deopt", *argv], cwd=work,
                         env=env, capture_output=True, text=True, check=False)
    if out.returncode:
        sys.exit(f"deoptfuscator {' '.join(argv)} failed:\n{out.stderr}")
    return out.stdout.replace(work + os.sep, "./").rstrip("\n").split("\n")


def colour(line, rule):
    if rule == "counters" and ("# f390" in line or "# f391" in line):
        return COUNTER  # the counter fields of the opaque predicates
    if rule == "names" and "ArticleHelper" in line:
        return NAME
    return FG


def frame(lines, glyphs):
    """lines: [(text, colour)], the last ROWS of the screen."""
    w, h = 2 * PAD + COLS * CELL_W, BAR + 2 * PAD + ROWS * CELL_H
    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w, BAR], fill=BAR_BG)
    for i, c in enumerate(DOTS):
        x = PAD + i * 20
        d.ellipse([x, BAR // 2 - 6, x + 12, BAR // 2 + 6], fill=c)
    title = "deoptfuscator · tests/fixtures/2buntu (obfuscated)"
    d.text((w // 2, BAR // 2), title, font=glyphs.font("d"), fill=DIM,
           anchor="mm")
    for row, (text, fill) in enumerate(lines[-ROWS:]):
        if len(text) > COLS:
            text = text[:COLS - 1] + "…"
        y = BAR + PAD + row * CELL_H + CELL_H // 2
        for col, ch in enumerate(text):
            if ch != " ":
                d.text((PAD + col * CELL_W, y), ch, font=glyphs.font(ch),
                       fill=fill, anchor="lm")
    return img


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "demo.gif"))
    ap.add_argument("--fixture", default=FIXTURE)
    args = ap.parse_args()
    redex = os.environ.get("REDEX") or shutil.which("redex-all")
    if not redex:
        sys.exit("needs redex-all on PATH or in $REDEX")
    env = dict(os.environ, REDEX=redex,
               PYTHONPATH=os.path.join(ROOT, "src"))
    glyphs = Glyphs()

    frames, durations = [], []  # durations in ms

    def show(lines, ms):
        frames.append(frame(lines, glyphs))
        durations.append(ms)

    work = tempfile.mkdtemp(prefix="deopt-demo-")
    try:
        shutil.copyfile(args.fixture, os.path.join(work, "app.apk"))
        screen = []
        for shown, argv, clear, hold, rule in SCENES:
            if clear:
                screen = []
            # Type the command in a dozen steps, then print its output.
            step = max(4, len(shown) // 12)
            style = DIM if shown.startswith("#") else CMD
            for n in range(step, len(shown) + step, step):
                show(screen + [("$ " + shown[:n], style)], 50)
            screen.append(("$ " + shown, style))
            if argv is not None:
                out = run(argv, work, env)
                if "| head -4" in shown:
                    out = out[:4]
                screen += [(line, colour(line, rule)) for line in out]
            show(screen, int(hold * 1000))
    finally:
        shutil.rmtree(work)

    # One palette for every frame, so that the colours do not flicker.
    # Swatches keep the small window dots from being merged away.
    colours = [BG, BAR_BG, FG, DIM, CMD, COUNTER, NAME, *DOTS]
    sample = Image.new("RGB", (frames[0].width, frames[0].height * 2 + 40))
    sample.paste(frames[0], (0, 0))
    sample.paste(frames[-1], (0, frames[0].height))
    for i, c in enumerate(colours):
        sample.paste(c, (i * 40, 2 * frames[0].height,
                         (i + 1) * 40, 2 * frames[0].height + 40))
    palette = sample.quantize(colors=64, method=Image.Quantize.MEDIANCUT)
    images = [f.quantize(palette=palette, dither=Image.Dither.NONE)
              for f in frames]
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    images[0].save(args.out, save_all=True, append_images=images[1:],
                   duration=durations, loop=0, optimize=True, disposal=1)
    print(f"wrote {args.out}: {len(images)} frames, "
          f"{sum(durations) / 1000:.1f} s, "
          f"{os.path.getsize(args.out) // 1024} KiB")


if __name__ == "__main__":
    main()
