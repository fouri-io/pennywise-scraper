"""CLI entry point.

Subcommands:
    run                       Long-running watcher (APScheduler, interval from
                              config). Wrap with `caffeinate -i` on a Mac so it
                              never sleeps.
    check [--target K]        Run one full cycle now: fetch, match, notify,
          [--dry-run]         persist state. --dry-run prints what *would*
                              notify and touches nothing (state or ntfy).

Examples:
    python -m pennywise check --target art_the_clown --dry-run   # positive control
    python -m pennywise check --target pennywise --dry-run        # expect 0 matches
    caffeinate -i python -m pennywise run
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, time, timedelta

from curl_cffi import requests as curl_requests
from dotenv import load_dotenv

from . import notify, state as state_mod, watcher
from .config import Config, load as load_config

log = logging.getLogger("pennywise")


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _within_active_window(cfg: Config) -> bool:
    start, end = cfg.poll.active_start, cfg.poll.active_end
    if start is None or end is None:
        return True
    now = datetime.now().time()
    if start <= end:
        return start <= now < end
    # Window wraps past midnight (e.g. 20:00–02:00).
    return now >= start or now < end


def _heartbeat_due(state: dict, cfg: Config) -> bool:
    last = state.get("last_heartbeat_at")
    if not last:
        return True
    try:
        return datetime.now() - datetime.fromisoformat(last) >= timedelta(
            hours=cfg.heartbeat.every_hours
        )
    except (ValueError, TypeError):
        return True


def check_once(
    cfg: Config,
    *,
    dry_run: bool = False,
    only_target: str | None = None,
    send_heartbeat: bool = False,
) -> list[dict]:
    """Run one full cycle. With `only_target` set, runs exactly that target
    (any role — handy for testing a control); otherwise runs every enabled
    `watch` target (controls are excluded from the alerting loop). Returns a
    per-target summary. In dry-run nothing is sent and no state is written.
    """
    if only_target is not None:
        targets = [t for t in cfg.targets if t.enabled and t.key == only_target]
        if not targets:
            known = ", ".join(t.key for t in cfg.targets)
            raise SystemExit(f"Unknown/disabled target {only_target!r}. Known: {known}")
    else:
        targets = cfg.watch_targets()

    st = state_mod.load(cfg.state_file)
    seen = st.setdefault("seen", {})
    summary: list[dict] = []

    # One curl_cffi session for all targets — impersonates Firefox's TLS
    # fingerprint to clear Spirit's Akamai bot check, and reuses cookies.
    with curl_requests.Session(impersonate=cfg.impersonate, timeout=30) as session:
        for t in targets:
            try:
                if t.url:
                    # Direct PDP fetch (authoritative live inventory); fall back
                    # to search only if the fixed URL fails (e.g. id changed).
                    try:
                        products = watcher.fetch_pdp_url(session, t.url)
                    except Exception as e:  # noqa: BLE001
                        if not t.query:
                            raise
                        log.warning("%s: direct URL failed (%s) — falling back to search",
                                    t.key, e)
                        products = watcher.fetch_products(session, t.query)
                else:
                    products = watcher.fetch_products(session, t.query)
            except Exception as e:  # noqa: BLE001 — one bad target shouldn't kill the run
                log.warning("target %s (%s) failed: %s", t.key, t.query, e)
                summary.append({"label": t.label, "ok": False, "products": 0, "matches": 0})
                continue

            matches = [pr for pr in products if watcher.is_target(pr, t.match)]
            # Dedup on SKU+stock-state so an OOS->in-stock transition re-alerts.
            seen_keys = seen.setdefault(t.key, [])
            new = [pr for pr in matches if watcher.state_key(pr) not in seen_keys]

            log.info(
                "%s: %d results, %d match, %d new",
                t.label, len(products), len(matches), len(new),
            )
            summary.append(
                {"label": t.label, "ok": True, "products": len(products), "matches": len(matches)}
            )

            for pr in matches:
                qty = watcher.stock_qty(pr)
                if pr.get("_source") == "pdp":
                    stock = "in stock" if qty > 0 else (
                        "out of stock" if pr.get("_stock_known") else "stock unknown"
                    )
                else:
                    stock = f"in stock ({qty})" if qty > 0 else "out of stock"
                marker = " *NEW*" if pr in new else ""
                log.info("    - %s [%s]%s", watcher.name_of(pr), stock, marker)

            for pr in new:
                if dry_run:
                    log.info("    [dry-run] would notify: %s", watcher.name_of(pr))
                    continue
                if notify.send_match(cfg.ntfy_server, cfg.ntfy_topic, t.label, pr):
                    seen_keys.append(watcher.state_key(pr))

    if not dry_run:
        st["last_run_at"] = _now_iso()
        if send_heartbeat and cfg.heartbeat.enabled and _heartbeat_due(st, cfg):
            if notify.send_heartbeat(cfg.ntfy_server, cfg.ntfy_topic, summary):
                st["last_heartbeat_at"] = _now_iso()
        state_mod.save(cfg.state_file, st)

    return summary


def _require_ntfy(cfg: Config) -> None:
    if not cfg.ntfy_topic:
        raise SystemExit(
            "No ntfy topic configured. Set NTFY_TOPIC in .env (see .env.example) "
            "or `ntfy.topic` in config.yaml, then subscribe to it in the ntfy app."
        )


def run_startup_test(cfg: Config) -> bool:
    """Fetch the configured control product, confirm it matches, and push the
    result — a positive 'pipeline healthy' ping on every (re)start, or a warning
    if the control fails. Never touches alert state. Returns True on success.
    """
    target = cfg.target_by_key(cfg.startup_test.target)
    watch_count = len(cfg.watch_targets())
    interval = cfg.poll.interval_human

    if target is None:
        detail = f"startup_test target {cfg.startup_test.target!r} not found in config"
        log.warning(detail)
        notify.send_startup(cfg.ntfy_server, cfg.ntfy_topic, ok=False,
                            target_label=cfg.startup_test.target, detail=detail,
                            watch_count=watch_count, interval_label=interval)
        return False

    try:
        with curl_requests.Session(impersonate=cfg.impersonate, timeout=30) as session:
            products = watcher.fetch_products(session, target.query)
        matches = [p for p in products if watcher.is_target(p, target.match)]
    except Exception as e:  # noqa: BLE001
        detail = f"fetch error: {e}"
        log.warning("startup test failed — %s", detail)
        notify.send_startup(cfg.ntfy_server, cfg.ntfy_topic, ok=False,
                            target_label=target.label, detail=detail,
                            watch_count=watch_count, interval_label=interval)
        return False

    if not matches:
        detail = "control returned 0 matches — Spirit's page or our matcher may have changed"
        log.warning("startup test failed — %s", detail)
        notify.send_startup(cfg.ntfy_server, cfg.ntfy_topic, ok=False,
                            target_label=target.label, detail=detail,
                            watch_count=watch_count, interval_label=interval)
        return False

    m = matches[0]
    stock = "in stock" if watcher.stock_qty(m) > 0 else "out of stock"
    detail = f"{watcher.name_of(m)} ({stock})"
    log.info("startup test OK — %s matched %s", target.key, watcher.name_of(m))
    notify.send_startup(cfg.ntfy_server, cfg.ntfy_topic, ok=True,
                        target_label=target.label, detail=detail,
                        watch_count=watch_count, interval_label=interval)
    return True


def _cmd_check(cfg: Config, args: argparse.Namespace) -> int:
    if not args.dry_run:
        _require_ntfy(cfg)
    check_once(cfg, dry_run=args.dry_run, only_target=args.target, send_heartbeat=False)
    return 0


def _cmd_run(cfg: Config) -> int:
    _require_ntfy(cfg)

    if cfg.startup_test.enabled:
        log.info("running startup self-test against control %r ...", cfg.startup_test.target)
        run_startup_test(cfg)

    from apscheduler.schedulers.blocking import BlockingScheduler
    from apscheduler.triggers.interval import IntervalTrigger

    scheduler = BlockingScheduler()

    def job() -> None:
        if not _within_active_window(cfg):
            log.info("outside active window — skipping this fire")
            return
        try:
            check_once(cfg, send_heartbeat=True)
        except Exception:  # noqa: BLE001 — never let one bad cycle kill the scheduler
            log.exception("check cycle crashed; will retry next interval")

    scheduler.add_job(
        job,
        trigger=IntervalTrigger(
            seconds=cfg.poll.interval_seconds,
            jitter=cfg.poll.jitter_seconds,
        ),
        id="check",
        # Fire shortly after startup, then on the interval.
        next_run_time=datetime.now() + timedelta(seconds=5),
        # None => always fire eventually even if the Mac slept through fires;
        # coalesce collapses a backlog of missed fires into one catch-up run.
        misfire_grace_time=None,
        coalesce=True,
    )

    log.info(
        "pennywise watcher started — every %s (±%ds jitter), watching %d target(s). Ctrl-C to stop.",
        cfg.poll.interval_human, cfg.poll.jitter_seconds,
        len(cfg.watch_targets()),
    )
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        log.info("stopping")
    return 0


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("apscheduler").setLevel(logging.WARNING)

    parser = argparse.ArgumentParser(prog="pennywise")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("run", help="Start the long-running watcher (APScheduler)")

    chk = sub.add_parser("check", help="Run one cycle now")
    chk.add_argument("--target", help="only this target key (default: all enabled)")
    chk.add_argument(
        "--dry-run",
        action="store_true",
        help="print what would notify; send nothing and don't update state",
    )

    args = parser.parse_args(argv)

    try:
        cfg = load_config()
    except (OSError, ValueError) as e:
        print(f"Config error: {e}", file=sys.stderr)
        return 1

    if args.cmd == "run":
        return _cmd_run(cfg)
    if args.cmd == "check":
        return _cmd_check(cfg, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
