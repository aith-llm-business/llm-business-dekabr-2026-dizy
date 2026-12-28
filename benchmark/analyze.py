"""Проверка первичных данных и воспроизводимый расчёт без API."""

import argparse
import json
from pathlib import Path

from benchmark.economics import server_costs, summarize
from benchmark.measure import RATES, accounting, outcome
from benchmark.protocol import MODELS, ROOT, dataset, digest, make_request

LABELS = dict(zip(MODELS, ("Nemotron 3.5 Lightning", "Solar Mini 4.5", "LFM3-1.7B")))
DEFAULT = ROOT / "results/kilo"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def verify(folder):
    env = read(folder / "environment.json")
    data = dataset()
    cases = {c["id"]: c for c in data}
    checks = {
        "models": list(MODELS), "cases": list(cases), "dataset_sha256": digest(data),
        "prices_sha256": digest(RATES),
        "protocol_sha256": digest((ROOT / "benchmark/protocol.py").read_text(encoding="utf-8")),
    }
    for key, value in checks.items():
        if env[key] != value:
            raise ValueError(f"Изменено поле {key} или его источник")
    expected = {(m, cid) for m in MODELS for cid in cases}
    runs = {m: [] for m in MODELS}
    for line in (folder / "runs.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        model, cid = r["model"], r["case_id"]
        if (model, cid) not in expected:
            raise ValueError(f"Лишний или повторный запуск {model} {cid}")
        expected.remove((model, cid))
        attempts = r["attempts"]
        if not 1 <= len(attempts) <= env["max_attempts"]:
            raise ValueError(f"Число попыток {model} {cid}")
        spent = sum(a["elapsed_s"] + a.get("backoff_s", 0) for a in attempts)
        if r["elapsed_s"] + 0.00001 < spent or any(a["elapsed_s"] < 0 for a in attempts):
            raise ValueError(f"Время не покрывает попытки {model} {cid}")
        case = cases[cid]
        status = outcome(case, model, attempts[-1], r["answer"])
        actual = {**accounting(model, attempts), "status": status, "solved": status == "solved",
                  "request_sha256": digest(make_request(case, model))}
        for key, value in actual.items():
            if r[key] != value:
                raise ValueError(f"{model} {cid}: не совпало поле {key}")
        runs[model].append(r)
    if expected:
        raise ValueError(f"Отсутствуют запуски {sorted(expected)}")
    return runs


def calculate(folder=DEFAULT):
    config = read(ROOT / "benchmark/scenario.json")
    monthly = config["posts_per_week"] * config["weeks_per_year"] / 12 * (1 + config["edits_per_post"])
    api = {m: summarize(m, rows, monthly, config["api_fixed_month_usd"])
           for m, rows in verify(folder).items()}
    server = server_costs(config["server"], api, monthly)
    return {"scenario": config, "monthly_solved": monthly, "api": api, "server": server}


def report(summary):
    lines = ["# Показатели по журналу", "",
             "Единица наблюдения совпадает с одним запуском от запроса до результата или ошибки.",
             "В скобках указано число полных измерений. Для времени приведены секунды.", "",
             "| Модель | Показатель (n) | p50 | p90 | p95 |",
             "| :--- | :--- | ---: | ---: | ---: |"]
    names = ("Время, с", "Вход", "Выход", "Всего токенов")
    for model, info in summary["api"].items():
        for metric, q in zip(names, info["quantiles"].values()):
            values = ["н/д" if q[k] is None else f"{q[k]:.3f}".rstrip("0").rstrip(".")
                      for k in ("p50", "p90", "p95")]
            lines.append(f"| {LABELS[model]} | {metric} ({q['n']}) | " + " | ".join(values) + " |")
    lines += ["", "## Денежные показатели в USD", "",
              f"План на месяц составляет {summary['monthly_solved']:g} решённых задач. "
              "Расчёт по тарифу включает измеренные попытки. Для 429 без usage принято нулевое списание.",
              "", "| Модель | Запуски | Вызовы | Решено | Списано | Набор по тарифу | За решение | "
              "Фикс. в месяц | Бюджет | Полная за решение |",
              "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for model, info in summary["api"].items():
        columns = ["runs", "calls", "solved", "charged_usd", "known_tariff_usd", "variable_unit_usd",
                   "fixed_month_usd", "budget_usd", "full_unit_usd"]
        cells = ["н/д" if info[k] is None else f"{info[k]:.12f}".rstrip("0").rstrip(".") for k in columns]
        lines.append("| " + LABELS[model] + " | " + " | ".join(cells) + " |")
    lines += ["", "## Исходы и пропуски", ""]
    for model, info in summary["api"].items():
        counts = ", ".join(f"{key} ({n})" for key, n in info["status"].items())
        missing = ", ".join(info["incomplete_usage_cases"]) or "нет"
        lines.append(f"- **{LABELS[model]}**. {counts}. Запуски с неполным учётом токенов ({missing}).")
    return "\n".join(lines) + "\n"


def generate(source, output):
    summary = calculate(source)
    if not summary["server"] and (output / "monthly.png").exists():
        raise ValueError("Нет данных для нового графика. Укажите другой каталог --out, "
                         "чтобы сохранить предыдущий расчёт и график вместе.")
    output.mkdir(parents=True, exist_ok=True)
    inputs = [{k: c[k] for k in ("id", "text", "post") if k in c} for c in dataset()]
    for name, obj in (("inputs.json", inputs), ("summary.json", summary)):
        (output / name).write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n",
                                   encoding="utf-8", newline="\n")
    tables = report(summary)
    (output / "metrics.md").write_text(tables, encoding="utf-8", newline="\n")
    print(tables)
    if summary["server"]:
        from benchmark.plot import render
        render(summary, LABELS, output / "monthly.png")
        print(json.dumps(summary["server"], ensure_ascii=False, indent=2))
    else:
        print("Недостаточно данных для оценки мощности и графика.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT)
    parser.add_argument("--out", type=Path, help="Каталог сводки, по умолчанию рядом с журналом")
    args = parser.parse_args()
    generate(args.source, args.out or args.source)
