"""Pure reviewer selection, extracted from a real multi-provider coordination system."""
import datetime as dt
import math

EFFORTS = ("low", "medium", "high")


def instant(value):
    value = dt.datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if not isinstance(value, dt.datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must include a timezone offset")
    return value


def finite_number(value, minimum=0):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value) and value >= minimum)


def configuration(config):
    providers = config["providers"]
    if not isinstance(providers, dict) or len(providers) < 2:
        raise ValueError("at least two independent provider families are required")
    for family, settings in providers.items():
        if not isinstance(family, str) or not family or not settings.get("model"):
            raise ValueError("every family needs a model identifier")
        if "enabled" in settings and type(settings["enabled"]) is not bool:
            raise ValueError("enabled must be boolean")
        if settings.get("expires_at"):
            instant(settings["expires_at"])
    for worker, peers in config["routes"].items():
        if worker not in providers or not peers or len(set(peers)) != len(peers):
            raise ValueError("invalid worker or duplicate/empty reviewer route")
        if any(peer not in providers or peer == worker for peer in peers):
            raise ValueError("review must use a different provider family")
    for key in ("fresh_seconds", "busy_fallback_seconds"):
        if key in config and not finite_number(config[key]):
            raise ValueError("invalid policy interval")
    return config


def quota_status(row, now, fresh_seconds=900):
    result = {"fresh": False, "remaining_percent": None}
    try:
        age = (instant(now) - instant(row["updated_at"])).total_seconds()
        remaining = row["remaining_percent"]
        if not finite_number(remaining) or remaining > 100:
            return result
        if -60 <= age <= fresh_seconds and not row.get("error"):
            result.update(fresh=True, remaining_percent=remaining)
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return result


def policy(level, provider, quota, now, fresh_seconds=900):
    if type(level) is not int or level not in (1, 2, 3, 4):
        raise ValueError("review level must be 1..4")
    now = instant(now)
    floor = "medium" if level >= 3 else "low"
    q = quota_status(quota, now, fresh_seconds)
    remaining = q["remaining_percent"]
    reason = "available"
    if provider.get("enabled", True) is not True:
        reason = "disabled"
    elif provider.get("expires_at") and now >= instant(provider["expires_at"]):
        reason = "expired"
    elif q["fresh"] and remaining < 10:
        reason = "quota-low"
    effort = EFFORTS[min(2, EFFORTS.index(floor) + 1)] if q["fresh"] and remaining > 50 else floor
    return {"enabled": reason == "available", "reason": reason, "model": provider["model"],
            "effort": effort, "floor": floor, "quota": q}


def choose(worker_family, config, quotas, availability, level, now):
    """worker_family must come from trusted execution records, never a model claim.

    Missing availability is unknown/unavailable. busy_seconds=null explicitly means idle.
    This function neither runs a model nor authenticates the supplied execution record.
    """
    configuration(config)
    now = instant(now)
    peers = config["routes"].get(worker_family, [])
    if not peers:
        return {"status": "controller", "reason": "unknown-worker-or-no-route", "provider": None}
    states = {}
    for family in peers:
        pol = policy(level, config["providers"][family], quotas.get(family, {}), now,
                     config.get("fresh_seconds", 900))
        state = availability.get(family, {})
        known = state.get("known") is True and "busy_seconds" in state
        busy = state.get("busy_seconds")
        if busy is not None and not finite_number(busy):
            raise ValueError("busy_seconds must be null or a nonnegative number")
        states[family] = {"policy": pol, "known": known, "busy": busy}
    grace = config.get("busy_fallback_seconds", 300)
    first = states[peers[0]]
    if first["known"] and first["policy"]["enabled"] and first["busy"] is not None and first["busy"] <= grace:
        return {"status": "wait", "provider": None, "reason": "preferred-reviewer-busy"}
    for family in peers:
        state = states[family]
        if state["known"] and state["policy"]["enabled"] and state["busy"] is None:
            return {"status": "ready", "provider": family, "reason": "independent-reviewer",
                    **state["policy"]}
    waiting = any(s["known"] and s["policy"]["enabled"] and s["busy"] is not None for s in states.values())
    return {"status": "wait" if waiting else "controller", "provider": None,
            "reason": "no-idle-independent-reviewer" if waiting else "no-available-independent-reviewer"}
