# Runs every experiment in the report and writes CSV files to results/.
#
#   julia -t 4 --project=. src/julia/run_all.jl                 # everything
#   julia -t 4 --project=. src/julia/run_all.jl budgets docks   # selected sections
#
# Sections
#   budgets   policies x nightly move budgets, evaluated on October (out of sample)       -> Table 2, Fig. 3
#   insample  the same policies replayed on September (the training month)                -> Table 3
#   stress    October with 20% extra demand (uncertainty that the training data never saw) -> Table 3
#   fleet     fleet size 80%..120% of today's                                              -> Table 5
#   alpha     failed returns weighted twice as much as failed pickups                      -> Table 5
#   docks     dock reallocation MILP, reconfiguration limit M, marginal value of docks/bikes -> Table 4
#   targets   recommended morning targets per station (unlimited budget)                   -> appendix
include(joinpath(@__DIR__, "BlueBikes.jl"))
using .BlueBikes, Random, Statistics, Printf, Dates

const SECTIONS = isempty(ARGS) ? ["budgets", "insample", "stress", "fleet", "alpha", "docks", "targets"] : ARGS
const BASE_B = 500                       # base-case nightly budget (bikes moved per night)
const BUDGETS = [100, 250, 500, 1000, 2000, Inf]

logmsg(s) = (println(Dates.format(now(), "HH:MM:SS"), "  ", s); flush(stdout))

inst = load_instance()
wk = [d for d in inst.train if inst.daytype[d] == 1]
we = [d for d in inst.train if inst.daytype[d] == 2]
logmsg(@sprintf("loaded: %d stations, %d docks, fleet %d, solver %s", inst.N, sum(inst.cap), inst.fleet, solver_name()))

tabs = [build_tables(inst, inst.cap, wk), build_tables(inst, inst.cap, we)]
SAA = [tabs[1].saa, tabs[2].saa]
ROB = [tabs[1].robust, tabs[2].robust]
EVT = [tabs[1].ev, tabs[2].ev]
TABLES = Dict("SAA" => SAA, "robust" => ROB, "mean-value" => EVT)
logmsg("failure tables built")

# ---------------------------------------------------------------------------------------------
const SUMMARY_HDR = ["experiment", "policy", "budget", "month", "fleet", "alpha", "demand_scale", "days",
    "attempts", "lost_pickups", "lost_returns", "failures", "failure_rate_pct", "failures_per_day",
    "worst_day_failures", "moves_per_night", "bike_km_per_night", "mean_dual_budget", "max_fractional"]
summary_rows = Any[]
daily_rows = Any[]

function record!(exp, pol, B, month, fleet, α, scale, days, res)
    f = res.lostP .+ res.lostR
    push!(summary_rows, (exp, pol, B, month, fleet, α, scale, length(days), sum(res.attempts), sum(res.lostP),
        sum(res.lostR), sum(f), 100 * sum(f) / sum(res.attempts), mean(f), maximum(f), mean(res.moves),
        mean(res.km), mean(res.dualB), maximum(res.frac)))
    for (k, d) in enumerate(days)
        push!(daily_rows, (exp, pol, B, d, res.attempts[k], res.lostP[k], res.lostR[k], res.moves[k], res.km[k], res.dualB[k]))
    end
    logmsg(@sprintf("%-9s %-13s B=%-5s %s: failures/day %.1f (%.2f%%), moves/night %.0f, bike-km %.0f",
        exp, pol, string(B), month, mean(f), 100 * sum(f) / sum(res.attempts), mean(res.moves), mean(res.km)))
end

function make_policy(pol, B; caps = inst.cap, tabset = TABLES, with_km = true)
    pol == "none" && return no_rebalancing()
    pol == "proportional" && return proportional_policy(inst, caps, B; with_km = with_km)
    return optimized_policy(inst, caps, tabset[pol], B; with_km = with_km)
end

