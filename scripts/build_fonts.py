"""Regenerate the bundled Manrope fonts in src/accio/fonts/.

Manrope (SIL Open Font License) ships as one variable font with no italic.
This script makes the three static files the resume layout uses:

  Manrope-Regular.ttf   weight 400
  Manrope-Bold.ttf      weight 700
  Manrope-Oblique.ttf   weight 400 sheared by 11 degrees, for dates

Usage:
    python scripts/build_fonts.py            # downloads the variable font
    python scripts/build_fonts.py SOURCE.ttf # uses a local copy
"""
from __future__ import annotations

import math
import sys
import tempfile
import urllib.request
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

SOURCE_URL = "https://github.com/google/fonts/raw/main/ofl/manrope/Manrope%5Bwght%5D.ttf"
OUTPUT_DIR = Path(__file__).resolve().parent.parent / "src" / "accio" / "fonts"
SLANT_DEGREES = 11


def _rename(font: TTFont, style: str) -> None:
    names = font["name"]
    postscript = f"Manrope-{style}"
    for record in list(names.names):
        if record.nameID in (1, 16):
            names.setName("Manrope", record.nameID, record.platformID, record.platEncID, record.langID)
        elif record.nameID in (2, 17):
            names.setName(style, record.nameID, record.platformID, record.platEncID, record.langID)
        elif record.nameID == 3:
            names.setName(f"accio;{postscript}", 3, record.platformID, record.platEncID, record.langID)
        elif record.nameID == 4:
            names.setName(f"Manrope {style}", 4, record.platformID, record.platEncID, record.langID)
        elif record.nameID == 6:
            names.setName(postscript, 6, record.platformID, record.platEncID, record.langID)


def _instance(source: Path, weight: int) -> TTFont:
    font = instancer.instantiateVariableFont(TTFont(str(source)), {"wght": weight})
    font["OS/2"].usWeightClass = weight
    return font


def _shear(font: TTFont, degrees: float) -> None:
    slant = math.tan(math.radians(degrees))
    glyf = font["glyf"]
    for glyph_name in glyf.keys():
        glyph = glyf[glyph_name]
        if glyph.isComposite():
            for component in glyph.components:
                component.x += round(component.y * slant)
        elif glyph.numberOfContours > 0:
            coordinates = glyph.coordinates
            for index, (x, y) in enumerate(coordinates):
                coordinates[index] = (round(x + y * slant), y)
    # Bounds: simple glyphs first, then composites (twice, for composites built
    # from composites), since a composite's bounds come from its components.
    names = list(glyf.keys())
    for glyph_name in names:
        if not glyf[glyph_name].isComposite():
            glyf[glyph_name].recalcBounds(glyf)
    for _pass in range(2):
        for glyph_name in names:
            if glyf[glyph_name].isComposite():
                glyf[glyph_name].recalcBounds(glyf)
    # The side bearing must follow the sheared outline, or the glyph is drawn
    # shifted and spacing goes uneven (most visibly before commas).
    for glyph_name in names:
        glyph = glyf[glyph_name]
        if glyph.numberOfContours != 0:
            advance, _old_bearing = font["hmtx"][glyph_name]
            font["hmtx"][glyph_name] = (advance, glyph.xMin)
    font["post"].italicAngle = -degrees


def build(source: Path) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for style, weight in (("Regular", 400), ("Bold", 700)):
        font = _instance(source, weight)
        _rename(font, style)
        font.save(str(OUTPUT_DIR / f"Manrope-{style}.ttf"))
    oblique = _instance(source, 400)
    _shear(oblique, SLANT_DEGREES)
    _rename(oblique, "Oblique")
    oblique.save(str(OUTPUT_DIR / "Manrope-Oblique.ttf"))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        build(Path(sys.argv[1]))
    else:
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "Manrope-variable.ttf"
            urllib.request.urlretrieve(SOURCE_URL, target)
            build(target)
    print(f"Fonts written to {OUTPUT_DIR}")
