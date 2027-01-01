"""Politica di accesso: cosa ha il permesso di arrivare sul filo.

La centrale non ha autenticazione: chiunque apra la porta 18034 puo' inserire,
disinserire, escludere zone. L'unica difesa dentro questa libreria e' decidere,
PRIMA di scrivere un byte, se una richiesta e' ammessa. Questo modulo lo decide.

Regole (ognuna ha un test in `tests/test_access.py`):

- **Lista bianca, non lista nera.** Una richiesta e' ammessa solo se e' una
  lettura del catalogo (`commands.READ`), il login, oppure una scrittura che la
  politica elenca esplicitamente. Un path sconosciuto e' negato, sempre.
- **Sola lettura per default.** `AccessPolicy()` non ammette nessuna scrittura,
  e `MeianClient` usa quella se non gliene si passa un'altra.
- **Si controlla la richiesta vera, non il nome del metodo.** Il controllo
  guarda path e campi che finiranno nel frame, quindi vale per `Panel.disarm()`
  come per `client.raw_request(...)` chiamato a mano.
- **Niente iniezione nei campi.** `build_xml` non fa escaping: un valore con
  `<` potrebbe chiudere il tag e aprirne un altro (un `SetAlarmStatus` dentro un
  `GetNet`). I valori con caratteri di markup sono negati, e i campi devono
  essere quelli del catalogo per quel comando.
- **Le scritture si riconoscono dal contenuto.** `SetAlarmStatus` e' un solo
  path per quattro operazioni diverse (totale, parziale, disinserimento,
  annullamento): la politica ne ammette solo quelle elencate, guardando il
  valore esatto di `DevStatus`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from . import commands as cmd
from .const import ARM_COMMANDS, PanelStatus
from .errors import OperationDenied


class Operation(StrEnum):
    """Operazioni che cambiano qualcosa sulla centrale."""

    ARM_AWAY = "arm_away"
    ARM_STAY = "arm_stay"
    DISARM = "disarm"
    CANCEL_ALARM = "cancel_alarm"
    BYPASS_ZONE = "bypass_zone"
    OPERATE_SWITCH = "operate_switch"
    #: `/Root/Pair/Push` registra un destinatario degli eventi sulla centrale:
    #: e' configurazione, non una lettura, e non serve (vedi docs/protocollo.md).
    SUBSCRIBE_PUSH = "subscribe_push"


class Kind(StrEnum):
    READ = "read"
    SESSION = "session"
    WRITE = "write"


@dataclass(frozen=True, slots=True)
class Classified:
    """Esito della classificazione di una richiesta."""

    kind: Kind
    #: nome del comando di catalogo (letture, sessione) o dell'operazione (scritture)
    name: str

    @property
    def retry_safe(self) -> bool:
        """Solo letture e login si possono ripetere: una scrittura mai."""
        return self.kind is not Kind.WRITE


_READ_BY_PATH = {command.path: name for name, command in cmd.READ.items()}
_LOGIN_PATH = cmd.WRITE["Client"].path
_STATUS_TO_OPERATION = {
    ARM_COMMANDS[PanelStatus.ARMED_AWAY]: Operation.ARM_AWAY,
    ARM_COMMANDS[PanelStatus.ARMED_STAY]: Operation.ARM_STAY,
    ARM_COMMANDS[PanelStatus.DISARMED]: Operation.DISARM,
    ARM_COMMANDS[PanelStatus.CANCEL]: Operation.CANCEL_ALARM,
}
_POSITION = re.compile(r"^S32,1,1\|[1-9][0-9]{0,2}$")
_BOOL = frozenset({"BOL|T", "BOL|F"})
_MARKUP = frozenset("<>&")


def _check_fields(name: str, fields: dict, allowed: Iterable[str]) -> None:
    if not isinstance(fields, dict):
        raise OperationDenied(f"{name}: campi non validi")
    extra = set(fields) - set(allowed)
    if extra:
        # i nomi dei campi si possono dire, i valori no (potrebbero essere un PIN)
        raise OperationDenied(f"{name}: campi fuori catalogo {sorted(extra)}")
    for key, value in fields.items():
        if value is None:
            continue
        if not isinstance(value, str) or _MARKUP & set(value):
            raise OperationDenied(f"{name}: valore non ammesso nel campo {key}")


def _write_operation(path: str, fields: dict) -> Operation:
    if path == cmd.WRITE["SetAlarmStatus"].path:
        _check_fields("SetAlarmStatus", fields, cmd.WRITE["SetAlarmStatus"].fields)
        operation = _STATUS_TO_OPERATION.get(fields.get("DevStatus"))
        if operation is None:
            raise OperationDenied("SetAlarmStatus: stato richiesto non riconosciuto")
        return operation
    if path in (cmd.WRITE["SetByWay"].path, cmd.WRITE["OpSwitch"].path):
        name = "SetByWay" if path == cmd.WRITE["SetByWay"].path else "OpSwitch"
        _check_fields(name, fields, cmd.WRITE[name].fields)
        if not _POSITION.match(fields.get("Pos") or "") or fields.get("En") not in _BOOL:
            raise OperationDenied(f"{name}: argomenti non riconosciuti")
        return Operation.BYPASS_ZONE if name == "SetByWay" else Operation.OPERATE_SWITCH
    if path == cmd.WRITE["Push"].path:
        _check_fields("Push", fields, cmd.WRITE["Push"].fields)
        return Operation.SUBSCRIBE_PUSH
    raise OperationDenied("operazione sconosciuta: negata per default")


def classify(path: str, fields: dict) -> Classified:
    """Riconosce una richiesta. Quello che non si riconosce e' negato."""
    if path in _READ_BY_PATH:
        name = _READ_BY_PATH[path]
        _check_fields(name, fields, cmd.READ[name].fields)
        return Classified(Kind.READ, name)
    if path == _LOGIN_PATH:
        _check_fields("Client", fields, cmd.WRITE["Client"].fields)
        return Classified(Kind.SESSION, "Client")
    return Classified(Kind.WRITE, _write_operation(path, fields).value)


