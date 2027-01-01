"""aiomeian — libreria asincrona per le centrali Meian / iAlarm / Antifurto365.

    import asyncio
    from aiomeian import MeianClient, Panel

    async def main():
        async with MeianClient("192.0.2.10") as client:
            panel = Panel(client)
            print(await panel.status())
            for zone in await panel.zones():
                print(zone)

    asyncio.run(main())
"""

from .access import AccessPolicy, Operation
from .client import MeianClient
from .const import CID_EVENT_KEYS, CID_EVENTS, DEFAULT_PORT, PanelStatus, ZoneFlag
from .discovery import discover
from .errors import (
    CommandRejected,
    ConnectionLost,
    MeianError,
    MeianTimeout,
    OperationDenied,
    WriteOutcomeUnknown,
)
from .panel import Event, Panel, Switch, Zone
from .protocol import ProtocolError

__version__ = "0.2.0"

__all__ = [
    "AccessPolicy",
    "CID_EVENT_KEYS",
    "CID_EVENTS",
    "CommandRejected",
    "ConnectionLost",
    "DEFAULT_PORT",
    "Event",
    "MeianClient",
    "MeianError",
    "MeianTimeout",
    "Operation",
    "OperationDenied",
    "Panel",
    "PanelStatus",
    "ProtocolError",
    "Switch",
    "Zone",
    "WriteOutcomeUnknown",
    "ZoneFlag",
    "discover",
]
