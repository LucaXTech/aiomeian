# Home Assistant integration contract (legacy Meian)

Status: `meian` **0.2.0** (config entry 1.2). This document specifies the stable entity IDs, freshness and access-policy semantics. **[FACT]** means code/tests; hardware compatibility is not universal.

## 1. Entities

| Entity ID (contract) | What | Notes |
|---|---|---|
| `alarm_control_panel.meian` | Panel state | Read-only by default (§3) |
| `sensor.meian_last_successful_read` | Timestamp of the last authoritative state read | Diagnostic, `device_class: timestamp` (§4) |
| `binary_sensor.meian_<zone>` | One per zone in use (open/closed, attributes: bypass, alarm, radio, lost) | Names come from the panel; not part of the contract |
| `binary_sensor.meian_<zone>_battery` | Low battery, radio zones only | Diagnostic |
| `event.meian_events` (`event.meian_eventi` on an Italian HA) | Panel push events (Contact ID) | Entity ID follows HA language and is not part of the contract; its **`event_type` values are** (§1a) |

- [FACT] The two contract IDs are **suggested explicitly** to the entity registry
  (`ALARM_ENTITY_ID`, `LAST_READ_ENTITY_ID` in `const.py`). They do not depend on the HA
  language (Italian generates "native" entity IDs from translated names, so a translated
  sensor name would otherwise become `sensor.meian_ultima_lettura_riuscita`) nor on the name
  the panel reports. Tested in `en`, `it`, `de` (`tests/ha/test_init.py::test_contratto_id_entita`).
- [FACT] Device name is fixed to `Meian`; unique IDs are `<panel MAC>-panel`,
  `<panel MAC>-last_successful_read`, … (MAC from the config entry, verified at every setup).
- [FACT] An **existing entity-registry entry wins**: HA never renames a registered entity.
  A second Meian panel would get `_2` suffixes. See §8 for the acceptance procedure.

## 1a. Event types (stable keys)

[FACT] `event_type` is a stable, language-independent key, one per Contact ID code the
library knows (`aiomeian.const.CID_EVENT_KEYS`). Automations must match on these keys only;
the human-readable name comes from the translations (`en`, `it`) and the raw code stays in
the `codice` attribute. Codes not in the table produce `unknown`. The panel does **not**
report plain zone open/close as events (see §5), so there are no such keys.

| CID | `event_type` |
|---|---|
| 1100 | `medical_alarm` |
| 1110 | `fire_alarm` |
| 1120 | `panic_alarm` |
| 1121 | `duress_alarm` |
| 1130 | `burglary_alarm` |
| 1131 | `perimeter_alarm` |
| 1132 | `interior_alarm` |
| 1133 | `alarm_24h` |
| 1134 | `entry_exit_alarm` |
| 1137 | `tamper` |
| 1301 | `ac_power_lost` |
| 1302 | `panel_battery_low` |
| 1350 | `communication_trouble` |
| 1381 | `sensor_supervision_lost` |
| 1384 | `sensor_battery_low` |
| 1401 | `disarm` |
| 1441 | `disarm_partial` |
| 1455 | `arm_failed` |
| 1570 | `zone_bypassed` |
| 1602 | `periodic_test` |
| 3110 | `fire_alarm_restored` |
| 3130 | `burglary_alarm_restored` |
| 3131 | `perimeter_alarm_restored` |
| 3132 | `interior_alarm_restored` |
| 3133 | `alarm_24h_restored` |
| 3134 | `entry_exit_alarm_restored` |
| 3137 | `tamper_restored` |
| 3301 | `ac_power_restored` |
| 3302 | `panel_battery_restored` |
| 3350 | `communication_restored` |
| 3381 | `sensor_supervision_restored` |
| 3384 | `sensor_battery_restored` |
| 3401 | `arm_away` |
| 3441 | `arm_home` |
| 3570 | `zone_bypass_removed` |
| any other | `unknown` |

Event attributes: `codice` (raw CID), `zona` (number), `nome_zona`, `orario_centrale`.
Keys are additive: a new code gets a new key; existing keys are never renamed.

## 2. Network assumptions and security posture

- The legacy integration uses one persistent local TCP connection; no cloud dependency.
- Use a dedicated, restricted network segment and never expose the panel protocol to the Internet. The software's read-only policy does not provide network isolation.
- The panel must retain a stable address; setup checks device identity instead of silently accepting a different panel.
- The integration vendors its library and has no additional Python requirements.

## 3. Read-only default and the no-write guarantee

- [DECISION] Fresh installs are read-only: option `control_operations = []`.
- [FACT] Enforcement exists at **two independent layers**:
  1. **Library transport boundary** (`aiomeian/access.py`, `AccessPolicy`). Every request is
     classified from its real path and fields *before* any connection is opened and again
     immediately before the frame is written (`MeianClient.raw_request` and
     `MeianClient._send_locked`). Allowlist only: catalog reads, login, and write operations
     named one by one. Unknown paths, unknown `SetAlarmStatus` values, extra fields and field
     values containing XML markup (`build_xml` does not escape; a value could inject a second
     command) are **denied with every policy**. A denied request raises `OperationDenied`; zero
     bytes are sent and no connection is opened or closed (`tests/test_access.py`, with a
     byte-recording fake transport; mutation-checked).
  2. **Home Assistant entity**: in read-only mode the panel declares no features and no keypad;
     every service — including `alarm_disarm`, which HA registers for all alarm panels — raises
     `ServiceValidationError(read_only)` before reaching the library
     (`tests/ha/test_readonly.py`, which also calls entity methods and the coordinator's
     `Panel`/client directly and checks the emulator received **no** write).
