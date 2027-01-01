"""Controllo di privacy sui file tracciati da git: niente dati reali di casa.

Cerca nei file del repository (solo quelli tracciati, al commit corrente):
- indirizzi IPv4 privati (RFC 1918) e CGNAT/tailnet (100.64.0.0/10);
- indirizzi MAC che non siano quelli finti dichiarati qui sotto;
- URL RTSP con credenziali, chiavi private, token evidenti.

Gli indirizzi per esempi e test sono quelli di documentazione (RFC 5737:
192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24) e il loopback.

    python scripts/privacy_scan.py     # esce con 1 e stampa file:riga se trova qualcosa

Solo libreria standard. Controlla solo i file tracciati correnti: la storia Git,
i log e le pull request richiedono un audit separato.
"""

from __future__ import annotations

import ipaddress
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: MAC finti usati da test, emulatore e documentazione. Nient'altro.
SYNTHETIC_MACS = frozenset({"00:00:61:00:00:01", "00:00:61:00:00:99",
                            "00:11:22:33:44:55"})
#: file binari o generati da non leggere come testo
SKIP_SUFFIXES = (".png", ".jpg", ".ico", ".gz", ".zip")

_IPV4 = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")
_MAC = re.compile(r"(?<![0-9A-Fa-f:])([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})(?![0-9A-Fa-f:])")
_SECRETS = [
    (re.compile(r"rtsp://[^/\s:@]+:[^/\s@]+@"), "URL RTSP con credenziali"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "chiave privata"),
    (re.compile(r"\btskey-[A-Za-z0-9-]{10,}"), "chiave Tailscale"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"), "token GitHub"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
     "token JWT"),
    (re.compile(r"\bhttps?://[^/\s:@]+:[^/\s@]+@"), "URL HTTP con credenziali"),
]
_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def _tracked() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True,
                         capture_output=True).stdout
    return [ROOT / name for name in out.decode().split("\0") if name]


def _bad_ip(text: str) -> bool:
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    if ip in _CGNAT:
        return True
    documentation = any(ip in ipaddress.ip_network(n) for n in
                        ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24"))
    return ip.is_private and not (ip.is_loopback or ip.is_unspecified or documentation)


def scan(files: list[Path] | None = None) -> list[str]:
    problems: list[str] = []
    for path in files if files is not None else _tracked():
        if path.suffix in SKIP_SUFFIXES or not path.is_file():
            continue
        if path.resolve() == Path(__file__).resolve():
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        rel = path.relative_to(ROOT)
        for number, line in enumerate(lines, start=1):
            for match in _IPV4.finditer(line):
                if _bad_ip(match.group(1)):
                    problems.append(f"{rel}:{number}: indirizzo privato")
            for match in _MAC.finditer(line):
                if match.group(1).upper() not in {m.upper() for m in SYNTHETIC_MACS}:
                    problems.append(f"{rel}:{number}: indirizzo MAC non sintetico")
            for pattern, what in _SECRETS:
                if pattern.search(line):
                    problems.append(f"{rel}:{number}: {what}")
    return problems


def main() -> int:
    problems = scan()
    # si stampa dove, mai il valore trovato: l'output finisce nei log della CI
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
