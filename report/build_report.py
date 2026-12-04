"""Build the technical report: report.md -> Word (.docx) -> PDF.

Steps
1. Read every number and table the report quotes from results/*.csv, so the text can never drift away
   from the experiments. report.md refers to them as {{key}} placeholders.
2. Convert the filled markdown to .docx with pandoc (equations become native Word equations), using a
   reference document whose styles are Times New Roman 12 pt with 1.15 line spacing.
3. Tidy the .docx with python-docx (fonts on every run, table borders, centred figures).
4. Export a PDF and count pages with Microsoft Word (Windows only; skipped elsewhere).

Usage:  py -3.13 report/build_report.py
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "report"
BUILD = REPORT / "build"
RES = ROOT / "results"
FONT = "Times New Roman"
OUT_NAME = "Optimizing_Bluebikes_Report"


# ---------------------------------------------------------------------------------------------
# 1. Numbers and tables from results/
# ---------------------------------------------------------------------------------------------
def fmt(x, nd=0):
    if isinstance(x, str):
        return x
    if nd == 0:
        return f"{x:,.0f}"
    return f"{x:,.{nd}f}"


def pct(a, b, nd=0):
    """Percentage reduction from a to b."""
    return fmt(100 * (a - b) / a, nd)


def md_table(df: pd.DataFrame, align: str | None = None) -> str:
    cols = list(df.columns)
    align = align or ("l" + "r" * (len(cols) - 1))
    sep = ["---" if a == "l" else "--:" for a in align]
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join(sep) + "|"]
    for _, r in df.iterrows():
        lines.append("| " + " | ".join(str(v) for v in r.values) + " |")
    return "\n".join(lines)


def and_join(items: list[str]) -> str:
    """'a, b and c' (names contain slashes, so a plain comma list reads badly)."""
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def load(name):
    return pd.read_csv(RES / name)


def budget_key(b):
    return "Inf" if (isinstance(b, float) and np.isinf(b)) or str(b) == "Inf" else str(int(float(b)))


def collect() -> dict[str, str]:
    v: dict[str, str] = {}
    ds = load("data_summary.csv").set_index("quantity").value
    for k, x in ds.items():
        v[f"data_{k}"] = fmt(float(x))
    v["data_dropped_total"] = fmt(float(ds.trips_in_window - ds.trips_kept))
    v["data_dropped_pct"] = fmt(100 * float(ds.trips_in_window - ds.trips_kept) / float(ds.trips_in_window), 1)
    v["data_fleet_share"] = fmt(100 * float(ds.fleet_snapshot_bikes_docked) / float(ds.docks_total), 0)

    val = load("validation_summary.csv").set_index("quantity").value
    v["val_samples"] = fmt(float(val.lp_replay_samples))
    v["val_station_days"] = fmt(float(val.station_days))
    v["val_infeasible"] = fmt(float(val.station_days_range_exceeds_capacity))
    v["val_infeasible_pct"] = fmt(100 * float(val.station_days_range_exceeds_capacity) / float(val.station_days), 1)
    v["solver"] = str(val.solver)

    vs = load("valet_stations.csv")
    words = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}
    v["valet_count"] = words.get(len(vs), str(len(vs)))

    # main out-of-sample results
    s = load("sim_summary_budgets.csv")
    s["bk"] = s.budget.map(budget_key)
    g = s.set_index(["policy", "bk"])
    none = g.loc[("none", "0")]
    for pol in ["proportional", "mean-value", "SAA", "robust"]:
        for b in ["100", "250", "500", "1000", "2000", "Inf"]:
            r = g.loc[(pol, b)]
            key = f"{pol.replace('-', '')}_{b}"
            v[f"fpd_{key}"] = fmt(r.failures_per_day)
            v[f"rate_{key}"] = fmt(r.failure_rate_pct, 1)
            v[f"moves_{key}"] = fmt(r.moves_per_night)
            v[f"km_{key}"] = fmt(r.bike_km_per_night)
            v[f"dual_{key}"] = fmt(r.mean_dual_budget, 2)
            v[f"red_none_{key}"] = pct(none.failures_per_day, r.failures_per_day)
    v["fpd_none"] = fmt(none.failures_per_day)
    v["rate_none"] = fmt(none.failure_rate_pct, 1)
    v["attempts_per_day"] = fmt(round(none.attempts / none.days, -2))
    saa, prop = g.loc[("SAA", "500")], g.loc[("proportional", "500")]
    mv, rob = g.loc[("mean-value", "500")], g.loc[("robust", "500")]
    v["red_saa_vs_prop_500"] = pct(prop.failures_per_day, saa.failures_per_day)
    v["red_saa_vs_mv_500"] = pct(mv.failures_per_day, saa.failures_per_day)
    v["red_saa_vs_rob_500"] = pct(rob.failures_per_day, saa.failures_per_day)
    v["saa_500_saved_per_day"] = fmt(none.failures_per_day - saa.failures_per_day)
    v["saa_500_saved_per_move"] = fmt((none.failures_per_day - saa.failures_per_day) / saa.moves_per_night, 2)
    v["prop_500_saved_per_move"] = fmt((none.failures_per_day - prop.failures_per_day) / prop.moves_per_night, 2)
    v["saa_vs_prop_saved_per_day"] = fmt(prop.failures_per_day - saa.failures_per_day)
    v["saa_500_worst"] = fmt(saa.worst_day_failures)
    v["prop_500_worst"] = fmt(prop.worst_day_failures)
    v["max_frac"] = fmt(s.max_fractional.max(), 3) if s.max_fractional.max() > 1e-6 else "0"
    # best proportional budget
    pr = s[s.policy == "proportional"].sort_values("failures_per_day").iloc[0]
    v["prop_best_budget"] = budget_key(pr.budget)
    v["prop_best_fpd"] = fmt(pr.failures_per_day)

    rows = [("No rebalancing", none)] + [(lab, g.loc[(p, "500")]) for lab, p in
            [("Proportional rule", "proportional"), ("Mean-value LP", "mean-value"),
             ("Robust LP (worst day)", "robust"), ("Sample-average LP", "SAA")]]
    t = pd.DataFrame({
        "Policy": [r[0] for r in rows],
        "Failed pickups": [fmt(r[1].lost_pickups / r[1].days) for r in rows],
        "Failed returns": [fmt(r[1].lost_returns / r[1].days) for r in rows],
        "Total": [fmt(r[1].failures_per_day) for r in rows],
        "Per 100 trips": [fmt(r[1].failure_rate_pct, 1) for r in rows],
        "Worst day": [fmt(r[1].worst_day_failures) for r in rows],
        "Moves": [fmt(r[1].moves_per_night) for r in rows],
        "Bike-km": [fmt(r[1].bike_km_per_night) for r in rows],
    })
    v["table_main"] = md_table(t)

    # uncertainty table: in-sample, out-of-sample, stress
    ins = load("sim_summary_insample.csv").set_index("policy")
    st = load("sim_summary_stress.csv").set_index("policy")
    labs = [("No rebalancing", "none"), ("Proportional rule", "proportional"), ("Mean-value LP", "mean-value"),
            ("Robust LP (worst day)", "robust"), ("Sample-average LP", "SAA")]
    oos = {p: (none if p == "none" else g.loc[(p, "500")]) for _, p in labs}
    t3 = pd.DataFrame({
        "Policy": [l for l, _ in labs],
        "Sep (training)": [fmt(ins.loc[p].failures_per_day) for _, p in labs],
        "Oct (test)": [fmt(oos[p].failures_per_day) for _, p in labs],
        "Oct, +20% demand": [fmt(st.loc[p].failures_per_day) for _, p in labs],
        "Worst Oct day, +20%": [fmt(st.loc[p].worst_day_failures) for _, p in labs],
    })
    v["table_uncertainty"] = md_table(t3)
    for _, p in labs:
        k = p.replace("-", "")
        v[f"ins_{k}"] = fmt(ins.loc[p].failures_per_day)
        v[f"stress_{k}"] = fmt(st.loc[p].failures_per_day)
        v[f"stressworst_{k}"] = fmt(st.loc[p].worst_day_failures)
    v["red_ins_SAA"] = pct(ins.loc["none"].failures_per_day, ins.loc["SAA"].failures_per_day)
    v["red_ins_prop"] = pct(ins.loc["none"].failures_per_day, ins.loc["proportional"].failures_per_day)
    v["red_stress_SAA"] = pct(st.loc["none"].failures_per_day, st.loc["SAA"].failures_per_day)
    v["vss_in"] = fmt(ins.loc["mean-value"].failures_per_day - ins.loc["SAA"].failures_per_day)
    v["vss_out"] = fmt(g.loc[("mean-value", "500")].failures_per_day - g.loc[("SAA", "500")].failures_per_day)
    v["gap_saa_in_out"] = fmt(oos["SAA"].failures_per_day - ins.loc["SAA"].failures_per_day)
    v["stress_rob_minus_saa"] = fmt(st.loc["robust"].failures_per_day - st.loc["SAA"].failures_per_day)

    # range diagnostics
    rs = load("station_range_summary.csv")
    stn = pd.read_csv(ROOT / "data" / "processed" / "stations.csv").set_index("idx")
    maj = rs[rs.share > 0.5]
    v["range_stations_majority"] = str(len(maj))
    v["range_stations_any"] = str(int((rs.share > 0).sum()))
    v["range_majority_regions"] = ", ".join(f"{n} in {r}" for r, n in maj.idx.map(stn.region).value_counts().items())
    v["range_majority_examples"] = and_join(list(stn.name[maj.sort_values("share", ascending=False).idx[:3]]))
    sdr = load("station_day_range.csv")
    vr = sdr[(sdr.valet == 1) & (sdr.daytype == 1)].groupby("idx").apply(lambda x: (x.range / x.capacity).median())
    v["valet_ratio_min"] = fmt(vr.min()); v["valet_ratio_max"] = fmt(vr.max())

    # fleet + alpha sensitivity
    fl = load("sim_summary_fleet.csv")
    piv = fl.pivot_table(index="fleet", columns="policy", values="failures_per_day")
    piv_r = fl.pivot_table(index="fleet", columns="policy", values="lost_returns")
    piv_p = fl.pivot_table(index="fleet", columns="policy", values="lost_pickups")
    days_n = fl.days.iloc[0]
    t5 = pd.DataFrame({
        "Fleet (bikes)": [fmt(x) for x in piv.index],
        "None": [fmt(x) for x in piv["none"]],
        "Rule": [fmt(x) for x in piv["proportional"]],
        "LP": [fmt(x) for x in piv["SAA"]],
        "LP pickups": [fmt(x / days_n) for x in piv_p["SAA"]],
        "LP returns": [fmt(x / days_n) for x in piv_r["SAA"]],
    })
    v["table_fleet"] = md_table(t5)
    best = piv["SAA"].idxmin()
    v["fleet_best"] = fmt(best)
    fl_sorted = list(piv.index)
    v["fleet_lo"] = fmt(fl_sorted[0]); v["fleet_hi"] = fmt(fl_sorted[-1])
    v["fleet_lo_saa"] = fmt(piv["SAA"].iloc[0]); v["fleet_hi_saa"] = fmt(piv["SAA"].iloc[-1])
    v["fleet_p10_saa"] = fmt(piv["SAA"].iloc[3])
    base_f = piv["SAA"].iloc[2]
    v["fleet_lo_pct"] = fmt(100 * (piv["SAA"].iloc[0] - base_f) / base_f)
    v["fleet_hi_pct"] = fmt(100 * (piv["SAA"].iloc[-1] - base_f) / base_f)
    v["fleet_hi_ret"] = fmt(piv_r["SAA"].iloc[-1] / days_n); v["fleet_base_ret"] = fmt(piv_r["SAA"].iloc[2] / days_n)
    v["fleet_best_fpd"] = fmt(piv["SAA"].min())
    al = load("sim_summary_alpha.csv").set_index("alpha")
    for a in [1.0, 2.0]:
        k = "a1" if a == 1.0 else "a2"
        v[f"{k}_pick"] = fmt(al.loc[a].lost_pickups / al.loc[a].days)
        v[f"{k}_ret"] = fmt(al.loc[a].lost_returns / al.loc[a].days)
        v[f"{k}_tot"] = fmt(al.loc[a].failures_per_day)

    # docks
    dd = load("dock_design.csv")
    city = dd[dd.by_city == 1].set_index("M")
    free = dd[dd.by_city == 0].set_index("M")
    base0 = city.loc[0]
    t4 = pd.DataFrame({
        "Limit M": [("none" if m >= 600 else str(m)) for m in city.index],
        "Stations changed": [str(int(x)) for x in city.stations_changed],
        "Docks moved": [fmt(x) for x in city.docks_moved],
        "Model (Sep)": [fmt(x) for x in city.model_failures_per_day],
        "Oct, 500 moves": [fmt(x) for x in city.oct_failures_per_day_B500],
        "Oct, unlimited moves": [fmt(x) for x in city.oct_failures_per_day_Binf],
        "Oct, 500 moves, across cities": [fmt(free.loc[m].oct_failures_per_day_B500) if m in free.index
                                                     else fmt(city.loc[m].oct_failures_per_day_B500) for m in city.index],
    })
    v["table_docks"] = md_table(t4)
    for tag, frame in (("dockc", city), ("dockf", free)):
        for m in frame.index:
            k = "all" if m >= 600 else str(m)
            r = frame.loc[m]
            v[f"{tag}_{k}_changed"] = str(int(r.stations_changed))
            v[f"{tag}_{k}_moved"] = fmt(r.docks_moved)
            v[f"{tag}_{k}_model"] = fmt(r.model_failures_per_day)
            v[f"{tag}_{k}_oct500"] = fmt(r.oct_failures_per_day_B500)
            v[f"{tag}_{k}_octinf"] = fmt(r.oct_failures_per_day_Binf)
            v[f"{tag}_{k}_red500"] = pct(base0.oct_failures_per_day_B500, r.oct_failures_per_day_B500)
            v[f"{tag}_{k}_redmodel"] = pct(base0.model_failures_per_day, r.model_failures_per_day)
    v["dock_max_secs"] = fmt(dd.solve_seconds.max(), 0)
    v["dock_max_gap"] = fmt(100 * dd.mip_gap.max(), 2)
    mvv = load("marginal_values.csv").set_index("quantity").value
    v["mv_dock"] = fmt(float(mvv.failures_avoided_per_extra_dock), 2)
    v["mv_bike"] = fmt(float(mvv.failures_avoided_per_extra_bike), 2)
    v["mv_bike_removed"] = fmt(float(mvv.failures_added_per_bike_removed), 2)
    v["mv_lp_dock"] = fmt(float(mvv.lp_dual_dock), 2)
    v["mv_lp_bike"] = fmt(-float(mvv.lp_dual_fleet_weekday), 2)
    gaps = [abs(float(mvv.integrality_gap_pct)), abs(float(mvv.integrality_gap_pct_city_M50))]
    v["mv_gap"] = fmt(max(gaps), 2) if max(gaps) > 0.005 else "0"
    v["mv_base"] = fmt(float(mvv.model_failures_per_day_base))
    stations_df = pd.read_csv(ROOT / "data" / "processed" / "stations.csv").set_index("idx")
    ch = load("dock_changes.csv")
    c50 = ch[(ch.M == 50) & (ch.by_city == 1)].copy()
    c50["d"] = c50.capacity_new - c50.capacity_now
    c50["name"] = c50.idx.map(stations_df.name)
    v["dock50_n_add"] = str(int((c50.d > 0).sum()))
    v["dock50_n_rem"] = str(int((c50.d < 0).sum()))
    v["dock50_step_all8"] = "all" if (c50.d.abs() == 8).all() else f"{int((c50.d.abs() == 8).sum())} of {len(c50)}"
    trips = pd.read_csv(ROOT / "data" / "processed" / "trips.csv")
    ndays = 60
    vol = (trips.start_idx.value_counts().add(trips.end_idx.value_counts(), fill_value=0)) / ndays
    c50["vol"] = c50.idx.map(vol).fillna(0)
    v["dock50_rem_maxvol"] = fmt(c50[c50.d < 0].vol.max())
    v["dock50_rem_medvol"] = fmt(c50[c50.d < 0].vol.median())
    v["dock50_add_medvol"] = fmt(c50[c50.d > 0].vol.median())
    v["dock50_add_minvol"] = fmt(c50[c50.d > 0].vol.min())
    v["median_station_vol"] = fmt(vol.median())
    add = c50[c50.d > 0].sort_values("vol", ascending=False)
    rem = c50[c50.d < 0].sort_values("vol")
    v["dock50_add_examples"] = and_join(list(add.name.iloc[:3]))
    v["dock50_rem_examples"] = ", ".join(rem.name.iloc[:5])
    v["dock50_add_regions"] = ", ".join(f"{r} ({n})" for r, n in add.region.value_counts().items())
    v["dock50_rem_regions"] = ", ".join(f"{r} ({n})" for r, n in rem.region.value_counts().items())

    # MILP size (same option rule as run_all.jl)
    caps = stations_df.capacity
    eff = dict(zip(vs.idx, vs.effective_capacity))
    nbin = 0; ny = 0
    for i, c in caps.items():
        opts = [eff[i]] if i in eff else sorted(set(max(6, c + d) for d in range(-8, 9, 2)))
        nbin += len(opts); ny += 2 * sum(opts)
    v["milp_binaries"] = fmt(nbin)
    v["milp_continuous"] = fmt(ny)

    # municipalities (appendix table)
    sf = load("station_failures.csv")
    sf["region"] = sf.idx.map(stations_df.region)
    test_days = set(range(31, 61))
    tday = trips.t_start // 86400 + 1
    pick = trips[tday.isin(test_days)].start_idx.map(stations_df.region).value_counts() / 30
    rows_r = []
    def fpd(pol, b):
        x = sf[(sf.policy == pol) & (sf.budget.map(budget_key) == b)]
        return (x.lost_pickups + x.lost_returns).groupby(x.region).sum() / 30
    f0, fp, fs = fpd("none", "0"), fpd("proportional", "500"), fpd("SAA", "500")
    for reg in pick.sort_values(ascending=False).index:
        n = int((stations_df.region == reg).sum())
        rows_r.append((reg, n, fmt(stations_df[stations_df.region == reg].capacity.sum()), fmt(pick[reg]),
                       fmt(f0.get(reg, 0)), fmt(fp.get(reg, 0)), fmt(fs.get(reg, 0)),
                       fmt(100 * fs.get(reg, 0) / pick[reg], 1)))
    t6 = pd.DataFrame(rows_r, columns=["Municipality", "Stations", "Docks", "Trips per day", "None",
                                       "Rule", "LP", "LP per 100 trips"])
    v["table_regions"] = md_table(t6)
    cam = fs.get("Cambridge", 0) / fs.sum()
    v["cam_share_fail"] = fmt(100 * cam)
    v["cam_share_trips"] = fmt(100 * pick.get("Cambridge", 0) / pick.sum())

    # LP integrality across all simulations, and number of nightly LPs solved
    sims = [load(f) for f in ("sim_summary_budgets.csv", "sim_summary_insample.csv", "sim_summary_stress.csv",
                              "sim_summary_fleet.csv", "sim_summary_alpha.csv")]
    allsim = pd.concat(sims)
    opt = allsim[allsim.policy.isin(["SAA", "robust", "mean-value"])]
    v["n_lp_nights"] = fmt(opt.days.sum())
    v["max_frac_all"] = "0" if allsim.max_fractional.max() < 1e-6 else fmt(allsim.max_fractional.max(), 3)
    # exchange rates
    d500 = g.loc[("SAA", "500")].mean_dual_budget
    v["move_in_docks"] = fmt(d500 / float(mvv.failures_avoided_per_extra_dock))
    v["move_in_bikes"] = fmt(d500 / float(mvv.failures_avoided_per_extra_bike))
    # Figure 2 stations (same choice as make_figures.fig_curves)
    am = load("am_net_flow.csv")
    tg0 = load("targets.csv").set_index("idx")
    am_nv = am[~am.idx.isin(set(tg0[tg0.valet == 1].index))]
    sink = am_nv.sort_values("net_am").iloc[-1].idx
    source = am.sort_values("net_am").iloc[0].idx
    v["sink_name"] = stations_df.name[sink]
    v["sink_prop"] = str(int(tg0.proportional[sink])); v["sink_target"] = str(int(tg0.target_weekday[sink]))
    v["source_name"] = stations_df.name[source]
    v["source_prop"] = str(int(tg0.proportional[source])); v["source_target"] = str(int(tg0.target_weekday[source]))
    v["source_cap"] = str(int(tg0.capacity[source]))

    # targets
    tg = load("targets.csv")
    nv = tg[tg.valet == 0]
    v["targets_fill_wd"] = fmt(100 * nv.target_weekday.sum() / nv.capacity.sum())
    v["targets_empty_wd"] = str(int((nv.target_weekday == 0).sum()))
    v["targets_full_wd"] = str(int((nv.target_weekday == nv.capacity).sum()))
    return v


# ---------------------------------------------------------------------------------------------
# 2. Styles (reference document) and pandoc
# ---------------------------------------------------------------------------------------------
def set_font(style_or_run, size=None, bold=None, italic=None, color=True):
    f = style_or_run.font
    f.name = FONT
    rpr = style_or_run.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts"); rpr.append(rfonts)
    for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rfonts.set(qn(a), FONT)
    for a in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
        if rfonts.get(qn(a)) is not None:
            del rfonts.attrib[qn(a)]
    if size is not None:
        f.size = Pt(size)
    if bold is not None:
        f.bold = bold
    if italic is not None:
        f.italic = italic
    if color:
        f.color.rgb = RGBColor(0, 0, 0)


def make_reference(path: Path) -> None:
    data = subprocess.run(["pandoc", "--print-default-data-file", "reference.docx"], capture_output=True, check=True).stdout
    path.write_bytes(data)
    d = Document(str(path))
    sizes = {"Title": 17, "Subtitle": 12, "Author": 12, "Date": 12, "Heading 1": 13, "Heading 2": 12,
             "Heading 3": 12, "Image Caption": 10, "Table Caption": 10, "Caption": 10, "Compact": 10}
    for s in d.styles:
        if s.type != 1:
            continue
        set_font(s, size=sizes.get(s.name, 12))
        pf = s.paragraph_format
        pf.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
        pf.line_spacing = 1.15
        if s.name.startswith("Heading"):
            s.font.bold = True
            s.font.italic = s.name == "Heading 3"
            pf.space_before = Pt(8 if s.name == "Heading 1" else 5)
            pf.space_after = Pt(2)
            pf.keep_with_next = True
        elif s.name in ("Body Text", "First Paragraph", "Normal"):
            pf.space_before = Pt(0)
            pf.space_after = Pt(4)
        elif s.name in ("Image Caption", "Table Caption"):
            s.font.italic = False
            pf.space_before = Pt(2)
            pf.space_after = Pt(6)
            pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
            if s.name == "Table Caption":
                pf.keep_with_next = True
        elif s.name in ("Title", "Author", "Date", "Subtitle"):
            pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
            pf.space_after = Pt(2)
            s.font.bold = s.name == "Title"
    for sec in d.sections:
        sec.left_margin = sec.right_margin = Inches(1)
        sec.top_margin = sec.bottom_margin = Inches(1)
    d.save(str(path))


def run_pandoc(md: Path, ref: Path, out: Path) -> None:
    cmd = ["pandoc", str(md), "-o", str(out), "--reference-doc", str(ref),
           "--resource-path", f"{REPORT}{';' if sys.platform == 'win32' else ':'}{ROOT}",
           "-f", "markdown+tex_math_dollars+pipe_tables+implicit_figures+raw_attribute"]
    subprocess.run(cmd, check=True)


# ---------------------------------------------------------------------------------------------
# 3. Post-processing
# ---------------------------------------------------------------------------------------------
def border(el, tag, sz=8):
    b = OxmlElement(f"w:{tag}")
    b.set(qn("w:val"), "single"); b.set(qn("w:sz"), str(sz)); b.set(qn("w:space"), "0"); b.set(qn("w:color"), "000000")
    return b


def set_widths(tbl, first: float | None = None, total: float = 6.5) -> None:
    n = len(tbl.columns)
    if first is None:   # size the label column to its longest entry
        longest = max(len(r.cells[0].text) for r in tbl.rows)
        first = max(0.75, min(1.7, 0.075 * longest + 0.25))
    widths = [first] + [(total - first) / (n - 1)] * (n - 1)
    tbl.autofit = False
    tblPr = tbl._tbl.tblPr
    for tag in ("w:tblLayout", "w:tblW"):
        old = tblPr.find(qn(tag))
        if old is not None:
            tblPr.remove(old)
    lay = OxmlElement("w:tblLayout"); lay.set(qn("w:type"), "fixed"); tblPr.append(lay)
    tw = OxmlElement("w:tblW"); tw.set(qn("w:w"), str(int(total * 1440))); tw.set(qn("w:type"), "dxa"); tblPr.append(tw)
    grid = tbl._tbl.tblGrid
    for j, gc in enumerate(grid.findall(qn("w:gridCol"))):
        gc.set(qn("w:w"), str(int(widths[j] * 1440)))
    for row in tbl.rows:
        for j, cell in enumerate(row.cells):
            cell.width = Inches(widths[j])


def style_table(tbl) -> None:
    set_widths(tbl)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tblPr = tbl._tbl.tblPr
    old = tblPr.find(qn("w:tblBorders"))
    if old is not None:
        tblPr.remove(old)
    b = OxmlElement("w:tblBorders")
    b.append(border(b, "top", 10)); b.append(border(b, "bottom", 10))
    tblPr.append(b)
    last = len(tbl.rows) - 1
    for k, row in enumerate(tbl.rows):
        trPr = row._tr.get_or_add_trPr()
        cs = OxmlElement("w:cantSplit"); trPr.append(cs)
        for cell in row.cells:
            for p in cell.paragraphs:
                p.paragraph_format.keep_with_next = k < last   # keep the table on one page
            if k == 0:
                tcPr = cell._tc.get_or_add_tcPr()
                tb = OxmlElement("w:tcBorders"); tb.append(border(tb, "bottom", 6)); tcPr.append(tb)
            for p in cell.paragraphs:
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.space_before = Pt(0)
                p.paragraph_format.line_spacing = 1.0
                for r in p.runs:
                    set_font(r, size=10, bold=True if k == 0 else None)


def postprocess(path: Path) -> None:
    d = Document(str(path))
    for p in d.paragraphs:
        for r in p.runs:
            set_font(r, color=False)
        if p.style.name in ("Captioned Figure", "Figure") or any(
                r._element.find(qn("w:drawing")) is not None for r in p.runs):
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.space_after = Pt(0)
    for t in d.tables:
        style_table(t)
        nxt = t._tbl.getnext()
        if nxt is not None and nxt.tag == qn("w:p"):
            from docx.text.paragraph import Paragraph
            Paragraph(nxt, t._parent).paragraph_format.space_before = Pt(8)
    d.save(str(path))


def export_pdf(docx: Path, pdf: Path) -> int | None:
    try:
        import win32com.client  # type: ignore
    except ImportError:
        print("pywin32 not available: skipping PDF export")
        return None
    word = win32com.client.DispatchEx("Word.Application")
    word.Visible = False
    try:
        doc = word.Documents.Open(str(docx), ReadOnly=True)
        pages = doc.ComputeStatistics(2)
        doc.ExportAsFixedFormat(str(pdf), 17)
        doc.Close(False)
    finally:
        word.Quit()
    return pages


def main() -> None:
    BUILD.mkdir(exist_ok=True)
    vals = collect()
    text = (REPORT / "report.md").read_text(encoding="utf-8")
    missing = sorted(set(re.findall(r"\{\{(\w+)\}\}", text)) - set(vals))
    if missing:
        raise SystemExit(f"placeholders without values: {missing}")
    filled = re.sub(r"\{\{(\w+)\}\}", lambda m: vals[m.group(1)], text)
    (BUILD / "report_filled.md").write_text(filled, encoding="utf-8")
    ref = BUILD / "reference.docx"
    make_reference(ref)
    out = REPORT / f"{OUT_NAME}.docx"
    run_pandoc(BUILD / "report_filled.md", ref, out)
    postprocess(out)
    pages = export_pdf(out, REPORT / f"{OUT_NAME}.pdf")
    words = len(re.sub(r"\$[^$]*\$", " ", filled).split())
    print(f"wrote {out.name}; words ~{words}; pages {pages}")


if __name__ == "__main__":
    main()
