"""
    BlueBikes

Optimization models for overnight rebalancing and dock allocation in the Bluebikes system.

Pieces (each one maps to a part of the report):
* `load_instance`            data from data/processed (stations, trips, calendar, fleet estimate)
* `replay`, `failure_table`  first-come-first-served replay of one station-day, and the failure
                             function F_i(s, c) averaged over training days (sample average)
* `station_day_lp`           the same station-day as a time-expanded network LP (used to verify the
                             replay and to read the dual price of a morning bike)
* `RebalModel`               nightly min-cost network flow: where trucks take bikes from and bring them to
* `bike_km`                  transportation problem that pairs pickups with drop-offs
* `dock_design`              MILP that redistributes the existing docks across stations
* `simulate`                 system-wide trip simulator used to evaluate every policy out of sample
"""
module BlueBikes

using JuMP, DelimitedFiles, Statistics, Printf, Random
import HiGHS, Gurobi

const ROOT = normpath(joinpath(@__DIR__, "..", ".."))
const PROC = joinpath(ROOT, "data", "processed")
const RES = joinpath(ROOT, "results")
const DAYSEC = 86_400
const NDAYS = 60

# ---------------------------------------------------------------------------------------------
# Solver: Gurobi if a licence is available, otherwise the open-source HiGHS solver.
# ---------------------------------------------------------------------------------------------
const _GRB_ENV = Ref{Any}(nothing)
const _USE_GRB = Ref{Union{Nothing,Bool}}(nothing)

function new_model(; time_limit::Float64 = 600.0, mip_gap::Float64 = 1e-4)
    if _USE_GRB[] === nothing
        try
            _GRB_ENV[] = Gurobi.Env()
            _USE_GRB[] = true
        catch err
            @warn "Gurobi is not available; falling back to HiGHS" err
            _USE_GRB[] = false
        end
    end
    if _USE_GRB[]
        m = Model(() -> Gurobi.Optimizer(_GRB_ENV[]))
        set_optimizer_attribute(m, "OutputFlag", 0)
        set_optimizer_attribute(m, "TimeLimit", time_limit)
        set_optimizer_attribute(m, "MIPGap", mip_gap)
        set_optimizer_attribute(m, "Threads", 4)
    else
        m = Model(HiGHS.Optimizer)
        set_silent(m)
        set_optimizer_attribute(m, "time_limit", time_limit)
        set_optimizer_attribute(m, "mip_rel_gap", mip_gap)
    end
    return m
end
solver_name() = (new_model(); _USE_GRB[] ? "Gurobi" : "HiGHS")

# ---------------------------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------------------------
struct Instance
    N::Int
    cap::Vector{Int}                         # effective capacity (= docks, except valet corrals)
    docks::Vector{Int}                       # physical docks from GBFS
    valet::Vector{Bool}                      # staffed corral stations (see `flag_valet`)
    lat::Vector{Float64}
    lon::Vector{Float64}
    region::Vector{String}
    short::Vector{String}
    trips::Matrix{Int}                       # columns: start idx, end idx, t_start, t_end (seconds)
    daytype::Vector{Int}                     # per service day: 1 weekday, 2 weekend/holiday
    train::Vector{Int}                       # training days (September)
    test::Vector{Int}                        # test days (October)
    fleet::Int
    dist::Matrix{Float64}                    # straight-line km between stations
    nbrs::Vector{Vector{Int}}                # stations sorted by distance (for redirected returns)
    ev::Vector{Vector{Vector{Int8}}}         # ev[d][i]: -1 pickup / +1 return, in time order
    evt::Vector{Vector{Vector{Int32}}}       # evt[d][i]: seconds since 04:00 of each event
end

function haversine(lat1, lon1, lat2, lon2)
    R = 6371.0
    φ1, φ2 = deg2rad(lat1), deg2rad(lat2)
    dφ, dλ = φ2 - φ1, deg2rad(lon2 - lon1)
    a = sin(dφ / 2)^2 + cos(φ1) * cos(φ2) * sin(dλ / 2)^2
    return 2R * asin(min(1.0, sqrt(a)))
