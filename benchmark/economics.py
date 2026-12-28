"""Расчёт в USD. Входом служат все попытки, включая ошибочные."""

from collections import Counter
from decimal import Decimal
from math import floor

from benchmark.measure import counts, price


def quantiles(values):
    """Интерполяция по (n - 1) * p, Hyndman & Fan type 7."""
    data = sorted(v for v in values if v is not None)
    if not data:
        return {"n": 0, "p50": None, "p90": None, "p95": None}
    result = {"n": len(data)}
    for pct in (50, 90, 95):
        i, fraction = divmod((len(data) - 1) * pct, 100)
        following = data[min(i + 1, len(data) - 1)]
        result[f"p{pct}"] = round(data[i] + (following - data[i]) * fraction / 100, 8)
    return result


def summarize(model, runs, monthly, fixed):
    attempts = [a for r in runs for a in r["attempts"]]
    known = [t for a in attempts if (t := counts(a.get("usage", {}))) is not None]
    unknown = [a for a in attempts if counts(a.get("usage", {})) is None]
    # Для сценария бюджета считаем, что отказ шлюза 429 до выдачи usage бесплатен.
    # Иные пропуски не позволяют рассчитать полный бюджет.
    usable = all(a.get("http") == 429 for a in unknown)
    solved = sum(r["solved"] for r in runs)
    external = sum(Decimal(r["external_usd"]) for r in runs)
    tariff = sum(Decimal(r["known_tariff_usd"]) for r in runs) + external
    no_cache = sum(price(model, t, full_input=True) for t in known) + external
    charged = sum(Decimal(r["charged_usd"]) for r in runs) + external
    unit = float(tariff / solved) if solved and usable else None
    budget = unit * monthly + fixed if unit is not None else None
    metrics = {k: quantiles(r[k] for r in runs)
               for k in ("elapsed_s", "input_tokens", "output_tokens")}
    metrics["total_tokens"] = quantiles(
        r["input_tokens"] + r["output_tokens"] for r in runs if r["input_tokens"] is not None)
    return {
        "runs": len(runs), "solved": solved, "calls": len(attempts), "quantiles": metrics,
        "max_s": max(r["elapsed_s"] for r in runs),
        "status": dict(Counter(r["status"] for r in runs)),
        "http": dict(Counter(str(a.get("http")) for a in attempts)),
        "finish": dict(Counter(a.get("finish", "absent") for a in attempts)),
        "missing_usage": len(unknown),
        "incomplete_usage_cases": [r["case_id"] for r in runs if r["input_tokens"] is None],
        "known_input": sum(t[0] for t in known), "known_output": sum(t[1] for t in known),
        "known_read": sum(t[2] for t in known), "known_write": sum(t[3] for t in known),
        "max_input": max((t[0] for t in known), default=None),
        "max_output": max((t[1] for t in known), default=None),
        "max_context": max((t[0] + t[1] for t in known), default=None),
        "charged_usd": float(charged), "external_usd": float(external),
        "actual_unit_usd": float(charged / solved) if solved else None,
        "free_month_if_available_usd": float(charged / solved) * monthly if solved else None,
        "known_tariff_usd": float(tariff), "variable_unit_usd": unit,
        "uncached_unit_usd": float(no_cache / solved) if solved and usable else None,
        "fixed_month_usd": fixed, "budget_usd": budget,
        "full_unit_usd": unit + fixed / monthly if unit is not None else None,
    }


def server_costs(config, api, monthly):
    ref = api[config["model"]]
    solved = ref["solved"]
    if not solved or ref["missing_usage"]:
        return None  # Без известного расхода и числа решений мощность не оцениваем.
    hours, energy = config["hours_month"], config["usd_kwh"]
    seconds = (ref["calls"] * config["overhead_s_call"]
               + ref["known_input"] / config["prefill_tps"]
               + ref["known_output"] / config["decode_tps"])
    per_task = seconds / solved
    capacity = floor(hours * 3600 * config["utilization"] / config["peak_factor"] / per_task)
    depreciation = config["purchase_usd"] / config["life_months"]
    idle = config["idle_kw"] * hours * energy
    fixed = depreciation + config["space_month_usd"] + config["maintenance_month_usd"] + idle
    busy = (config["busy_kw"] - config["idle_kw"]) * energy * per_task / 3600
    variable = busy + ref["external_usd"] / solved
    budget = fixed + variable * monthly if monthly <= capacity else None
    crossings = {}
    for model, info in api.items():
        unit = info["variable_unit_usd"]
        if unit is None:
            continue
        saving = unit - variable
        x = (fixed - info["fixed_month_usd"]) / saving if saving > 0 else None
        first = floor(x) + 1 if x is not None else None
        crossings[model] = {
            "equal_at_tasks": x,
            "first_cheaper_within_capacity": first if first is not None and first <= capacity else None,
            "api_at_capacity_usd": info["fixed_month_usd"] + unit * capacity,
        }
    return {
        "calls_per_solved": ref["calls"] / solved, "seconds_set": seconds,
        "seconds_per_solved": per_task, "capacity": capacity,
        "depreciation_usd": depreciation, "idle_usd": idle, "fixed_month_usd": fixed,
        "variable_unit_usd": variable, "budget_usd": budget,
        "full_unit_usd": budget / monthly if budget is not None else None,
        "at_capacity_usd": fixed + capacity * variable, "comparison": crossings,
    }
