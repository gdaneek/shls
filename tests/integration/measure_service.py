"""Короткие HTTPS-замеры и контролируемые перезапуски API с журналом JSONL."""

import argparse
from datetime import datetime, timezone
import json
import os
import statistics
import time
from urllib.parse import urlsplit

from support import (ROOT, create_probe_game, inspect, interruptible, is_initial_game,
                     measure_request, p95, run)

BASE_URL = os.environ.get("BASE_URL", "https://127.0.0.1:8000/api").rstrip("/")


def probe(game=None):
    path = f"/games/{game}" if game else "/health/ready"
    started = time.monotonic()
    status, error = None, None
    try:
        status, body, _ = measure_request(BASE_URL + path)
        if status != 200:
            error = f"HTTP {status}"
        elif game and not is_initial_game(json.loads(body), game):
            error = "unexpected game state"
    except (RuntimeError, ValueError) as caught:
        error = str(caught)
    return dict(ok=error is None, status=status, elapsed_s=time.monotonic() - started, error=error)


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
    before = inspect("game-api")
    if (not before["State"]["Running"]
            or before["HostConfig"]["RestartPolicy"]["Name"] not in ("always", "unless-stopped")):
        raise RuntimeError("API must be running with always/unless-stopped restart policy")
    time.sleep(12)  # Reset Docker restart backoff between trials.
    if not probe()["ok"] or not probe(game)["ok"]:
        raise RuntimeError("API is not ready before the trial")
    log("fault", trial=trial, service="game-api", signal="SIGTERM",
        previous_restart_count=before["RestartCount"])
    started, recovered, streak = time.monotonic(), False, 0
    try:
        result = run("docker", "exec", before["Id"], "sh", "-c", "kill -TERM 1", check=False, timeout=10)
        log("signal_result", trial=trial, exit_code=result.returncode)
        while time.monotonic() - started < 60:
            sample = probe(game)
            ready = probe()["ok"]
            state = json.loads(run("docker", "inspect", before["Id"], timeout=5).stdout)[0]
            restarted = state["RestartCount"] > before["RestartCount"] and state["State"]["Running"]
            elapsed = time.monotonic() - started
            log("recovery_probe", trial=trial, offset_s=elapsed, ready=ready, restarted=restarted, **sample)
            streak = streak + 1 if sample["ok"] and ready and restarted else 0
            if streak == 3 and elapsed <= 60:
                recovered = True
                log("recovered", trial=trial, recovery_s=elapsed, within_30s=elapsed <= 30)
                return elapsed
            time.sleep(0.5)
        log("recovery_timeout", trial=trial, limit_s=60)
    finally:
        if not recovered:
            run("docker", "start", before["Id"], timeout=30)
            log("cleanup", trial=trial, action="docker start game-api")


def recover(args, game, log):
    durations = []
    for trial in range(1, args.repeats + 1):
        elapsed = restart_trial(game, trial, log)
        if elapsed is None:
            return dict(mode="mttr", completed_trials=len(durations), recovery_s=durations,
                        mttr_s=None, timed_out_trial=trial, passed=False)
        durations.append(elapsed)
        print(f"{trial}/{args.repeats}: API recovered in {elapsed:.2f}s", flush=True)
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
        parser.error("set CHECKERS_DISRUPTIVE=1 to restart Game API")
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
