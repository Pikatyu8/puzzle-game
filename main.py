import os
import sys

if "--version" in sys.argv or "-V" in sys.argv:
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

from src.game import main

if __name__ == "__main__":
    main()