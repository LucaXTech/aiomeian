"""Test del livello protocollo: byte in, byte out, nessuna rete."""

import pytest

from aiomeian.protocol import (
    ProtocolError,
    build_xml,
    crypt,
    decode_header,
    decode_value,
    encode_message,
    extract,
    hex_to_text,
    maybe_hex,
    parse_xml,
)


def test_xor_e_simmetrico():
    data = b"<Root><Host><GetNet></GetNet></Host></Root>"
    assert crypt(crypt(data)) == data


def test_xor_oltre_la_chiave():
    """La chiave e' lunga 128 byte e riparte: i messaggi lunghi la superano."""
    data = b"x" * 300
    assert crypt(crypt(data)) == data


def test_costruzione_xml_mantiene_ordine():
    xml = build_xml("/Root/Host/GetNet", {"Mac": None, "Name": None})
    assert xml == b"<Root><Host><GetNet><Mac></Mac><Name></Name></GetNet></Host></Root>"


def test_messaggio_completo():
    xml = build_xml("/Root/Host/GetNet", {"Err": None})
    message = encode_message(xml, 7)
    kind, size, sequence = decode_header(message[:16])
    assert kind == b"@ieM"
    assert sequence == 7
    assert size == len(xml)
    assert crypt(message[16:16 + size]) == xml


def test_header_invalido():
    with pytest.raises(ProtocolError):
        decode_header(b"XXXX000100010000")


@pytest.mark.parametrize(
    "raw,atteso",
    [
        ("STR,16|Cucina", "Cucina"),
        ("S32,0,99|7", 7),
        ("TYP,ARM|0", 0),
        ("BOL|T", True),
        ("BOL|F", False),
        ("MAC,17|00:11:22:33:44:55", "00:11:22:33:44:55"),
        ("ERR|02", 2),
        ("GBA,16|494E47524553534F", "INGRESSO"),
    ],
)
def test_tipi(raw, atteso):
    assert decode_value(raw) == atteso


def test_gba_con_accenti():
    """UTF-8 con errors='ignore' (le altre librerie) perderebbe la lettera accentata."""
    testo = "Camera Nonnà"
    assert hex_to_text(testo.encode("utf-8").hex()) == testo


def test_gba_non_utf8_non_perde_dati():
    """Se i byte non sono UTF-8 validi si ripiega, non si scartano caratteri."""
    assert hex_to_text("43616DE8") != ""


def test_maybe_hex_non_rovina_nomi_legittimi():
    """Un nome fatto di sole lettere esadecimali deve restare quello che e'.

    Regressione: la prima versione ripiegava su latin-1, che accetta qualunque
    byte, e trasformava "ABBA" in "«º".
    """
    assert maybe_hex("ABBA") == "ABBA"
    assert maybe_hex("DEADBEEF") == "DEADBEEF"
    assert maybe_hex("CAFEBABE") == "CAFEBABE"
    assert maybe_hex("User/Zone 70") == "User/Zone 70"
    assert maybe_hex("416E746120506F72742E46696E") == "Anta Port.Fin"


def test_err_fuori_dal_root():
    """Ogni risposta vera arriva preceduta da <Err> fuori dal root: XML non valido."""
    text = ("<Err>ERR|00</Err><Root><Host><GetAlarmStatus>"
            "<DevStatus>TYP,DISARM|1</DevStatus><Err></Err>"
            "</GetAlarmStatus></Host></Root>")
    data = parse_xml(text)
    assert extract(data, "/Root/Host/GetAlarmStatus")["DevStatus"] == 1


def test_ampersand_non_scappata():
    text = "<Root><Host><GetZone><Name>STR,4|A & B</Name></GetZone></Host></Root>"
    assert extract(parse_xml(text), "/Root/Host/GetZone")["Name"] == "A & B"


def test_risposta_vuota():
    with pytest.raises(ProtocolError):
        parse_xml("")


def test_chiavi_evento_stabili():
    """Ogni codice Contact ID noto ha una chiave stabile, unica, in snake_case."""
    import re

    from aiomeian.const import CID_EVENT_KEYS, CID_EVENTS, UNKNOWN_EVENT_KEY
    from aiomeian.panel import Event

    assert set(CID_EVENT_KEYS) == set(CID_EVENTS)
    chiavi = list(CID_EVENT_KEYS.values())
    assert len(chiavi) == len(set(chiavi))
    assert UNKNOWN_EVENT_KEY not in chiavi
    assert all(re.fullmatch(r"[a-z][a-z0-9_]*", k) for k in chiavi)
    assert Event(time=None, code="1131", description="").key == "perimeter_alarm"
    assert Event(time=None, code="9999", description="").key == UNKNOWN_EVENT_KEY
