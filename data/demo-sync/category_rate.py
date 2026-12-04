"""Recover an explicitly enrolled category button after a recorded HTTP 429."""

import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import time

from inventory import HERE, ROOT, retry_after_time

CAPTURE = HERE / "category-capture-state.json"
RECOVERY = HERE / "category-rate-recovery.json"
ARCHIVE = HERE / "visible/category-pages/rate-events"
PROBE = HERE / "category-button-result.json"


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    temp.replace(path)


def archive(event, name):
    content = json.dumps(event, sort_keys=True).encode()
    dest = ARCHIVE / (name + "-" + hashlib.sha256(content).hexdigest()[:16] + ".json")
    if not dest.exists():
        write(dest, event)


def iso(stamp):
    return dt.datetime.fromtimestamp(stamp, dt.UTC).isoformat(timespec="milliseconds")


def relevant_service():
    capture = read(CAPTURE)
    event = capture.get("service") or {}
    if (
        capture.get("state") != "paused"
        or event.get("http_status") != 429
        or capture.get("category") != event.get("collection_url")
        or not re.fullmatch(
            r"https://memecub\.com/(?:zh/)?c/[a-z0-9-]+",
            event.get("collection_url", ""),
        )
        or not re.fullmatch(r"/[A-Za-z0-9/_-]+", event.get("source_path", ""))
    ):
        raise ValueError("There is no matching category-button 429 to recover")
    return event


def write_enrollment(event, attempts=None, count=1):
    seen = dt.datetime.fromisoformat(event["seen_at"]).timestamp()
    due = max(
        seen + 1800 * 2 ** min(5, count - 1),
        retry_after_time(event.get("retry_after") or "", seen),
    )
    mark = {
        "mode": "normal-category-button",
        "authorized": True,
        "state": "waiting",
        "site": ROOT,
        "collection_url": event["collection_url"],
        "source_path": event["source_path"],
        "seen_at": event["seen_at"],
        "last_saved_page": event["last_saved_page"],
        "last_saved_position": event["last_saved_position"],
        "due": due,
        "due_iso": iso(due),
        "attempts": attempts or [],
        "rate_count": count,
        "probe_pid": None,
    }
    archive(read(CAPTURE), "source-refusal")
    write(RECOVERY, mark)
    return mark


def enroll():
    event = relevant_service()
    if RECOVERY.exists():
        prev = read(RECOVERY)
        if prev.get("seen_at") == event["seen_at"]:
            if prev.get("state") != "waiting" or prev.get("authorized") is not True:
                raise ValueError("The matching hold is no longer waiting")
            return prev
        if prev.get("state") in ("denied", "cancelled", "probing"):
            raise ValueError(
                "The previous category check is explicitly stopped or uncertain"
            )
    return write_enrollment(event)


def check_holds(db, mark):
    live = read(RECOVERY)
    if (
        live.get("state") != "waiting"
        or live.get("authorized") is not True
        or live.get("mode") != "normal-category-button"
        or live.get("site") != ROOT
        or any(
            live.get(k) != mark.get(k)
            for k in ("collection_url", "source_path", "seen_at", "due")
        )
    ):
        raise ValueError("The enrolled category hold changed")
    source_state = dict(db.execute("SELECT key,value FROM worker_state"))
    if (
        source_state.get("stop_requested") != "0"
        or source_state.get("pause")
        or db.execute("SELECT 1 FROM pages WHERE state='blocked' LIMIT 1").fetchone()
    ):
        raise ValueError("The source has an additional service or operator hold")
    event = relevant_service()
    if any(
        event.get(k) != mark.get(k)
        for k in (
            "collection_url",
            "source_path",
            "seen_at",
            "last_saved_page",
            "last_saved_position",
        )
    ):
        raise ValueError("The original category-button refusal changed")
    seen = dt.datetime.fromisoformat(event["seen_at"]).timestamp()
    earliest = max(
        seen + 1800 * 2 ** min(5, max(0, int(mark["rate_count"]) - 1)),
        retry_after_time(event.get("retry_after") or "", seen),
    )
    if mark["due"] < earliest:
        raise ValueError("The stored deadline would shorten the source cooldown")


def recover(db, node, env, lock):
    mark = read(RECOVERY)
    while True:
        check_holds(db, mark)
        mark["probe_pid"] = os.getpid()
        write(RECOVERY, mark)
        print(
            json.dumps(
                {
                    "state": "waiting",
                    "pid": os.getpid(),
                    "due": mark["due_iso"],
                    "url": mark["collection_url"],
                }
            ),
            flush=True,
        )
        while time.time() < mark["due"]:
            time.sleep(min(20, max(0, mark["due"] - time.time())))
            check_holds(db, mark)
        check_holds(db, mark)
        mark.update(state="probing", started_at=iso(time.time()))
        write(RECOVERY, mark)
        target = {
            **env,
            "CATEGORY_PROBE_URL": mark["collection_url"],
            "CATEGORY_PROBE_PATH": mark["source_path"],
            "CATEGORY_INTERVAL_MS": "12000",
        }
        result = subprocess.run(
            [node, str(HERE / "capture_categories.cjs"), "--check-button"],
            env=target,
            pass_fds=(lock.fileno(),),
            check=False,
        )
        proof = read(PROBE)
        if proof.get("probe_started_at") != mark["started_at"]:
            # The JS process identifies the frozen enrollment it actually read.
            raise ValueError("The browser check did not publish matching evidence")
        archive(proof, "button-probe")
        mark["attempts"].append(proof)
        if proof.get("state") == "probe-succeeded" and result.returncode == 0:
            mark.update(state="resuming", probe_pid=os.getpid())
            write(RECOVERY, mark)
            return resume_categories(db, node, env, lock, mark)
        service = proof.get("service") or {}
        if (
            service.get("http_status") == 429
            and service.get("source_path") == mark["source_path"]
        ):
            # Keep the old material ranks; this new browser only held the visible source first page.
            service.update(
                collection_url=mark["collection_url"],
                last_saved_page=mark["last_saved_page"],
                last_saved_position=mark["last_saved_position"],
            )
            previous = read(CAPTURE)
            previous.update(
                state="paused",
                at=service["seen_at"],
                service=service,
                reason="HTTP 429 on " + service["source_path"],
            )
            write(CAPTURE, previous)
            mark = write_enrollment(service, mark["attempts"], mark["rate_count"] + 1)
            continue
        mark.update(state="denied", authorized=False, probe_pid=None)
        write(RECOVERY, mark)
        return 1


def resume_categories(db, node, env, lock, mark):
    source_state = dict(db.execute("SELECT key,value FROM worker_state"))
    if (
        source_state.get("stop_requested") != "0"
        or source_state.get("pause")
        or read(RECOVERY).get("authorized") is not True
    ):
        return 1
    args = {
        **env,
        "CATEGORY_RESUME_FIRST": mark["collection_url"],
        "CATEGORY_INTERVAL_MS": "12000",
    }
    result = subprocess.run(
        [node, str(HERE / "capture_categories.cjs")],
        env=args,
        pass_fds=(lock.fileno(),),
        check=False,
    )
    last = read(CAPTURE)
    if (
        last.get("state") == "paused"
        and (last.get("service") or {}).get("http_status") == 429
    ):
        event = relevant_service()
        write_enrollment(event, mark["attempts"], mark["rate_count"] + 1)
        return recover(db, node, env, lock)
    mark.update(
        state="done" if result.returncode == 0 else "denied",
        authorized=False,
        probe_pid=None,
    )
    write(RECOVERY, mark)
    return result.returncode
