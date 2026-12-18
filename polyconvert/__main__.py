"""Allow ``python -m polyconvert``."""

import sys

from polyconvert.cli.main import main

if __name__ == "__main__":
    sys.exit(main())
