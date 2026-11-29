import pytest
from fontTools.ttLib import TTFont

from accio import fonts_dir

FONT_FILES = ["Manrope-Regular.ttf", "Manrope-Bold.ttf", "Manrope-Oblique.ttf"]


@pytest.mark.parametrize("name", FONT_FILES)
def test_bundled_font_has_the_characters_the_resume_needs(name):
    cmap = TTFont(str(fonts_dir() / name)).getBestCmap()
    for ch in "•→—–’‘“”é&|":
        assert ord(ch) in cmap, ch


@pytest.mark.parametrize("name,style", [("Manrope-Regular.ttf", "Regular"), ("Manrope-Bold.ttf", "Bold"), ("Manrope-Oblique.ttf", "Oblique")])
def test_bundled_font_is_named_for_its_style(name, style):
    names = TTFont(str(fonts_dir() / name))["name"]
    assert names.getDebugName(1) == "Manrope"
    assert names.getDebugName(4) == f"Manrope {style}"


def test_licence_ships_with_the_fonts():
    assert "SIL Open Font License" in (fonts_dir() / "OFL.txt").read_text()


def test_oblique_is_slanted_relative_to_regular():
    regular = TTFont(str(fonts_dir() / "Manrope-Regular.ttf"))["glyf"]["l"]
    oblique = TTFont(str(fonts_dir() / "Manrope-Oblique.ttf"))["glyf"]["l"]
    assert oblique.xMax > regular.xMax


def test_bold_is_heavier_than_regular():
    regular = TTFont(str(fonts_dir() / "Manrope-Regular.ttf"))
    bold = TTFont(str(fonts_dir() / "Manrope-Bold.ttf"))
    assert bold["OS/2"].usWeightClass == 700 and regular["OS/2"].usWeightClass == 400


@pytest.mark.parametrize("name", FONT_FILES)
def test_every_glyph_side_bearing_matches_its_outline(name):
    """A sheared outline with a stale side bearing is drawn shifted (uneven gaps before commas)."""
    font = TTFont(str(fonts_dir() / name))
    glyf, hmtx = font["glyf"], font["hmtx"]
    wrong = [g for g in glyf.keys() if glyf[g].numberOfContours != 0 and hmtx[g][1] != glyf[g].xMin]
    assert wrong == []
