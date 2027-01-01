"""Comandare la centrale: inserimento, esclusione zone, uscite.

Interattivo di proposito. La CLI della libreria resta di sola lettura: i comandi
che cambiano lo stato di un antifurto stanno qui, dietro una conferma battuta a
mano, non a una freccia-su nella cronologia del terminale.

    python examples/comandi.py --host 192.0.2.10

Ogni azione viene verificata rileggendo lo stato E l'ultimo evento del registro
della centrale: la conferma buona e' quella che scrive lei, non quella che
speriamo noi.
"""

from __future__ import annotations

import argparse
import asyncio

from aiomeian import AccessPolicy, MeianClient, Operation, Panel, ZoneFlag
from aiomeian.client import MeianError


async def mostra_stato(panel: Panel) -> list:
    stato = await panel.status()
    zone = await panel.zones()
    aperte = [z for z in zone if z.open]
    escluse = [z for z in zone if z.flags & ZoneFlag.BYPASS]
    print(f"\nstato centrale : {stato.name}")
    print(f"zone in uso    : {len(zone)}")
    print("zone aperte    : " + (", ".join(f"{z.number} {z.name}" for z in aperte)
                                 or "nessuna"))
    if escluse:
        print("zone escluse   : " + ", ".join(f"{z.number} {z.name}" for z in escluse))
    deboli = [z for z in zone if z.low_battery or z.lost]
    if deboli:
        print("da guardare    : " + ", ".join(
            f"{z.number} {z.name} ({'batteria' if z.low_battery else 'non risponde'})"
            for z in deboli))
    return zone


async def conferma_dal_registro(panel: Panel) -> None:
    """Rilegge l'ultimo evento: e' la centrale a dire cosa e' successo davvero."""
    try:
        eventi = await panel.log(limit=2)
    except MeianError as err:
        print(f"(registro non leggibile: {err})")
        return
    if eventi:
        print(f"registro       : {eventi[0]}")


def chiedi_conferma(azione: str) -> bool:
    risposta = input(f"\nScrivi CONFERMO per {azione}: ").strip()
    if risposta != "CONFERMO":
        print("annullato.")
        return False
    return True


async def inserisci(panel: Panel, zone: list, totale: bool) -> None:
    modo = "l'inserimento TOTALE" if totale else "l'inserimento PARZIALE"
    aperte = [z for z in zone if z.open]
    try:
        sistema = await panel.client.request("GetSys")
        uscita = sistema.get("OutDelay")
        forzato = sistema.get("ForceArm")
    except MeianError:
        uscita, forzato = None, None

    if uscita:
        print(f"\nHai {uscita} secondi di tempo di uscita prima che diventi attivo.")
    if aperte:
        print("Zone aperte in questo momento: "
              + ", ".join(f"{z.number} {z.name}" for z in aperte))
        if forzato:
            print("ForceArm e' ATTIVO: la centrale si inserira' comunque, ESCLUDENDO")
            print("quelle zone. Resteranno scoperte finche' non le reinserisci.")
        else:
            print("ForceArm e' spento: l'inserimento probabilmente fallira'.")

    if not chiedi_conferma(modo):
        return
    if totale:
        await panel.arm_away()
    else:
        await panel.arm_stay()
    await asyncio.sleep(1.5)
    print(f"\nora risulta: {(await panel.status()).name}")
    await conferma_dal_registro(panel)


async def bypass(panel: Panel, zone: list) -> None:
    for z in zone:
        marchio = " [ESCLUSA]" if z.flags & ZoneFlag.BYPASS else ""
        print(f"  {z.number:>3}  {z.name}{marchio}")
    scelta = input("\nnumero zona (invio per annullare): ").strip()
    if not scelta.isdigit():
        return
    numero = int(scelta)
    corrente = next((z for z in zone if z.number == numero), None)
    if corrente is None:
        print("zona non in uso.")
        return
    era_esclusa = bool(corrente.flags & ZoneFlag.BYPASS)
    azione = "REINSERIRE" if era_esclusa else "ESCLUDERE"
    if not chiedi_conferma(f"{azione} la zona {numero} ({corrente.name})"):
        return

    await panel.set_bypass(numero, not era_esclusa)
    await asyncio.sleep(1.0)
    dopo = next((z for z in await panel.zones() if z.number == numero), None)
    adesso = bool(dopo.flags & ZoneFlag.BYPASS) if dopo else None
    print(f"\nzona {numero}: esclusa = {adesso} (prima era {era_esclusa})")
    if adesso == era_esclusa:
        print("ATTENZIONE: lo stato non e' cambiato. Il comando non ha avuto effetto.")
    await conferma_dal_registro(panel)


async def uscita(panel: Panel) -> None:
    numero = input("numero uscita (invio per annullare): ").strip()
    if not numero.isdigit():
        return
    acceso = input("accendere? [s/N]: ").strip().lower().startswith("s")
    if not chiedi_conferma(f"{'ACCENDERE' if acceso else 'SPEGNERE'} l'uscita {numero}"):
        return
    from aiomeian import commands as cmd
    await panel.client.raw_request(
        cmd.WRITE["OpSwitch"].path, cmd.operate_switch(int(numero), acceso),
        idempotent=False)
    print("comando inviato.")
    await conferma_dal_registro(panel)


MENU = """
  1  stato e zone
  2  escludi / reinserisci una zona
  3  inserimento PARZIALE (stay)
  4  inserimento TOTALE
  5  disinserimento
  6  annulla allarme in corso
  7  comanda un'uscita
  0  esci
"""


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=18034)
    args = ap.parse_args()

    # Questo e' l'unico strumento del repo che scrive sulla centrale: la politica
    # elenca una per una le operazioni del menu (lista bianca), e ogni scelta
    # chiede comunque una conferma battuta a mano.
    politica = AccessPolicy.control(
        Operation.ARM_AWAY, Operation.ARM_STAY, Operation.DISARM,
        Operation.CANCEL_ALARM, Operation.BYPASS_ZONE, Operation.OPERATE_SWITCH,
    )
    async with MeianClient(args.host, args.port, timeout=8, policy=politica) as client:
        panel = Panel(client)
        panel.on_event(lambda evento: print(f"\n>>> EVENTO: {evento}"))
        zone = await mostra_stato(panel)

        while True:
            print(MENU)
            try:
                scelta = input("scelta: ").strip()
            except (EOFError, KeyboardInterrupt):
                return 0
            try:
                if scelta == "1":
                    zone = await mostra_stato(panel)
                elif scelta == "2":
                    await bypass(panel, zone)
                    zone = await panel.zones()
                elif scelta in ("3", "4"):
                    await inserisci(panel, zone, totale=(scelta == "4"))
                elif scelta == "5":
                    if chiedi_conferma("DISINSERIRE l'impianto"):
                        await panel.disarm()
                        await asyncio.sleep(1.0)
                        print(f"ora risulta: {(await panel.status()).name}")
                        await conferma_dal_registro(panel)
                elif scelta == "6":
                    if chiedi_conferma("ANNULLARE l'allarme in corso"):
                        await panel.cancel_alarm()
                        await asyncio.sleep(1.0)
                        print(f"ora risulta: {(await panel.status()).name}")
                elif scelta == "7":
                    await uscita(panel)
                elif scelta == "0":
                    return 0
            except MeianError as err:
                # Un comando di scrittura non viene mai ritentato di nascosto:
                # se non e' arrivata risposta, NON sai se ha avuto effetto.
                print(f"\nERRORE: {err}")
                print("Verifica lo stato con l'opzione 1 prima di riprovare.")


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
