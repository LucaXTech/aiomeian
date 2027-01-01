# iAlarm-MK for Home Assistant

Unofficial community-maintained adaptation of the component supplied by GUARD
support. Designed for iALARM-MK panels; specifically validated on the MK7
3XXXC / firmware V1.15F_SIA_TCP with Home Assistant Core 2026.12.3.

## Features

- Authenticated remote communication through the original vendor protocol
  and server (not a local API and not an IFTTT integration).
- Alarm entity: total/away, partial/home, disarm and observed alarm state.
- Named radio and wired zones; robust pagination beyond the first response.
- An independently assignable logical device for each zone from v1.0.4,
  preserving the existing entity registry keys.
- 30-second polling with push-triggered refreshes, last complete read timestamp.
- Zone flags, where supported, and time of a verified change observed by polling.
- Optional Home Assistant PIN protection for disarm.

The underlying connection and framing are inherited from the vendor-supplied
library. Do not assume transport encryption or local availability. A separate
SIA receiver may be useful for local event reporting but is not part of this
integration.

## Install / update

This is a custom component, not an official Home Assistant integration.
Manual installation is supported; HACS installation has not been validated.

1. Back up the current Home Assistant configuration and custom component.
2. Extract the installation archive (or copy the directory
   `custom_components/ialarm-mk` from this subproject source) so
   `<HA config>/custom_components/ialarm-mk/manifest.json` exists.
3. Check configuration and restart Home Assistant. For updates, retain the
   existing config entry — **do not remove and re-add the integration**.
4. For a first installation: Settings > Devices & services > Add integration
   > iAlarm-MK Integration, enter the device ID and password of your own panel,
   enable sensors and choose the disarm PIN option. Never put secrets in Git.
5. Check the alarm state and zone readings against the physical panel before
   relying on automations. Existing systems should check fresh reads after
   restart, that entity IDs are unchanged, and review any automation that
   targets a device ID or area rather than an entity ID.

From v1.0.4 each zone device has the zone's name. Open its settings to assign
it to an existing area. No names or area mappings specific to an individual
home are shipped. Existing user-supplied entity name/area overrides are not
deleted. Each zone remains part of the same integration/config entry.

### Upgrade and rollback notes

v1.0.4 intentionally changes **device** associations, not entity registry keys.
The panel retains its MAC-based identity. Home Assistant Core 2026.12.3
reuses existing entity registry records by domain/platform/unique ID and
updates the associated device ID. The migration was confirmed on one running Core installation: existing entity IDs were retained, named zone devices were assigned independently, and panel state and freshness were reported. If unexpected entity IDs appear on other installations, do not
repair production automations by guessing. Restore the backup and
investigate. If rolling back, restore the previous component with Core
stopped; inspect any leftover logical zone devices before manually deleting
them. No automatic registry deletion is performed.

## Test and build (offline)

From the repository root, no alarm or network access is required:

```sh
cd integrations/ialarm-mk
python -m unittest discover -s tests -v
python -m compileall -q custom_components tests tools
python tools/build_zip.py
```

The regression suite exercises pagination, protocol mock responses, state
verification, freshness, observed transitions and zone device metadata.
It is not an end-to-end Home Assistant runtime simulation. The v1.0.4
registry migration and basic live readings have been confirmed on one MK7
installation; this is not a full hardware or automation acceptance test. The 1.0.3 base has been
installed and observed reporting the central state, wired/radio zone states
and fresh reads. Total, partial and disarm were demonstrated with the
authenticated vendor library; complete automation scenarios have not yet been verified after migration.

## Limitations

- Remote service dependency; offline availability is not guaranteed.
- The observed change time is a polling observation, not the physical event
  occurrence time; short openings between samples can be missed.
- Zone bit 8 may represent an open contact or a fault. Other inherited flags,
  including low battery and loss, have not all been physically validated.
  No battery percentage or separate tamper status is inferred.
- Sensor discovery and push framing are not fully exercised by the offline suite.

## License

Combined work: GPL-3.0-or-later. Original MIT component notices and GPL
library license retained. See [NOTICE.md](NOTICE.md) and [LICENSE](LICENSE).
GUARD and iALARM are names of their respective owners; this project is
unofficial.
