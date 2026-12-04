---
title: "Optimizing Bluebikes: Overnight Rebalancing and Dock Allocation in Greater Boston"
subtitle: "MIT 6.C571 / 15.C57 Optimization, Fall 2026. Term project technical report, December 2026"
author: "Franco Miguel Valencia, [Team member 2], [Team member 3]"
---

**Video (5 minutes):** [insert video link]. **Code, data pipeline and results:** <https://github.com/Funkey08/Optimizing-Bluebikes>.

# 1. Which problem did we address?

Bluebikes is the public bike-share system of Greater Boston. In September and October 2026 it ran {{data_stations}} stations with {{data_docks_total}} docks in total. A rider can be failed in two ways. A *failed pickup* happens when the rider arrives at an empty station, and a *failed return* happens when the rider arrives with a bike at a full station. Both failures have the same cause: bikes do not stay where riders need them. On weekday mornings, riders carry bikes from residential neighbourhoods to job centres such as Kendall Square, MIT and Longwood, and the evening flow only partly brings them back (Figure 1).

Bluebikes corrects this imbalance with trucks that move bikes between stations. Acting as consultants, we asked two questions. The operational one is about overnight rebalancing: given where the bikes are tonight, how many bikes should each station hold at 4 a.m., and which stations should trucks take bikes from and bring bikes to, if they can move at most $B$ bikes per night? The strategic one is about docks: if Bluebikes could move some of its existing docks between stations, where should they go?

We judge both decisions by one number, the failed pickups plus failed returns per day. We learned the demand patterns from the trips of September 2026 and tested every plan on the trips of October 2026, which no model saw while it was being built.

![Figure 1. Weekday morning tide in September 2026. Each dot is a station (size proportional to its docks), coloured by the average number of bikes it gains between 7 and 10 a.m.: blue stations fill up and red stations empty out.](figures/fig1_tide_map.png){width=3.6in}

# 2. Why does it matter?

Availability is what riders care about most. In Bluebikes' 2025 annual rider survey, riders ranked bike and dock availability, together with station proximity, as the most important parts of the service (Bluebikes, 2025). The system is large and still growing: riders took more than 4.6 million trips in 2025 (City of Boston, 2026a), and in our October data the system served about {{attempts_per_day}} trips on an average day. Every failure is a rider who gives up the trip or detours to another station, and repeated failures push members toward other ways of getting around. Rebalancing also costs driver time and fuel, so every bike moved by truck should go where it prevents the most failures.

# 3. Which data did we use?

We used three public sources. The first is the Bluebikes trip history (Bluebikes, 2026), which lists every trip with its start and end station and time. We used September 2026 for training and October 1 to 30, 2026 for testing; each month has {{data_train_weekdays}} weekdays and {{data_train_weekend_days}} weekend days or holidays. Removing trips with a missing or unmatched station and trips shorter than a minute or longer than a day left {{data_trips_kept}} of {{data_trips_in_window}} trips ({{data_dropped_pct}}% removed). The second source is the live station feed in the General Bikeshare Feed Specification (GBFS), which gives each station's docks, location and municipality. The feed keeps no history and drops about 35 seasonal stations every winter, so we used an Internet Archive copy from 18 August 2026 and added the stations that opened later. The third source is a GBFS snapshot taken at midnight on 4 December 2026, when almost every bike is parked; it shows {{data_fleet_snapshot_bikes_docked}} docked bikes, {{data_fleet_share}}% of the docks. We do not know the exact autumn fleet, so Section 5.5 varies it by up to 20% either way.

Two features of the data shaped the models. First, the data are *censored*: a rider who finds an empty station leaves no record, so observed trips understate demand at busy stations. We treat observed trips as demand and test the plans against 20% more. Second, {{valet_count}} stations absorb far more bikes than they have docks: on a typical weekday, the swing in their bike count is {{valet_ratio_min}} to {{valet_ratio_max}} times their number of docks. We flagged a station as a valet station when this median swing exceeded three times its docks. The rule picked exactly the two stations where Bluebikes staffs a valet attendant on weekdays from 7 a.m. to 7 p.m., Ames St at Main St and Longwood Ave at Binney St (Bluebikes, n.d.). We gave these two stations a capacity large enough that returns there never fail, kept them out of the dock model, and treated every other station's docks as a hard limit.

