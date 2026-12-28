"""График полной месячной стоимости, включая ограничение одной машины."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter, LogLocator, NullLocator

INK = "#122e45"
BASE = "#f3f7fa"


def number(value):
    return f"{value:,.0f}".replace(",", " ") if value >= 1 else f"{value:g}".replace(".", ",")


def render(result, labels, target):
    n, server = result["monthly_solved"], result["server"]
    cap = server["capacity"]
    local = result["scenario"]["server"]["model"]
    right = max(cap * 3, n * 2)
    fig, ax = plt.subplots(figsize=(13.5, 8.2), facecolor=BASE)
    fig.subplots_adjust(left=.1, right=.965, top=.815, bottom=.16)
    fig.text(.045, .92, "Сколько стоит работа редактора за месяц", color=INK, size=22, weight="bold")
    fig.text(.046, .872, "mindfulMkt Editor    /    Платные тарифы на измеренном наборе    /    USD",
             color="#45637a", size=12)
    ax.set(xscale="log", yscale="log", xlim=(1, right))
    ax.set_axisbelow(True)
    ax.grid(which="major", color="#dce5eb", linewidth=.8)
    ax.axvspan(cap, right, color="#e9eff4", zorder=0)
    ax.axvline(n, color="#506578", linestyle=(0, (3, 3)), linewidth=1.4)
    ax.axvline(cap, color="#506578", linestyle=(0, (3, 3)), linewidth=1.4)
    for x, text, align in [(n, f"Пилот  ·  {number(n)}", "left"), (cap, f"Мощность  ·  {number(cap)}", "right")]:
        ax.text(x, 1.025, text, transform=ax.get_xaxis_transform(), ha=align, color=INK, weight="bold")
    palette = ["#2060c3", "#00816e", "#b65105"]
    for (model, item), color in zip(result["api"].items(), palette):
        unit = item["variable_unit_usd"]
        if unit is None:
            continue
        def price(x):
            return item["fixed_month_usd"] + unit * x
        xs = [right ** (i / 160) for i in range(161)]
        ax.plot(xs, [price(x) for x in xs], color=color, lw=2.4, label=labels[model] + "  ·  API")
        ax.scatter(n, price(n), color=color, edgecolor="white", s=45, zorder=5)
    xs = [cap ** (i / 160) for i in range(161)]
    ax.plot(xs, [server["fixed_month_usd"] + x * server["variable_unit_usd"] for x in xs],
            color=INK, lw=3, label=labels[local].split()[0] + "  ·  сервер")
    ax.scatter(cap, server["at_capacity_usd"], color=INK, s=68, edgecolor="white", zorder=6)
    for model, comp in server["comparison"].items():
        x = comp["equal_at_tasks"]
        if x and 1 <= x <= cap:
            y = server["fixed_month_usd"] + x * server["variable_unit_usd"]
            ax.scatter(x, y, color="white", edgecolor=INK, s=65, linewidth=2, zorder=6)
            ax.annotate(f"Сервер = {labels[model]}\n≈ {number(x)} задач  ·  {y:.2f} USD",
                        xy=(x, y), xytext=(-33, 22), textcoords="offset points", ha="right",
                        color=INK, size=10, weight="bold", arrowprops={"arrowstyle": "-", "color": INK})
    no_cross = [labels[m].split()[0] for m, c in server["comparison"].items()
                if c["first_cheaper_within_capacity"] is None]
    if no_cross:
        ax.text(.022, .945, "Дешевле сервера до предела мощности\n" + " и ".join(no_cross) + " по API",
                transform=ax.transAxes, va="top", fontsize=10.5, weight="bold", color=INK,
                bbox={"facecolor": BASE, "edgecolor": "none", "pad": 6})
    ax.set_ylabel("Полные расходы, USD / месяц", color=INK, size=12, labelpad=10)
    ax.set_xlabel("Решённые задачи за месяц  ·  обе шкалы логарифмические", color=INK, size=12, labelpad=10)
    for axis in (ax.xaxis, ax.yaxis):
        axis.set_major_locator(LogLocator(base=10, numticks=12))
        axis.set_major_formatter(FuncFormatter(lambda x, pos: number(x)))
        axis.set_minor_locator(NullLocator())
    ax.tick_params(length=0, pad=8, colors="#445e71")
    for spine in ax.spines.values():
        spine.set_visible(False)
    handles, names = ax.get_legend_handles_labels()
    fig.legend(handles, names, ncol=4, loc="lower center", bbox_to_anchor=(.53, .014),
               frameon=False, handlelength=2.6, fontsize=11, labelcolor=INK)
    fig.savefig(target, dpi=145)
    plt.close(fig)
