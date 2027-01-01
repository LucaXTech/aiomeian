#!/usr/bin/env python3
"""
ialarm_probe.py - scopre e interroga centrali iAlarm / Meian (e OEM: Focus,
Emooluxr, Orion, ecc.) sulla rete locale, senza dipendenze esterne.

Uso tipico:
    python ialarm_probe.py                      # scansiona le subnet locali
    python ialarm_probe.py --host 192.0.2.10  # interroga una centrale nota
    python ialarm_probe.py --host 192.0.2.10 --full --dump out/

Protocollo (reverse engineering della community, vedi wildstray/meian-client):
    TCP porta 18034. Ogni messaggio e':
        b'@ieM' + %04d len + %04d seq + '0000' + payload + %04d trailer
    dove payload = XML XORato con una chiave fissa di 128 byte (indice i & 0x7f).
    Tipi di messaggio: '@ieM' richiesta/risposta, '@alA' push, '%maI' keepalive.
    I valori sono tipizzati: STR,n|..  S32,min,max|..  TYP,NAME|n  MAC,n|..
        IPA,n|..  DTA|yyyy.MM.dd.HH.mm.ss  BOL|T/F  PWD,n|..  ERR|nn
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import ipaddress
import json
import re
import socket
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

try:  # catalogo completo dei comandi di lettura (file a fianco, opzionale)
    from meian_commands import READ_COMMANDS as CATALOG
except ImportError:
    CATALOG = {}

DEFAULT_PORT = 18034

_KEY = bytes.fromhex(
    "0c384e4e62382d620e384e4e44382d300f382b382b0c5a6234384e304e4c372b"
    "10535a0c20432d171142444e58422c421157322a204036172056446262382b5f"
    "0c384e4e62382d620e385858082e232c0f382b382b0c5a62343830304e2e362b"
    "10545a0c3e432e1711384e625824371c1157324220402c17204c444e624c2e12"
)
assert len(_KEY) == 128

_TYPED = re.compile(
    r"^(?P<t>BOL|DTA|ERR|GBA|HMA|IPA|MAC|NEA|NUM|PWD|S32|STR|TYP)"
    r"(?:,[^|]*)?\|(?P<v>.*)$",
    re.S,
)

DEV_STATUS = {0: "ARMED_AWAY", 1: "DISARMED", 2: "ARMED_STAY", 3: "CANCEL", 4: "TRIGGERED"}

ZONE_FLAGS = {
    1 << 0: "in uso",
    1 << 1: "ALLARME",
    1 << 2: "bypass",
    1 << 3: "aperta/guasto",
    1 << 4: "batteria scarica",
    1 << 5: "persa",
}

# Codici Contact ID nel log eventi. Prefisso 1 = evento, 3 = ripristino/chiusura.
CID_EVENTS = {
    "1100": "emergenza medica", "1110": "incendio", "1120": "panico",
    "1121": "coercizione", "1130": "allarme intrusione", "1131": "allarme perimetrale",
    "1132": "allarme interno", "1133": "allarme 24h", "1134": "allarme ingresso/uscita",
    "1137": "manomissione (tamper)", "1301": "assenza rete elettrica",
    "1302": "batteria centrale scarica", "1350": "guasto comunicazione",
    "1381": "sensore radio non risponde", "1384": "batteria sensore scarica",
    "1401": "disinserito da utente", "3401": "inserito TOTALE da utente",
    "1441": "disinserito parziale", "3441": "inserito PARZIALE (stay)",
    "1570": "zona esclusa (bypass)", "3570": "esclusione zona rimossa",
    "1602": "test periodico", "1455": "inserimento fallito",
}

# ---------------------------------------------------------------- protocollo


def crypt(data: bytes) -> bytes:
    """XOR simmetrico con la chiave fissa (cifra e decifra)."""
    return bytes(b ^ _KEY[i & 0x7F] for i, b in enumerate(data))


def build_xml(path: str, fields: dict[str, str | None]) -> bytes:
    """/Root/Host/GetNet + {'Mac': None} -> <Root><Host><GetNet><Mac></Mac>..."""
    parts = path.strip("/").split("/")
    body = "".join(
        f"<{k}></{k}>" if v is None else f"<{k}>{v}</{k}>" for k, v in fields.items()
    )
    xml = body
    for tag in reversed(parts):
        xml = f"<{tag}>{xml}</{tag}>"
    return xml.encode("utf-8")


def hex_to_text(value: str) -> str:
    """GBA/NEA: stringa esadecimale di byte. Le centrali usano ASCII o GB2312/GBK
    (eredita' cinese); l'UTF-8 secco perde gli accenti, quindi si prova a cascata."""
    value = (value or "").strip()
    if not value:
        return ""
    try:
        raw = bytes.fromhex(value)
    except ValueError:
        return value
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc).strip()
        except (UnicodeDecodeError, LookupError):
            continue
    return value


def decode_value(raw):
    """'STR,16|Cucina' -> 'Cucina';  'S32,0,99|7' -> 7;  'GBA,16|494E47' -> 'ING'."""
    if not isinstance(raw, str):
        return raw
    m = _TYPED.match(raw.strip())
    if not m:
        return raw
    t, v = m.group("t"), m.group("v")
    if t in ("S32", "NUM", "TYP", "ERR"):
        try:
            return int(v)
        except ValueError:
            return v
    if t == "BOL":
        return v == "T"
    if t in ("GBA", "NEA"):
        return hex_to_text(v)
    return v


def xml_to_dict(elem: ET.Element):
    children = list(elem)
    if not children:
        return decode_value(elem.text or "")
    out: dict = {}
    for child in children:
        val = xml_to_dict(child)
        if child.tag in out:  # tag ripetuto -> lista
            if not isinstance(out[child.tag], list):
                out[child.tag] = [out[child.tag]]
            out[child.tag].append(val)
        else:
            out[child.tag] = val
    return out


class MeianError(Exception):
    pass


class MeianClient:
    """Client minimale del protocollo Meian/iAlarm: una connessione per comando."""

    def __init__(self, host: str, port: int = DEFAULT_PORT, timeout: float = 6.0):
        self.host, self.port, self.timeout = host, port, timeout
        self.sock: socket.socket | None = None
        self.seq = 0
        self.last_raw_xml = ""

    # -- connessione ------------------------------------------------------
    def connect(self) -> None:
        if self.sock:
            return
        self.sock = socket.create_connection((self.host, self.port), self.timeout)
        self.sock.settimeout(self.timeout)
        self.seq = 0

    def close(self) -> None:
        if self.sock:
            try:
                self.sock.close()
            finally:
                self.sock = None

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc):
        self.close()

    # -- I/O --------------------------------------------------------------
    def _recv_exactly(self, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise MeianError("connessione chiusa dalla centrale")
            buf += chunk
        return buf

    def _send(self, path: str, fields: dict) -> None:
        xml = build_xml(path, fields)
        self.seq += 1
        head = b"@ieM%04d%04d0000" % (len(xml), self.seq)
        self.sock.sendall(head + crypt(xml) + b"%04d" % self.seq)

    def _receive(self) -> dict:
        """Legge un messaggio completo usando la lunghezza dichiarata nell'header."""
        head = self._recv_exactly(16)
        msg_type = head[0:4]
        try:
            size = int(head[4:8])
        except ValueError as err:
            raise MeianError(f"header non valido: {head!r}") from err
        payload = self._recv_exactly(size)
        self._recv_exactly(4)  # trailer
        if msg_type not in (b"@ieM", b"@alA", b"%maI"):
            raise MeianError(f"tipo messaggio sconosciuto: {msg_type!r}")

        text = crypt(payload).decode("utf-8", errors="replace")
        self.last_raw_xml = text
        text = text.replace("<Err>ERR|00</Err>", "")
        start = text.find("<Root")
        if start > 0:
            text = text[start:]
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            safe = re.sub(r"&(?!(amp|lt|gt|quot|apos);)", "&amp;", text)
            root = ET.fromstring(safe)  # se fallisce ancora, l'eccezione risale
        return {root.tag: xml_to_dict(root)}

    # -- comandi ----------------------------------------------------------
    def request(self, path: str, fields: dict | None = None):
        self.connect()
        self._send(path, fields or {"Err": None})
        data = self._receive()
        for key in path.strip("/").split("/"):
            if not isinstance(data, dict):
                return data
            data = data.get(key)
        return data

    def request_list(self, path: str, fields: dict | None = None, max_items: int = 128):
        """Comandi paginati (GetZone, GetByWay, GetLog...): Total/Offset/Ln/L0..Ln."""
        fields = dict(fields or {})
        fields.setdefault("Total", None)
        fields.setdefault("Offset", "S32,0,0|0")
        fields.setdefault("Ln", None)
        fields.setdefault("Err", None)
        items, offset = [], 0
        while True:
            fields["Offset"] = f"S32,0,0|{offset}"
            data = self.request(path, fields)
            if not isinstance(data, dict):
                break
            total = int(data.get("Total") or 0)
            ln = int(data.get("Ln") or 0)
            for i in range(ln):
                items.append(data.get(f"L{i}"))
            offset += ln
            if ln == 0 or offset >= total or len(items) >= max_items:
                break
            self.close()  # molte centrali chiudono dopo ogni risposta
        return items

    def login(self, uid: str, pwd: str):
        return self.request(
            "/Root/Pair/Client",
            {
                "Id": f"STR,{len(uid)}|{uid}",
                "Pwd": f"PWD,{len(pwd)}|{pwd}",
                "Type": "TYP,ANDROID|0",
                "Token": "STR,36|00000000-0000-4000-8000-000000000000",
                "Action": "TYP,IN|0",
                "Err": None,
            },
        )


# ---------------------------------------------------------------- comandi

READ_COMMANDS: dict[str, dict] = {
    "GetNet": {"Mac": None, "Name": None, "Ip": None, "Gate": None, "Subnet": None,
               "Dns1": None, "Dns2": None, "Err": None},
    "GetAlarmStatus": {"DevStatus": None, "Err": None},
    "GetSys": {"InDelay": None, "OutDelay": None, "AlarmTime": None, "WlLoss": None,
               "AcLoss": None, "ComLoss": None, "ArmVoice": None, "ArmReport": None,
               "ForceArm": None, "DoorCheck": None, "BreakCheck": None,
               "AlarmLimit": None, "Err": None},
    "GetTime": {"En": None, "Type": None, "Time": None, "Dst": None, "Err": None},
    "GetVoiceType": {"Typ": None, "Err": None},
}

LIST_COMMANDS = {
    "GetZone": {},        # configurazione zone (tipo, nome, voce)
    "GetByWay": {},       # stato sensori (allarme/aperto/bypass/batteria)
    "GetSensor": {},      # elenco sensori appresi
    "GetZoneType": {},
    "GetDefense": {},     # fasce orarie zone
    "GetSwitch": {},      # uscite / prese comandate
    "GetSwitchInfo": {},
    "GetWlsList": {},     # dispositivi wireless
    "GetArea": {},        # aree/partizioni (solo alcuni modelli)
    "GetLog": {},         # storico eventi
}


def probe_wireless(client: MeianClient, byway: list) -> dict:
    """GetWlsStatus zona per zona: batteria, tamper e stato dei sensori RADIO.

    Nessuna libreria esistente lo usa (in node-ialarm e' commentato con '????').
    Le zone cablate non hanno un dispositivo radio associato, quindi rispondono
    con errore o con campi vuoti: e' cosi' che si distingue radio da filo."""
    out: dict = {}
    for idx, state in enumerate(byway, start=1):
        if not (isinstance(state, int) and state & 1):
            continue  # zona non in uso
        try:
            out[idx] = client.request(
                "/Root/Host/GetWlsStatus",
                {"Num": f"S32,0,0|{idx}", "Bat": None, "Tamp": None,
                 "Status": None, "Err": None},
            )
        except Exception as err:  # noqa: BLE001
            out[idx] = f"ERRORE {type(err).__name__}: {err}"
        finally:
            client.close()
    return out


def sweep_catalog(client: MeianClient, include_config: bool) -> dict:
    """Prova tutti i comandi di lettura noti: matrice di cosa supporta il firmware."""
    matrix: dict = {}
    for name, spec in sorted(CATALOG.items()):
        if spec["args"]:
            matrix[name] = "salto: richiede argomenti"
            continue
        if spec["sensitive"] and not include_config:
            matrix[name] = "salto: dati personali (usa --include-config)"
            continue
        try:
            if spec["list"]:
                data = client.request_list(spec["path"], dict(spec["fields"]),
                                           max_items=16)
                matrix[name] = f"OK, {len(data)} elementi" if data else "risposta vuota"
            else:
                data = client.request(spec["path"], dict(spec["fields"]))
                err = data.get("Err") if isinstance(data, dict) else None
                matrix[name] = (f"errore ERR|{err:02d}" if isinstance(err, int) and err
                                else "OK")
        except Exception as err:  # noqa: BLE001
            matrix[name] = f"ERRORE {type(err).__name__}"
        finally:
            client.close()
    return matrix


def redact(obj):
    """Toglie password e credenziali prima di scrivere il dump su disco."""
    if isinstance(obj, dict):
        return {k: ("***" if re.search(r"pwd|pass", k, re.I) and v else redact(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    return obj


def probe(host: str, port: int, timeout: float, full: bool, creds=None,
          wireless: bool = False, sweep: bool = False,
          include_config: bool = False) -> dict:
    """Interroga una centrale e ritorna un report + gli XML grezzi."""
    report: dict = {"host": host, "port": port, "ok": False, "commands": {}, "raw": {}}
    client = MeianClient(host, port, timeout)

    if creds:
        try:
            report["login"] = client.login(*creds)
            report["raw"]["Client"] = client.last_raw_xml
        except Exception as err:  # noqa: BLE001
            report["login_error"] = f"{type(err).__name__}: {err}"

    for name, fields in READ_COMMANDS.items():
        try:
            report["commands"][name] = client.request(f"/Root/Host/{name}", fields)
            report["raw"][name] = client.last_raw_xml
            report["ok"] = True
        except Exception as err:  # noqa: BLE001
            report["commands"][name] = f"ERRORE {type(err).__name__}: {err}"
        finally:
            client.close()

    if full:
        for name, fields in LIST_COMMANDS.items():
            try:
                limit = 8 if name == "GetLog" else 64
                report["commands"][name] = client.request_list(
                    f"/Root/Host/{name}", fields, max_items=limit
                )
                report["raw"][name] = client.last_raw_xml
            except Exception as err:  # noqa: BLE001
                report["commands"][name] = f"ERRORE {type(err).__name__}: {err}"
            finally:
                client.close()

    if wireless:
        byway = report["commands"].get("GetByWay")
        if isinstance(byway, list):
            report["wireless"] = probe_wireless(client, byway)
        else:
            report["wireless"] = "GetByWay non disponibile: zone sconosciute"
    if sweep:
        report["capabilities"] = sweep_catalog(client, include_config)

    client.close()
    return report


# ---------------------------------------------------------------- scansione


def local_networks() -> list[ipaddress.IPv4Network]:
    """Subnet /24 degli indirizzi IPv4 locali (Windows, Linux, macOS)."""
    nets: list[ipaddress.IPv4Network] = []
    addrs = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addrs.add(info[4][0])
    except OSError:
        pass
    try:  # rotta di default: piu' affidabile con VPN/interfacce multiple
        probe_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe_sock.connect(("8.8.8.8", 80))
        addrs.add(probe_sock.getsockname()[0])
        probe_sock.close()
    except OSError:
        pass
    for addr in addrs:
        if addr.startswith("127."):
            continue
        net = ipaddress.ip_network(f"{addr}/24", strict=False)
        if net not in nets:
            nets.append(net)
    return nets


def port_open(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout):
            return True
    except OSError:
        return False


def scan(networks, port: int, timeout: float, workers: int) -> list[str]:
    hosts = [str(ip) for net in networks for ip in net.hosts()]
    found = []
    print(f"[*] scansione di {len(hosts)} indirizzi sulla porta {port} ...", flush=True)
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(port_open, h, port, timeout): h for h in hosts}
        for fut in cf.as_completed(futures):
            if fut.result():
                host = futures[fut]
                found.append(host)
                print(f"    [+] {host}:{port} aperta", flush=True)
    return sorted(found, key=lambda h: tuple(int(p) for p in h.split(".")))


def arp_vendor(host: str) -> str:
    """MAC dalla tabella ARP locale, se disponibile (best effort)."""
    try:
        out = subprocess.run(
            ["arp", "-a", host], capture_output=True, text=True, timeout=5
        ).stdout
        mac = re.search(r"([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}", out)
        return mac.group(0) if mac else ""
    except Exception:  # noqa: BLE001
        return ""


# ---------------------------------------------------------------- output


def print_report(report: dict) -> None:
    cmds = report["commands"]
    net = cmds.get("GetNet")
    print(f"\n=== {report['host']}:{report['port']} ===")
    if isinstance(net, dict):
        print(f"  nome centrale : {net.get('Name')}")
        print(f"  MAC           : {net.get('Mac')}")
        print(f"  IP / gateway  : {net.get('Ip')} / {net.get('Gate')}")
    status = cmds.get("GetAlarmStatus")
    if isinstance(status, dict):
        raw = status.get("DevStatus")
        print(f"  stato         : {DEV_STATUS.get(raw, raw)}")
    sys_cfg = cmds.get("GetSys")
    if isinstance(sys_cfg, dict):
        print(f"  ritardi (in/out/sirena): {sys_cfg.get('InDelay')}/"
              f"{sys_cfg.get('OutDelay')}/{sys_cfg.get('AlarmTime')} s")
    zones = cmds.get("GetZone")
    byway = cmds.get("GetByWay")
    types = cmds.get("GetZoneType")
    if isinstance(byway, list) and byway:
        print(f"  capienza      : {len(byway)} zone, "
              f"{len(cmds.get('GetSwitch') or [])} uscite, "
              f"{len(cmds.get('GetArea') or [])} aree")
        print("\n  --- zone in uso ---")
        used = 0
        for idx, state in enumerate(byway, start=1):
            zone = zones[idx - 1] if isinstance(zones, list) and idx <= len(zones) else None
            name = zone.get("Name", "") if isinstance(zone, dict) else ""
            ztype = zone.get("Type") if isinstance(zone, dict) else None
            if (not isinstance(state, int) or not state & 1) and not name:
                continue
            used += 1
            label = (types[ztype] if isinstance(types, list) and isinstance(ztype, int)
                     and ztype < len(types) else ztype)
            flags = ", ".join(n for bit, n in ZONE_FLAGS.items()
                              if isinstance(state, int) and state & bit)
            print(f"    {idx:>3}  {str(name)[:20]:<20} tipo={str(label):<5} {flags}")
        print(f"  -> {used} zone configurate")

    log = cmds.get("GetLog")
    if isinstance(log, list) and log:
        print("\n  --- ultimi eventi ---")
        for entry in log:
            if not isinstance(entry, dict):
                continue
            code = str(entry.get("Event", ""))
            who = entry.get("Name", "")
            if isinstance(who, str) and re.fullmatch(r"[0-9A-Fa-f]{2,}", who):
                who = hex_to_text(who)  # nel log i nomi zona arrivano in esadecimale
            print(f"    {entry.get('Time')}  {CID_EVENTS.get(code, 'codice ' + code):<32}"
                  f" {who}")

    wls = report.get("wireless")
    if isinstance(wls, dict) and wls:
        print("\n  --- dispositivi radio (GetWlsStatus zona per zona) ---")
        zones = cmds.get("GetZone")
        radio = cabled = 0
        for idx, info in sorted(wls.items()):
            zone = zones[idx - 1] if isinstance(zones, list) and idx <= len(zones) else None
            name = zone.get("Name", "") if isinstance(zone, dict) else ""
            if isinstance(info, dict) and any(
                    info.get(k) not in (None, "", []) for k in ("Bat", "Tamp", "Status")):
                radio += 1
                print(f"    {idx:>3}  {str(name)[:20]:<20} RADIO  batteria={info.get('Bat')}"
                      f" tamper={info.get('Tamp')} stato={info.get('Status')}")
            else:
                cabled += 1
                detail = info if isinstance(info, str) else "nessun dispositivo radio"
                print(f"    {idx:>3}  {str(name)[:20]:<20} filo?  ({detail})")
        print(f"  -> {radio} radio, {cabled} senza risposta radio (presumibilmente cablate)")

    caps = report.get("capabilities")
    if isinstance(caps, dict) and caps:
        print("\n  --- comandi supportati dal firmware ---")
        for name, outcome in caps.items():
            print(f"    {name:<18} {outcome}")

    for name, val in cmds.items():
        if isinstance(val, str) and val.startswith("ERRORE"):
            print(f"  {name:<14}: {val}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", help="IP della centrale (salta la scansione)")
    ap.add_argument("--network", help="subnet da scansionare, es. 192.0.2.0/24")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--timeout", type=float, default=6.0)
    ap.add_argument("--scan-timeout", type=float, default=0.4)
    ap.add_argument("--workers", type=int, default=256)
    ap.add_argument("--full", action="store_true",
                    help="interroga anche zone, sensori, uscite, log")
    ap.add_argument("--wireless", action="store_true",
                    help="stato radio (batteria/tamper) zona per zona: distingue "
                         "sensori radio da sensori cablati")
    ap.add_argument("--all", action="store_true", dest="sweep",
                    help="prova tutti i comandi di lettura noti e stampa la "
                         "matrice di cosa supporta il firmware")
    ap.add_argument("--include-config", action="store_true",
                    help="include anche i comandi che restituiscono numeri di "
                         "telefono, email e credenziali (esclusi per default)")
    ap.add_argument("--user", help="utente per il login (di solito non serve)")
    ap.add_argument("--password", help="password per il login")
    ap.add_argument("--dump", metavar="DIR",
                    help="salva report JSON e XML grezzi in questa cartella")
    args = ap.parse_args()

    if args.host:
        targets = [args.host]
    else:
        nets = ([ipaddress.ip_network(args.network, strict=False)]
                if args.network else local_networks())
        if not nets:
            print("Nessuna rete locale rilevata: usa --network 192.0.2.0/24")
            return 1
        print(f"[*] reti: {', '.join(str(n) for n in nets)}")
        targets = scan(nets, args.port, args.scan_timeout, args.workers)
        if not targets:
            print("\nNessuna centrale trovata sulla porta "
                  f"{args.port}. Prova --network con la subnet giusta, "
                  "verifica che il PC sia sulla stessa VLAN del Wi-Fi, "
                  "oppure leggi l'IP dall'app Guard IP.")
            return 1

    creds = (args.user, args.password) if args.user and args.password else None
    reports = []
    for host in targets:
        rep = probe(host, args.port, args.timeout, args.full or args.wireless, creds,
                    wireless=args.wireless, sweep=args.sweep,
                    include_config=args.include_config)
        rep["arp"] = arp_vendor(host)
        reports.append(rep)
        print_report(rep)

    if args.dump:
        out = Path(args.dump)
        out.mkdir(parents=True, exist_ok=True)
        for rep in reports:
            tag = rep["host"].replace(".", "_")
            raws = rep.pop("raw", {})
            (out / f"{tag}.json").write_text(
                json.dumps(redact(rep), indent=2, ensure_ascii=False, default=str),
                encoding="utf-8")
            for name, xml in raws.items():
                (out / f"{tag}.{name}.xml").write_text(xml, encoding="utf-8")
        print(f"\n[*] report e XML grezzi salvati in {out.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
