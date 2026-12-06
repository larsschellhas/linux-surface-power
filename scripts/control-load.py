#!/usr/bin/env python3
"""Load for the control run before the beta (docs/beta.md): CPU always, the NVIDIA GPU where the device's blob has a dGPU limit.

Usage, without sudo, while the daemon controls: python3 scripts/control-load.py [--minutes 10]
Details: src/surface_power/tools/control_load.py.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from surface_power.tools import control_load  # noqa: E402

if __name__ == "__main__":
    sys.exit(control_load.main())
