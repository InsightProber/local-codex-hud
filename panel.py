"""Compose the native Codex footer with small, theme-aware UI elements."""

import unicodedata
from pathlib import Path
from typing import TypeGuard

STATES = {
    "working": "info",
    "thinking": "info",
    "starting": "secondary",
    "waiting": "warning",
    "ready": "success",
}
AGENTS = ("running", "waiting", "completed", "failed", "stopped", "unknown")
COLORS = {"running": "green", "waiting": "yellow", "failed": "red"}


def label(value, width=36):
    """Strip control sequences and bound the size of optional local labels."""
    value = str(value or "")[:256]
    text = " ".join("".join(c if unicodedata.category(c)[0] != "C" else " " for c in value).split())
    return text if len(text) <= width else text[: width - 1] + "…"


def number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1e18


def count(value):
    for scale, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if value >= scale:
            return f"{value / scale:.1f}{suffix}"
    return str(int(value))


def duration(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    prefix = f"{hours}:" if hours else ""
    return f"{prefix}{minutes:02}:{seconds:02}"


def text(value, color="status-metadata", bold=False):
    props = {"color": color, "maxLines": 1}
    if bold:
        props["weight"] = "bold"
    return {"type": "text", "props": props, "children": [value]}


def row(*items):
    props = {"gap": 2, "wrap": "nowrap", "rowGap": 0}
    return {"type": "row", "props": props, "children": [i for i in items if i]}


def session_link(value, href, color):
    item = text(value, color, True)
    if href:
        item["children"] = [{"type": "link", "props": {"href": href}, "children": [value]}]
    return item


def quota(account):
    limits = [entry for entry in account.get("rate_limits") or [] if isinstance(entry, dict)]
    if not limits:
        return []
    limit = next((entry for entry in limits if entry.get("limit_id") == "codex"), limits[0])
    result = []
    for key, fallback in (("primary_limit", "Primary"), ("secondary_limit", "Secondary")):
        window = limit.get(key) or {}
        used = window.get("used_percent")
        if not number(used):
            continue
        minutes = window.get("window_minutes")
        name = fallback
        if number(minutes) and minutes:
            if minutes == 10080:
                name = "Week"
            elif minutes % 1440 == 0:
                name = f"{minutes // 1440}d"
            elif minutes % 60 == 0:
                name = f"{minutes // 60}h"
            else:
                name = f"{minutes}m"
        left = max(0, 100 - used)
        if limit.get("limit_id") not in (None, "", "codex"):
            scope = label(limit.get("limit_name") or limit["limit_id"], 18)
            name = f"{scope} {name}"
        result.append(text(f"{name} {left:.0f}% left", "yellow" if left <= 15 else "status-limit"))
    return result


def usage_row(usage, turn):
    speed = turn.get("speed")
    metric = f"≈{speed:.1f}" if number(speed) else "—"
    fields = [text(f"Turn avg {metric} tok/s", "cyan", number(speed))]
    context = usage.get("context") or {}
    used = context.get("used_percentage")
    size = context.get("context_window_size")
    if not number(used) and number(size) and size and number(context.get("used_tokens")):
        used = context["used_tokens"] * 100 / size
    if number(used):
        bars = min(8, round(used * 8 / 100))
        meter = "━" * bars + "─" * (8 - bars)
        fields.append(
            text(f"Ctx {meter} {used:.0f}% used", "yellow" if used >= 80 else "status-usage")
        )
    totals = usage.get("total") or {}
    for key, title in (
        ("total_input_tokens", "In"),
        ("output_tokens", "Out"),
        ("cache_read_input_tokens", "Cached"),
    ):
        value = totals.get(key)
        if number(value) and (value or title != "Cached"):
            fields.append(text(f"{title} {count(value)}", "status-usage"))
    return row(*fields)


def activity_row(agents, turn, account):
    """Keep the live count and first task visible even in a three-line footer."""
    fields = []
    if agents:
        group = agents[0].get("href", "").partition("#")[0]
        fields.append(session_link("Agents", group, "status-state"))
        totals = {key: sum(a["state"] == key for a in agents) for key in AGENTS}
        for key in ("running", "waiting"):
            if totals[key] or key == "running":
                fields.append(text(f"{totals[key]} {key}", COLORS[key]))
        active = [a for a in agents if a["state"] in ("running", "waiting")]
        for agent in active[:3]:
            name = label(agent["name"], 20 if len(active) == 1 else 13)
            detail = label(agent.get("activity"), 22)
            if len(active) > 1:
                detail = detail.removeprefix("Last: ")[:10]
            elapsed = agent.get("elapsed")
            if number(elapsed) and len(active) == 1:
                name += " " + duration(elapsed)
            fields.append(
                session_link(f"{name} · {detail}", agent.get("href"), COLORS[agent["state"]])
            )
        if len(active) > 3:
            fields.append(session_link(f"+{len(active) - 3} more", group, "accent"))
        for key in AGENTS[2:]:
            if totals[key]:
                fields.append(
                    session_link(f"{totals[key]} {key}", group, COLORS.get(key, "status-metadata"))
                )
        if not active and group:
            for agent in agents[:2]:
                fields.append(session_link(label(agent["name"], 15), agent.get("href"), "accent"))
    elif turn.get("active"):
        fields.append(text("Agents", "status-state", True))
        fields.append(text("No children reported"))
    fields.extend(quota(account))
    if not fields:
        fields.append(text("Local HUD", "accent", True))
        if not turn.get("started_at"):
            fields.append(text("Usage appears after the first response"))
    fields.append(text("/subagents", "status-path"))
    return row(*fields)


def render(state, turn, agents, branch=""):
    thread = state.get("thread") or {}
    model = thread.get("model") or {}
    name = label(model.get("display_name") or model.get("id") or "Codex")
    effort = label(model.get("reasoning_level"), 12)
    if effort and not name.lower().endswith(" " + effort.lower()):
        name += " " + effort
    status = (thread.get("agent") or {}).get("state")
    status = status if status in STATES else "starting"
    badge = {"type": "badge", "props": {"color": STATES[status]}, "children": [status.title()]}
    cwd = (thread.get("workspace") or {}).get("cwd") or ""
    project = label(Path(cwd).name, 30)
    elapsed = turn.get("elapsed")
    progress = turn.get("progress")
    activity = label(turn.get("activity"), 26) if status != "ready" else ""
    head = row(
        badge,
        text(name, "status-model", True),
        text(project, "status-path") if project else None,
        text("git " + label(branch, 22), "status-branch") if branch else None,
        text(duration(elapsed)) if number(elapsed) else None,
        text(activity, "status-state") if activity else None,
        text(f"Plan {progress[0]}/{progress[1]}", "status-progress") if progress else None,
    )
    lines = [
        head,
        usage_row(thread.get("usage") or {}, turn),
        activity_row(agents, turn, state.get("account") or {}),
    ]
    return {"type": "col", "props": {"gap": 0}, "children": lines}
