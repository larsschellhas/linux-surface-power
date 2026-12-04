"""Has this device's blob a dGPU limit (`0B7B5350/201`)? The installers ask this: only then they install the clock helper of the
dGPU stand-in, the only user of which is that output (spec dgpu-standin-service 8). The blob decides, not the GPU that happens to
be there: on a Surface Book the base can be detached while installing.

`python3 -m surface_power.tools.dgpu_output [--blob FILE]`. Exit 0: yes, 1: no, 2: the blob cannot be read.
"""
import argparse
import sys

from ..daemon import DGPU
from ..engine.graph import build_graph
from ..loader.source import load


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--blob", help="blob file (default: the UEFI variable)")
    args = ap.parse_args(argv)
    try:
        # the controller variant changes the controllers' arithmetic, not which outputs a blob has
        outputs = build_graph(load(args.blob).parsed, "direct").outputs
    except Exception as e:                       # whatever stops the loader: the caller must not take it for "no"
        print(f"cannot read the blob: {e}", file=sys.stderr)
        return 2
    print(f"dGPU limit in the blob: {'yes' if DGPU in outputs else 'no'}")
    return 0 if DGPU in outputs else 1


if __name__ == "__main__":
    sys.exit(main())
