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
        from src.selftest import run
        sys.exit(run())

    from src.gui.app import DPPGManagerApp
    app = DPPGManagerApp()
    app.run()


if __name__ == "__main__":
    main()