end

"""Split every trip into a pickup event at its start station and a return event at its end
station, each assigned to the service day (04:00-03:59) in which it happens."""
function build_events(trips::Matrix{Int}, N::Int)
    ev = [[Int8[] for _ in 1:N] for _ in 1:NDAYS]
    tt = [[Int32[] for _ in 1:N] for _ in 1:NDAYS]
    for r in 1:size(trips, 1)
        s, e, ts, te = trips[r, 1], trips[r, 2], trips[r, 3], trips[r, 4]
        d = ts ÷ DAYSEC + 1
        if 1 <= d <= NDAYS
            push!(ev[d][s], Int8(-1)); push!(tt[d][s], Int32(ts - (d - 1) * DAYSEC))
        end
        d2 = te ÷ DAYSEC + 1
        if 1 <= d2 <= NDAYS
            push!(ev[d2][e], Int8(1)); push!(tt[d2][e], Int32(te - (d2 - 1) * DAYSEC))
        end
    end
    for d in 1:NDAYS, i in 1:N
        p = sortperm(tt[d][i]; alg = MergeSort)       # stable: ties keep file order
        ev[d][i] = ev[d][i][p]; tt[d][i] = tt[d][i][p]
    end
    return ev, tt
end

function load_instance(; fleet_scale::Float64 = 1.0)
    S, _ = readdlm(joinpath(PROC, "stations.csv"), ',', Any; header = true, quotes = true)
    N = size(S, 1)
    @assert all(S[:, 1] .== 1:N)
    short = String.(string.(S[:, 2]))
    lat = Float64.(S[:, 4]); lon = Float64.(S[:, 5])
    cap = Int.(S[:, 6]); region = String.(string.(S[:, 7]))
    T, _ = readdlm(joinpath(PROC, "trips.csv"), ',', Int; header = true)
    D, _ = readdlm(joinpath(PROC, "days.csv"), ',', Any; header = true)
    daytype = Int.(D[:, 4])
    train = [Int(D[k, 1]) for k in 1:size(D, 1) if D[k, 5] == "train"]
    test = [Int(D[k, 1]) for k in 1:size(D, 1) if D[k, 5] == "test"]
    Q, _ = readdlm(joinpath(RES, "data_summary.csv"), ',', Any; header = true)
    fleet0 = Int(Q[findfirst(==("fleet_snapshot_bikes_docked"), Q[:, 1]), 2])
    fleet = round(Int, fleet_scale * fleet0)
    dist = [haversine(lat[i], lon[i], lat[j], lon[j]) for i in 1:N, j in 1:N]
    nbrs = [sortperm(dist[i, :])[2:end] for i in 1:N]
    ev, evt = build_events(T, N)
    docks = copy(cap)
    valet, cap = flag_valet(ev, docks, [d for d in train if daytype[d] == 1], train)
    return Instance(N, cap, docks, valet, lat, lon, region, short, T, daytype, train, test, fleet, dist, nbrs, ev, evt)
end

"""
A few stations absorb far more bikes than they have docks because Bluebikes staff run a valet corral there.
We flag a station as valet when its median weekday range of cumulative net flow (bikes it must absorb or
release in one day) exceeds `ratio` times its docks, and give it an effective capacity equal to 1.2 times
the largest daily range seen in training, so that returns there never fail (as with a real corral).
"""
function flag_valet(ev, docks::Vector{Int}, wkdays::Vector{Int}, train::Vector{Int}; ratio = 3.0)
    N = length(docks)
    valet = falses(N); cap = copy(docks)
    for i in 1:N
        rngs = [(x -> x[2] - x[1])(cumulative_range(ev[d][i])) for d in wkdays]
        if median(rngs) > ratio * docks[i]
            valet[i] = true
            cap[i] = ceil(Int, 1.2 * maximum((x -> x[2] - x[1])(cumulative_range(ev[d][i])) for d in train))
        end
    end
    return Vector{Bool}(valet), cap
