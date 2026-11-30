"""Draw the three DP-11 report charts from the saved Athena results.

Reads ``analysis/results/*.csv`` (written by ``run_queries.py``; no AWS access needed) and writes
PNG files to ``analysis/charts/``. Also prints the few derived numbers the report quotes (e.g. the
tourists–temperature correlation), so every number in the report can be traced to this output.

Usage:
    pip install -r analysis/requirements.txt
    python analysis/make_charts.py
"""

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

ANALYSIS_DIR = Path(__file__).resolve().parent
RESULTS_DIR = ANALYSIS_DIR / "results"
CHARTS_DIR = ANALYSIS_DIR / "charts"

WHO_PM25_DAILY = 15  # WHO 2021 daily PM2.5 guideline, µg/m³ (same rule as gold pm25_above_who)

# Reference data-viz palette (validated: CVD-safe pair; orange < 3:1 on white, so every chart
# also carries a legend and direct labels). Text never uses the series colours.
COLORS = {"weekday": "#257de0", "weekend": "#f47230"}
TEXT = "#191919"
TEXT_MUTED = "#666666"
GRID = "#e5e5e5"
REFERENCE = "#8a8a8a"

plt.rcParams.update(
    {
        "font.size": 9,
        "axes.edgecolor": GRID,
        "axes.labelcolor": TEXT_MUTED,
        "axes.titlecolor": TEXT,
        "axes.titlesize": 10,
        "axes.titleweight": "bold",
        "axes.titlelocation": "left",
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "axes.axisbelow": True,
        "axes.grid.axis": "y",
        "grid.color": GRID,
        "grid.linewidth": 0.8,
        "xtick.color": TEXT_MUTED,
        "ytick.color": TEXT_MUTED,
        "legend.frameon": False,
        "figure.facecolor": "white",
        "savefig.dpi": 150,
        "savefig.bbox": "tight",
    }
)


def thousands(value: float, _pos: object = None) -> str:
    return f"{value / 1000:.0f}K" if value else "0"


def legend_handles(days: pd.Series) -> list[Patch]:
    counts = days.value_counts()
    return [
        Patch(color=COLORS[t], label=f"{t.capitalize()} ({counts.get(t, 0)} days)")
        for t in ("weekday", "weekend")
    ]


def daily_chart(daily: pd.DataFrame) -> Path:
    """Chart 1 (Q1): tourists per day, weekends highlighted; PM2.5 per day against the WHO line."""
    fig, (top, bottom) = plt.subplots(
        2, 1, figsize=(8, 4.6), sharex=True, gridspec_kw={"height_ratios": [3, 1.3]}
    )
    dates = pd.to_datetime(daily["date"])
    bars = top.bar(
        dates,
        daily["tourists"],
        width=0.8,
        color=daily["day_type"].map(COLORS),
        edgecolor="white",
        linewidth=0.6,
    )
    incomplete = ~daily["is_complete_day"].astype(bool)
    for bar, is_incomplete in zip(bars, incomplete, strict=True):
        if is_incomplete:
            bar.set_hatch("////")
    top.yaxis.set_major_formatter(thousands)
    top.set_ylabel("Estimated tourists")
    top.set_title(f"Visitors per day, Lviv, {len(daily)} days (30 Mar – 16 May 2022)")
    # The two busiest days are a week apart: label the first to the left, the second to the right.
    busiest = daily.nlargest(2, "tourists").sort_values("date")
    for (_, row), side in zip(busiest.iterrows(), ("right", "left"), strict=True):
        day = pd.Timestamp(row["date"])
        top.annotate(
            f"{day:%a %d %b}: {row['tourists']:,}",
            (day, row["tourists"]),
            xytext=(-8 if side == "right" else 8, 2),
            textcoords="offset points",
            ha=side,
            color=TEXT,
        )
    top.set_ylim(0, daily["tourists"].max() * 1.25)
    handles = legend_handles(daily["day_type"])
    handles.append(
        Patch(
            facecolor="white",
            edgecolor=TEXT_MUTED,
            hatch="////",
            label=f"Incomplete day ({incomplete.sum()} days, < 20 h measured)",
        )
    )
    top.legend(handles=handles, loc="upper left", ncol=3, bbox_to_anchor=(0, 1.0))

    bottom.plot(dates, daily["pm25_avg"], color=TEXT, linewidth=2)
    bottom.axhline(WHO_PM25_DAILY, color=REFERENCE, linewidth=1, linestyle=(0, (4, 3)))
    bottom.text(dates.iloc[0], WHO_PM25_DAILY - 7, "WHO daily guideline 15", color=TEXT_MUTED)
    bottom.text(
        dates.iloc[0],
        daily["pm25_avg"].iloc[0] + 3,
        f"PM2.5 = {daily['pm25_avg'].iloc[0]:.2f} µg/m³ every day (constant sensor value)",
        color=TEXT,
    )
    bottom.set_ylim(0, 40)
    bottom.set_ylabel("PM2.5 µg/m³")
    bottom.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%d %b"))
    return save(fig, "1_daily_visitors_and_pm25.png")


