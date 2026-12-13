"""Compatibility entry point for the Astroneer save parser."""

from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astro_gui.world import astro_save

if __name__ == "__main__":
    astro_save.main()
else:
    sys.modules[__name__] = astro_save
