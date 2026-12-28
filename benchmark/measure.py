"""Live, anonymous Kilo Gateway experiment. No network activity on import."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import platform
import threading
import time

from benchmark.protocol import ENDPOINT, MODELS, ROOT, dataset, digest, make_request, verdict

CATALOG = {m["id"]: m["pricing"] for m in json.loads(
    (ROOT / "benchmark/catalog.json").read_text(encoding="utf-8"))}
RATES = {m: CATALOG[m.removesuffix(":free").removesuffix("-free")] for m in MODELS}
INTERVAL = 12  # Interval between independent arrivals for one model.
RETRYABLE = {408, 429, 500, 502, 503, 504}
LOCK = threading.Lock()
# Сверяем сериализованные инструкции и заметки с разрешённым учебным набором.
PUBLIC_MESSAGES = "1faab9a63f1092e1c23da0ab0d5631d3625220612cda271b08d685675a94affe"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def counts(usage):
    numbers = (usage.get("prompt_tokens"), usage.get("completion_tokens"))
    if not all(type(v) is int and v >= 0 for v in numbers):
        return None
    if usage.get("total_tokens", sum(numbers)) != sum(numbers):
        raise ValueError("Inconsistent total_tokens")
    details = usage.get("prompt_tokens_details") or {}
    read = details.get("cached_tokens", 0)
    write = details.get("cache_write_tokens", usage.get("cache_creation_input_tokens", 0))
    if not (0 <= read and 0 <= write and read + write <= numbers[0]):
        raise ValueError("Inconsistent cache counters")
    return (*numbers, read, write)


def price(model, tokens, *, full_input=False):
    inp, out, read, write = tokens
    rate = {k: Decimal(str(v)) for k, v in RATES[model].items()}
    if full_input:
        read = write = 0
    return ((inp - read - write) * rate["prompt"] + out * rate["completion"]
            + read * rate["input_cache_read"] + write * rate.get("input_cache_write", rate["prompt"])
            + rate.get("request", 0))


def accounting(model, attempts):
    measured = [counts(a.get("usage", {})) for a in attempts]
    # Do not silently turn unknown consumption into zero after a timeout.
    subtotal = sum((price(model, t) for t in measured if t is not None), Decimal(0))
    complete = all(t is not None for t in measured)
    fields = ("input_tokens", "output_tokens", "cached_tokens", "write_tokens")
    sums = {field: sum(t[i] for t in measured) if complete else None
            for i, field in enumerate(fields)}
    charged = sum((Decimal(str(a.get("usage", {}).get("cost", 0))) for a in attempts), Decimal(0))
    return {**sums, "calls": len(attempts), "tariff_usd": str(subtotal) if complete else None,
            "known_tariff_usd": str(subtotal), "charged_usd": str(charged), "external_usd": "0"}


def call(session, payload):
    import requests

    record = {"started_utc": now()}
    start = time.perf_counter()
    answer = ""
    try:
        response = session.post(ENDPOINT, json=payload, timeout=(12, 75), allow_redirects=False)
        record["http"] = response.status_code
        if response.status_code == 200:
            obj = response.json()
            record["model"] = obj.get("model")
            record["provider"] = obj.get("provider")
            record["usage"] = obj.get("usage") or {}
            choice = obj["choices"][0]
            record["finish"] = choice.get("finish_reason")
            # Whitelist the answer. Never log internal reasoning, credentials or response headers.
            answer = choice["message"].get("content") or ""
        else:
            record["error"] = "http_" + str(response.status_code)
            retry = response.headers.get("Retry-After", "")
            if retry.isdecimal():
                record["retry_after_s"] = int(retry)
    except requests.RequestException as exc:
        record["error"] = type(exc).__name__
    except (ValueError, KeyError, TypeError, IndexError):
        record["error"] = "invalid_response"
    record["elapsed_s"] = round(time.perf_counter() - start, 6)
    return record, answer


def outcome(case, model, record, answer):
    if "error" in record:
        return "api_error"
    if record.get("model") != model:
        return "model_mismatch"
    if record.get("finish") != "stop":
        return "incomplete"
    return verdict(case, answer)


def approved_messages(data):
    messages = [make_request(c, MODELS[0])["messages"] for c in data]
    if digest(messages) != PUBLIC_MESSAGES:
        raise ValueError("Учебные материалы изменились. Отправка в API остановлена.")
    return {c["id"]: digest(msg) for c, msg in zip(data, messages)}


def run_case(session, case, model, approved):
    start = time.perf_counter()
    started = now()
    payload = make_request(case, model)
    if digest(payload["messages"]) != approved[case["id"]]:
        raise ValueError("Учебные материалы изменились во время прогона. Запрос не отправлен.")
    attempts = []
    for index in range(2):
        before_call = time.perf_counter()
        record, answer = call(session, payload)
        attempts.append(record)
        if index or not (record.get("http") in RETRYABLE or "http" not in record):
            break
        if record.get("retry_after_s", 0) > 90:
            break
        pause = max(record.get("retry_after_s", 0), INTERVAL - (time.perf_counter() - before_call))
        record["backoff_s"] = round(pause, 6)
        time.sleep(pause)
    status = outcome(case, model, record, answer)
    elapsed = time.perf_counter() - start
    row = {"case_id": case["id"], "model": model, "started_utc": started,
           "request_sha256": digest(payload), "status": status, "solved": status == "solved",
           "elapsed_s": round(elapsed, 6), **accounting(model, attempts), "attempts": attempts,
           "answer": answer}
    return row, before_call


def collect(destination):
    import requests

    data = dataset()
    approved = approved_messages(data)
    destination.mkdir(parents=True, exist_ok=False)
    metadata = {"provider": "Kilo Gateway", "url": ENDPOINT, "tier": "anonymous / free",
                "started_utc": now(), "python": platform.python_version(), "requests": requests.__version__,
                "models": MODELS, "cases": [c["id"] for c in data], "interval_s": INTERVAL,
                "max_attempts": 2, "connect_read_timeout_s": [12, 75],
                "protocol_sha256": digest((ROOT / "benchmark/protocol.py").read_text(encoding="utf-8")),
                "dataset_sha256": digest(data), "prices_sha256": digest(RATES)}
    (destination / "environment.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    log = destination / "runs.jsonl"

    def run_model(pair):
        offset, model = pair
        time.sleep(4 * offset)
        next_start = time.perf_counter()
        with requests.Session() as session:
            for case in data:
                # The driver admits an independent request only after the previous quota slot.
                time.sleep(max(0, next_start - time.perf_counter()))
                row, last_call = run_case(session, case, model, approved)
                next_start = last_call + INTERVAL
                with LOCK, log.open("a", encoding="utf-8", newline="\n") as out:
                    out.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
                    print(model, case["id"], row["status"], row["elapsed_s"], row["calls"], flush=True)

    with ThreadPoolExecutor(len(MODELS)) as pool:
        list(pool.map(run_model, enumerate(MODELS)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Live anonymous API run on synthetic cases only")
    parser.add_argument("--out", type=Path, required=True, help="New directory for an independent run")
    parser.add_argument("--live", action="store_true", required=True, help="Allow real API calls")
    collect(parser.parse_args().out)