def weekend_chart(by_type: pd.DataFrame) -> Path:
    """Chart 2 (Q2): average PM2.5 and (context) average tourists, weekday vs weekend."""
    by_type = by_type.set_index("day_type").loc[["weekday", "weekend"]]
    labels = [f"{t.capitalize()}\n({by_type.loc[t, 'days']} days)" for t in by_type.index]
    colors = [COLORS[t] for t in by_type.index]
    fig, (pm, tourists) = plt.subplots(1, 2, figsize=(8, 3.2))

    bars = pm.bar(labels, by_type["avg_pm25"], width=0.45, color=colors)
    pm.bar_label(bars, labels=[f"{v:.2f}" for v in by_type["avg_pm25"]], padding=3, color=TEXT)
    pm.axhline(WHO_PM25_DAILY, color=REFERENCE, linewidth=1, linestyle=(0, (4, 3)))
    pm.text(0.5, WHO_PM25_DAILY + 1, "WHO 15", color=TEXT_MUTED, ha="center")
    pm.set_ylim(0, 40)
    pm.set_title("Average PM2.5 (µg/m³): identical")

    bars = tourists.bar(labels, by_type["avg_tourists"], width=0.45, color=colors)
    tourists.bar_label(
        bars, labels=[f"{v:,.0f}" for v in by_type["avg_tourists"]], padding=3, color=TEXT
    )
    tourists.yaxis.set_major_formatter(thousands)
    tourists.set_ylim(0, by_type["avg_tourists"].max() * 1.2)
    tourists.set_title("Context: average tourists per day")
    fig.tight_layout()
    return save(fig, "2_weekend_vs_weekday.png")


def weekly_chart(weekly: pd.DataFrame) -> Path:
    """Chart 3 (Q3): average tourists and temperature per ISO week (two panels, no dual axis)."""
    weeks = pd.to_datetime(weekly["week_start"])
    partial = weekly["days"] < 7
    labels = [f"{w:%d %b}\n{d} d" for w, d in zip(weeks, weekly["days"], strict=True)]
    fig, (tourists, temperature) = plt.subplots(2, 1, figsize=(8, 4.4), sharex=True)
    for ax, column, color, title in (
        (tourists, "avg_tourists", COLORS["weekday"], "Average tourists per day, by week"),
        (temperature, "avg_temperature", TEXT_MUTED, "Average temperature (°C), by week"),
    ):
        # Solid line between full weeks; a segment that touches a partial week is dotted, so a
        # 1-day "week" does not read as a real drop or jump.
        for i in range(len(weekly) - 1):
            ax.plot(
                [i, i + 1],
                weekly[column].iloc[i : i + 2],
                color=color,
                linewidth=2,
                linestyle=":" if partial[i] or partial[i + 1] else "-",
                zorder=2,
            )
        ax.scatter(
            [i for i in range(len(weekly)) if not partial[i]],
            weekly.loc[~partial, column],
            s=36,
            color=color,
            edgecolor="white",
            linewidth=1.5,
            zorder=3,
            label="Full week (7 days)",
        )
        ax.scatter(
            [i for i in range(len(weekly)) if partial[i]],
            weekly.loc[partial, column],
            s=36,
            facecolor="white",
            edgecolor=color,
            linewidth=1.5,
            zorder=3,
            label="Partial week",
        )
        ax.set_title(title)
    tourists.yaxis.set_major_formatter(thousands)
    tourists.set_ylim(0, weekly["avg_tourists"].max() * 1.15)
    tourists.legend(loc="lower right")
    temperature.set_ylim(
        min(0, weekly["avg_temperature"].min()), weekly["avg_temperature"].max() * 1.25
    )
    temperature.set_xticks(range(len(weekly)), labels)
    temperature.set_xlabel("Week starting (Monday) · days of data in the week")
    fig.tight_layout()
    return save(fig, "3_weekly_trend.png")


def save(fig: plt.Figure, name: str) -> Path:
    path = CHARTS_DIR / name
    fig.savefig(path)
    plt.close(fig)
    return path


def report_numbers(daily: pd.DataFrame, weekly: pd.DataFrame) -> None:
    """Print the derived numbers the report quotes."""
    full = weekly[weekly["days"] == 7]
    first, last = full.iloc[0], full.iloc[-1]
    r = daily["tourists"].corr(daily["temperature_avg"])
    weekend = daily[daily["day_type"] == "weekend"]["tourists"]
    weekday = daily[daily["day_type"] == "weekday"]["tourists"]
    print(f"days: {len(daily)} (weekend {len(weekend)}, weekday {len(weekday)})")
    print(f"weekend / weekday avg tourists: {weekend.mean() / weekday.mean():.3f}")
    print(
        f"full weeks: {len(full)}; first {first['week_start']} avg tourists "
        f"{first['avg_tourists']:,.0f}, last {last['week_start']} {last['avg_tourists']:,.0f} "
        f"({last['avg_tourists'] / first['avg_tourists'] - 1:+.1%}); temperature "
        f"{first['avg_temperature']:.1f} → {last['avg_temperature']:.1f} °C"
    )
    print(f"Pearson r(tourists, temperature_avg) over {len(daily)} days: {r:.2f}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # "→" and "°C" on a cp1252 Windows console
    CHARTS_DIR.mkdir(exist_ok=True)
    daily = pd.read_csv(RESULTS_DIR / "04_daily_series.csv")
    weekly = pd.read_csv(RESULTS_DIR / "03_weekly_trend.csv")
    by_type = pd.read_csv(RESULTS_DIR / "02_weekend_vs_weekday.csv")
    for path in (daily_chart(daily), weekend_chart(by_type), weekly_chart(weekly)):
        print(f"wrote {path.relative_to(ANALYSIS_DIR.parent)}")
    report_numbers(daily, weekly)


if __name__ == "__main__":
    main()
