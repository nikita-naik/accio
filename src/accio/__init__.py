from pathlib import Path


def fonts_dir() -> Path:
    """Folder holding the bundled Manrope fonts and their licence."""
    return Path(__file__).parent / "fonts"
