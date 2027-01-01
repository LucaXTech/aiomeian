"""Trasporto finto: sostituisce `asyncio.open_connection` e registra ogni byte.

L'emulatore (`emulator.py`) serve a provare il protocollo con un socket vero.
Qui serve l'opposto: un confine osservabile al byte, per dimostrare che una
richiesta negata non arriva MAI al trasporto — nemmeno l'apertura della
connessione. Nessun socket, nessuna rete.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from aiomeian.protocol import (
    HEADER_SIZE,
    MSG_KEEPALIVE,
    MSG_REQUEST,
    crypt,
    decode_header,
    decode_payload,
)

Responder = Callable[[str, int], bytes | None]


def envelope(body: str, sequence: int) -> bytes:
    payload = crypt(body.encode("utf-8"))
    return b"%s%04d%04d0000%s%04d" % (MSG_REQUEST, len(payload), sequence, payload,
                                      len(payload))


def default_responder(xml: str, sequence: int) -> bytes:
    """Risponde "ok" a qualunque comando, con uno stato DISARM per GetAlarmStatus."""
    if "<GetAlarmStatus>" in xml:
        body = ("<Root><Host><GetAlarmStatus><DevStatus>TYP,DISARM|1</DevStatus>"
                "<Err>ERR|00</Err></GetAlarmStatus></Host></Root>")
    elif "<GetNet>" in xml:
        body = ("<Root><Host><GetNet><Mac>MAC,17|00:00:61:00:00:01</Mac>"
                "<Name>STR,11|TCPIP_PANEL</Name><Err>ERR|00</Err></GetNet></Host></Root>")
    else:
        tag = xml.split("><")[2].split(">")[0] if xml.count("><") >= 2 else "X"
        body = f"<Root><Host><{tag}><Err>ERR|00</Err></{tag}></Host></Root>"
    return envelope(body, sequence)


class FakeWriter:
    def __init__(self, transport: FakeTransport, reader: asyncio.StreamReader) -> None:
        self._transport = transport
        self._reader = reader
        self._closing = False

    def write(self, data: bytes) -> None:
        if self._closing:
            raise ConnectionResetError("scrittura su trasporto chiuso")
        self._transport.written.append(bytes(data))
        if data == MSG_KEEPALIVE:
            return
        _, size, sequence = decode_header(data[:HEADER_SIZE])
        xml = decode_payload(data[HEADER_SIZE:HEADER_SIZE + size])
        self._transport.requests.append(xml)
        reply = self._transport.responder(xml, sequence)
        if reply is None:            # risposta ingoiata
            return
        if reply == b"":             # la "centrale" chiude dopo aver letto
            self.close()
            return
        self._reader.feed_data(reply)

    async def drain(self) -> None:
        await asyncio.sleep(0)

    def is_closing(self) -> bool:
        return self._closing

    def close(self) -> None:
        if not self._closing:
            self._closing = True
            self._reader.feed_eof()

    async def wait_closed(self) -> None:
        return None


class FakeTransport:
    """Da installare con `monkeypatch.setattr(asyncio, "open_connection", t.open)`."""

    def __init__(self, responder: Responder = default_responder, *,
                 refuse: bool = False) -> None:
        self.responder = responder
        self.refuse = refuse
        self.opened = 0
        self.written: list[bytes] = []
        self.requests: list[str] = []

    async def open(self, host: str, port: int, **_kwargs):
        if self.refuse:
            raise ConnectionRefusedError(111, f"Connect call failed ('{host}', {port})")
        self.opened += 1
        reader = asyncio.StreamReader()
        return reader, FakeWriter(self, reader)

    @property
    def bytes_written(self) -> int:
        return sum(len(chunk) for chunk in self.written)

    def count(self, tag: str) -> int:
        return sum(f"<{tag}>" in xml for xml in self.requests)