end

"""Weights for the proportional rule: physical docks (a valet corral is filled like a normal station)."""
fill_weights(inst, caps::Vector{Int}) = [inst.valet[i] ? inst.docks[i] : caps[i] for i in 1:inst.N]

# ---------------------------------------------------------------------------------------------
# Station-day replay and failure functions
# ---------------------------------------------------------------------------------------------
"""First-come-first-served replay of one station-day that starts with `s` bikes and has `c` docks.
Returns (failed pickups, failed returns, bikes at the end of the day)."""
function replay(ev::AbstractVector{Int8}, s::Int, c::Int)
    inv, lp, lr = s, 0, 0
    @inbounds for x in ev
        if x < 0
            if inv > 0; inv -= 1; else; lp += 1; end
        else
            if inv < c; inv += 1; else; lr += 1; end
        end
    end
    return lp, lr, inv
end

"""f[s+1, k] = failures (pickups + α·returns) on the k-th day of `days` when the station starts
with s bikes and has c docks, for s = 0..c."""
function failure_matrix(inst::Instance, i::Int, c::Int, days::Vector{Int}; α::Float64 = 1.0)
    f = zeros(c + 1, length(days))
    for (k, d) in enumerate(days), s in 0:c
        lp, lr, _ = replay(inst.ev[d][i], s, c)
        f[s + 1, k] = lp + α * lr
    end
    return f
end

"""Piecewise-linear failure function of one station, stored as F(0) and increments Δ[k] = F(k) - F(k-1).
The LP fills the increments in order only because Δ is nondecreasing (F convex)."""
struct PWL
    F0::Float64
    Δ::Vector{Float64}
end
pwl(F::AbstractVector{Float64}) = PWL(F[1], diff(F))
value_at(p::PWL, s::Int) = p.F0 + sum(@view p.Δ[1:s]; init = 0.0)

"""Fluid ('mean-value') failure function: replace the random sequence of trips by the average number of
pickups and returns in each 15-minute bin over the training days, and replay that deterministic day."""
function fluid_failures(inst::Instance, i::Int, c::Int, days::Vector{Int}; α::Float64 = 1.0, binsec::Int = 900)
    nb = DAYSEC ÷ binsec
    net = zeros(nb)
    for d in days
        for (x, t) in zip(inst.ev[d][i], inst.evt[d][i])
            b = min(nb, Int(t) ÷ binsec + 1)
            net[b] += x
        end
    end
    net ./= length(days)
    F = zeros(c + 1)
    for s in 0:c
        inv, lost = Float64(s), 0.0
        for b in 1:nb
            inv += net[b]
            if inv < 0; lost += -inv; inv = 0.0
            elseif inv > c; lost += α * (inv - c); inv = Float64(c)
            end
        end
        F[s + 1] = lost
    end
    return F
end

"""Failure tables for all stations at capacities `caps`, for one day type, built from `days`.
Returns three vectors of PWL: sample average (SAA), worst training day (robust), fluid average day (EV)."""
function build_tables(inst::Instance, caps::Vector{Int}, days::Vector{Int}; α::Float64 = 1.0)
    saa = Vector{PWL}(undef, inst.N); rob = similar(saa); ev = similar(saa)
    Threads.@threads for i in 1:inst.N
        f = failure_matrix(inst, i, caps[i], days; α = α)
        saa[i] = pwl(vec(mean(f; dims = 2)))
        rob[i] = pwl(vec(maximum(f; dims = 2)))
        ev[i] = pwl(fluid_failures(inst, i, caps[i], days; α = α))
    end
    return (saa = saa, robust = rob, ev = ev)
end

"""Largest violation of discrete convexity (a negative second difference) over all tables."""
max_convexity_violation(tabs::Vector{PWL}) =
    maximum((length(p.Δ) < 2 ? 0.0 : maximum(max.(0.0, p.Δ[1:end-1] .- p.Δ[2:end]))) for p in tabs)

