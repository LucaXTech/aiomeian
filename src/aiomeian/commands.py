"""Catalogo dei comandi del protocollo Meian.

I comandi di LETTURA sono generati dal reverse engineering di wildstray/meian-client
(27 su 55 comandi noti). Quelli di SCRITTURA sono scritti a mano uno per uno: cambiano
lo stato di un impianto di sicurezza, quindi nessuna generazione automatica.

`sensitive=True` marca i comandi che restituiscono numeri di telefono, email e
credenziali del server di vigilanza: chi li usa deve saperlo.
"""

from __future__ import annotations

from dataclasses import dataclass

from .const import ARM_COMMANDS, PanelStatus
from .protocol import s32, string


@dataclass(frozen=True)
class Command:
    """Un comando: dove si manda, con quali campi, e come torna indietro."""

    path: str
    fields: dict
    paginated: bool = False
    sensitive: bool = False
    args: tuple = ()
    retry_safe: bool = True

    def with_fields(self, **overrides) -> dict:
        merged = dict(self.fields)
        merged.update(overrides)
        return merged


READ: dict[str, Command] = {
    # Aggiunto a mano: non e' in meian-client ma in node-ialarm. Esiste solo sulle
    # centrali con partizioni (es. Focus FC-7688Plus); sulla famiglia ST-IVCGT
    # risponde "vuoto" invece che con un errore, che non e' la stessa cosa.
    "GetArea": Command(
        path="/Root/Host/GetArea",
        fields={"Total": None, "Offset": "S32,0,0|0", "Ln": None, "Err": None},
        paginated=True,
    ),
    "GetAlarmStatus": Command(
        path='/Root/Host/GetAlarmStatus',
        fields={'DevStatus': None, 'Err': None},
        paginated=False,
        sensitive=False,
        args=(),
    ),
    "GetByWay": Command(
        path='/Root/Host/GetByWay',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=True,
        sensitive=False,
        args=(),
    ),
    "GetDefense": Command(
        path='/Root/Host/GetDefense',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=True,
        sensitive=False,
        args=(),
    ),
    "GetEmail": Command(
        path='/Root/Host/GetEmail',
        fields={
            'Ip': None,
            'Port': None,
            'User': None,
            'Pwd': None,
            'EmailSend': None,
            'EmailRecv': None,
            'Err': None,
        },
        paginated=False,
        sensitive=True,
        args=(),
    ),
    "GetEvents": Command(
        path='/Root/Host/GetEvents',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=True,
        sensitive=False,
        args=(),
    ),
    "GetGprs": Command(
        path='/Root/Host/GetGprs',
        fields={'Apn': None, 'User': None, 'Pwd': None, 'Err': None},
        paginated=False,
        sensitive=True,
        args=(),
    ),
    "GetLog": Command(
        path='/Root/Host/GetLog',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=True,
        sensitive=False,
        args=(),
    ),
    "GetNet": Command(
        path='/Root/Host/GetNet',
        fields={
            'Mac': None,
            'Name': None,
            'Ip': None,
            'Gate': None,
            'Subnet': None,
            'Dns1': None,
            'Dns2': None,
            'Err': None,
        },
        paginated=False,
        sensitive=False,
        args=(),
    ),
    "GetOverlapZone": Command(
        path='/Root/Host/GetOverlapZone',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=True,
        sensitive=False,
        args=(),
    ),
    "GetPairServ": Command(
        path='/Root/Host/GetPairServ',
        fields={'Ip': None, 'Port': None, 'Id': None, 'Pwd': None, 'Err': None},
        paginated=False,
        sensitive=True,
        args=(),
    ),
    "GetPhone": Command(
        path='/Root/Host/GetPhone',
        fields={
            'Total': None,
            'Offset': 'S32,0,0|0',
            'Ln': None,
            'RepeatCnt': None,
            'Err': None,
        },
        paginated=True,
        sensitive=True,
        args=(),
    ),
    "GetRemote": Command(
        path='/Root/Host/GetRemote',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=True,
        sensitive=True,
        args=(),
    ),
    "GetRfid": Command(
        path='/Root/Host/GetRfid',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=True,
        sensitive=True,
        args=(),
    ),
    "GetRfidType": Command(
        path='/Root/Host/GetRfidType',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=True,
        sensitive=False,
        args=(),
    ),
    "GetSendby": Command(
        path='/Root/Host/GetSendby',
        fields={
            'Cid': '<STR(cid)>',
            'Tel': None,
            'Voice': None,
            'Sms': None,
            'Email': None,
            'Err': None,
        },
        paginated=False,
        sensitive=False,
        args=('cid',),
    ),
    "GetSensor": Command(
        path='/Root/Host/GetSensor',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=True,
        sensitive=False,
        args=(),
    ),
    "GetServ": Command(
        path='/Root/Host/GetServ',
        fields={
            'En': None,
            'Ip': None,
            'Port': None,
            'Name': None,
            'Pwd': None,
            'Cnt': None,
            'Err': None,
        },
        paginated=False,
        sensitive=True,
        args=(),
    ),
    "GetSwitch": Command(
        path='/Root/Host/GetSwitch',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=True,
        sensitive=False,
        args=(),
    ),
    "GetSwitchInfo": Command(
        path='/Root/Host/GetSwitchInfo',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=True,
        sensitive=False,
        args=(),
    ),
    "GetSys": Command(
        path='/Root/Host/GetSys',
        fields={
            'InDelay': None,
            'OutDelay': None,
            'AlarmTime': None,
            'WlLoss': None,
            'AcLoss': None,
            'ComLoss': None,
            'ArmVoice': None,
            'ArmReport': None,
            'ForceArm': None,
            'DoorCheck': None,
            'BreakCheck': None,
            'AlarmLimit': None,
            'Err': None,
        },
        paginated=False,
        sensitive=False,
        args=(),
    ),
    "GetTel": Command(
        path='/Root/Host/GetTel',
        fields={
            'En': None,
            'Code': None,
            'Cnt': None,
            'Total': None,
            'Offset': 'S32,0,0|0',
            'Ln': None,
            'Err': None,
        },
        paginated=True,
        sensitive=True,
        args=(),
    ),
    "GetTime": Command(
        path='/Root/Host/GetTime',
        fields={
            'En': None,
            'Name': None,
            'Type': None,
            'Time': None,
            'Dst': None,
            'Err': None,
        },
        paginated=False,
        sensitive=False,
        args=(),
    ),
    "GetVoiceType": Command(
        path='/Root/Host/GetVoiceType',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=True,
        sensitive=False,
        args=(),
    ),
    "GetWlsList": Command(
        path='/Root/Host/GetWlsList',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=False,
        sensitive=False,
        args=(),
    ),
    "GetWlsStatus": Command(
        path='/Root/Host/GetWlsStatus',
        fields={'Num': 'S32,0,0|0', 'Bat': None, 'Tamp': None, 'Status': None, 'Err': None},
        paginated=False,
        sensitive=False,
        args=('num',),
    ),
    "GetZone": Command(
        path='/Root/Host/GetZone',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=True,
        sensitive=False,
        args=(),
    ),
    "GetZoneType": Command(
        path='/Root/Host/GetZoneType',
        fields={'Total': None, 'Offset': 'S32,0,0|0', 'Ln': None, 'Err': None},
        paginated=True,
        sensitive=False,
        args=(),
    ),
}