# 4. How did we tackle the problem?

## 4.1 One station, one day: failures as a network-flow LP

Consider station $i$ with $c$ docks on day $\omega$, and list its pickups and returns in time order, $k=1,\dots,K$. Let $a_k=-1$ if event $k$ is a pickup and $a_k=+1$ if it is a return. If the station starts the day with $s$ bikes, its number of failures that day is the optimal value of the linear program

$$f_{i\omega}(s,c)=\min_{I,u}\ \sum_{k=1}^{K} w_k\,(1-u_k)$$

$$\text{s.t.}\quad I_0=s,\qquad I_k=I_{k-1}+a_k u_k,\qquad 0\le I_k\le c,\qquad 0\le u_k\le 1,\qquad k=1,\dots,K.$$

Here $I_k$ is the number of bikes after event $k$, $u_k=1$ means that event $k$ is served, and $w_k$ is the cost of losing it, which is 1 for a pickup and $\alpha$ for a return ($\alpha=1$ unless we say otherwise). This is a minimum-cost flow on a time-expanded network with one node per event, one inventory arc of capacity $c$ from each event to the next, and one arc of capacity 1 for each pickup or return. Every variable appears in at most two flow-balance equations, once with $+1$ and once with $-1$, so the constraint matrix is totally unimodular. With integer $s$ and $c$ the LP therefore has an integral optimal solution, and its value is a true count of failures. We also compared it with a direct first-come-first-served replay of the day, which is how the real system behaves, on {{val_samples}} randomly drawn station-days with random $s$, $c$ and $\alpha$. The LP and the replay agreed exactly every time, and every LP solution was integral.

This LP view gives the property that makes the rest of the project tractable. The start level $s$ and the capacity $c$ appear only on the right-hand side. By LP duality, the optimal value equals the largest value of $p^\top b(s,c)$ over the vertices of the dual feasible set, which is a maximum of linear functions of $(s,c)$. Hence $f_{i\omega}$ is convex and piecewise linear in $s$ and $c$ jointly (Bertsimas and Tsitsiklis, 1997, Ch. 5). The dual price of the constraint $I_0=s$ is the slope of this function, which is the number of failures that one more bike at 4 a.m. would avoid. We checked both facts on the data: no training station-day has a negative second difference in $s$, and the dual price matched the slope of the replay in every sampled case. Raviv and Kolka (2013) proved a similar convexity result for a model of random arrivals; here it follows directly from LP duality and the observed trips.

Averaging over the training days of the same type (weekday, or weekend and holiday) gives the station's expected failure function $F_i(s)=\frac{1}{|\Omega|}\sum_{\omega\in\Omega} f_{i\omega}(s,C_i)$, where $C_i$ is its current number of docks; an average of convex functions is convex. Figure 2 shows three examples. MIT Vassar St, beside MIT dormitories, loses bikes every morning and should start almost full; the Stata Center fills up every morning and should start nearly empty; and a busy but balanced station such as Central Square has its best start in the middle.

![Figure 2. Weekday failure functions $F_i(s)$ at three Cambridge stations, computed from the 21 training weekdays. The three curves summarise the days in the three ways described in Section 4.3. The solid vertical line is the optimized 4 a.m. target and the dash-dot line is the proportional fill.](figures/fig2_failure_curves.png){width=6.0in}

## 4.2 Overnight rebalancing as a minimum-cost network flow

