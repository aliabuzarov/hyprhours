"""Focus mode: a timed session that keeps you away from distractions.

Outside a session nothing here runs: no windows are moved and no notifications are sent.
"""

import math
import time
from dataclasses import dataclass, field

from . import rules

DISTRACTION = "distraction"
BLOCKED_WORKSPACE = "special:blocked"


def fmt_remaining(seconds: float) -> str:
    """Countdowns round up: a fresh 25-min session shows '25m', not '24m'."""
    from .daemon import fmt_duration

    return fmt_duration(math.ceil(seconds / 60) * 60 if seconds >= 60 else seconds)


def classify(r: rules.Rules | None, app_class: str | None, title: str | None) -> str | None:
    """'block' if the app itself is a distraction (its class alone decides: YouTube/X web app,
    Steam...), 'nudge' if only its title is (a browser tab), else None."""
    if r is None:
        return None
    if r.categorize(app_class, None) == DISTRACTION:
        return "block"
    if r.categorize(app_class, title) == DISTRACTION:
        return "nudge"
    return None


@dataclass
class FocusSession:
    start: float
    end: float
    blocked: dict[str, str] = field(default_factory=dict)  # window address -> workspace to restore
    blocked_labels: list[str] = field(default_factory=list)
    nudges: int = 0

    def remaining(self, now: float | None = None) -> float:
        return max(0.0, self.end - (time.time() if now is None else now))

    def record_block(self, address: str, workspace: str, label: str) -> None:
        self.blocked.setdefault(address, workspace)  # keep the original workspace if re-blocked
        if label not in self.blocked_labels:
            self.blocked_labels.append(label)

    def summary(self, by_category: dict[str, float], now: float) -> str:
        """e.g. '50m session · Coding 41m · Study 6m\\nBlocked: YouTube, X\\n2 nudges back to work'."""
        from .daemon import fmt_duration

        top = sorted(by_category.items(), key=lambda kv: kv[1], reverse=True)[:3]
        first = [f"{fmt_duration(min(now, self.end) - self.start)} session"]
        first += [f"{cat.capitalize()} {fmt_duration(s)}" for cat, s in top if s >= 60]
        lines = [" · ".join(first)]
        if self.blocked_labels:
            lines.append("Blocked: " + ", ".join(self.blocked_labels))
        if self.nudges:
            lines.append(f"{self.nudges} nudge{'s' if self.nudges != 1 else ''} back to work")
        return "\n".join(lines)
