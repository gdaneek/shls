"""Короткие HTTPS-замеры и контролируемая замена подов API с журналом JSONL."""

import argparse
from datetime import datetime, timezone
import json
import os
import statistics
import time
from urllib.parse import urlsplit

from support import (ROOT, create_probe_game, interruptible, is_initial_game, kubectl,
                     measure_request, p95, ready_api_uids)

BASE_URL = os.environ.get("BASE_URL", "https://10.10.1.20:8000/api").rstrip("/")


def probe(game):
    started = time.monotonic()
    status, pod, error = None, None, None
    try:
        status, body, pod = measure_request(f"{BASE_URL}/games/{game}")
        if status != 200:
            error = f"HTTP {status}"
        elif not is_initial_game(json.loads(body), game):
            error = "unexpected game state"
    except (RuntimeError, ValueError) as caught:
        error = str(caught)
    return dict(ok=error is None, status=status, pod=pod, elapsed_s=time.monotonic() - started, error=error)


def observe(args, game, log):
    start = previous = time.monotonic()
    deadline = start + args.seconds
    was_ok, failures, samples = True, 0, 0
    uptime, latencies = 0.0, []
    while time.monotonic() < deadline:
        tick = time.monotonic()
        sample = probe(game)
        now = time.monotonic()
        # До завершения каждой пробы учитываем состояние предыдущей.
        if was_ok:
            uptime += now - previous
            if not sample["ok"]:
                failures += 1
        was_ok, previous = sample["ok"], now
        samples += 1
        if was_ok:
            latencies.append(sample["elapsed_s"])
        log("probe", offset_s=now - start, **sample)
        time.sleep(max(0, min(tick + 1, deadline) - time.monotonic()))
    end = time.monotonic()
    if was_ok:
        uptime += end - previous
    ratio, latency = len(latencies) / samples, p95(latencies)
    return dict(mode="sli", observation_s=end - start, requests=samples,
                correct_reads=len(latencies), correct_read_ratio=ratio, successful_read_p95_s=latency,
                slo_correct_reads=dict(target=0.99, passed=ratio >= 0.99),
                slo_p95=dict(target_s=0.5, passed=latency is not None and latency <= 0.5),
                observed_read_path_outages=failures, unresolved_outage=not was_ok,
                estimated_uptime_s=uptime, estimated_downtime_s=end - start - uptime,
                read_path_mtbf_estimate_s=uptime / failures if failures else None,
                mtbf_note="Short observation only. No estimate without observed outages.")


def restart_trial(game, trial, log):
    before = ready_api_uids()
    if set(before) != {"game-api-0", "game-api-1"}:
        raise RuntimeError("Both API pods must be ready before the trial")
    pod = f"game-api-{(trial - 1) % 2}"
    log("fault", trial=trial, pod=pod, previous_uid=before[pod])
    started = time.monotonic()
    kubectl("delete", "pod", pod, "--wait=false")
    streak = []
    while time.monotonic() - started < 60:
        ready = ready_api_uids()
        if ready.keys() == before.keys() and ready[pod] != before[pod]:
            sample = probe(game)
            elapsed = time.monotonic() - started
            log("recovery_probe", trial=trial, offset_s=elapsed, new_uid=ready[pod], **sample)
            # Check the external route too. The surviving pod alone can return 200.
            streak = streak[-2:] + [sample["pod"]] if sample["ok"] else []
            if len(streak) == 3 and set(streak) == set(before) and elapsed <= 60:
                log("recovered", trial=trial, recovery_s=elapsed, within_30s=elapsed <= 30)
                return elapsed
        else:
            streak.clear()
        time.sleep(0.5)
    log("recovery_timeout", trial=trial, limit_s=60)


def recover(args, game, log):
    durations = []
    for trial in range(1, args.repeats + 1):
        elapsed = restart_trial(game, trial, log)
        if elapsed is None:
            return dict(mode="mttr", completed_trials=len(durations), recovery_s=durations,
                        mttr_s=None, timed_out_trial=trial, passed=False)
        durations.append(elapsed)
        print(f"{trial}/{args.repeats}: both API pods serving in {elapsed:.2f}s", flush=True)
    mean, longest = statistics.mean(durations), max(durations)
    return dict(mode="mttr", completed_trials=len(durations), recovery_s=durations,
                mttr_s=mean, max_recovery_s=longest, target_mean_s=30, passed=mean <= 30,
                all_trials_within_30s=longest <= 30,
                mtbf_note="Injected failures are excluded from operational MTBF.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("sli", "mttr"))
    parser.add_argument("--seconds", type=int, default=180)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    url = urlsplit(BASE_URL)
    if url.scheme != "https" or not url.hostname or url.username is not None or url.query or url.fragment:
        parser.error("BASE_URL must be an HTTPS base address without credentials, query or fragment")
    if args.seconds < 1 or args.repeats < 1:
        parser.error("seconds and repeats must be positive")
    if args.mode == "mttr" and os.environ.get("CHECKERS_DISRUPTIVE") != "1":
        parser.error("set CHECKERS_DISRUPTIVE=1 to replace API pods")
    directory = ROOT / "build/service-metrics"
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    path = directory / f"{args.mode}-{stamp}.jsonl"
    print(f"Log: {path}", flush=True)
    with path.open("x", encoding="utf-8") as output:
        def log(kind, **fields):
            record = dict(kind=kind, utc=datetime.now(timezone.utc).isoformat(), **fields)
            print(json.dumps(record, ensure_ascii=False), file=output, flush=True)

        log("start", mode=args.mode, base_url=BASE_URL, seconds=args.seconds,
            repeats=args.repeats, request_timeout_s=2)
        try:
            with interruptible():
                game, _ = create_probe_game(BASE_URL + "/games")
                if not probe(game)["ok"]:
                    raise RuntimeError("Initial game read failed")
                log("fixture", game_id=game)
                summary = (observe if args.mode == "sli" else recover)(args, game, log)
                log("summary", **summary)
                print(json.dumps(summary, indent=2))
                if args.mode == "sli":
                    return 0 if summary["slo_correct_reads"]["passed"] and summary["slo_p95"]["passed"] else 1
                return 0 if summary["passed"] else 1
        except (Exception, KeyboardInterrupt) as caught:
            log("aborted", error=str(caught), complete=False)
            print(f"Stopped: {caught}. Partial log: {path}", flush=True)
            return 2


if __name__ == "__main__":
    raise SystemExit(main())