Each night we know $e_i$, the number of bikes at station $i$ at 4 a.m. We choose $r_i$, the bikes a truck removes, and $a_i$, the bikes a truck adds, so that the station starts the day with $s_i=e_i-r_i+a_i$ bikes. Because $F_i$ is convex, we can write it with one variable per dock: $y_{ik}\in[0,1]$ says whether the $k$-th bike slot of station $i$ is filled, and its cost is the marginal failure $\Delta_{ik}=F_i(k)-F_i(k-1)$. Convexity means that $\Delta_{ik}$ increases with $k$, so the LP always fills the cheaper slots first and $\sum_k \Delta_{ik}y_{ik}=F_i(s_i)-F_i(0)$. This is the standard LP model of a convex piecewise-linear cost. The nightly model is

$$\min\ \sum_{i}\sum_{k=1}^{C_i}\Delta_{ik}\,y_{ik}+h\,z$$

$$\text{s.t.}\quad e_i-r_i+a_i=\sum_{k=1}^{C_i}y_{ik}\ \ \forall i,\qquad \sum_i r_i=z,\qquad \sum_i a_i=z,\qquad z\le B,$$

with $0\le r_i\le e_i$, $a_i\ge 0$ and $0\le y_{ik}\le 1$. The variable $z$ is the number of bikes moved. The model is again a network flow. Each station sends its $e_i$ bikes either to itself or to a "truck-in" node, a single arc of capacity $B$ joins truck-in to "truck-out", truck-out sends bikes to stations, and each station passes its bikes to a sink along $C_i$ parallel arcs with costs $\Delta_{i1}\le\dots\le\Delta_{iC_i}$. Total unimodularity makes every vertex integral, and all {{n_lp_nights}} nightly LPs in our simulations returned an integral plan (largest fractional part {{max_frac_all}}). A tiny cost per move, $h=0.001$, stops the model from making moves that do not reduce failures. The dual price of $z\le B$ tells Bluebikes how many failures one more truck move per night would avoid. This model is the static repositioning problem of Raviv, Tzur and Forma (2013) without the truck routes.

The model does not say which station feeds which. To measure truck effort, we pair givers with receivers through a transportation problem, $\min\sum_{ij}d_{ij}x_{ij}$ subject to $\sum_j x_{ij}=r_i$, $\sum_i x_{ij}=a_j$ and $x\ge 0$, where $d_{ij}$ is the straight-line distance; its optimal value is the bike-kilometres carried by truck.

## 4.3 Three ways to handle uncertain demand

Demand changes from day to day, and the failure function we optimize depends on how we summarise the training days. We compared three summaries from the course. The *sample-average* version, our main optimized plan, is the one defined above: $F_i$ averages the failures over all training days of the same type, as in a scenario-based stochastic program in which each observed day is an equally likely scenario. The *mean-value* version first averages the demand and then optimizes: we build one smooth "average day" from the mean number of pickups and returns in each 15-minute interval and count the failures of that single day. This is the mean-value problem of stochastic optimization, and the difference between its results and those of the sample-average plan is the value of the stochastic solution. The *robust* version protects every station against its own worst training day, $F^{\text{rob}}_i(s)=\max_{\omega}f_{i\omega}(s,C_i)$. Its uncertainty set is the finite set of observed days, and each station gets its own worst case, as with constraint-wise robustness. A maximum of convex functions is convex, so all three versions plug into the same nightly LP.

## 4.4 Dock allocation as a mixed-integer program

For the strategic question, each regular station chooses a capacity from the menu $c\in\{C_i-8, C_i-6,\dots,C_i+8\}$, with at least 6 docks. The binary variable $w_{io}$ equals 1 when station $i$ takes option $o$, which has $c_{io}$ docks. For every option and day type $d$ we precompute $F^d_{io}(s)$ and its slopes $\Delta^d_{iok}$, and we solve

$$\min\ \sum_d \pi_d\sum_{i,o}\Big(F^d_{io}(0)\,w_{io}+\sum_{k=1}^{c_{io}}\Delta^d_{iok}\,y^d_{iok}\Big)$$