# ---------------------------------------------------------------------------------------------
# Station-day as a time-expanded network LP (verification + dual prices)
# ---------------------------------------------------------------------------------------------
"""Solve the station-day LP: inventory arcs I[k-1] -> I[k] with bounds [0, c], one unit of pickup or
return flow per event that may be served (u[k] = 1) or lost (u[k] = 0). Returns the optimal number of
failures and the dual price of the start-inventory constraint I[0] = s (failures avoided per extra
morning bike, with a minus sign)."""
function station_day_lp(ev::AbstractVector{Int8}, s::Int, c::Int; α::Float64 = 1.0)
    n = length(ev)
    m = new_model()
    @variable(m, 0 <= I[0:n] <= c)
    @variable(m, 0 <= u[1:n] <= 1)
    start = @constraint(m, I[0] == s)
    for k in 1:n
        @constraint(m, I[k] == I[k - 1] + ev[k] * u[k])
    end
    @objective(m, Min, sum((ev[k] < 0 ? 1.0 : α) * (1 - u[k]) for k in 1:n; init = 0.0))
    optimize!(m)
    uv = value.(u)
    frac = n == 0 ? 0.0 : maximum(abs.(uv .- round.(uv)))
    return objective_value(m), dual(start), frac
end

# ---------------------------------------------------------------------------------------------
# Nightly rebalancing: min-cost network flow
# ---------------------------------------------------------------------------------------------
"""
Network (one per day type, re-used every night by updating right-hand sides):

    station i (supply e_i) --r_i--> truck-in --z <= B--> truck-out --a_j--> station j
    station i --y_ik (k = 1..C_i, capacity 1, cost Δ_ik)--> sink

Every variable appears in at most two flow-conservation rows with coefficients +1/-1, so the
constraint matrix is totally unimodular and the LP returns integer moves for integer supplies.
"""
mutable struct RebalModel
    m::Model
    r::Vector{VariableRef}
    a::Vector{VariableRef}
    z::VariableRef
    y::Vector{VariableRef}
    yst::Vector{Int}
    bal::Vector{ConstraintRef}
    budget::Union{Nothing,ConstraintRef}
end

function RebalModel(tabs::Vector{PWL}, caps::Vector{Int}, B::Real; h::Float64 = 1e-3)
    N = length(caps)
    m = new_model()
    yst = Int[]; cost = Float64[]
    for i in 1:N, k in 1:caps[i]
        push!(yst, i); push!(cost, tabs[i].Δ[k])
    end
    K = length(yst)
    @variable(m, 0 <= y[1:K] <= 1)
    @variable(m, r[1:N] >= 0)
    @variable(m, a[1:N] >= 0)
    @variable(m, z >= 0)
    @constraint(m, sum(r) == z)                       # truck-in node
    @constraint(m, z == sum(a))                       # truck-out node
    budget = isfinite(B) ? @constraint(m, z <= B) : nothing
    groups = [Int[] for _ in 1:N]
    for (j, i) in enumerate(yst); push!(groups[i], j); end
    # station node: supply e_i = r_i + (bikes kept) ; bikes kept + a_i = Σ_k y_ik
    @constraint(m, bal[i = 1:N], -r[i] + a[i] - sum(y[j] for j in groups[i]) == 0)
    @objective(m, Min, sum(cost[j] * y[j] for j in 1:K) + h * z)
    return RebalModel(m, r, a, z, y, yst, collect(bal), budget)
end

