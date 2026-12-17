"""Allow ``python -m polyconvert.gui``."""

import sys

from polyconvert.gui.app import main

if __name__ == "__main__":
    sys.exit(main())
