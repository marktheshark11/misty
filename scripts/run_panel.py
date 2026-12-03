"""Run the local Misty control panel."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "misty-python-sdk"))
from misty_app.panel.server import main

if __name__ == "__main__":
    main()
