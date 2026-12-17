"""Write DataGram's deterministic synthetic sample files to a folder (default examples/datagram)."""
from __future__ import annotations

import argparse
from pathlib import Path

from dragdata.datagram.samples import generate


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="examples/datagram")
    out = generate(Path(ap.parse_args().out))
    print(f"wrote synthetic demo files to {out}")


if __name__ == "__main__":
    main()
