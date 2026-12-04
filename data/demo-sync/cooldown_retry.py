"""Wait for one recorded 429, then check the same public page with the same crawler identity."""

import argparse
import datetime as dt
import fcntl
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.robotparser
from pathlib import Path

from inventory import (
    AGENT,
    HERE,
    ROOT,
    PublicWebsite,
    now,
    retry_after_time,
    run_tracked,
    save_page,
    set_state,
    site,
    state,
)


def scheduled_check(db):
    signal = state(db, "pause") or ""
    info = re.fullmatch(r"HTTP 429 (\S+) on (https://\S+), Retry-After=(.*)", signal)
    if not info or not site(info[2]):
        raise SystemExit("No specific public page has a recorded 429 to recheck.")
    if state(db, "rate_probe_state") in ("probing", "failed"):
        raise SystemExit("An earlier scheduled check already ran for this pause.")
    blocked_at = dt.datetime.fromisoformat(info[1]).timestamp()
    due = max(
        blocked_at + 1800,
        retry_after_time(info[3], blocked_at),
        float(state(db, "rate_retry_at") or 0),
    )
    with db:
        set_state(db, "rate_limit_count", state(db, "rate_limit_count") or "1")
        set_state(db, "rate_retry_at", str(due))
        set_state(db, "rate_probe_state", "waiting")
        set_state(db, "rate_probe_pid", str(os.getpid()))
    print(
        json.dumps(
            {
                "waiting_until": dt.datetime.fromtimestamp(due, dt.UTC).isoformat(),
                "page": info[2],
            }
        ),
        flush=True,
    )
    while time.time() < due:
        if state(db, "stop_requested") == "1" or state(db, "pause") != signal:
            raise SystemExit(
                "Scheduled recovery stopped because the recorded state changed."
            )
        time.sleep(min(20, max(0, due - time.time())))
    if state(db, "stop_requested") == "1" or state(db, "pause") != signal:
        raise SystemExit("The recorded recovery is no longer current.")
    return info[2]


def check_once(db, url):
    # The previous run consulted this site's live robots. Reuse its recent public copy for the
    # single check so no new site request precedes the page that emitted the rate signal.
    copy = HERE / "sitemaps/robots.txt"
    if not copy.is_file() or time.time() - copy.stat().st_mtime >= 86400:
        raise SystemExit("A recent robots record is required for this one-page check.")
    robot = urllib.robotparser.RobotFileParser(ROOT + "/robots.txt")
    robot.parse(copy.read_text(encoding="utf-8").splitlines())
    if not robot.can_fetch(AGENT, url):
        raise SystemExit("The recorded robots rules exclude this public page.")
    client = PublicWebsite()
    client.robot = client.redirects.robot = robot
    with db:
        set_state(db, "rate_probe_state", "probing")
        set_state(db, "rate_probe_at", now())
    status = None
    after = ""
    error = None
    try:
        raw = client.read(url)
        status = 200
        with db:
            if not save_page(db, raw, url):
                raise ValueError(
                    "The source did not return the expected public metadata"
                )
    except urllib.error.HTTPError as exc:
        status = exc.code
        error = str(exc)
        after = exc.headers.get("Retry-After", "")
    except (OSError, ValueError, EOFError) as exc:
        error = str(exc)
    if error:
        with db:
            set_state(db, "rate_probe_state", "failed")
            set_state(db, "rate_probe_result", error)
            if status == 429:
                count = int(state(db, "rate_limit_count") or 1) + 1
                due = max(
                    time.time() + 1800 * 2 ** min(count - 1, 5),
                    retry_after_time(after, time.time()),
                )
                set_state(db, "rate_limit_count", str(count))
                set_state(db, "rate_retry_at", str(due))
                set_state(
                    db, "pause", f"HTTP 429 {now()} on {url}, Retry-After={after}"
                )
            db.execute(
                "UPDATE pages SET attempts=attempts+1,http_status=?,error=?,checked_at=? WHERE url=?",
                (status, error, now(), url),
            )
        raise SystemExit("The single check did not restore service: " + error)
    with db:
        db.execute(
            "UPDATE pages SET attempts=attempts+1,next_try=0,http_status=200,checked_at=? WHERE url=?",
            (now(), url),
        )
        db.execute("DELETE FROM worker_state WHERE key IN ('pause','rate_retry_at')")
        set_state(db, "rate_probe_state", "succeeded")
        set_state(db, "rate_probe_result", f"HTTP 200 {now()} on {url}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=HERE / "site-inventory.sqlite")
    parser.add_argument("--delay", type=float, default=8)
    parser.add_argument("--crawl", type=int, default=120000)
    args = parser.parse_args()
    args.enrich_metadata = False
    if args.delay < 8:
        raise SystemExit("Recovery uses at least eight seconds between requests.")
    with open(str(args.db) + ".worker.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another worker already owns this queue.")
        with sqlite3.connect(args.db, timeout=30) as db:
            try:
                page = scheduled_check(db)
                check_once(db, page)
                with db:
                    set_state(db, "minimum_delay", str(args.delay))
                time.sleep(args.delay)
                if state(db, "stop_requested") != "1":
                    run_tracked(db, args)
            finally:
                with db:
                    set_state(db, "rate_probe_pid", "")


if __name__ == "__main__":
    main()
