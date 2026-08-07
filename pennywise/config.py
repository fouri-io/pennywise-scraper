"""Config loading.

Hunt targets and runtime knobs live in `config.yaml`; the ntfy topic lives in
`.env` (or the real environment). Match terms are lower-cased at load time so
the matcher in `watcher.py` can do plain case-insensitive substring tests.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path

import yaml

# curl_cffi impersonation target. Firefox's TLS fingerprint clears Spirit's
# Akamai bot check where plain `requests` gets blocked. See curl_cffi docs for
# other valid values (e.g. chrome124, safari17_0).
DEFAULT_IMPERSONATE = "firefox135"


@dataclass
class MatchRule:
    """A product matches when its name contains every term in `name_all`
    AND (its name contains any term in `name_any` OR its license field is
    exactly one of `license_any`).

    The license-only restriction is deliberate: short tokens like "it" must
    never be tested as a name substring (it would match "S-it-ting Scarecrow
    Animatronic"). Put such tokens in `license_any`, distinctive words like
    "pennywise" / "art the clown" in `name_any`.
    """

    name_all: list[str] = field(default_factory=list)
    name_any: list[str] = field(default_factory=list)
    license_any: list[str] = field(default_factory=list)


@dataclass
class Target:
    key: str          # stable id, used to namespace seen-SKU state
    label: str        # human label shown in notifications
    query: str        # search term sent to spirithalloween.com
    match: MatchRule
    enabled: bool = True
    # Optional fixed product-page URL. When set, we fetch it directly for
    # authoritative live inventory and only fall back to `query` search if the
    # direct fetch fails. Use once a target has a known SKU page.
    url: str | None = None
    # "watch"  -> a real target; fires alerts when a new match appears.
    # "control" -> a known-live product used only for self-testing the
    #              pipeline (startup test / manual `check --target`); never
    #              fires alerts during the scheduled loop.
    role: str = "watch"

    @property
    def is_control(self) -> bool:
        return self.role == "control"


@dataclass
class PollCfg:
    interval_seconds: int = 120
    jitter_seconds: int = 60
    # Optional local-time window; scheduled checks outside it are skipped.
    # `check` from the CLI always runs regardless.
    active_start: time | None = None
    active_end: time | None = None

    @property
    def interval_human(self) -> str:
        m, s = divmod(self.interval_seconds, 60)
        if s == 0:
            return f"{m}m"
        if m == 0:
            return f"{s}s"
        return f"{m}m{s}s"


@dataclass
class HeartbeatCfg:
    enabled: bool = True
    every_hours: int = 24


@dataclass
class StartupTestCfg:
    # On `run` startup, fetch the `target` control and push a confirmation that
    # fetch+match+notify all work (or a warning if the control fails).
    enabled: bool = True
    target: str = "valak"


@dataclass
class Config:
    targets: list[Target]
    poll: PollCfg
    heartbeat: HeartbeatCfg
    startup_test: StartupTestCfg
    impersonate: str
    state_file: Path
    ntfy_server: str
    ntfy_topic: str | None

    def target_by_key(self, key: str) -> Target | None:
        return next((t for t in self.targets if t.key == key), None)

    def watch_targets(self) -> list[Target]:
        return [t for t in self.targets if t.enabled and not t.is_control]


def _parse_hhmm(value: str | None) -> time | None:
    if not value:
        return None
    hh, mm = value.split(":")
    return time(int(hh), int(mm))


def _lower_list(values) -> list[str]:
    return [str(v).lower() for v in (values or [])]


def load(path: str | Path = "config.yaml") -> Config:
    raw = yaml.safe_load(Path(path).read_text()) or {}

    targets: list[Target] = []
    for t in raw.get("targets", []):
        m = t.get("match", {})
        targets.append(
            Target(
                key=t["key"],
                label=t.get("label", t["key"]),
                query=t["query"],
                enabled=t.get("enabled", True),
                role=t.get("role", "watch"),
                url=t.get("url") or None,
                match=MatchRule(
                    name_all=_lower_list(m.get("name_all")),
                    name_any=_lower_list(m.get("name_any")),
                    license_any=_lower_list(m.get("license_any")),
                ),
            )
        )
    if not targets:
        raise ValueError("config.yaml defines no targets")

    poll_raw = raw.get("poll", {})
    aw = poll_raw.get("active_window") or {}
    # Interval accepts either `interval_seconds` (fine-grained) or the legacy
    # `interval_minutes`; seconds wins if both are present.
    if "interval_seconds" in poll_raw:
        interval_seconds = int(poll_raw["interval_seconds"])
    elif "interval_minutes" in poll_raw:
        interval_seconds = int(poll_raw["interval_minutes"]) * 60
    else:
        interval_seconds = 120
    poll = PollCfg(
        interval_seconds=max(1, interval_seconds),
        jitter_seconds=int(poll_raw.get("jitter_seconds", 60)),
        active_start=_parse_hhmm(aw.get("start")),
        active_end=_parse_hhmm(aw.get("end")),
    )

    hb_raw = raw.get("heartbeat", {})
    heartbeat = HeartbeatCfg(
        enabled=hb_raw.get("enabled", True),
        every_hours=int(hb_raw.get("every_hours", 24)),
    )

    st_raw = raw.get("startup_test", {})
    startup_test = StartupTestCfg(
        enabled=st_raw.get("enabled", True),
        target=st_raw.get("target", "valak"),
    )

    ntfy = raw.get("ntfy", {})
    topic_env = ntfy.get("topic_env", "NTFY_TOPIC")
    # Env var wins (keeps the semi-secret topic out of git); inline `topic` is a
    # convenience fallback.
    topic = os.environ.get(topic_env) or ntfy.get("topic") or None

    return Config(
        targets=targets,
        poll=poll,
        heartbeat=heartbeat,
        startup_test=startup_test,
        impersonate=raw.get("impersonate", DEFAULT_IMPERSONATE),
        state_file=Path(os.environ.get("STATE_FILE", raw.get("state_file", "data/state.json"))),
        ntfy_server=ntfy.get("server", "https://ntfy.sh"),
        ntfy_topic=topic,
    )