function flush_results(tag)
    write_csv(joinpath(RES, "sim_summary_$(tag).csv"), SUMMARY_HDR, summary_rows)
    write_csv(joinpath(RES, "sim_daily_$(tag).csv"),
        ["experiment", "policy", "budget", "day", "attempts", "lost_pickups", "lost_returns", "moves", "bike_km", "dual_budget"],
        daily_rows)
    empty!(summary_rows); empty!(daily_rows)
end

init0 = proportional_target(fill_weights(inst, inst.cap), inst.fleet)
write_csv(joinpath(RES, "valet_stations.csv"), ["idx", "station", "docks", "effective_capacity"],
          [(i, inst.short[i], inst.docks[i], inst.cap[i]) for i in 1:inst.N if inst.valet[i]])
logmsg("valet stations: " * join([inst.short[i] for i in 1:inst.N if inst.valet[i]], ", "))

# ---------------------------------------------------------------------------------------------
if "budgets" in SECTIONS
    station_rows = Any[]
    res = simulate(inst, inst.test, inst.cap, init0, no_rebalancing())
    record!("budgets", "none", 0, "Oct", inst.fleet, 1.0, 1.0, inst.test, res)
    append!(station_rows, [(i, "none", 0, res.lostP_st[i], res.lostR_st[i]) for i in 1:inst.N])
    for B in BUDGETS, pol in ["proportional", "mean-value", "SAA", "robust"]
        r = simulate(inst, inst.test, inst.cap, init0, make_policy(pol, B))
        record!("budgets", pol, B, "Oct", inst.fleet, 1.0, 1.0, inst.test, r)
        if B == BASE_B || B == Inf
            append!(station_rows, [(i, pol, B, r.lostP_st[i], r.lostR_st[i]) for i in 1:inst.N])
        end
    end
    write_csv(joinpath(RES, "station_failures.csv"), ["idx", "policy", "budget", "lost_pickups", "lost_returns"], station_rows)
    flush_results("budgets")
end

if "insample" in SECTIONS
    res = simulate(inst, inst.train, inst.cap, init0, no_rebalancing())
    record!("insample", "none", 0, "Sep", inst.fleet, 1.0, 1.0, inst.train, res)
    for pol in ["proportional", "mean-value", "SAA", "robust"]
        r = simulate(inst, inst.train, inst.cap, init0, make_policy(pol, BASE_B; with_km = false))
        record!("insample", pol, BASE_B, "Sep", inst.fleet, 1.0, 1.0, inst.train, r)
    end
    flush_results("insample")
end

if "stress" in SECTIONS
    # 20% more demand: duplicate a random 20% of October trips, shifted by up to +/- 15 minutes.
    rng = MersenneTwister(7)
    sday = inst.trips[:, 3] .÷ DAYSEC .+ 1
    oct = findall(d -> d in inst.test, sday)
    extra = rand(rng, oct, round(Int, 0.2 * length(oct)))
    shift = rand(rng, -900:900, length(extra))
    X = copy(inst.trips[extra, :]); X[:, 3] .+= shift; X[:, 4] .+= shift
    X = X[(X[:, 3] .÷ DAYSEC .+ 1) .∈ Ref(Set(inst.test)), :]
    T2 = vcat(inst.trips, X)
    res = simulate(inst, inst.test, inst.cap, init0, no_rebalancing(); trips = T2)
    record!("stress", "none", 0, "Oct", inst.fleet, 1.0, 1.2, inst.test, res)
    for pol in ["proportional", "mean-value", "SAA", "robust"]
        r = simulate(inst, inst.test, inst.cap, init0, make_policy(pol, BASE_B; with_km = false); trips = T2)
        record!("stress", pol, BASE_B, "Oct", inst.fleet, 1.0, 1.2, inst.test, r)
    end
    flush_results("stress")
end

if "fleet" in SECTIONS
    for scale in [0.8, 0.9, 1.0, 1.1, 1.2]
        fl = round(Int, scale * inst.fleet)
        init = proportional_target(fill_weights(inst, inst.cap), fl)
        for pol in ["none", "proportional", "SAA"]
            B = pol == "none" ? 0 : BASE_B
            r = simulate(inst, inst.test, inst.cap, init, make_policy(pol, B; with_km = false))
            record!("fleet", pol, B, "Oct", fl, 1.0, 1.0, inst.test, r)
        end
    end
    flush_results("fleet")
