"""Compatibility entry point for the Astroneer actor inventory."""

from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astro_gui.world import actors

if __name__ == "__main__":
    actors.main()
else:
    sys.modules[__name__] = actors
