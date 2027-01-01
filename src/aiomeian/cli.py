"""Riga di comando: `python -m aiomeian <comando>`.

    python -m aiomeian discover
    python -m aiomeian info     --host 192.0.2.10
    python -m aiomeian zones    --host 192.0.2.10 --wireless
    python -m aiomeian log      --host 192.0.2.10 --limit 20
    python -m aiomeian watch    --host 192.0.2.10 --user admin --password ...
    python -m aiomeian monitor  --host 192.0.2.10      # ripiego: rilegge le zone
    python -m aiomeian dump     --host 192.0.2.10 --command GetSensor
    python -m aiomeian capabilities --host 192.0.2.10

Solo lettura: inserimento, disinserimento ed esclusione zone si fanno dalla
libreria, non da qui. Un comando che disinserisce un antifurto non deve essere
a una battitura di distanza in un terminale aperto. Il client della CLI usa la
politica di accesso di sola lettura: anche un comando scritto male non arriva
sul filo se non e' una lettura del catalogo.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from datetime import datetime

from . import commands as cmd
from .access import AccessPolicy
from .client import MeianClient
from .const import DEFAULT_PORT, ZoneFlag
from .discovery import discover
from .errors import MeianError
from .panel import Panel


async def run(args: argparse.Namespace) -> int:
    if args.command == "discover":
        hosts = await discover(timeout=args.timeout)
        if not hosts:
            print("Nessuna centrale trovata sulla porta", args.port)
            return 1
        for host in hosts:
            print(f"trovata: {host}:{args.port}")
            async with MeianClient(host, args.port) as client:
                info = await Panel(client).info()
                print(f"   nome {info.get('Name')}   MAC {info.get('Mac')}")
        return 0

    async with MeianClient(
        args.host, args.port, timeout=args.timeout,
        uid=args.user, password=args.password,
        keep_raw=(args.command == "dump"),
        # sola lettura sempre; i comandi con dati personali solo se chiesti
        policy=AccessPolicy.read_only(sensitive_reads=args.include_config),
    ) as client:
        panel = Panel(client)

        if args.command == "info":
            info = await panel.info()
            status = await panel.status()
            print(f"centrale : {info.get('Name')}")
            print(f"MAC      : {info.get('Mac')}")
            print(f"IP       : {info.get('Ip')}  gateway {info.get('Gate')}")
            print(f"stato    : {status.name}")

        elif args.command == "zones":
            zones = await panel.zones()
            if args.wireless:
                zones = await panel.wireless_status(zones)
            for zone in zones:
                if zone.wireless is True:
                    extra = "  radio" + (f" [{zone.rf_code}]" if zone.rf_code else "")
                    if zone.low_battery:
                        extra += "  BATTERIA SCARICA"
                    if zone.lost:
                        extra += "  NON RISPONDE"
                elif zone.wireless is False:
                    extra = "  cablata"
                else:
                    extra = f"  ? {zone.wireless_detail}" if zone.wireless_detail else ""
                print(f"{zone}{extra}")
            radio = sum(1 for z in zones if z.wireless is True)
            print(f"\n{len(zones)} zone configurate"
                  + (f": {radio} radio, {len(zones) - radio} cablate"
                     if args.wireless else ""))

        elif args.command == "log":
            for event in await panel.log(limit=args.limit):
                print(event)

        elif args.command == "watch":
            print("in ascolto degli eventi (Ctrl+C per uscire)...")
            print("la centrale li manda da sola quando succede qualcosa: "
                  "niente output = niente eventi")
            panel.on_event(lambda event: print(
                f"{datetime.now():%H:%M:%S}  {event}"))
            # Niente sottoscrizione esplicita (/Root/Pair/Push): non serve, la
            # centrale manda gli eventi a chiunque sia connesso, e registrare un
            # destinatario e' una scrittura di configurazione.
            await asyncio.Event().wait()

        elif args.command == "monitor":
            print(f"controllo le zone ogni {args.interval:g}s (Ctrl+C per uscire)...")
            print("nota: un'apertura piu' breve dell'intervallo non viene vista")

            def cambiato(zone, prima):
                acceso = [f.name.lower() for f in ZoneFlag if zone.flags & f and not prima & f]
                spento = [f.name.lower() for f in ZoneFlag if prima & f and not zone.flags & f]
                stamp = datetime.now().strftime("%H:%M:%S")
                variazione = " ".join(["+" + f for f in acceso] + ["-" + f for f in spento])
                print(f"{stamp}  zona {zone.number} {zone.name or ''}: {variazione}")

            def intoppo(err, attesa):
                stamp = datetime.now().strftime("%H:%M:%S")
                print(f"{stamp}  centrale muta ({err}); riprovo tra {attesa:g}s")

            await panel.watch_changes(cambiato, interval=args.interval,
                                      on_problem=intoppo)

        elif args.command == "dump":
            for name in args.command_name or []:
                if name not in cmd.READ:
                    # Prima si costruiva /Root/Host/<nome> per qualunque nome: con
                    # "SetAlarmStatus" partiva una scrittura. Ora solo il catalogo.
                    print(f"--- {name}: non e' una lettura del catalogo, salto")
                    continue
                if name == "GetWlsStatus":
                    fields = {"Num": f"S32,0,0|{args.zone or 1}", "Bat": None,
                              "Tamp": None, "Status": None, "Err": None}
                else:
                    fields = dict(cmd.READ[name].fields)
                path = cmd.READ[name].path
                try:
                    await client.raw_request(path, fields)
                except MeianError as err:
                    print(f"--- {name}: {err}")
                print(f"--- {name} (XML grezzo)\n{client.last_raw}\n")

        elif args.command == "capabilities":
            for name, command in sorted(cmd.READ.items()):
                if command.args:
                    print(f"{name:<18} salto: richiede argomenti")
                    continue
                if command.sensitive and not args.include_config:
                    print(f"{name:<18} salto: dati personali (--include-config)")
                    continue
                try:
                    if command.paginated:
                        data = await client.request_list(name, max_items=8)
                        esito = f"OK, {len(data)} elementi" if data else "risposta vuota"
                        print(f"{name:<18} {esito}")
                    else:
                        await client.request(name)
                        print(f"{name:<18} OK")
                except MeianError as err:
                    print(f"{name:<18} {err}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aiomeian", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["discover", "info", "zones", "log",
                                            "watch", "monitor", "dump",
                                            "capabilities"],
                        help="discover: cerca centrali sulla LAN; info: stato e "
                             "anagrafica; zones: elenco zone (--wireless per "
                             "radio/filo); log: ultimi eventi; watch: ascolta i "
                             "push; monitor: rilegge le zone a intervalli; dump: "
                             "XML grezzo di un comando; capabilities: prova quali "
                             "comandi risponde la centrale")
    parser.add_argument("--host", help="IP o hostname della centrale (non serve "
                                       "per 'discover')")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT,
                        help=f"porta TCP della centrale (default {DEFAULT_PORT})")
    parser.add_argument("--timeout", type=float, default=10.0,
                        help="timeout in secondi per connessione e risposta "
                             "(default 10)")
    parser.add_argument("--limit", type=int, default=32,
                        help="numero massimo di eventi da mostrare (log, "
                             "default 32)")
    parser.add_argument("--interval", type=float, default=1.0,
                        help="secondi tra un controllo e l'altro (monitor)")
    parser.add_argument("--wireless", action="store_true",
                        help="in 'zones', interroga anche stato radio/filo, "
                             "batteria e perdita segnale")
    parser.add_argument("--include-config", action="store_true",
                        help="in 'capabilities' e 'dump', ammette anche i comandi "
                             "che espongono dati personali (telefoni, e-mail, ...)")
    parser.add_argument("--user", help="utente dell'app Guard IP (per il login)")
    parser.add_argument("--password", help="password dell'app Guard IP")
    parser.add_argument("--command-name", "--command", dest="command_name",
                        action="append",
                        help="comando da mostrare in XML grezzo (ripetibile)")
    parser.add_argument("--zone", type=int, help="numero zona per GetWlsStatus")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="log di debug del protocollo su stderr")
    args = parser.parse_args(argv)

    if args.command != "discover" and not args.host:
        parser.error("serve --host (oppure usa 'discover')")
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING)
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
