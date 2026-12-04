# Validation of the modelling building blocks (Section 4.1 of the report).
#   1. The failure function of every station is convex in the starting inventory (needed by the LP).
#   2. The station-day LP (time-expanded network) gives the same number of failures as the
#      first-come-first-served replay, and its optimal solution is integral.
#   3. The LP dual price of the start-inventory constraint equals the slope of the failure function.
# Also writes the station-day "range versus capacity" diagnostic used in Section 5.
include(joinpath(@__DIR__, "BlueBikes.jl"))
using .BlueBikes, Random, Statistics, Printf

inst = load_instance()
@printf("stations %d, docks %d, fleet %d, trips %d, valet %s\n", inst.N, sum(inst.docks), inst.fleet, size(inst.trips, 1),
        join([inst.short[i] for i in 1:inst.N if inst.valet[i]], ","))
wk = [d for d in inst.train if inst.daytype[d] == 1]
we = [d for d in inst.train if inst.daytype[d] == 2]

t = @elapsed tabs = [build_tables(inst, inst.cap, wk), build_tables(inst, inst.cap, we)]
@printf("tables built in %.1f s\n", t)
viol = maximum(max_convexity_violation(getfield(tabs[k], f)) for k in 1:2 for f in (:saa, :robust, :ev))
@printf("largest convexity violation over all tables: %.3g\n", viol)

# Convexity of every single training day (not only the average)
worst_day = 0.0
for d in inst.train, i in 1:inst.N
    f = failure_matrix(inst, i, inst.cap[i], [d])[:, 1]
    length(f) >= 3 && (global worst_day = max(worst_day, maximum(max.(0.0, -diff(diff(f))))))
end
@printf("largest convexity violation over single station-days: %.3g\n", worst_day)

# LP versus replay on a random sample of station-days
rng = MersenneTwister(2026)
rows = Any[]
maxdiff = 0.0; maxfrac = 0.0; slope_err = 0.0
for trial in 1:300
    d = rand(rng, inst.train); i = rand(rng, 1:inst.N)
    ev = inst.ev[d][i]
    isempty(ev) && continue
    c = inst.cap[i] + rand(rng, -4:4); c = max(c, 2)
    s = rand(rng, 1:c-1)
    α = rand(rng) < 0.5 ? 1.0 : 2.0
    lp, lr, _ = replay(ev, s, c)
    obj, du, frac = station_day_lp(ev, s, c; α = α)
    rep = lp + α * lr
    # one-sided slopes of the replay failure function around s
    fl = sum((x -> (x[1] + α * x[2]))(replay(ev, s - 1, c)[1:2]))
    fr = sum((x -> (x[1] + α * x[2]))(replay(ev, s + 1, c)[1:2]))
    left = rep - fl; right = fr - rep
    ok_slope = (min(left, right) - 1e-6 <= du <= max(left, right) + 1e-6)
    global maxdiff = max(maxdiff, abs(obj - rep)); global maxfrac = max(maxfrac, frac)
    global slope_err += ok_slope ? 0 : 1
    push!(rows, (d, inst.short[i], c, s, α, length(ev), rep, obj, du, left, right, frac))
end
@printf("LP vs replay: max |difference| = %.3g, max fractional part = %.3g, slope mismatches = %d of %d\n",
        maxdiff, maxfrac, slope_err, length(rows))
write_csv(joinpath(RES, "validation_lp_vs_replay.csv"),
          ["day", "station", "capacity", "start", "alpha", "events", "replay_failures", "lp_failures",
           "lp_dual_start", "left_slope", "right_slope", "max_fractional"], rows)

# Station-day cumulative range versus capacity (training days)
rng_rows = Any[]
for d in inst.train, i in 1:inst.N
    lo, hi = cumulative_range(inst.ev[d][i])
    push!(rng_rows, (d, inst.daytype[d], i, inst.docks[i], Int(inst.valet[i]), length(inst.ev[d][i]), lo, hi, hi - lo))
end
write_csv(joinpath(RES, "station_day_range.csv"),
          ["day", "daytype", "idx", "capacity", "valet", "events", "cum_min", "cum_max", "range"], rng_rows)
infeas = count(r -> r[5] == 0 && r[9] > r[4], rng_rows)
@printf("station-days whose net-flow range exceeds capacity: %d of %d (%.2f%%)\n",
        infeas, length(rng_rows), 100 * infeas / length(rng_rows))

write_csv(joinpath(RES, "validation_summary.csv"), ["quantity", "value"], [
    ("solver", solver_name()),
    ("max_convexity_violation_tables", viol),
    ("max_convexity_violation_single_days", worst_day),
    ("lp_replay_samples", length(rows)),
    ("lp_replay_max_abs_diff", maxdiff),
    ("lp_max_fractional", maxfrac),
    ("lp_dual_slope_mismatches", slope_err),
    ("station_days", length(rng_rows)),
    ("station_days_range_exceeds_capacity", infeas),
    ("valet_stations", count(inst.valet)),
])
