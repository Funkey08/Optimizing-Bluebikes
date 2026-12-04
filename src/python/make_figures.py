"""Figures for the report, built from data/processed and results/ (run after run_all.jl)."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
PROC = ROOT / "data" / "processed"
RES = ROOT / "results"
FIG = ROOT / "figures"
FIG.mkdir(exist_ok=True)

plt.rcParams.update({
    "font.family": "serif",
    "font.serif": ["Times New Roman", "Times", "DejaVu Serif"],
    "font.size": 10,
    "axes.titlesize": 10.5,
    "axes.labelsize": 10,
    "legend.fontsize": 8.5,
    "figure.dpi": 200,
    "savefig.bbox": "tight",
    "axes.spines.top": False,
    "axes.spines.right": False,
})
POLICY_STYLE = {
    "none": ("No rebalancing", "#7f7f7f", "x"),
    "proportional": ("Proportional rule", "#d62728", "s"),
    "mean-value": ("Mean-value LP", "#ff7f0e", "^"),
    "SAA": ("Sample-average LP", "#1f77b4", "o"),
    "robust": ("Robust LP", "#2ca02c", "D"),
}
LANDMARKS = {
    "Kendall/MIT": (42.3625, -71.0862),
    "Longwood": (42.3376, -71.1060),
    "Downtown": (42.3555, -71.0603),
    "Harvard Sq.": (42.3736, -71.1190),
    "Back Bay": (42.3503, -71.0810),
}
ASPECT = 1 / np.cos(np.deg2rad(42.36))


def stations() -> pd.DataFrame:
    return pd.read_csv(PROC / "stations.csv")


def map_axes(ax, st):
    ax.set_aspect(ASPECT)
    core = st[(st.lat.between(42.30, 42.41)) & (st.lon.between(-71.17, -71.02))]
    ax.set_xlim(core.lon.min() - 0.005, core.lon.max() + 0.005)
    ax.set_ylim(core.lat.min() - 0.005, core.lat.max() + 0.005)
    ax.set_xticks([]); ax.set_yticks([])
    for s in ax.spines.values():
        s.set_visible(True); s.set_color("#bbbbbb")
    for name, (la, lo) in LANDMARKS.items():
        ax.annotate(name, (lo, la), fontsize=8, ha="center", va="bottom", color="black",
                    xytext=(0, 9), textcoords="offset points",
                    bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.75))


def fig_tide():
    """Weekday morning (07:00-10:00) net flow per station: returns minus pickups, per day."""
    st = stations()
    trips = pd.read_csv(PROC / "trips.csv")
    days = pd.read_csv(PROC / "days.csv")
    train_wd = set(days[(days.split == "train") & (days.daytype == 1)].day)
    n = len(train_wd)
    day0 = trips.t_start // 86400 + 1
    sec0 = trips.t_start % 86400          # seconds after 04:00
    am = day0.isin(train_wd) & (sec0 >= 3 * 3600) & (sec0 < 6 * 3600)
    out_ = trips[am].groupby("start_idx").size() / n
    dayE = trips.t_end // 86400 + 1
    secE = trips.t_end % 86400
    amE = dayE.isin(train_wd) & (secE >= 3 * 3600) & (secE < 6 * 3600)
    in_ = trips[amE].groupby("end_idx").size() / n
    st["net_am"] = st.idx.map(in_).fillna(0) - st.idx.map(out_).fillna(0)
    st[["idx", "short_name", "name", "capacity", "region", "net_am"]].to_csv(RES / "am_net_flow.csv", index=False)

    fig, ax = plt.subplots(figsize=(4.8, 3.7))
    v = st.net_am.clip(-30, 30)
    sc = ax.scatter(st.lon, st.lat, c=v, cmap="coolwarm_r", vmin=-30, vmax=30,
                    s=6 + 1.3 * st.capacity, edgecolor="#444444", linewidth=0.25)
    map_axes(ax, st)
    cb = fig.colorbar(sc, ax=ax, shrink=0.8, pad=0.01)
    cb.set_label("Bikes gained per weekday, 7-10 a.m.\n(returns minus pickups)")
    fig.savefig(FIG / "fig1_tide_map.png")
    plt.close(fig)


def fig_curves():
    cur = pd.read_csv(RES / "failure_curves.csv")
    tg = pd.read_csv(RES / "targets.csv")
    tide = pd.read_csv(RES / "am_net_flow.csv")
    st = stations()
    # A morning sink, a morning source, and a busy station with little net flow.
    valet = set(tg[tg.valet == 1].idx)
    sink = tide[~tide.idx.isin(valet)].sort_values("net_am").iloc[-1].idx
    source = tide.sort_values("net_am").iloc[0].idx
    busy = pd.read_csv(PROC / "trips.csv").start_idx.value_counts()
    balanced = [i for i in busy.index[:60] if abs(tide.set_index("idx").net_am[i]) < 3][0]
    fig, axes = plt.subplots(1, 3, figsize=(7.0, 2.5), sharey=False)
    for ax, i, label in zip(axes, [source, balanced, sink], ["Morning source", "Busy, balanced", "Morning sink"]):
        c = cur[(cur.idx == i) & (cur.daytype == 1)]
        name = st.set_index("idx").name[i]
        ax.plot(c.start, c.saa, "-o", ms=2.5, color=POLICY_STYLE["SAA"][1], label="Sample average")
        ax.plot(c.start, c.robust, "--", color=POLICY_STYLE["robust"][1], label="Worst training day")
        ax.plot(c.start, c.mean_value, ":", color=POLICY_STYLE["mean-value"][1], lw=1.6, label="Fluid average day")
        t = tg.set_index("idx").loc[i]
        ax.axvline(t.target_weekday, color=POLICY_STYLE["SAA"][1], lw=0.8)
        ax.axvline(t.proportional, color=POLICY_STYLE["proportional"][1], lw=0.8, ls="-.")
        ax.set_title(f"{label}\n{name[:30]}", fontsize=8.5)
        ax.set_xlabel(f"Bikes at 4 a.m. (capacity {int(t.capacity)})")
    axes[0].set_ylabel("Failures per weekday")
    from matplotlib.lines import Line2D
    extra = [Line2D([0], [0], color=POLICY_STYLE["SAA"][1], lw=0.8, label="Optimized 4 a.m. target"),
             Line2D([0], [0], color=POLICY_STYLE["proportional"][1], lw=0.8, ls="-.", label="Proportional fill")]
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h + extra, l + [e.get_label() for e in extra], loc="lower center", ncol=5, fontsize=7.5,
               frameon=False, bbox_to_anchor=(0.5, -0.08))
    fig.tight_layout()
    fig.savefig(FIG / "fig2_failure_curves.png")
    plt.close(fig)


def fig_frontier():
    s = pd.read_csv(RES / "sim_summary_budgets.csv")
    s["budget"] = s.budget.replace({"Inf": np.inf}).astype(float)
    fig, ax = plt.subplots(figsize=(5.2, 2.9))
    none = s[s.policy == "none"].iloc[0]
    ax.axhline(none.failures_per_day, color="#7f7f7f", ls=":", lw=1)
    ax.text(330, none.failures_per_day + 20, f"No rebalancing: {none.failures_per_day:.0f} failures/day",
            fontsize=8, color="#555555")
    for pol in ["proportional", "mean-value", "robust", "SAA"]:
        d = s[s.policy == pol].sort_values("budget")
        lab, col, mk = POLICY_STYLE[pol]
        x = np.r_[0, d.moves_per_night]; y = np.r_[none.failures_per_day, d.failures_per_day]
        ax.plot(x, y, marker=mk, color=col, label=lab, ms=4)
    ax.set_xlabel("Bikes moved per night (October average)")
    ax.set_ylabel("Failed pickups + returns per day")
    ax.legend(frameon=False)
    fig.savefig(FIG / "fig3_frontier.png")
    plt.close(fig)


def fig_range():
    r = pd.read_csv(RES / "station_day_range.csv")
    wd = r[(r.daytype == 1) & (r.valet == 0)]
    g = wd.groupby("idx").agg(capacity=("capacity", "first"), med_range=("range", "median"),
                              share=("range", lambda x: 0))
    g["share"] = wd.assign(bad=wd.range > wd.capacity).groupby("idx").bad.mean()
    g.to_csv(RES / "station_range_summary.csv")
    fig, ax = plt.subplots(figsize=(5.2, 2.8))
    sc = ax.scatter(g.capacity + np.random.default_rng(0).uniform(-0.3, 0.3, len(g)), g.med_range,
                    c=g.share, cmap="viridis", s=10, vmin=0, vmax=1)
    lim = max(g.capacity.max(), g.med_range.max()) + 2
    ax.plot([0, lim], [0, lim], color="black", lw=0.8)
    ax.text(lim * 0.70, lim * 0.62, "range = docks", rotation=0, fontsize=8)
    ax.set_xlabel("Docks at the station")
    ax.set_ylabel("Median weekday range of\ncumulative net flow")
    cb = fig.colorbar(sc, ax=ax, pad=0.01)
    cb.set_label("Share of weekdays with\nrange > docks")
    fig.savefig(FIG / "fig4_range_vs_capacity.png")
    plt.close(fig)


def fig_docks():
    ch = pd.read_csv(RES / "dock_changes.csv")
    ch = ch[ch.by_city == 1]
    dd_all = pd.read_csv(RES / "dock_design.csv")
    dd = dd_all[dd_all.by_city == 1]
    free = dd_all[(dd_all.by_city == 0) | (dd_all.M == 0)]
    st = stations()
    M = 50
    c = ch[ch.M == M].merge(st[["idx", "lat", "lon"]], on="idx")
    c["delta"] = c.capacity_new - c.capacity_now
    fig, (ax, ax2) = plt.subplots(1, 2, figsize=(7.0, 3.3), gridspec_kw={"width_ratios": [1.35, 1]})
    ax.scatter(st.lon, st.lat, s=3, color="#cccccc")
    up = c[c.delta > 0]; dn = c[c.delta < 0]
    ax.scatter(up.lon, up.lat, s=12 + 6 * up.delta, marker="^", color="#1f77b4", label="Docks added")
    ax.scatter(dn.lon, dn.lat, s=12 - 6 * dn.delta, marker="v", color="#d62728", label="Docks removed")
    ax.set_aspect(ASPECT); ax.set_xticks([]); ax.set_yticks([])
    for s_ in ax.spines.values():
        s_.set_visible(True); s_.set_color("#bbbbbb")
    for name in ("Kendall/MIT", "Downtown"):
        la, lo = LANDMARKS[name]
        ax.annotate(name, (lo, la), fontsize=7.5, ha="center", xytext=(0, 14), textcoords="offset points",
                    bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.8))
    ax.legend(loc="lower right", fontsize=7.5)
    ax.set_title(f"At most M = {M} stations changed, docks stay in their city", fontsize=8.5)
    ax2.plot(dd.stations_changed, dd.oct_failures_per_day_B500, "-o", ms=4, color="#1f77b4", label="Within each city, 500 moves")
    ax2.plot(free.stations_changed, free.oct_failures_per_day_B500, "--s", ms=3.5, color="#9467bd", label="Across cities, 500 moves")
    ax2.set_xlabel("Stations reconfigured")
    ax2.set_ylabel("October failures per day")
    ax2.legend(frameon=False, fontsize=7.5)
    ax2.set_title("Effect of the reconfiguration limit", fontsize=9)
    fig.tight_layout()
    fig.savefig(FIG / "fig5_docks.png")
    plt.close(fig)


if __name__ == "__main__":
    for f in (fig_tide, fig_curves, fig_frontier, fig_range, fig_docks):
        try:
            f()
            print("ok ", f.__name__)
        except FileNotFoundError as e:
            print("skip", f.__name__, "(missing", Path(e.filename).name + ")")