"""Solve tonight's problem from the current inventory e. Returns the new inventory and diagnostics."""
function solve!(rm::RebalModel, e::Vector{Int})
    for i in eachindex(e)
        set_normalized_rhs(rm.bal[i], -e[i])
        set_upper_bound(rm.r[i], e[i])
    end
    optimize!(rm.m)
    @assert termination_status(rm.m) == MOI.OPTIMAL "rebalancing LP not optimal: $(termination_status(rm.m))"
    rv = value.(rm.r); av = value.(rm.a); yv = value.(rm.y)
    frac = max(maximum(abs.(rv .- round.(rv))), maximum(abs.(av .- round.(av))), maximum(abs.(yv .- round.(yv))))
    r = round.(Int, rv); a = round.(Int, av)
    s = e .- r .+ a
    @assert sum(s) == sum(e) "rounding changed the fleet"
    dualB = rm.budget === nothing ? 0.0 : -dual(rm.budget)   # failures avoided per extra move
    return s, r, a, (frac = frac, dualB = dualB, obj = objective_value(rm.m))
end

"""Pair the stations that give bikes with the stations that receive them at minimum total distance
(transportation problem). Returns the bike-kilometres moved (straight-line)."""
function bike_km(r::Vector{Int}, a::Vector{Int}, dist::Matrix{Float64})
    S = findall(>(0), r); T = findall(>(0), a)
    (isempty(S) || isempty(T)) && return 0.0
    m = new_model()
    @variable(m, x[1:length(S), 1:length(T)] >= 0)
    @constraint(m, [p = 1:length(S)], sum(x[p, q] for q in 1:length(T)) == r[S[p]])
    @constraint(m, [q = 1:length(T)], sum(x[p, q] for p in 1:length(S)) == a[T[q]])
    @objective(m, Min, sum(dist[S[p], T[q]] * x[p, q] for p in 1:length(S), q in 1:length(T)))
    optimize!(m)
    return objective_value(m)
end

# ---------------------------------------------------------------------------------------------
# Simple benchmark rule: fill every station to the same fraction of its docks
# ---------------------------------------------------------------------------------------------
function proportional_target(caps::Vector{Int}, fleet::Int)
    t = floor.(Int, caps .* fleet / sum(caps))
    rem = fleet - sum(t)
    order = sortperm(caps .* fleet / sum(caps) .- t; rev = true)
    for k in 1:rem; t[order[k]] += 1; end
    return t
end

"""Greedy operator rule: with at most B moves, repeatedly take a bike from the station furthest above
its target and give it to the station furthest below its target."""
function greedy_to_target(e::Vector{Int}, target::Vector{Int}, B::Real)
    s = copy(e); moves = 0
    r = zeros(Int, length(e)); a = zeros(Int, length(e))
    while moves < B
        gap = s .- target
        i = argmax(gap); j = argmin(gap)
        (gap[i] <= 0 || gap[j] >= 0) && break
        s[i] -= 1; s[j] += 1; r[i] += 1; a[j] += 1; moves += 1
    end
    # a station can both give and receive only if targets cross; net it out
    net = min.(r, a); r .-= net; a .-= net
    return s, r, a
end

