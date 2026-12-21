"""Entry point: python3 watchdog.py ... (see omega/watchdog.py)."""
import sys

from omega.watchdog import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
