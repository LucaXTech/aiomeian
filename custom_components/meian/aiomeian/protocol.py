"""Livello protocollo: framing, "cifratura", tipi di dato.

Nessuna I/O qui dentro: solo byte in, byte out. E' il pezzo piu' facile da testare
e quello dove tutte le librerie esistenti sbagliano qualcosa.

Formato di un messaggio (16 byte di header + payload + 4 byte di coda):

    @ieM | %04d lunghezza | %04d sequenza | 0000 | payload | %04d

Il payload e' XML passato in XOR con una chiave fissa di 128 byte (indice i & 0x7f).
La chiave e' pubblica in tutti i progetti open source: la cifratura e' cosmetica,
serve solo a rendere illeggibile il traffico a un occhio distratto.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

#: Tipi di messaggio che la centrale usa sulla porta 18034.
MSG_REQUEST = b"@ieM"   #: richiesta e relativa risposta
MSG_PUSH = b"@alA"      #: evento spontaneo (allarme, apertura, inserimento)
MSG_KEEPALIVE = b"%maI"  #: battito per tenere viva la connessione

HEADER_SIZE = 16
TRAILER_SIZE = 4
KIND_SIZE = 4

#: Gli eventi push (`@alA`) finiscono con questo marcatore invece di rispettare la
#: lunghezza dichiarata nel loro header. Verificato sul campo: leggendo la
#: lunghezza dichiarata restano byte nel socket e la connessione si disallinea
#: subito dopo ogni evento. E' anche il motivo per cui le altre librerie, al
#: massimo, questi frame li SCARTANO cercando "FFFF" invece di leggerli.
PUSH_TERMINATOR = b"FFFF"

#: Il keepalive e' un frame di SOLI 4 BYTE: `%maI`, senza lunghezza, senza payload,
#: senza coda. Verificato sul campo leggendo `b'%maI@ieM03480085'`, cioe' il battito
#: immediatamente seguito dall'header del messaggio successivo. Chi legge sempre 16
#: byte di header si mangia mezzo messaggio e va in errore dopo qualche minuto di
#: connessione aperta: e' il motivo per cui questa libreria legge prima i 4 byte del
#: tipo e poi decide quanti byte restano.

_KEY = bytes.fromhex(
    "0c384e4e62382d620e384e4e44382d300f382b382b0c5a6234384e304e4c372b"
    "10535a0c20432d171142444e58422c421157322a204036172056446262382b5f"
    "0c384e4e62382d620e385858082e232c0f382b382b0c5a62343830304e2e362b"
    "10545a0c3e432e1711384e625824371c1157324220402c17204c444e624c2e12"
)

_TYPED = re.compile(
    r"^(?P<t>BOL|DTA|ERR|GBA|HMA|IPA|MAC|NEA|NUM|PWD|S32|STR|TYP)"
    r"(?:,[^|]*)?\|(?P<v>.*)$",
    re.S,
)

_HEX_ONLY = re.compile(r"^[0-9A-Fa-f]+$")


class ProtocolError(Exception):
    """Messaggio malformato o non interpretabile."""


# --------------------------------------------------------------- cifratura


def crypt(data: bytes) -> bytes:
    """XOR simmetrico con la chiave fissa: cifra e decifra allo stesso modo."""
    return bytes(b ^ _KEY[i & 0x7F] for i, b in enumerate(data))


# --------------------------------------------------------------- tipi dato


def hex_to_text(value: str) -> str:
    """Decodifica i tipi GBA/NEA: byte in esadecimale.

    Le centrali cinesi scrivono i nomi in GB2312/GBK, non in UTF-8. Le librerie
    esistenti decodificano solo UTF-8 (con errors='ignore'), quindi un nome
    accentato come "Camera Nonna'" perde caratteri in silenzio. Qui si prova a
    cascata e in ultima istanza si tiene il dato grezzo: mai perdere byte.
    """
    value = (value or "").strip()
    if not value:
        return ""
    try:
        raw = bytes.fromhex(value)
    except ValueError:
        return value
    for encoding in ("utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(encoding).strip()
        except (UnicodeDecodeError, LookupError):
            continue
    return value


def maybe_hex(value: str) -> str:
    """Alcuni campi dichiarati STR contengono esadecimale (il Name nel log).

    Il campo e' ambiguo, quindi qui si e' prudenti in modo diverso da hex_to_text:
    - almeno 8 cifre (4 byte): "ABBA" e' un nome, non esadecimale;
    - decodifica UTF-8 STRETTA, senza ripieghi: latin-1 accetta qualunque byte e
      trasformerebbe "ABBA" in "«º", che e' stampabile e quindi passerebbe il
      controllo (ci e' cascato il primo tentativo, l'ha beccato un test);
    - niente caratteri di controllo nel risultato.
    Su un campo dichiarato GBA l'ambiguita' non c'e' e si usa hex_to_text.
    """
    if not isinstance(value, str) or len(value) < 8 or len(value) % 2:
        return value
    if not _HEX_ONLY.match(value):
        return value
    try:
        decoded = bytes.fromhex(value).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return value
    if not decoded.strip() or any(ch < " " or ch == "\x7f" for ch in decoded):
        return value
    return decoded


def decode_value(raw):
    """'STR,16|Cucina' -> 'Cucina';  'S32,0,99|7' -> 7;  'GBA,16|494E47' -> 'ING'."""
    if not isinstance(raw, str):
        return raw
    match = _TYPED.match(raw.strip())
    if not match:
        return raw
    kind, value = match.group("t"), match.group("v")
    if kind in ("S32", "NUM", "TYP", "ERR"):
        try:
            return int(value)
        except ValueError:
            return value
    if kind == "BOL":
        return value == "T"
    if kind in ("GBA", "NEA"):
        return hex_to_text(value)
    return value


def s32(value: int, low: int = 0, high: int = 0) -> str:
    return f"S32,{low},{high}|{value}"


def string(value: str) -> str:
    return f"STR,{len(value)}|{value}"


def password(value: str) -> str:
    return f"PWD,{len(value)}|{value}"


def typ(name: str, value: int) -> str:
    return f"TYP,{name}|{value}"


# --------------------------------------------------------------- XML


def build_xml(path: str, fields: dict) -> bytes:
    """'/Root/Host/GetNet' + {'Mac': None} -> <Root><Host><GetNet><Mac></Mac>..."""
    body = "".join(
        f"<{k}></{k}>" if v is None else f"<{k}>{v}</{k}>" for k, v in fields.items()
    )
    for tag in reversed(path.strip("/").split("/")):
        body = f"<{tag}>{body}</{tag}>"
    return body.encode("utf-8")


def _element_to_dict(elem: ET.Element):
    children = list(elem)
    if not children:
        return decode_value(elem.text or "")
    out: dict = {}
    for child in children:
        value = _element_to_dict(child)
        if child.tag in out:
            if not isinstance(out[child.tag], list):
                out[child.tag] = [out[child.tag]]
            out[child.tag].append(value)
        else:
            out[child.tag] = value
    return out


def parse_xml(text: str) -> dict:
    """Trasforma la risposta in dizionario, ripulendo le stranezze del firmware.

    Ogni risposta arriva preceduta da <Err>ERR|00</Err> FUORI dal root: XML non
    valido che va tolto prima del parsing.
    """
    cleaned = text.replace("<Err>ERR|00</Err>", "")
    start = cleaned.find("<Root")
    if start > 0:
        cleaned = cleaned[start:]
    if not cleaned.strip():
        raise ProtocolError("risposta vuota")
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError:
        # nomi con & non scappata: si ripara invece di buttare via la risposta
        patched = re.sub(r"&(?!(amp|lt|gt|quot|apos);)", "&amp;", cleaned)
        try:
            root = ET.fromstring(patched)
        except ET.ParseError as err:
            raise ProtocolError(f"XML non interpretabile: {err}") from err
    return {root.tag: _element_to_dict(root)}


def extract(data: dict, path: str):
    """Scende nel dizionario seguendo il path del comando."""
    for key in path.strip("/").split("/"):
        if not isinstance(data, dict):
            return data
        data = data.get(key)
    return data


# --------------------------------------------------------------- framing


def encode_message(xml: bytes, sequence: int, is_request: bool = True) -> bytes:
    """Impacchetta un payload XML gia' pronto in un messaggio completo."""
    payload = crypt(xml)
    trailer = b"%04d" % (sequence if is_request else len(payload))
    return b"%s%04d%04d0000%s%s" % (
        MSG_REQUEST, len(payload), sequence, payload, trailer,
    )


def decode_header(header: bytes) -> tuple[bytes, int, int]:
    """Ritorna (tipo, lunghezza payload, sequenza). La lunghezza e' dichiarata:
    va usata quella, non un recv(1024) a caso come fa pyialarm."""
    if len(header) < HEADER_SIZE:
        raise ProtocolError(f"header troncato: {header!r}")
    kind = header[0:4]
    if kind not in (MSG_REQUEST, MSG_PUSH, MSG_KEEPALIVE):
        raise ProtocolError(f"tipo messaggio sconosciuto: {kind!r}")
    # solo cifre: int() accetterebbe anche "-001" o " +12", e una lunghezza
    # negativa farebbe esplodere readexactly() fuori dalla gestione degli errori
    if not (header[4:8].isdigit() and header[8:12].isdigit()):
        raise ProtocolError(f"header non numerico: {header[:12]!r}")
    return kind, int(header[4:8]), int(header[8:12])


def decode_payload(payload: bytes) -> str:
    return crypt(payload).decode("utf-8", errors="replace")
