#!/usr/bin/env python3
"""
D-PPG Manager - Vasoquant 1000
Gerenciamento de exames, laudos e pacientes para fotopletismografia digital.
"""

import sys
import os

# Ensure src/ is importable
sys.path.insert(0, os.path.dirname(__file__))



def main():
    if "--self-test" in sys.argv[1:]:
        # Never let an error reach the packaged app's error dialog: a build
        # machine has nobody to click it. os._exit also skips any cleanup that
        # could block.
        try:
            from src.selftest import run
            extra = [a for a in sys.argv[1:] if a != "--self-test"]
            code = run(extra[0] if extra else None)
        except BaseException:
            code = 1
        os._exit(code)

    from src.gui.app import DPPGManagerApp
    app = DPPGManagerApp()
    app.run()


if __name__ == "__main__":
    main()