@dataclass(frozen=True)
class AccessPolicy:
    """Cosa puo' fare un client. Immutabile: si sceglie quando lo si crea.

    - `writes`: operazioni di scrittura ammesse. Vuoto (default) = sola lettura.
    - `reads`: letture ammesse per nome di catalogo. `None` = tutte quelle non
      sensibili del catalogo. Restringerle e' difesa in profondita': chi non ha
      bisogno di `GetPairServ` non deve poterlo chiedere.
    - `sensitive_reads`: ammette le letture che restituiscono credenziali,
      telefoni, codici radio dei telecomandi (`Command.sensitive`).
    """

    writes: frozenset[Operation] = field(default_factory=frozenset)
    reads: frozenset[str] | None = None
    sensitive_reads: bool = False

    def __post_init__(self) -> None:
        writes = frozenset(Operation(op) for op in self.writes)
        object.__setattr__(self, "writes", writes)
        if self.reads is not None:
            reads = frozenset(self.reads)
            unknown = reads - set(cmd.READ)
            if unknown:
                raise ValueError(f"letture non a catalogo: {sorted(unknown)}")
            object.__setattr__(self, "reads", reads)

    @classmethod
    def read_only(cls, *, reads: Iterable[str] | None = None,
                  sensitive_reads: bool = False) -> AccessPolicy:
        return cls(reads=None if reads is None else frozenset(reads),
                   sensitive_reads=sensitive_reads)

    @classmethod
    def control(cls, *operations: Operation | str, reads: Iterable[str] | None = None,
                sensitive_reads: bool = False) -> AccessPolicy:
        """Politica con scritture: ognuna va nominata, non c'e' un "tutto"."""
        if not operations:
            raise ValueError("una politica di controllo deve elencare le operazioni")
        return cls(writes=frozenset(Operation(op) for op in operations),
                   reads=None if reads is None else frozenset(reads),
                   sensitive_reads=sensitive_reads)

    @property
    def is_read_only(self) -> bool:
        return not self.writes

    def allows(self, operation: Operation | str) -> bool:
        return Operation(operation) in self.writes

    def authorize(self, path: str, fields: dict) -> Classified:
        """Ritorna la classificazione se la richiesta e' ammessa, altrimenti
        solleva `OperationDenied`. Non fa I/O e non tocca la connessione."""
        classified = classify(path, fields)
        if classified.kind is Kind.READ:
            if self.reads is not None and classified.name not in self.reads:
                raise OperationDenied(f"lettura {classified.name} non prevista")
            if cmd.READ[classified.name].sensitive and not self.sensitive_reads:
                raise OperationDenied(
                    f"lettura {classified.name} sensibile: non ammessa da questa politica")
        elif classified.kind is Kind.WRITE and classified.name not in self.writes:
            mode = "sola lettura" if self.is_read_only else "operazione non in lista"
            raise OperationDenied(f"{classified.name} negato ({mode})")
        return classified