$$\text{s.t.}\quad \sum_o w_{io}=1\ \ \forall i,\qquad \sum_{i\in g}\sum_o c_{io}w_{io}\le D_g\ \ \forall g,\qquad \sum_{i,o,k}y^d_{iok}=F\ \ \forall d,$$

$$0\le y^d_{iok}\le w_{io},\qquad \sum_i\sum_{o:\,c_{io}\neq C_i}w_{io}\le M,\qquad w_{io}\in\{0,1\}.$$

The weights $\pi_d$ are the shares of weekdays and weekend days, $F$ is the fleet, and $M$ limits how many stations may be rebuilt. The constraint with $D_g$ keeps each municipality's docks inside that municipality, because the cities own the stations (City of Boston, 2026b); we also report the version with a single system-wide total. The model assumes that trucks can set every station to its target each night, so it values each layout under good operations, and the simulator then tests the layout with a limited truck budget. We linked $y$ to $w$ with the disaggregated constraints $y^d_{iok}\le w_{io}$ instead of the weaker aggregate $\sum_k y^d_{iok}\le c_{io}w_{io}$. This is the tighter formulation from the integer-modelling lectures, and it paid off: in the two instances we checked, the LP relaxation bound was within {{mv_gap}}% of the integer optimum, and Gurobi solved every instance, with {{milp_binaries}} binary and {{milp_continuous}} continuous variables, in at most {{dock_max_secs}} seconds. Freund, Henderson and Shmoys (2022) studied the same question for Boston, New York and Chicago with a specialised algorithm; a standard MILP solver handles our version in seconds.

## 4.5 Benchmarks and out-of-sample evaluation

Two benchmarks represent what an operator could do without optimization. *No rebalancing* leaves the bikes where riders left them. The *proportional rule* fills every station to the same share of its docks, about {{data_fleet_share}}%, which is the most common rule of thumb; with a budget of $B$ moves, it repeatedly takes a bike from the station furthest above its target and gives it to the station furthest below. The mean-value and robust plans serve as simpler or more cautious optimization benchmarks.

We evaluated every plan in a simulator of the whole system, not in the model that produced it. The simulator replays all {{data_test_trips}} October trips in time order and applies each policy's moves at 4 a.m. every day. A rider who finds an empty station loses the trip, so its return never happens; a rider who finds a full station counts as a failed return and docks at the nearest station with space. Every policy starts on 1 October from the same proportional state, and the nightly LP is re-solved each night from the state the simulator reached. Because the simulator links stations through trips while the planning model treats each station on its own, it is an honest test of that simplification. One caution applies to every number below: the real system also rebalances during the day and runs valet service, so it served most of these trips. Our counts show how much demand an overnight plan alone can serve and are best read as comparisons between policies.

# 5. What are the key findings?

## 5.1 Optimized targets beat the rules of thumb

Without rebalancing, the simulated system loses {{fpd_none}} trips a day, or {{rate_none}} per 100 attempted trips (Table 1). With 500 moves a night, the sample-average plan cuts this to {{fpd_SAA_500}} a day, a {{red_none_SAA_500}}% reduction. The proportional rule, with the same number of moves, only reaches {{fpd_proportional_500}}, so the optimized plan avoids {{saa_vs_prop_saved_per_day}} more failures per day ({{red_saa_vs_prop_500}}% fewer). Its worst October day is also better ({{saa_500_worst}} failures against {{prop_500_worst}}).

Figure 3 shows the whole trade-off, and two patterns stand out. First, the proportional rule gets *worse* as it moves more bikes: its best result, {{prop_best_fpd}} failures a day, comes with {{prop_best_budget}} moves, and with an unlimited budget it climbs back to {{fpd_proportional_Inf}}. The reason is the commuter tide. By 4 a.m. the evening flow has already returned many bikes to residential stations, where riders will want them at 7 a.m., and has left docks free at the job centres, where those riders will arrive. Filling every station to the same level undoes this, because it moves bikes from homes to Kendall and Downtown, exactly where the morning needs empty docks. Figure 2 shows the effect at single stations. The proportional rule puts {{sink_prop}} bikes at {{sink_name}}, where the best weekday start is {{sink_target}}, and only {{source_prop}} at {{source_name}}, where the best start is {{source_target}} of its {{source_cap}} docks.