end

if "alpha" in SECTIONS
    tabs2 = [build_tables(inst, inst.cap, wk; α = 2.0), build_tables(inst, inst.cap, we; α = 2.0)]
    tabset = Dict("SAA" => [tabs2[1].saa, tabs2[2].saa])
    r = simulate(inst, inst.test, inst.cap, init0, make_policy("SAA", BASE_B; tabset = tabset, with_km = false))
    record!("alpha", "SAA", BASE_B, "Oct", inst.fleet, 2.0, 1.0, inst.test, r)
    r = simulate(inst, inst.test, inst.cap, init0, make_policy("SAA", BASE_B; with_km = false))
    record!("alpha", "SAA", BASE_B, "Oct", inst.fleet, 1.0, 1.0, inst.test, r)
    flush_results("alpha")
end

if "targets" in SECTIONS
    # Morning targets with an unlimited budget (what each station should hold at 04:00).
    rows = Any[]
    s1, _, _, _ = solve!(RebalModel(SAA[1], inst.cap, Inf), init0)
    s2, _, _, _ = solve!(RebalModel(SAA[2], inst.cap, Inf), init0)
    for i in 1:inst.N
        push!(rows, (i, inst.short[i], inst.cap[i], Int(inst.valet[i]), init0[i], s1[i], s2[i],
                     value_at(SAA[1][i], s1[i]), value_at(SAA[1][i], init0[i])))
    end
    write_csv(joinpath(RES, "targets.csv"), ["idx", "station", "capacity", "valet", "proportional", "target_weekday",
              "target_weekend", "saa_failures_at_target_wd", "saa_failures_at_proportional_wd"], rows)
    # Example failure curves for the figures (largest weekday tide stations + a balanced one).
    curve_rows = Any[]
    for i in 1:inst.N, d in 1:2, s in 0:inst.cap[i]
        push!(curve_rows, (i, d, s, value_at(SAA[d][i], s), value_at(ROB[d][i], s), value_at(EVT[d][i], s)))
    end
    write_csv(joinpath(RES, "failure_curves.csv"), ["idx", "daytype", "start", "saa", "robust", "mean_value"], curve_rows)
    logmsg("targets written")
end

