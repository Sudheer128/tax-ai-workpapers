"""CLI: python -m taxai.synthetic --pack demo --out data/synthetic/demo [--seed 1] [--fy 2025-26]"""
import argparse
import sys

from taxai.synthetic import PACKS, write_pack


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m taxai.synthetic", description="Generate synthetic tax documents")
    ap.add_argument("--pack", required=True, choices=PACKS + ("all",))
    ap.add_argument("--out", required=True, help="output directory")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--fy", default="2025-26")
    a = ap.parse_args(argv)
    packs = PACKS if a.pack == "all" else (a.pack,)
    for p in packs:
        out = a.out if len(packs) == 1 else f"{a.out}/{p}"
        paths = write_pack(p, out, seed=a.seed, fy=a.fy)
        print(f"{p}: wrote {len(paths)} files + truth.json to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