: Table 1. October 2026 results (30 test days, out of sample) with a budget of 500 bikes moved per night. Failures are per day, "per 100 trips" divides them by attempted pickups, "worst day" is the largest daily total, and moves and bike-kilometres are per night.

{{table_main}}

![Figure 3. Failures per day in October against the bikes moved per night, for budgets of 100, 250, 500, 1,000 and 2,000 moves and an unlimited budget.](figures/fig3_frontier.png){width=4.5in}

Second, the optimized plan has diminishing returns. The LP's dual price of the budget falls from {{dual_SAA_100}} failures avoided per extra move at 100 moves to {{dual_SAA_250}} at 250, {{dual_SAA_500}} at 500 and {{dual_SAA_1000}} at 1,000. Out of sample, moving more than 500 bikes does not help: with an unlimited budget the plan uses {{moves_SAA_Inf}} moves and ends slightly worse, at {{fpd_SAA_Inf}} failures a day, because the extra moves chase September patterns that did not repeat in October. About 500 well-chosen moves therefore capture nearly everything overnight rebalancing can offer. The optimized plan does send bikes farther ({{km_SAA_500}} bike-kilometres per night against {{km_proportional_500}}), because it takes them from where they pile up to where they will be needed rather than to the nearest station below target.

## 5.2 Plan with the real days, not the average day

The sample-average plan wins in every column of Table 2. The mean-value plan sees one smooth day on which most stations never run out (the dotted curves in Figure 2), so it believes there is little to fix and stops after about {{moves_meanvalue_500}} moves even though it may use 500. Using the whole sample of days instead of their average is worth {{vss_in}} failures a day in September and {{vss_out}} in October; this is the value of the stochastic solution in our setting. The robust plan has the opposite problem. Protecting every station against its own worst day amounts to assuming that all stations have their worst day at once, which never happened in the data, so the plan gives up average performance for protection it does not need. Even with 20% more demand, where caution should help most, it loses {{stress_rob_minus_saa}} more trips a day than the sample-average plan and has a worse worst day ({{stressworst_robust}} against {{stressworst_SAA}}). The sample-average plan also generalises well: it removes {{red_ins_SAA}}% of the no-rebalancing failures in September (training) and {{red_none_SAA_500}}% in October (test).

: Table 2. Failures per day under the three ways of handling uncertainty, with a budget of 500 moves. The "+20%" columns add a random 20% of October trips a second time, each shifted by up to 15 minutes, to mimic demand that the training month never showed.

{{table_uncertainty}}

## 5.3 Where overnight rebalancing cannot help

![Figure 4. For each regular station, its docks against the median weekday range of its cumulative net flow (returns minus pickups since 4 a.m.). Above the line, no 4 a.m. stock can avoid every failure on a typical weekday.](figures/fig4_range_vs_capacity.png){width=3.8in}

Figure 4 explains the failures that remain. Let $N_k$ be a station's returns minus pickups from 4 a.m. up to event $k$, with $N_0=0$. A start level $s$ avoids every failure that day only if $s+\min_k N_k\ge 0$ and $s+\max_k N_k\le c$, and such an $s$ exists exactly when the range $\max_k N_k-\min_k N_k$ is at most the number of docks $c$. When the range is larger, no overnight plan can prevent failures that day. This happened on {{val_infeasible_pct}}% of regular station-days in September, and on most weekdays at {{range_stations_majority}} stations ({{range_majority_regions}}), such as {{range_majority_examples}}. These stations need help during the day (valet service, a midday truck visit) or more docks, which is what the dock model explores.

## 5.4 Moving docks to the tidal hubs

