"""Visibility of the archived version, including the engagement counts it carries."""
from datetime import datetime, timedelta


def available(published, metadata):
    if not published or not metadata.get("first_collected_at"):
        return None
    values = [published]
    for field in ("first_collected_at", "last_snapshot_at", "updated_at"):
        value = metadata.get(field)
        if not value:
            continue
        try:
            stamp = datetime.strptime(value, "%Y/%m/%d %H:%M:%S") - timedelta(hours=8)
        except (TypeError, ValueError, OverflowError):
            return None
        values.append(stamp.isoformat())
    return max(values)
