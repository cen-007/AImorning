"""Allow running via `python -m aimorning`."""

import sys

from aimorning.cli import main

if __name__ == "__main__":
    sys.exit(main())