# ---------------------------------------------------------------------------------------------
# Dock reallocation MILP
# ---------------------------------------------------------------------------------------------
"""
Choose a capacity c_i from a menu around today's capacity (binary w_io), and morning targets s_i^d for
weekdays and weekends, to minimise expected daily failures (weights π) under full overnight rebalancing.

    Σ_o w_io = 1                         one capacity per station
    Σ_io c_io w_io ≤ D                   total docks no more than today
    Σ_{i,o,k} y^d_iok = fleet            every bike starts the day in a dock (each day type)
    y^d_iok ≤ w_io                       increments only for the chosen capacity (tight formulation)
    Σ_i Σ_{o: c_io ≠ C_i} w_io ≤ M       at most M stations are reconfigured
    Σ_{i in g} Σ_o c_io w_io ≤ D_g       (optional) each municipality g keeps its own dock count
"""
function dock_design(opts::Vector{Vector{Int}}, tabs::Dict{Tuple{Int,Int},Vector{PWL}},
                     caps0::Vector{Int}, fleet::Int, π::Vector{Float64};
                     D::Int = sum(caps0), M::Int = length(caps0), relax::Bool = false, time_limit = 600.0,
                     groups::Union{Nothing,Vector{String}} = nothing)
    N = length(caps0)
    m = new_model(; time_limit = time_limit, mip_gap = 1e-4)
    pairs = [(i, o) for i in 1:N for o in eachindex(opts[i])]
    pid = Dict(p => k for (k, p) in enumerate(pairs))
    if relax
        @variable(m, 0 <= w[1:length(pairs)] <= 1)
    else
        @variable(m, w[1:length(pairs)], Bin)
    end
    @constraint(m, [i = 1:N], sum(w[pid[(i, o)]] for o in eachindex(opts[i])) == 1)
    dockcon = @constraint(m, sum(opts[i][o] * w[pid[(i, o)]] for (i, o) in pairs) <= D)
    if groups !== nothing
        for g in unique(groups)
            members = Set(findall(==(g), groups))
            @constraint(m, sum(opts[i][o] * w[pid[(i, o)]] for (i, o) in pairs if i in members) <=
                           sum(caps0[i] for i in members))
        end
    end
    changed = [(i, o) for (i, o) in pairs if opts[i][o] != caps0[i]]
    @constraint(m, sum(w[pid[p]] for p in changed; init = 0.0) <= M)
    obj = AffExpr(0.0)
    fleetcons = ConstraintRef[]
    for d in 1:length(π)
        yidx = Tuple{Int,Int,Int}[]
        for (i, o) in pairs, k in 1:opts[i][o]
            push!(yidx, (i, o, k))
        end
        y = @variable(m, [1:length(yidx)], lower_bound = 0, upper_bound = 1)
        for (j, (i, o, k)) in enumerate(yidx)
            @constraint(m, y[j] <= w[pid[(i, o)]])
            add_to_expression!(obj, π[d] * tabs[(i, d)][o].Δ[k], y[j])
        end
        for (i, o) in pairs
            add_to_expression!(obj, π[d] * tabs[(i, d)][o].F0, w[pid[(i, o)]])
        end
        push!(fleetcons, @constraint(m, sum(y) == fleet))
    end
    @objective(m, Min, obj)
    optimize!(m)
    st = termination_status(m)
    @assert st in (MOI.OPTIMAL, MOI.TIME_LIMIT) "dock model: $st"
    wv = value.(w)
    choice = [argmax([wv[pid[(i, o)]] for o in eachindex(opts[i])]) for i in 1:N]
    caps = [opts[i][choice[i]] for i in 1:N]
    gap = relax ? 0.0 : relative_gap(m)
    out = (caps = caps, choice = choice, obj = objective_value(m), gap = gap, status = string(st))
    if relax
        out = merge(out, (dual_dock = -dual(dockcon), dual_fleet = [dual(c) for c in fleetcons]))
    end
    return out
end

