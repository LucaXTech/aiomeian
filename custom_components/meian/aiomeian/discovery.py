"""Ricerca delle centrali sulla rete locale.

Nessuna delle librerie esistenti la fa: si configura tutto a mano con l'IP.
La centrale non risponde a broadcast, quindi si prova la porta 18034 su tutta
la subnet — con centinaia di tentativi in parallelo ci vogliono pochi secondi.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import socket

from .const import DEFAULT_PORT


def local_networks(prefix: int = 24) -> list[ipaddress.IPv4Network]:
    """Subnet degli indirizzi IPv4 locali, rotta di default inclusa."""
    addresses: set[str] = set()
    with contextlib.suppress(OSError):
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addresses.add(info[4][0])
    with contextlib.suppress(OSError):
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("8.8.8.8", 80))   # non invia nulla: serve solo la rotta
        addresses.add(probe.getsockname()[0])
        probe.close()

    networks: list[ipaddress.IPv4Network] = []
    for address in sorted(addresses):
        if address.startswith("127."):
            continue
        network = ipaddress.ip_network(f"{address}/{prefix}", strict=False)
        if network not in networks:
            networks.append(network)
    return networks


async def _is_open(host: str, port: int, timeout: float) -> bool:
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout
        )
    except (TimeoutError, OSError):
        return False
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()
    return True


async def discover(
    networks: list[ipaddress.IPv4Network] | None = None,
    *,
    port: int = DEFAULT_PORT,
    timeout: float = 0.5,
    concurrency: int = 256,
) -> list[str]:
    """Ritorna gli IP che hanno la porta della centrale aperta."""
    networks = networks or local_networks()
    hosts = [str(ip) for net in networks for ip in net.hosts()]
    semaphore = asyncio.Semaphore(concurrency)
    found: list[str] = []

    async def check(host: str) -> None:
        async with semaphore:
            if await _is_open(host, port, timeout):
                found.append(host)

    await asyncio.gather(*(check(host) for host in hosts))
    return sorted(found, key=lambda h: tuple(int(p) for p in h.split(".")))
