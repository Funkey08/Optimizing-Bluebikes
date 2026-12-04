# CLAUDE.md: Optimizing-Bluebikes

Term project for MIT 6.C571 / 15.C57 Optimization (Fall 2026), "problem-driven" category.
Remote: https://github.com/Funkey08/Optimizing-Bluebikes (public). Local copy lives in the course folder
`Schoolwork/6.C571 - Optimization Methods/Final Project/Optimizing-Bluebikes` on OneDrive.

## What the project does
Bluebikes (Greater Boston bike share) loses trips when a rider finds a station empty (failed pickup) or full
(failed return). We decide, using Sep 2026 trips as training data and Oct 2026 trips as test data:
1. **Overnight rebalancing** (operational): how many bikes each station should hold at 4 a.m., and which stations
   trucks should take bikes from or bring bikes to, under a nightly budget of bike moves.
2. **Dock reallocation** (strategic): how to redistribute the existing total number of docks across stations.

## Deliverables and rubric (from `../Term project description.pdf` and the TA post `../Topic_ Term Project Submission and Logistics.pdf`)
- Report: 5 to 10 pages, PDF on Gradescope. Structure around: (i) problem, (ii) why it matters, (iii) data,
  (iv) approach, (v) key findings, (vi) impact, (vii) what we would do with another week.
  Video link goes on the first page. Appendix must contain a GenAI-use statement.
- Grading ladder: good = simplified model + optimization + benchmark comparison; very good = + sensitivity
  analysis + qualitative discussion of complexities; excellent = + one or two complexities built into the model.
- TA: spend most space on methodology and the course concepts applied; "we will deduct points for AI slop".
- Slides (10-minute talk, PDF) and a 5-minute video (mp4) are also due. Due Dec 4, 11:59 pm, accepted without
  penalty until Dec 7, 11:59 pm.
- Interim-report comments (team Google Doc): reviewers wanted the objective stated more sharply, and pointed out
  that station capacity (docks) is the natural restriction. Our model uses GBFS capacity directly.

## Ground rules for this repo
- **Only use concepts taught in the course**: LP modelling, geometry/simplex, duality and sensitivity (shadow prices),
  network flows and total unimodularity, integer modelling (binary choices, fixed charges), branch and bound,
  robust optimization (scenario uncertainty sets, worst case), stochastic/adaptive optimization (sample average
  over scenarios, mean-value problem, value of the stochastic solution), dynamic programming, convexity.
  Do not introduce outside techniques (no machine-learning forecasts, no metaheuristics, no queueing theory).
- Writing: natural language, complete and easy-to-understand sentences, no bullet-fragment prose, no filler.
  Every claim in the report must be backed by a number in `results/`.
- Report format: Word document, Times New Roman 12 pt, 1.15 line spacing (built by `report/build_report.py`).
- Commits: conventional commits (`feat:`, `fix:`, `docs:`, `chore:`, `refactor:`, `test:`), one per major change.
- Never commit raw data, solver logs, or the Gurobi licence file.

## Layout
```
src/python/download_data.py   download Sep+Oct 2026 trip files and the GBFS feeds into data/raw/
src/python/prepare_data.py    clean trips, match stations to GBFS, write data/processed/*.csv
src/julia/BlueBikes.jl        module: data loading, replay, failure tables, models, simulator
src/julia/validate.jl         convexity, LP = replay, integrality, dual = slope; station-day range diagnostic
src/julia/run_all.jl          runs every experiment and writes results/*.csv (sections selectable via ARGS)
src/python/make_figures.py    figures/*.png from results/
report/report.md              report source (pandoc markdown with LaTeX math)
report/build_report.py        markdown -> docx (pandoc) -> formatting fixes (python-docx) -> PDF (Word COM)
```