#: Comandi che modificano lo stato dell'impianto. Scritti a mano, uno per uno.
#: `WlsStudy`, `FskStudy`, `SwScan`, `Reset` e `DelWlsDev` esistono nel protocollo
#: ma NON sono qui: mettono la centrale in apprendimento o la riportano ai valori
#: di fabbrica, e non hanno posto in una libreria di automazione.
WRITE: dict[str, Command] = {
    "Client": Command(  # login, /Root/Pair/...
        path="/Root/Pair/Client",
        fields={"Id": None, "Pwd": None, "Type": "TYP,ANDROID|0",
                "Token": None, "Action": "TYP,IN|0", "Err": None},
        args=("uid", "pwd"),
    ),
    "Push": Command(  # sottoscrizione agli eventi spontanei
        path="/Root/Pair/Push",
        fields={"Id": None, "Err": None},
        args=("uid",),
    ),
    "SetAlarmStatus": Command(
        path="/Root/Host/SetAlarmStatus",
        fields={"DevStatus": None, "Err": None},
        args=("status",),
        retry_safe=False,
    ),
    "SetByWay": Command(  # esclusione/reinserimento di una zona
        path="/Root/Host/SetByWay",
        fields={"Pos": None, "En": None, "Err": None},
        args=("zone", "bypassed"),
        retry_safe=False,
    ),
    "OpSwitch": Command(  # accensione/spegnimento di un'uscita
        path="/Root/Host/OpSwitch",
        fields={"Pos": None, "En": None, "Err": None},
        args=("output", "on"),
        retry_safe=False,
    ),
}


def set_alarm_status(status: PanelStatus) -> dict:
    """Campi per SetAlarmStatus: inserimento totale, parziale, disinserimento, reset."""
    return WRITE["SetAlarmStatus"].with_fields(DevStatus=ARM_COMMANDS[PanelStatus(status)])


#: Il numero di zona nei comandi di scrittura si codifica `S32,1,1|N`. Lo fanno
#: cosi' sia meian-client sia node-ialarm, ed e' l'unica forma verificata contro
#: centrali vere: sulle letture il campo intervallo sembra ignorato, ma su un
#: comando che cambia lo stato di un antifurto non si tira a indovinare.
_ZONE_ARG = (1, 1)


def set_bypass(zone: int, bypassed: bool) -> dict:
    """Campi per escludere (o reinserire) una zona. `zone` e' 1-based."""
    return WRITE["SetByWay"].with_fields(
        Pos=s32(zone, *_ZONE_ARG), En=f"BOL|{'T' if bypassed else 'F'}")


def operate_switch(output: int, on: bool) -> dict:
    """Campi per comandare un'uscita. `output` e' 1-based."""
    return WRITE["OpSwitch"].with_fields(
        Pos=s32(output, *_ZONE_ARG), En=f"BOL|{'T' if on else 'F'}")


def get_sendby(cid: str) -> dict:
    """Campi per GetSendby: come viene inoltrato un evento Contact ID `cid`."""
    return READ["GetSendby"].with_fields(Cid=string(cid))


def login(uid: str, pwd: str, token: str) -> dict:
    return WRITE["Client"].with_fields(Id=string(uid), Pwd=f"PWD,{len(pwd)}|{pwd}",
                                       Token=string(token))


def subscribe_push(uid: str) -> dict:
    return WRITE["Push"].with_fields(Id=string(uid))