Moving docks is a strong lever (Table 3). If 50 stations are rebuilt, moving {{dockc_50_moved}} docks within their cities, October failures with 500 moves a night fall from {{dockc_0_oct500}} to {{dockc_50_oct500}} a day, {{dockc_50_red500}}% fewer. With 200 stations rebuilt the reduction is {{dockc_200_red500}}%, and with no limit on the number of stations it is {{dockc_all_red500}}%. The model takes docks from {{dock50_n_rem}} lightly used stations (a median of {{dock50_rem_medvol}} trips a day, against {{median_station_vol}} for the system) and gives them to {{dock50_n_add}} tidal hubs (a median of {{dock50_add_medvol}} trips a day), such as {{dock50_add_examples}} (Figure 5). In {{dock50_step_all8}} cases the change is the full eight docks the menu allows, which tells us that the per-station limit binds and that these hubs would like even more space. Letting docks cross city lines would help more, but the gain over the municipal version is modest ({{dockf_50_oct500}} against {{dockc_50_oct500}} failures a day with 50 stations).

: Table 3. Dock reallocation with at most $M$ stations changed. "Model (Sep)" is the MILP objective in failures per day (September demand, full overnight rebalancing); the October columns are simulated failures per day with the new layout. Except in the last column, each municipality keeps its own docks.

{{table_docks}}

![Figure 5. Left: stations that gain (blue) or lose (red) eight docks when at most 50 stations change and each city keeps its own docks. Right: October failures per day as more stations are allowed to change.](figures/fig5_docks.png){width=5.6in}

Duality also gives an exchange rate between Bluebikes' three resources. In the dock model, 200 extra docks avoid {{mv_dock}} failures per dock per day and 200 extra bikes avoid {{mv_bike}} per bike per day, close to the LP duals of the dock and fleet constraints ({{mv_lp_dock}} and {{mv_lp_bike}}). In the nightly model, the 500th move avoids about {{dual_SAA_500}} failures, so one nightly move is worth roughly {{move_in_docks}} extra docks or {{move_in_bikes}} extra bikes. Better use of trucks and docks should come before buying bikes.

One warning matters for any real decision. Most Boston stations that would lose docks are in neighbourhoods such as Dorchester, Mattapan and Hyde Park, where the City of Boston has deliberately added stations to widen access to bike share (City of Boston, 2026b). A model that only counts failures cannot see that goal, so Bluebikes should add a floor on the docks in these neighbourhoods, one more linear constraint $\sum_{i\in g}\sum_o c_{io}w_{io}\ge L_g$ in the same MILP.

## 5.5 Sensitivity analysis

We varied every main parameter: the budget in Figure 3, demand in Table 2, the reconfiguration limit in Table 3, and the fleet in Table B1 (Appendix B). Today's fleet is close to the best size for the optimized plan: with 20% fewer bikes its failures rise by {{fleet_lo_pct}}%, and with 20% more bikes they also rise, by {{fleet_hi_pct}}%, because the extra bikes fill the docks and failed returns grow from {{fleet_base_ret}} to {{fleet_hi_ret}} a day. When we weighted failed returns twice as heavily as failed pickups ($\alpha=2$), since a rider stuck with a bike may be more upset than one who never starts a trip, failed returns fell from {{a1_ret}} to {{a2_ret}} a day and failed pickups rose from {{a1_pick}} to {{a2_pick}}, so Bluebikes can set its preferred balance with a single parameter. Finally, Table B2 splits the results by municipality: Cambridge has {{cam_share_trips}}% of the trips but {{cam_share_fail}}% of the remaining failures under the optimized plan, because most tidal hubs are there.

# 6. What is the impact?

