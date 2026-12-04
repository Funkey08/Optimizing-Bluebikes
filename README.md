# Optimizing Bluebikes

Overnight rebalancing and dock allocation for Bluebikes, Greater Boston's bike-share system.
Term project for MIT 6.C571 / 15.C57 *Optimization* (Fall 2026).

A rider is failed when a station is empty (no bike to take) or full (no dock to return to). Using every
Bluebikes trip from September 2026 (training) and October 2026 (testing), this project decides:

1. **Overnight rebalancing**: how many bikes each station should hold at 4 a.m. and where trucks should move
   bikes, under a nightly budget of bike moves (a minimum-cost network flow, re-solved every night).
2. **Dock allocation**: how to redistribute the existing docks across stations, with each city keeping its own
   docks (a mixed-integer program).

## Main results (October 2026, out of sample, 500 bikes moved per night)

| Policy | Failures per day | Per 100 trips |
|---|--:|--:|
| No rebalancing | 1,707 | 9.3 |
| Proportional rule (fill every station to the same share) | 1,281 | 6.9 |
| Mean-value LP (plan for an "average day") | 878 | 4.8 |
| Robust LP (plan for each station's worst day) | 914 | 5.0 |
| **Sample-average LP (this project)** | **726** | **3.9** |

* With the same number of moves, the optimized plan has 43% fewer failures than the proportional rule.
  The proportional rule gets *worse* with more moves because it fights the commuter tide.
* Beyond about 500 moves per night, overnight rebalancing stops paying off. On most weekdays, 32 stations (22 of them in
  Cambridge, around Kendall/MIT) overflow or run dry whatever the 4 a.m. stock.
* Moving 200 docks at 50 stations (within each city) cuts failures by a further 10%.
* By the LP duals, one nightly truck move is worth about 7 extra docks or 14 extra bikes.

The full write-up is in [`report/Optimizing_Bluebikes_Report.pdf`](report/Optimizing_Bluebikes_Report.pdf)
(Word version alongside).

## Methods (all from the course)

* **Station-day model.** Each station-day is a time-expanded network LP. It is totally unimodular (integral),
  matches a first-come-first-served replay exactly, and by LP duality its value is convex and piecewise linear
  in the starting inventory and capacity; the dual price is the value of one more morning bike.
* **Nightly rebalancing.** Convex piecewise-linear failure costs become parallel arcs in a min-cost flow with a
  truck-capacity arc; a transportation problem pairs pickups with drop-offs to measure bike-kilometres.
* **Uncertainty.** Sample average over observed days (stochastic), mean-value (deterministic average day), and
  station-wise worst case (robust); the gap gives the value of the stochastic solution.
* **Dock allocation.** MILP with binary capacity choices, a tight disaggregated formulation, municipal dock
  budgets, and a limit on the number of stations rebuilt.
* **Evaluation.** A system-wide trip simulator (failed pickups cancel trips; failed returns go to the nearest
  station with space), with sensitivity analysis on budget, demand (+20%), fleet size, return weight and the
  reconfiguration limit.

## Repository layout

```
src/python/download_data.py   trip files (Sep-Oct 2026) and GBFS station feeds -> data/raw/
src/python/prepare_data.py    cleaning and station matching -> data/processed/
src/julia/BlueBikes.jl        replay, failure tables, LP/MILP models (JuMP), simulator
src/julia/validate.jl         checks: convexity, LP = replay, integrality, dual = slope
src/julia/run_all.jl          all experiments -> results/*.csv
src/python/make_figures.py    figures/*.png
report/report.md              report text; numbers are {{placeholders}} filled from results/
report/build_report.py        report.md -> .docx (pandoc + python-docx) -> .pdf (Word)
```

## Reproducing

Requirements: Python 3.11+ (`pip install -r requirements.txt`), Julia 1.10+, pandoc, and Microsoft Word for the
PDF export (optional). Gurobi is used when licensed; otherwise the code falls back to HiGHS.

```bash
python src/python/download_data.py
python src/python/prepare_data.py
julia --project=. -e "import Pkg; Pkg.instantiate()"
julia -t 4 --project=. src/julia/validate.jl
julia -t 4 --project=. src/julia/run_all.jl        # about 10 minutes with Gurobi
python src/python/make_figures.py
python report/build_report.py
```

## Data sources

* Bluebikes trip histories: <https://bluebikes.com/system-data> (S3 bucket `hubway-data`).
* GBFS station feed: <https://gbfs.lyft.com/gbfs/1.1/bos/en/>. The 18 Aug 2026 station list comes from the
  Internet Archive because the live feed drops seasonal stations in winter.
