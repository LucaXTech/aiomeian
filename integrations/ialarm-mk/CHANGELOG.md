# Changelog

## 1.0.4 — 2027-01-01

- Register each named alarm zone as an independent logical device, with its
  zone name as the device name and its binary sensor as the main entity.
- Preserve existing config entries, entity registry unique IDs, entity ID
  suggestions, device classes, panel identity, poll/push behavior, and states.
- Devices can be assigned individually to Home Assistant areas; no areas are
  created automatically. Zones deliberately do not use a parent device name.
- Add offline regression tests for device identity, names, collisions,
  relabeling, and unchanged state properties.
- First source distribution in the existing aiomeian repository, reproducible
  package and offline CI workflow.
- Runtime migration confirmed on Core 2026.12.3: existing entity IDs
  retained, independent zone devices, basic live state/read timestamp.
  Complete automation scenarios still require field validation.

## 1.0.3 — 2027-01-01

- Add verified zone transition timestamps and atomic read timestamp on panel.
- Do not infer changes from first reads, failed reads or long gaps.
- Used in a supervised production installation; basic entity states and
  freshness confirmed. Complete automation scenarios not yet validated.

## 1.0.2 — 2027-01-01

- Add diagnostic timestamp for the last complete authenticated read.
- Preserve previous read timestamp on failed or partial reads.

## 1.0.1 — 2027-01-01

- Fix pagination by reading actual contiguous response fields, including
  higher-numbered wired zones.
- Stable zone IDs, named-zone discovery and status flags.
- Verified command outcomes; polling fallback and optional HA PIN behavior.
