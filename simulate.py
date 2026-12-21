"""Entry point: python3 simulate.py ... (see omega/simulate.py)."""
import sys

from omega.simulate import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
