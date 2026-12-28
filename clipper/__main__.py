"""Allow invoking clipper via `python3 -m clipper`."""

import sys

from clipper.cli import main

if __name__ == "__main__":
    sys.exit(main())
