"""Configurable execution planning. Produces advice, never executes commands."""
from .review import instant


def plan(request, config, now):
    now = instant(now)
    workers = config["workers"]
    default = config["default_worker"]
    if default not in workers:
        raise ValueError("default worker is not configured")
    chosen = request.get("worker")
    if chosen and chosen not in workers:
        raise ValueError("unknown explicitly requested worker")
    reason = "explicit" if chosen else "kind-match"
    if not chosen:
        chosen = config.get("kind_routes", {}).get(request.get("kind"), default)
    if chosen not in workers:
        raise ValueError("kind route references an unknown worker")
    settings = workers[chosen]
    sensitive = request.get("sensitive", False)
    if type(sensitive) is not bool:
        raise ValueError("sensitive must be boolean")
    if sensitive and settings.get("allow_sensitive") is not True:
        return {"status": "controller", "worker": None, "reason": "sensitive-scope"}
    if settings.get("enabled", True) is not True:
        return {"status": "controller", "worker": None, "reason": "worker-disabled"}
    if settings.get("expires_at") and now >= instant(settings["expires_at"]):
        return {"status": "controller", "worker": None, "reason": "worker-expired"}
    return {"status": "planned", "worker": chosen, "reason": reason,
            "executes": False, "grants_permission": False}
