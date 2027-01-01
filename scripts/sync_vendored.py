"""Riallinea (o controlla) la copia di aiomeian dentro l'integrazione.

L'integrazione Home Assistant include una copia della libreria in
`custom_components/meian/aiomeian/` per installarsi senza PyPI. La fonte di
verita' e' `src/aiomeian`: questo script copia i moduli e il marcatore
`py.typed`, e rimuove dalla copia quello che nella fonte non c'e' piu'.

    python scripts/sync_vendored.py          # riallinea
    python scripts/sync_vendored.py --check  # esce con 1 se divergono (CI)

Solo libreria standard, nessuna rete.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "aiomeian"
VENDOR = ROOT / "custom_components" / "meian" / "aiomeian"
#: cosa fa parte della libreria spedita: moduli Python e il marcatore PEP 561
PATTERNS = ("*.py", "py.typed")


def _files(folder: Path) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    for pattern in PATTERNS:
        for path in folder.glob(pattern):
            found[path.name] = path.read_bytes()
    return found


def differences() -> list[str]:
    src, vendor = _files(SRC), _files(VENDOR)
    out = [f"manca nella copia: {n}" for n in sorted(set(src) - set(vendor))]
    out += [f"di troppo nella copia: {n}" for n in sorted(set(vendor) - set(src))]
    out += [f"diverso: {n}" for n in sorted(set(src) & set(vendor)) if src[n] != vendor[n]]
    return out


def sync() -> None:
    src = _files(SRC)
    for name in set(_files(VENDOR)) - set(src):
        (VENDOR / name).unlink()
    for name in src:
        shutil.copyfile(SRC / name, VENDOR / name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true",
                        help="non scrive: segnala le differenze ed esce con 1")
    args = parser.parse_args(argv)
    if args.check:
        diff = differences()
        for line in diff:
            print(line)
        return 1 if diff else 0
    sync()
    return 0


if __name__ == "__main__":
    sys.exit(main())
