# Installation and updates (legacy Meian)

The `meian` integration is available under `custom_components/meian`. The MK7 integration is separate; follow its [installation guide](../integrations/ialarm-mk/README.md).

## Manual installation

1. Back up your Home Assistant configuration.
2. Copy the complete `custom_components/meian` directory into your Home Assistant configuration's `custom_components` directory.
3. Check configuration and restart Home Assistant.
4. Add Meian / iAlarm in Settings → Devices & services, using your own panel address. Credentials, if needed, belong only in the integration configuration.
5. Check the [entity contract](HA_CONTRACT.md), fresh reads and zone states. Read-only is the default.

For updates, retain the existing configuration entry. To roll back, stop Home Assistant, restore the backed-up component, and restart.

## HACS

The root HACS metadata refers to the legacy Meian integration; MK7 uses the documented manual installation. HACS validation runs in CI, but do not assume any particular release has passed HACS distribution checks until the public CI results are available.

## Test

```sh
pip install -e ".[dev]"
pytest
```

See the root README and `requirements/ha-test*.txt` for the Home Assistant test matrix. Tests use synthetic data and fake transports.
