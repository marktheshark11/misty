"""Play one of the experiment's idle animations, to judge and tune it without the panel.

    python scripts/run_idle.py working
    python scripts/run_idle.py sleeping --seed 7
"""
import argparse
import json
import sys
import time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "misty-python-sdk"))
from misty_app.behaviours.experiment_config import load_experiment_config
from misty_app.behaviours.idle import IdleAnimator, VARIANTS
from misty_app.config import DATA_DIR, MISTY_IP
from misty_app.robot import MistyRobot


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("variant", choices=VARIANTS)
    parser.add_argument("--seed", type=int, default=None, help="repeat the same sequence of movements")
    args = parser.parse_args()
    try:
        settings = json.loads((DATA_DIR / "ui_config.json").read_text()).get("experiment")
    except (OSError, ValueError):
        settings = None
    config, problems = load_experiment_config(settings)
    for problem in problems:
        print(f"experiment settings ignored: {problem}")
    animation = IdleAnimator(MistyRobot(MISTY_IP), args.variant, config.idle, args.seed)
    animation.start()
    print(f"Playing '{args.variant}'. Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        animation.stop()


if __name__ == "__main__":
    main()