## How to run
```bash
py -3.13 src/python/download_data.py
py -3.13 src/python/prepare_data.py
julia -t 4 --project=. src/julia/validate.jl
julia -t 4 --project=. src/julia/run_all.jl     # ~8 min with Gurobi; `run_all.jl docks` runs one section
py -3.13 src/python/make_figures.py
py -3.13 report/build_report.py
```

## Modelling decisions (keep the report consistent with these)
- Service day runs 04:00 to 03:59; repositioning happens instantly at 04:00 (static rebalancing).
- Weekdays and weekends/holidays get separate failure tables. Holidays: 2026-09-07, 2026-10-12.
- Trips kept only if both stations match GBFS `short_name` and duration is between 1 minute and 24 hours.
- Failure at a station = failed pickup (empty) + alpha * failed return (full); alpha = 1 by default.
- Station-day model is a time-expanded network LP. Its optimal value is a convex piecewise-linear function of the
  right-hand side (start inventory s, capacity c) by LP duality, and equals the first-come-first-served replay.
- Overnight model: min-cost network flow (stations -> truck hub with capacity B -> stations -> convex cost arcs).
  Integral by total unimodularity. A transportation problem then pairs pickups with drop-offs to measure bike-km.
- Uncertainty variants: SAA (average over training days), mean-value (fluid average day), robust (station-wise
  worst training day).
- Dock model: MILP with a binary capacity choice per station (menu C_i-8..C_i+8 step 2, at least 6 docks),
  fleet equality per day type, a cap M on stations reconfigured, and (main version) a dock budget per
  municipality because cities own their stations. The system-wide version is reported for comparison and
  is used for the marginal values (finite differences of +200 docks / +-200 bikes, plus LP duals).
- Valet stations: Ames St at Main St (M32037) and Longwood Ave at Binney St (A32004) are flagged by the rule
  "median weekday range of cumulative net flow > 3 x docks" and match Bluebikes' published valet sites. They get
  an effective capacity of 1.2 x their largest training range, are excluded from the dock model, and the
  proportional rule fills them by physical docks (`fill_weights`). Without this they produced ~20% of failures.
- Fleet = 5,098 bikes docked in the midnight GBFS snapshot of 2026-12-04 (sensitivity 80-120%).
- Base nightly budget B = 500 moves; sweep 100..2000 and unlimited. h = 0.001 per move (tie-breaker).
- Evaluation: a coupled, system-wide trip simulator on October 2026 (a failed pickup cancels the trip; a rider who
  finds a full station returns to the nearest station with a free dock).

## Report build (report/)
- `report.md` holds the text; every number is a `{{key}}` placeholder filled by `collect()` in
  `build_report.py` from results/*.csv. The build fails if a placeholder has no value. Add new numbers there;
  never type them into the text.
- Page budget: Sections 1-7 exactly fill 10 pages (references and appendices follow on pages 11-12). Any
  addition needs an equal cut. Check page breaks with pdftotext on the PDF (form feed = new page).
- Tables are kept on one page (rows keep-with-next), so place a table AFTER the paragraph that discusses it;
  otherwise it leaves a gap at the bottom of the previous page.
- Body 12 pt TNR, 1.15 spacing, 4 pt after paragraphs; tables and captions 10 pt. Figure widths are set in
  `report.md` ({width=...}); matplotlib figsize in `make_figures.py` is chosen so fonts print at ~9-10 pt.
- Windows: Python `open(..., "w")` writes CRLF; pass `newline="\n"` when editing these files by script.

## Open items for the team
- Fill in teammate names (title block) and the video link (first page) in `report/report.md`.
- Edit Appendix A (GenAI statement) so it describes each member's actual AI use; it has a bracketed note.
- Slides (10-minute talk, PDF) and the 5-minute video are not made yet.

## Status log
- 2026-12-04: repo scaffolded; Sep and Oct 2026 data downloaded and cleaned (1,106,464 trips, 627 stations).
- 2026-12-04: models, validation, experiments, figures and the Word/PDF report built; Sections 1-7 = 10 pages.
