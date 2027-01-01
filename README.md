<div align="center">
  <img src="custom_components/meian/brand/icon.png" width="104" alt="aiomeian project logo">
  <h1>aiomeian</h1>
  <p><strong>Your alarm system. Your Home Assistant.</strong></p>
  <p>Open-source integrations for Meian and GUARD iALARM-MK alarm panels.</p>
  <p>
    <a href="https://github.com/LucaXTech/aiomeian/actions/workflows/test.yml"><img alt="Legacy tests" src="https://github.com/LucaXTech/aiomeian/actions/workflows/test.yml/badge.svg"></a>
    <a href="https://github.com/LucaXTech/aiomeian/actions/workflows/test-mk7.yml"><img alt="MK7 tests" src="https://github.com/LucaXTech/aiomeian/actions/workflows/test-mk7.yml/badge.svg"></a>
    <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white">
    <img alt="Home Assistant" src="https://img.shields.io/badge/Home%20Assistant-Custom%20integration-18BCF2?logo=homeassistant&logoColor=white">
  </p>
  <p><a href="#choose-your-integration">Get started</a> · <a href="README.it.md">Italiano</a> · <a href="https://github.com/LucaXTech/aiomeian/issues">Report an issue</a></p>
</div>

---

## Choose your integration

Two independent integrations, one project. The right choice depends on your alarm panel generation.

| | **Meian / legacy iAlarm** | **GUARD iALARM-MK / MK7** |
|---|---|---|
| Connection | Local TCP, persistent push | Authenticated vendor remote service |
| Internet dependency | No cloud required | Internet and vendor availability required |
| Home Assistant domain | `meian` | `ialarm-mk` |
| Alarm control | Optional, explicitly enabled | Total / partial arming and disarming |
| Wired and wireless zones | Yes, firmware-dependent | Yes, named zone discovery and pagination |
| Freshness diagnostics | Last successful complete read | Last successful complete read |
| Current component | **0.2.0** | **1.0.4** |
| Guide | [Legacy installation](docs/HACS.md) | [MK7 installation](integrations/ialarm-mk/README.md) |

> **MK7 is not a local API.** The newer platform uses a different connection and authentication model. Do not select the legacy integration for MK7 simply because both products share the iAlarm name.

## What you can do

- View the central alarm state in Home Assistant and use explicitly supported alarm controls.
- Monitor named wired and wireless zones with appropriate binary sensors.
- Use freshness timestamps to distinguish a verified reading from stale state.
- Build automations around documented entities, while treating unknown or unavailable readings conservatively.
- Test and develop offline with an included legacy emulator and MK7 regression suite.

### New in iAlarm-MK 1.0.4

Each named zone can now appear as a separate logical device, so doors, windows and motion detectors can be assigned to Home Assistant areas individually. Existing entity registry keys are preserved by design. Pagination has been corrected for higher-numbered wired zones, and the integration includes observed zone-change timestamps and last-complete-read diagnostics.

See the [MK7 changelog](integrations/ialarm-mk/CHANGELOG.md) for the full release history and limitations.

## Installation

### Home Assistant — MK7

1. Back up your Home Assistant configuration.
2. Copy the complete [`ialarm-mk` component](integrations/ialarm-mk/custom_components/ialarm-mk/) into `<HA config>/custom_components/ialarm-mk/`.
3. Check configuration and restart Home Assistant.
4. In **Settings → Devices & services → Add integration**, select **iAlarm-MK Integration**.
5. Configure your own device ID and password in Home Assistant. Verify the panel state and zone readings before enabling automations.

Keep the existing configuration entry when upgrading. The [full guide](integrations/ialarm-mk/README.md) includes migration and rollback guidance. Manual installation is supported; MK7 HACS distribution has not yet been validated.

### Home Assistant — legacy Meian

Copy [`custom_components/meian`](custom_components/meian/) into the Home Assistant configuration directory, restart, and add **Meian / iAlarm**. The integration uses a persistent local connection and defaults to read-only. Control can be opted into explicitly.

See the [installation guide](docs/HACS.md) and [entity contract](docs/HA_CONTRACT.md).

### Python library — legacy Meian

The standalone asynchronous client only uses the Python standard library. The following example is read-only and uses a reserved documentation address.

```bash
git clone https://github.com/LucaXTech/aiomeian.git
cd aiomeian
pip install -e .
```

```python
import asyncio
from aiomeian import MeianClient, Panel

async def main():
    async with MeianClient("192.0.2.10") as client:
        panel = Panel(client)
        print(await panel.status())
        for zone in await panel.zones():
            print(zone)

asyncio.run(main())
```

For local diagnostics, the CLI provides read-only operations including `info`, `zones`, `log` and `capabilities`. Run `python -m aiomeian --help` for details.

## Quality and development

| Test suite | Scope |
|---|---|
| Legacy library | Protocol, access policy, emulator, packaging, privacy and vendored consistency |
| Legacy HA integration | Entities, read-only defaults, reconnect, event and freshness semantics |
| MK7 | Pagination, state mapping, zone devices, freshness and observed transitions |

```bash
pip install -e ".[dev]"
pytest tests --ignore=tests/ha
python scripts/sync_vendored.py --check
python scripts/privacy_scan.py

cd integrations/ialarm-mk
python -m unittest discover -s tests -v
python tools/build_zip.py
```

The HA test harness has its own pinned requirements. See [CI workflows](.github/workflows/) for the actual test matrix and results. The MK7 offline suite does not constitute a complete live hardware acceptance test. Neither integration is a certified or manufacturer-supported security system.

## Security and privacy

Use only devices you own or are authorized to manage. Keep alarm controllers on a trusted, isolated network and never expose legacy protocol ports to the Internet. Device support varies by firmware. The MK7 connection depends on the vendor service; transport encryption and local operation must not be assumed.

Never post credentials, raw diagnostic captures, or actual installation identifiers in issues. See [SECURITY.md](SECURITY.md) for responsible reporting and [CONTRIBUTING.md](CONTRIBUTING.md) for development guidance.

## Project structure

```text
src/aiomeian/                  Legacy asynchronous Python client
custom_components/meian/      Legacy Home Assistant integration
integrations/ialarm-mk/        MK7 Home Assistant component and tests
docs/                         Installation and protocol documentation
tests/                        Legacy emulator and regression tests
```

## Credits and licenses

Independent community project, not affiliated with or endorsed by Meian, GUARD Engineering, Antifurto365, or Home Assistant.

- Legacy `aiomeian`: [Apache-2.0](LICENSE).
- MK7 combined work: [GPL-3.0-or-later](integrations/ialarm-mk/LICENSE), retaining the original MIT and GPL notices in the component and library. Read [NOTICE.md](integrations/ialarm-mk/NOTICE.md).
- Legacy interoperability references: [wildstray/meian-client](https://github.com/wildstray/meian-client), [maxill1/node-ialarm](https://github.com/maxill1/node-ialarm), [RyuzakiKK/pyialarm](https://github.com/RyuzakiKK/pyialarm), and [bigmoby/pyasyncialarm](https://github.com/bigmoby/pyasyncialarm).

Maintained by [LucaXTech](https://github.com/LucaXTech).