if "docks" in SECTIONS
    π = [length(wk), length(we)] ./ length(inst.train)
    # valet corrals are not reconfigured; other stations may change by up to 8 docks, keeping at least 6
    opts = [inst.valet[i] ? [inst.cap[i]] : sort(unique(max.(6, inst.cap[i] .+ (-8:2:8)))) for i in 1:inst.N]
    for i in 1:inst.N
        inst.cap[i] in opts[i] || (push!(opts[i], inst.cap[i]); sort!(opts[i]))
    end
    dtabs = Dict{Tuple{Int,Int},Vector{PWL}}()
    lk = ReentrantLock()
    Threads.@threads for i in 1:inst.N
        for (d, days) in enumerate((wk, we))
            v = [pwl(vec(mean(failure_matrix(inst, i, c, days); dims = 2))) for c in opts[i]]
            lock(lk) do; dtabs[(i, d)] = v; end
        end
    end
    logmsg("dock option tables built")
    design_rows = Any[]
    change_rows = Any[]
    for bycity in (true, false), M in [0, 25, 50, 100, 200, inst.N]
        bycity == false && M == 0 && continue
        t = @elapsed sol = dock_design(opts, dtabs, inst.cap, inst.fleet, π; M = M,
                                       groups = bycity ? inst.region : nothing)
        moved = sum(max.(0, sol.caps .- inst.cap))
        nchg = count(sol.caps .!= inst.cap)
        tab_new = [[dtabs[(i, d)][sol.choice[i]] for i in 1:inst.N] for d in 1:2]
        init = proportional_target(fill_weights(inst, sol.caps), inst.fleet)
        pol = optimized_policy(inst, sol.caps, tab_new, BASE_B; with_km = false)
        rb = simulate(inst, inst.test, sol.caps, init, pol)
        f = rb.lostP .+ rb.lostR
        rinf = simulate(inst, inst.test, sol.caps, init, optimized_policy(inst, sol.caps, tab_new, Inf; with_km = false))
        finf = rinf.lostP .+ rinf.lostR
        push!(design_rows, (Int(bycity), M, sum(fill_weights(inst, sol.caps)), nchg, moved, sol.obj, sol.gap, t,
                            sum(rb.attempts), sum(rb.lostP), sum(rb.lostR), mean(f), 100 * sum(f) / sum(rb.attempts), mean(finf)))
        logmsg(@sprintf("docks bycity=%d M=%-4d stations changed %3d, docks moved %4d, model obj %.1f/day, Oct failures/day %.1f (B=500), %.1f (B=Inf), solve %.1fs gap %.2g",
                        bycity, M, nchg, moved, sol.obj, mean(f), mean(finf), t, sol.gap))
        if M in (50, 100, inst.N)
            for i in 1:inst.N
                sol.caps[i] != inst.cap[i] && push!(change_rows, (Int(bycity), M, i, inst.short[i], inst.region[i], inst.cap[i], sol.caps[i]))
            end
        end
    end
    write_csv(joinpath(RES, "dock_design.csv"), ["by_city", "M", "total_docks", "stations_changed", "docks_moved", "model_failures_per_day",
              "mip_gap", "solve_seconds", "oct_attempts", "oct_lost_pickups", "oct_lost_returns",
              "oct_failures_per_day_B500", "oct_failure_rate_pct_B500", "oct_failures_per_day_Binf"], design_rows)
    write_csv(joinpath(RES, "dock_changes.csv"), ["by_city", "M", "idx", "station", "region", "capacity_now", "capacity_new"], change_rows)

    # Marginal value of one more dock and one more bike (finite differences on the MILP, M unlimited,
    # docks free to move across municipalities so that a single dock budget D has a single price)
    base = dock_design(opts, dtabs, inst.cap, inst.fleet, π)
    more_docks = dock_design(opts, dtabs, inst.cap, inst.fleet, π; D = sum(inst.cap) + 200)
    more_bikes = dock_design(opts, dtabs, inst.cap, inst.fleet + 200, π)
    fewer_bikes = dock_design(opts, dtabs, inst.cap, inst.fleet - 200, π)
    lp = dock_design(opts, dtabs, inst.cap, inst.fleet, π; relax = true)
    # LP relaxation of the municipal version, to check the integrality gap of the tight formulation there too
    lpc = dock_design(opts, dtabs, inst.cap, inst.fleet, π; relax = true, M = 50, groups = inst.region)
    ipc = dock_design(opts, dtabs, inst.cap, inst.fleet, π; M = 50, groups = inst.region)
    write_csv(joinpath(RES, "marginal_values.csv"), ["quantity", "value"], [
        ("model_failures_per_day_base", base.obj),
        ("failures_avoided_per_extra_dock", (base.obj - more_docks.obj) / 200),
        ("failures_avoided_per_extra_bike", (base.obj - more_bikes.obj) / 200),
        ("failures_added_per_bike_removed", (fewer_bikes.obj - base.obj) / 200),
        ("lp_relaxation_obj", lp.obj),
        ("lp_dual_dock", lp.dual_dock),
        ("lp_dual_fleet_weekday", lp.dual_fleet[1]),
        ("lp_dual_fleet_weekend", lp.dual_fleet[2]),
        ("integrality_gap_pct", 100 * (base.obj - lp.obj) / base.obj),
        ("integrality_gap_pct_city_M50", 100 * (ipc.obj - lpc.obj) / ipc.obj),
    ])
    logmsg(@sprintf("marginal: per dock %.4f, per bike %.4f; LP relaxation gap %.3f%%",
        (base.obj - more_docks.obj) / 200, (base.obj - more_bikes.obj) / 200, 100 * (base.obj - lp.obj) / base.obj))
end
logmsg("done")
