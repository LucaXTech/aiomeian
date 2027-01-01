#!/usr/bin/env python3
"""recon.py - ricognizione di rete di una centrale Meian/iAlarm, sul TUO impianto.

Sola lettura. Nessuna dipendenza esterna (solo libreria standard). Serve a mappare
tutta la superficie di rete della centrale: quali porte espone, che interfaccia web
ha, quali dei 55 comandi del protocollo risponde e con che dati. E' il materiale
che serve sia per costruire l'integrazione sia per una segnalazione al produttore.

Uso:
    python recon.py --host 192.0.2.10                 # scan porte comuni + web + comandi
    python recon.py --host 192.0.2.10 --all-ports     # scan completo 1-65535 (lento)
    python recon.py --host 192.0.2.10 --dump out/     # salva tutto (redatto) su file

NB: e' pensato SOLO per una centrale tua, su una rete tua. Scansionare host altrui
senza permesso e' un'altra cosa, e questo strumento non serve a quello.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import re
import socket
import ssl
import sys
from pathlib import Path

try:
    from meian_commands import READ_COMMANDS as CATALOG
except ImportError:
    CATALOG = {}

# Porte che vale la pena guardare per prime su un dispositivo IoT/allarme cinese.
COMMON_PORTS = {
    21: "FTP", 22: "SSH", 23: "Telnet", 25: "SMTP", 53: "DNS",
    80: "HTTP", 443: "HTTPS", 554: "RTSP (video)", 1883: "MQTT",
    5000: "UPnP/HTTP", 8000: "HTTP-alt", 8080: "HTTP-proxy", 8081: "HTTP-alt",
    8443: "HTTPS-alt", 8888: "HTTP-alt", 9000: "HTTP-alt",
    # tipiche di queste centrali / moduli TCP-IP
    18034: "Meian (protocollo locale)", 10001: "seriale-su-TCP (Lantronix-like)",
    5060: "SIP", 1723: "PPTP", 2000: "Cisco-SCCP/altro",
    # il canale verso il centro di vigilanza (CMS/SIA) e verso il cloud
    12368: "CMS/pair server (comune Meian)", 12345: "servizio generico",
}


def scan_port(host: str, port: int, timeout: float) -> tuple[int, bool, str]:
    """Prova a connettersi e, se apre, sbircia il banner iniziale."""
    banner = ""
    try:
        with socket.create_connection((host, port), timeout) as sock:
            sock.settimeout(1.0)
            try:
                data = sock.recv(128)
                banner = data.decode("latin-1", "replace").strip()
            except OSError:  # socket.timeout e' sottoclasse di OSError
                pass
            return port, True, banner
    except OSError:
        return port, False, ""


def scan_ports(host: str, ports, timeout: float, workers: int) -> list[tuple[int, str]]:
    aperte = []
    print(f"[*] scansione di {len(ports)} porte su {host} ...", flush=True)
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(scan_port, host, p, timeout): p for p in ports}
        for fut in cf.as_completed(futs):
            port, is_open, banner = fut.result()
            if is_open:
                nome = COMMON_PORTS.get(port, "?")
                extra = f"  banner: {banner[:60]!r}" if banner else ""
                print(f"    [+] {port:>5}/tcp aperta  {nome}{extra}", flush=True)
                aperte.append((port, banner))
    return sorted(aperte)


# ----------------------------------------------------------------- HTTP


def http_probe(host: str, port: int, use_tls: bool, timeout: float) -> dict:
    """Richiesta HTTP grezza: server, titolo, auth richiesta, redirect."""
    out: dict = {"port": port, "tls": use_tls}
    try:
        raw = socket.create_connection((host, port), timeout)
        sock = (ssl._create_unverified_context().wrap_socket(raw, server_hostname=host)
                if use_tls else raw)
        sock.settimeout(timeout)
        req = (f"GET / HTTP/1.1\r\nHost: {host}\r\n"
               "User-Agent: recon/1.0\r\nConnection: close\r\n\r\n")
        sock.sendall(req.encode())
        buf = b""
        while len(buf) < 8192:
            try:
                chunk = sock.recv(2048)
            except OSError:  # socket.timeout e' sottoclasse di OSError
                break
            if not chunk:
                break
            buf += chunk
        sock.close()
    except OSError as err:
        out["error"] = str(err)
        return out

    text = buf.decode("latin-1", "replace")
    head, _, body = text.partition("\r\n\r\n")
    out["status"] = head.split("\r\n", 1)[0] if head else ""
    for riga in head.split("\r\n")[1:]:
        for campo in ("Server:", "WWW-Authenticate:", "Location:", "Set-Cookie:"):
            if riga.lower().startswith(campo.lower()):
                out.setdefault(campo.rstrip(":").lower(), riga.split(":", 1)[1].strip())
    titolo = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    if titolo:
        out["title"] = titolo.group(1).strip()[:80]
    # link e form: rivelano gli endpoint dell'interfaccia
    out["links"] = sorted(set(re.findall(r'href=["\']([^"\'#]+)', body)))[:30]
    out["forms"] = sorted(set(re.findall(r'action=["\']([^"\']+)', body)))[:20]
    return out


# ----------------------------------------------------------------- protocollo


def enumerate_commands(host: str, port: int, timeout: float, include_config: bool):
    """Prova ogni comando di lettura del catalogo: la matrice del firmware."""
    try:
        from ialarm_probe import MeianClient  # riuso il client gia' scritto
    except ImportError:
        return {"errore": "ialarm_probe.py non trovato accanto a recon.py"}

    matrice: dict = {}
    client = MeianClient(host, port, timeout)
    for nome, spec in sorted(CATALOG.items()):
        if spec.get("args"):
            matrice[nome] = "salto: richiede argomenti"
            continue
        if spec.get("sensitive") and not include_config:
            matrice[nome] = "salto: dati personali (usa --include-config)"
            continue
        try:
            if spec.get("list"):
                data = client.request_list(spec["path"], dict(spec["fields"]), max_items=8)
                matrice[nome] = f"OK, {len(data)} elementi" if data else "risposta vuota"
            else:
                data = client.request(spec["path"], dict(spec["fields"]))
                err = data.get("Err") if isinstance(data, dict) else None
                guasto = isinstance(err, int) and err
                matrice[nome] = f"errore ERR|{err:02d}" if guasto else "OK"
        except Exception as e:  # noqa: BLE001
            matrice[nome] = f"ERRORE {type(e).__name__}"
        finally:
            client.close()
    return matrice


# ----------------------------------------------------------------- main


def redact(obj):
    """Toglie password/credenziali prima di scrivere su disco."""
    if isinstance(obj, dict):
        return {k: ("***" if re.search(r"pwd|pass|cookie", k, re.I) and v else redact(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    return obj


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", required=True, help="IP della TUA centrale")
    ap.add_argument("--all-ports", action="store_true", help="scan completo 1-65535")
    ap.add_argument("--port-timeout", type=float, default=0.6)
    ap.add_argument("--workers", type=int, default=400)
    ap.add_argument("--proto-port", type=int, default=18034)
    ap.add_argument("--proto-timeout", type=float, default=6.0)
    ap.add_argument("--include-config", action="store_true",
                    help="interroga anche i comandi con telefoni/email/credenziali")
    ap.add_argument("--dump", metavar="DIR", help="salva il report (redatto) qui")
    args = ap.parse_args()

    report: dict = {"host": args.host}

    ports = range(1, 65536) if args.all_ports else sorted(COMMON_PORTS)
    aperte = scan_ports(args.host, ports, args.port_timeout, args.workers)
    report["porte_aperte"] = [{"porta": p, "servizio": COMMON_PORTS.get(p, "?"),
                               "banner": b} for p, b in aperte]

    # interfaccia web su ogni porta HTTP(S) trovata
    report["web"] = []
    for porta, _ in aperte:
        if porta in (80, 5000, 8000, 8080, 8081, 8888, 9000):
            print(f"\n[*] interrogo l'interfaccia web su :{porta} ...", flush=True)
            info = http_probe(args.host, porta, False, 4.0)
            report["web"].append(info)
            if info.get("title"):
                print(f"    titolo: {info['title']}")
            if info.get("server"):
                print(f"    server: {info['server']}")
            if info.get("www-authenticate"):
                print(f"    richiede login: {info['www-authenticate']}")
            for link in info.get("links", [])[:12]:
                print(f"    link: {link}")
        elif porta in (443, 8443):
            report["web"].append(http_probe(args.host, porta, True, 4.0))

    # matrice dei comandi del protocollo
    print(f"\n[*] enumero i comandi del protocollo su :{args.proto_port} ...", flush=True)
    matrice = enumerate_commands(args.host, args.proto_port, args.proto_timeout,
                                 args.include_config)
    report["comandi"] = matrice
    for nome, esito in matrice.items():
        print(f"    {nome:<18} {esito}")

    if args.dump:
        out = Path(args.dump)
        out.mkdir(parents=True, exist_ok=True)
        tag = args.host.replace(".", "_")
        (out / f"recon_{tag}.json").write_text(
            json.dumps(redact(report), indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\n[*] report salvato in {(out / f'recon_{tag}.json').resolve()}")
        print("    (password oscurate; resta comunque la mappa di casa tua: "
              "non metterlo in un repo pubblico)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
