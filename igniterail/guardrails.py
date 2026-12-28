"""Evaluate local GPU capacity and model review independence."""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ET_ZONE = "America/New_York"


def _model_id(model):
    return model.strip().rsplit("/", 1)[-1].strip().casefold()


def identify_model(model, families_map):
    if not isinstance(model, str) or not isinstance(families_map, dict):
        return "unknown", False
    model_id = _model_id(model)
    families = {
        family.strip().casefold() if isinstance(family, str) else ""
        for key, family in families_map.items()
        if model_id and isinstance(key, str) and _model_id(key) == model_id
    }
    if len(families) == 1:
        family = families.pop()
        if family and family != "unknown":
            return family, True
    return "unknown", False


def _first_sunday(year, month):
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7)


def _local_time(when, zone):
    if when.utcoffset() is None:
        raise ValueError("timestamp must include a UTC offset")
    try:
        local_zone = ZoneInfo(zone)
    except ZoneInfoNotFoundError:
        if zone != ET_ZONE:
            raise
        utc = when.astimezone(timezone.utc)
        year = utc.year
        if year < 2007:
            raise ValueError("Eastern timezone data is required for dates before 2007")
        start = datetime.combine(_first_sunday(year, 3) + timedelta(days=7),
                                 time(7), timezone.utc)
        end = datetime.combine(_first_sunday(year, 11), time(6), timezone.utc)
        local_zone = timezone(timedelta(hours=-4 if start <= utc < end else -5))
    return when.astimezone(local_zone)


def check_gpu_admission(config, when=None, active_local=0):
    """Check whether one additional local worker can start."""
    local_time = None
    quiet_hours_active = None

    def result(code, reason):
        return {"ok": code == "allowed", "code": code, "reason": reason,
                "local_time": local_time, "quiet_hours_active": quiet_hours_active}

    try:
        rules = config.get("guardrails", {})
        policy = rules.get("quiet_hours", {})
        legacy = rules.get("rth_blackout", {})
        use_legacy = (policy.get("enabled", False) is False
                      and isinstance(legacy, dict) and legacy.get("enabled") is True)
        if use_legacy:
            policy = legacy
        enabled = policy.get("enabled", False)
        zone = policy.get("timezone", ET_ZONE)
        local = _local_time(datetime.now(timezone.utc) if when is None else when, zone)
        local_time = local.isoformat()
        weekdays = policy.get("weekdays", [0, 1, 2, 3, 4])
        if (type(enabled) is not bool
                or not isinstance(weekdays, list)
                or not all(type(day) is int and 0 <= day <= 6 for day in weekdays)):
            raise ValueError("invalid GPU Quiet Hours configuration")
        start = time.fromisoformat(policy.get("start_hhmm", "07:30" if use_legacy else "09:00"))
        end = time.fromisoformat(policy.get("end_hhmm", "16:15" if use_legacy else "17:00"))
        if start.tzinfo or end.tzinfo or start >= end:
            raise ValueError("invalid GPU Quiet Hours window")
        quiet_hours_active = enabled and local.weekday() in weekdays and start <= local.time() < end
        capacity = rules.get("concurrency", {}).get("max_local_gpu", 1)
        if type(capacity) is not int or capacity < 0:
            raise ValueError("invalid local GPU capacity")
        if type(active_local) is not int or active_local < 0:
            raise ValueError("active local worker count must be a nonnegative integer")
    except (AttributeError, TypeError, ValueError, OverflowError, ZoneInfoNotFoundError) as exc:
        return result("invalid_input", str(exc))
    if quiet_hours_active:
        return result("quiet_hours", "Local GPU starts are blocked during GPU Quiet Hours.")
    if active_local >= capacity:
        return result("local_capacity", "All local GPU slots are occupied or disabled.")
    return result("allowed", "A local GPU slot is available.")


check_rth_gpu = check_gpu_admission


def check_review_eligibility(config, authors, reviewers, designers=(), safety_critical=False):
    def result(code, reason):
        return {"ok": code == "eligible", "code": code, "reason": reason}

    authors, reviewers, designers = tuple(authors), tuple(reviewers), tuple(designers)
    if not authors or not reviewers:
        return result("missing_models", "At least one author and reviewer are required.")
    families_map = config.get("model_families")
    families = {}
    for model in (*authors, *reviewers, *designers):
        family, known = identify_model(model, families_map)
        if not known:
            return result("unknown_model", f"Unknown model: {model!r}")
        families[_model_id(model)] = family
    participants = {_model_id(model) for model in (*authors, *designers)}
    author_families = {families[_model_id(model)] for model in authors}
    involved_families = {families[_model_id(model)] for model in (*authors, *designers)}
    for reviewer in reviewers:
        key = _model_id(reviewer)
        if key in participants:
            return result("reviewer_overlap", f"{reviewer} authored or designed the work.")
        if families[key] in author_families:
            return result("family_overlap", f"{reviewer} shares a family with an author.")
        if safety_critical and families[key] in involved_families:
            return result("family_overlap", f"{reviewer} shares a family with an author or designer.")
    return result("eligible", "All reviewers meet the independence requirements.")
