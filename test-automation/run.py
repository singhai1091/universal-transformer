#!/usr/bin/env python3
"""Entry point for Parley test automation.

    python test-automation/run.py run [IDS | industry]   run the use-case library (engine suite)
    python test-automation/run.py update [IDS]           refresh expected outputs (review the diff!)
    python test-automation/run.py report                 regenerate reports/COVERAGE.md and the client PDF / Word
    python test-automation/run.py test [pytest args]     run every automated suite with pytest
    python test-automation/run.py formats run|update|report   the format catalogue (one folder per format)
"""
import subprocess
import sys
from pathlib import Path

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))


def main(argv: list[str]) -> int:
    if argv and argv[0] == "test":
        return subprocess.call([sys.executable, "-m", "pytest", str(HOME / "suites"), *argv[1:]], cwd=HOME.parent)
    if argv and argv[0] == "formats":
        from framework.formats import main as formats_main
        return formats_main(argv[1:])
    from framework.usecases import main as usecases_main
    return usecases_main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