# ---------------------------------------------------------------------------------------------
# System-wide simulator
# ---------------------------------------------------------------------------------------------
"""
Replay all trips that start on `days`, in time order, across the whole system:
* at 04:00 of each day the `policy(inv, d)` callback repositions bikes;
* a pickup at an empty station fails and the trip is cancelled (its return never happens);
* a rider who finds a full station counts as a failed return and docks at the nearest station with space.
"""
function simulate(inst::Instance, days::Vector{Int}, caps::Vector{Int}, init::Vector{Int}, policy;
                  trips::Matrix{Int} = inst.trips)
    @assert sum(init) <= sum(caps) && all(init .<= caps)
    sday = trips[:, 3] .÷ DAYSEC .+ 1
    keep = findall(d -> d in days, sday)
    T = trips[keep, :]
    n = size(T, 1)
    # events: (time, kind, trip) with kind 0 = return, 1 = pickup (returns first on ties)
    times = vcat(T[:, 4], T[:, 3]); kind = vcat(zeros(Int, n), ones(Int, n)); tid = vcat(1:n, 1:n)
    order = sortperm(collect(zip(times, kind)))
    served = falses(n)
    inv = copy(init)
    nd = length(days); dpos = Dict(d => k for (k, d) in enumerate(days))
    lostP = zeros(Int, nd); lostR = zeros(Int, nd); attempts = zeros(Int, nd)
    moves = zeros(Int, nd); km = zeros(Float64, nd); dualB = zeros(nd); frac = zeros(nd)
    lostP_st = zeros(Int, inst.N); lostR_st = zeros(Int, inst.N)
    next = 1
    for idx in order
        t = times[idx]
        while next <= nd && t >= (days[next] - 1) * DAYSEC
            inv, info = policy(inv, days[next])
            moves[next] = info.moves; km[next] = info.km; dualB[next] = info.dualB; frac[next] = info.frac
            next += 1
        end
        p = tid[idx]; d = t ÷ DAYSEC + 1; k = get(dpos, d, 0)
        if kind[idx] == 1
            i = T[p, 1]
            k > 0 && (attempts[k] += 1)
            if inv[i] > 0
                inv[i] -= 1; served[p] = true
            else
                k > 0 && (lostP[k] += 1); lostP_st[i] += 1
            end
        elseif served[p]
            j = T[p, 2]
            if inv[j] < caps[j]
                inv[j] += 1
            else
                k > 0 && (lostR[k] += 1); lostR_st[j] += 1
                for q in inst.nbrs[j]
                    if inv[q] < caps[q]; inv[q] += 1; break; end
                end
            end
        end
    end
    return (lostP = lostP, lostR = lostR, attempts = attempts, moves = moves, km = km, dualB = dualB,
            frac = frac, lostP_st = lostP_st, lostR_st = lostR_st, final = inv)
end

# Policy constructors --------------------------------------------------------------------------
no_rebalancing() = (inv, d) -> (inv, (moves = 0, km = 0.0, dualB = 0.0, frac = 0.0))

function proportional_policy(inst::Instance, caps::Vector{Int}, B::Real; with_km::Bool = true)
    w = fill_weights(inst, caps)
    return function (inv, d)
        target = proportional_target(w, sum(inv))
        s, r, a = greedy_to_target(inv, target, B)
        km = with_km ? bike_km(r, a, inst.dist) : 0.0
        return s, (moves = sum(r), km = km, dualB = 0.0, frac = 0.0)
    end
end

"""Optimized policy: one RebalModel per day type, solved every night from the current inventory."""
function optimized_policy(inst::Instance, caps::Vector{Int}, tabs_by_type::Vector{Vector{PWL}}, B::Real;
                          with_km::Bool = true, h::Float64 = 1e-3)
    models = [RebalModel(tabs_by_type[t], caps, B; h = h) for t in 1:length(tabs_by_type)]
    return function (inv, d)
        s, r, a, info = solve!(models[inst.daytype[d]], inv)
        km = with_km ? bike_km(r, a, inst.dist) : 0.0
        return s, (moves = sum(r), km = km, dualB = info.dualB, frac = info.frac)
    end
end

# ---------------------------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------------------------
function write_csv(path::String, header::Vector{String}, rows::Vector)
    open(path, "w") do io
        println(io, join(header, ","))
        for r in rows
            println(io, join([x isa AbstractFloat ? @sprintf("%.6g", x) : string(x) for x in r], ","))
        end
    end
end

"""Bikes and docks needed at a station-day: the range of the cumulative net flow. If the range exceeds
the capacity, no starting inventory can avoid every failure that day."""
function cumulative_range(ev::AbstractVector{Int8})
    cum = 0; lo = 0; hi = 0
    for x in ev
        cum += x; lo = min(lo, cum); hi = max(hi, cum)
    end
    return lo, hi
end

export Instance, load_instance, replay, failure_matrix, PWL, pwl, value_at, fluid_failures, build_tables,
       max_convexity_violation, station_day_lp, RebalModel, solve!, bike_km, proportional_target,
       greedy_to_target, dock_design, simulate, no_rebalancing, proportional_policy, optimized_policy,
       write_csv, cumulative_range, new_model, solver_name, fill_weights, ROOT, RES, DAYSEC

end # module