Our analysis leads to five recommendations for Bluebikes. First, plan overnight moves from station-specific failure curves rather than a common fill level: with the same 500 moves, this avoided {{saa_vs_prop_saved_per_day}} failed trips per day in our October replay, and each night's plan is a network LP that solves in under a second. Second, about 500 overnight moves capture nearly all the value of overnight rebalancing, so extra truck time is better spent during the day at the {{range_stations_majority}} stations where no overnight plan can work. Third, rebuild the busiest tidal stations with docks from quiet stations in the same city; moving {{dockc_50_moved}} docks at 50 stations cut failures by a further {{dockc_50_red500}}%, subject to the neighbourhood floors discussed above. Fourth, do not buy more bikes yet, because the fleet is close to its best size and a bike is worth far less at the margin than a well-placed move or dock. Fifth, plan from the full set of observed days, not from an average day or from each station's worst day. For riders, these changes mean fewer empty and full stations at commuting times; for the municipalities, they give a dock plan that respects each city's own docks.

# 7. If we had another week, what else would we do?

First, we would add truck routes: a vehicle-routing model with truck capacities, like the school-bus routing case from class, would turn our pickup and drop-off quantities into routes. Second, we would add a midday rebalancing round, which makes the problem a two-stage adaptive problem (or a short dynamic program over the day) in which the midday decision reacts to the actual morning. Third, we would correct for censored demand by logging the live feed every few minutes to see when stations are empty or full. Fourth, we would let failed riders walk to a nearby station inside the planning model, as the simulator already does. Finally, we would add the dock floors from Section 5.4 and repeat the study for summer and winter.

# References

Bertsimas, D., and Tsitsiklis, J. N. (1997). *Introduction to Linear Optimization*. Athena Scientific.

Bluebikes (n.d.). Commuter valet service returns April 2nd. <https://bluebikes.com/blog/commuter-valet-service> (accessed 4 December 2026).

Bluebikes (2025). 2025 Bluebikes annual rider survey takeaways. <https://bluebikes.com/blog/2025-survey-results>

Bluebikes (2026). System data: trip histories, September and October 2026. <https://bluebikes.com/system-data>

City of Boston (2026a). Bluebikes. <https://www.boston.gov/departments/transportation/bluebikes>

City of Boston (2026b). Bike share expansion 2024-2026. <https://www.boston.gov/departments/transportation/bike-share-expansion-2024-2026>

Freund, D., Henderson, S. G., and Shmoys, D. B. (2022). Minimizing multimodular functions and allocating capacity in bike-sharing systems. *Operations Research*, 70(5), 2715-2731.

Raviv, T., and Kolka, O. (2013). Optimal inventory management of a bike-sharing station. *IIE Transactions*, 45(10), 1077-1093.

Raviv, T., Tzur, M., and Forma, I. A. (2013). Static repositioning in a bike-sharing system: models and solution approaches. *EURO Journal on Transportation and Logistics*, 2(3), 187-229.

# Appendix A. Use of generative AI

We used an AI assistant (Claude, by Anthropic) during this project. It helped write and debug the Python data pipeline and the Julia/JuMP models and simulator, produced the figures, and drafted and edited parts of this report from our results. Every number in the report is generated by the code in our repository from the result files. [Team: before submitting, edit this statement so that it describes accurately how each of you used AI tools.]

# Appendix B. Additional sensitivity results

: Table B1. October failures per day for different fleet sizes. "None" is no rebalancing, "Rule" is the proportional rule and "LP" is the sample-average LP, both with 500 moves a night; the last two columns split the LP's failures into pickups and returns.

{{table_fleet}}

: Table B2. October failures per day by municipality, with the same column names as Table B1. Trips per day counts attempted pickups.

{{table_regions}}

# Appendix C. Reproducing the results

The repository contains every step. `src/python/download_data.py` and `src/python/prepare_data.py` download and clean the data; `src/julia/validate.jl` runs the checks in Section 4.1; `src/julia/run_all.jl` runs all experiments (about ten minutes with Gurobi, and it falls back to the open-source HiGHS solver without a licence); `src/python/make_figures.py` draws the figures; and `report/build_report.py` fills every number in this report from the result files and builds the Word and PDF versions.
