"""MK7 zone pagination and flags (GPL-3.0-or-later)."""
# Modified/added 2027-01-01 by LucaXTech project contributors.
from collections.abc import Mapping

def collect_pages(read_page, start=0, max_total=512):
    """Use actual contiguous L fields, not inconsistent Ln. Never invent positions."""
    if type(start) is not int or start < 0:
        raise ValueError("Invalid offset")
    result = []
    offset = start
    expected_total = None
    while True:
        page = read_page(offset)
        if not isinstance(page, Mapping) or page.get("Err") != 0:
            raise ValueError("Invalid page or remote error")
        total = page.get("Total")
        if type(total) is not int or not 0 <= total <= max_total or offset > total:
            raise ValueError("Invalid zone total")
        if expected_total is not None and total != expected_total:
            raise ValueError("Zone total changed during read")
        expected_total = total
        fields = {int(k[1:]): v for k,v in page.items()
                  if isinstance(k,str) and k.startswith("L") and k[1:].isdigit()}
        if offset == total:
            if fields:
                raise ValueError("Unexpected trailing data")
            return result
        n = len(fields)
        if not n or set(fields) != set(range(n)) or offset + n > total:
            raise ValueError("Incomplete/noncontiguous page")
        result.extend(fields[i] for i in range(n))
        offset += n
        if offset == total:
            return result

def flags(raw):
    if type(raw) is not int or raw < 0:
        return None
    return {"in_use": bool(raw & 1), "alarm": bool(raw & 2),
            "bypassed": bool(raw & 4), "fault": bool(raw & 8),
            "battery_low": bool(raw & 16), "loss": bool(raw & 32)}

def named_zones(zones, states):
    """Use absolute zone positions as IDs; skip unnamed placeholders."""
    if len(zones) != len(states):
        raise ValueError("Zone/status length mismatch")
    sensors = {}
    for idx, z in enumerate(zones):
        if not isinstance(z, Mapping) or not str(z.get("Name") or "").strip():
            continue
        if not isinstance(z.get("Type"), int) or z["Type"] <= 0:
            continue
        ident = f"zone-{idx+1:03d}"
        sensors[ident] = {"id": ident, "zone": dict(z), "index": idx, "state": states[idx]}
    return sensors


def reset_observation(sensor):
    """Forget evidence across disconnects, invalid samples and restarts."""
    sensor["_observed_open"] = None
    sensor["last_observed_transition"] = None


def track_observation(sensor, raw, read_at, previous_read_at):
    """Only a change between consecutive verified normal open/closed samples counts.

    The timestamp is when we observed the change, not the physical event time.
    No evidence is made from the first sample, a long gap, alarms, bypass,
    power/battery faults or supervision loss.
    """
    consecutive = previous_read_at is not None and 0 < (read_at - previous_read_at).total_seconds() <= 90
    if type(raw) is not int or raw not in (1, 9):
        reset_observation(sensor)
        return
    if not consecutive:
        reset_observation(sensor)
    current = raw == 9
    previous = sensor.get("_observed_open")
    if previous is not None and previous != current:
        sensor["last_observed_transition"] = read_at.isoformat()
    sensor["_observed_open"] = current
