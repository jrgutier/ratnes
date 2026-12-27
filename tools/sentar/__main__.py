"""Run with python3 tools/sentar or python3 -m tools.sentar."""
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.sentar.cli import main

if __name__ == "__main__":
    sys.exit(main())