- [FACT] The HA client's policy also lists the only **reads** it needs (`GetNet`,
  `GetAlarmStatus`, `GetZone`, `GetByWay`, `GetSensor`): sensitive reads (monitoring-server
  credentials, phone numbers, remote/RFID codes) are denied too.
- [FACT] The integration registers **no services** of its own (no raw command, no generic
  write) — tested.
- [FACT] Writes are never retried by the library, whatever the caller asks: retry safety comes
  from the classification, not from a flag.

## 4. Freshness: what earns `last_successful_read`

[FACT] Exactly one event earns a new value: a **complete, successful coordinator read cycle**:

1. `GetAlarmStatus` answers with a valid `DevStatus` (a known `PanelStatus`), **and**
2. `GetByWay` (zone state bitmask) completes,

after which an immutable `PanelData` snapshot is published with `read_at` = the instant the
`GetAlarmStatus` answer arrived (the oldest component of the snapshot, i.e. conservative).
The sensor value is that `read_at`; state and timestamp are published together.

Does **not** earn freshness (all tested in `tests/ha/test_freshness.py`): TCP (re)connect,
keepalive frames, push events (`@alA`), a successful non-state read (e.g. `GetNet`), the config
flow, a cycle where `GetAlarmStatus` succeeded but `GetByWay` failed, a malformed status.

Lifetime:
- [FACT] No `RestoreEntity`. After HA start or integration reload the sensor is `unknown` /
  `unavailable` (entity not yet added) until a read succeeds **in this process**; a restored
  state cache is ignored (tested with `mock_restore_cache`).
- [FACT] When reads fail the sensor **stays available with the old timestamp**, which therefore
  ages naturally; it never advances on its own.
- Polling interval 60 s; push events trigger an extra (debounced 1.5 s) read. Expected age in
  normal operation: < 61 s. Automations should reject a reading older than the 180 s bound.

## 5. Availability and state semantics of `alarm_control_panel.meian`

| Condition | State |
|---|---|
| Last read cycle failed (timeout, disconnect, malformed) | `unavailable` |
| Snapshot older than 180 s (defence in depth; normally impossible without a failure) | `unknown` |
| A write left an **unknown outcome** (control mode only) | `unknown` until a read that started after it succeeds |
| Status ARM/STAY and a zone has the ALARM bit, or status TRIGGERED | `triggered` |
| Otherwise | `disarmed` / `armed_away` / `armed_home` from `GetAlarmStatus` |

- [FACT] A push alarm event (11xx/1137) marks the zone in alarm immediately (→ `triggered`
  if armed) without touching freshness or availability; the following read confirms.
- [FACT] [from the 25 Sep 2026 field session] zone open/close is **not pushed while
  disarmed**; it appears at the next poll (≤ 60 s). Automations needing faster door/window
  state must not assume push (AM-8).

## 6. Lifecycle expectations

[FACT] (tests in `tests/ha/test_init.py`, `test_lifecycle.py`):
- One client, one reader task, one keepalive task, one push listener per config entry; reload
  ×3 leaves exactly one of each and one open TCP connection; a push after reloads is
  delivered once.
- Unload and `EVENT_HOMEASSISTANT_STOP` close the socket, cancel reader/keepalive tasks, remove
  push/disconnect listeners and cancel the reconnect timer (HA does not unload entries at
  stop, so the stop listener is required). Setup failures after connect clean up the same way.
- Panel unreachable at start → `SETUP_RETRY` with HA's own backoff; no entities, no freshness.
- Spontaneous disconnect → one reconnect timer, delays 2, 4, 8, 16, 32, 60, 60… s; the
  counter resets only after a connection that stayed up ≥ 60 s, so a panel that accepts and
  immediately closes cannot create a tight loop. Otherwise the 60 s poll reconnects lazily.
- One protocol request in flight at a time (library lock covers write *and* response);
  push frames are demultiplexed by the single reader and coexist with requests.
- Reads are retried once on a fresh connection; writes never.

## 7. Control mode (future, disabled by default)

- [DECISION] Opt-in through the options flow: `control_operations` is an **allowlist** of
  `arm_away`, `arm_home`, `disarm` (no cancel, bypass, outputs, push subscription — they exist
  in the library but are not exposed). Changing options reloads the integration and rebuilds the
  client policy.
- [FACT] `disarm` requires a PIN (digits, ≥ 4); the options flow refuses to enable it without
  one, and the entity refuses a hand-edited entry without one. Compared in constant time; never
  logged (tested), never prefilled in the form, removed from the entry when disarm is not
  allowed. It is a Home Assistant check, **not** panel authentication. It is stored in the
  config entry (HA storage and backups) like other integrations' codes.
- [FACT] Outcomes are distinguished: **confirmed** (panel `Err=0`: optimistic state until the
  next read), **rejected** (`Err≠0`: error, state unchanged), **unknown** (bytes sent, no
  answer: never retried; panel state becomes `unknown`; a repair issue is raised and cleared by
  the next successful read), **not sent** (connection failed before writing).
- [FACT] Disarm keeps priority over an in-flight arm (field fix): it closes the busy
  connection; the interrupted arm reports an unknown outcome. `PARALLEL_UPDATES = 0` on the
  panel is required for this (1 would queue the disarm behind the arm in HA).
- [DECISION] Upgrading a 0.1 (config entry 1.1) install migrates to **read-only**, removes the
  saved PIN and raises a persistent repair issue explaining how to re-enable control.

## 8. Installation acceptance

Use the offline tests first. On an authorized installation, confirm entity registry IDs, state, and freshness against the panel before enabling automations. Check behavior on communication loss and restart. Never treat an unknown or unavailable state as disarmed. Do not rely on unverified hardware behavior.
