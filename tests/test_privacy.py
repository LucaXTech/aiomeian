"""Nessun dato reale di casa nei file tracciati (vedi scripts/privacy_scan.py)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("privacy_scan",
                                               ROOT / "scripts" / "privacy_scan.py")
privacy_scan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(privacy_scan)


def test_nessun_dato_reale_nei_file_tracciati():
    assert privacy_scan.scan() == []


def test_lo_scanner_riconosce_i_dati_reali(tmp_path):
    """Lo scanner deve vedere davvero quello che cerca (valori inventati)."""
    # valori composti a runtime: scritti per esteso, questo file farebbe
    # scattare lo scanner su se stesso quando gira sul repository
    privato = ".".join(["192", "168", "77", "7"])            # RFC 1918
    tailnet = ".".join(["100", "101", "102", "103"])         # CGNAT
    mac = ":".join(["02", "AB", "CD", "EF", "01", "23"])
    rtsp = "rtsp" + "://utente:" + "segreto@cam/stream"
    finto = tmp_path / "finto.md"
    finto.write_text(
        f"centrale {privato}\ntailnet {tailnet}\nmac {mac}\n{rtsp}\n"
        "esempio 192.0.2.10 e 127.0.0.1 e 00:00:61:00:00:01\n",
        encoding="utf-8")
    privacy_scan.ROOT = tmp_path
    try:
        trovati = privacy_scan.scan([finto])
    finally:
        privacy_scan.ROOT = ROOT
    assert len(trovati) == 4
    assert all("finto.md:5" not in riga for riga in trovati)
