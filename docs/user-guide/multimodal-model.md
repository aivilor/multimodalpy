# The model behind the multimodal network

This page states the multimodal network formally, as a multilayer network in
the notation of Kivelä et al. (2014), and lists the literature it rests on.
[The multimodal network](multimodal-network.md) describes the same in plain
words.

Symbols: $h$ headway, $\tau$ cut-off, $a$ access time, $\lambda$ length, $c$
fixed costs, $\mathcal{A}$ adjacency tensor, $\mathcal{S}$ supra-adjacency
matrix (its diagonal blocks are $\mathcal{S}_{\alpha\alpha}$).

## Inputs

- A study area $\Omega$ (a polygon, with its buffer).
- Street modes $L^{\text{st}}=\{\text{walk},\text{bike},\text{drive}\}$. For
  each $\alpha\in L^{\text{st}}$, a directed street graph
  $G_\alpha=(N_\alpha,R_\alpha)$ from OpenStreetMap, clipped to $\Omega$.
  $N_\alpha$ are OSM node ids; node $u$ has coordinates $\mathbf{x}_u$. The
  street graphs share ids: $N_{\text{walk}}\cap N_{\text{drive}}\neq\varnothing$
  in general. The walking graph is required.
- Transit modes $L^{\text{pt}}=\{\text{bus},\text{train}\}$, fed by any number
  of GTFS datasets $F$. Every line $r$ of every dataset goes to one layer by its
  own GTFS `route_type` $\rho(r)$, not by the dataset:

  $$\mathcal{R}_{\text{train}}=\{r:\rho(r)\text{ is rail}\},\qquad \mathcal{R}_{\text{bus}}=\{r:\rho(r)\text{ is not rail}\}$$

  (rail: metro, tram, rail and their extended codes). A line is identified by
  its dataset and `route_id`, $r=(f,\text{route\_id})$. For each line: the
  stops it serves $\mathcal{Z}_r$, its trips $\mathcal{J}_r$ (sequences of stop
  events with departure and arrival times) and its shape.
- A service date $D$ and periods $P$, each $T_p=[t^{\text{start}}_p,t^{\text{end}}_p)$
  of length $|T_p|$, plus the whole day $p=\text{day}$.
- Parameters: walking speed $v_{\text{walk}}$ (5 km/h); street speeds
  $v_\alpha(u,v)$; the access rule $\mathcal{N}(s)\subseteq N_{\text{walk}}$ (the
  nearest walking node to stop $s$, if within $d^{\text{acc}}_{\max}$,
  `max_access_m`, 500 m by default; otherwise none); parking costs
  $c^{\text{park}}_\alpha$ (`parking_seconds`: 300 s by car, 60 s by bike);
  pick-up costs $c^{\text{pick}}_\alpha=0$; the longest believable segment time
  $t_{\max}=3$ h.

## Aspect, layers and nodes

$$M=(V_M,\,E_M,\,V,\,\mathbf{L}),\qquad \mathbf{L}=\{L_1\},\quad d=1,\quad L_1=L^{\text{st}}\cup L^{\text{pt}}=\{\text{walk},\text{bike},\text{drive},\text{bus},\text{train}\}$$

$$V=N^{\text{osm}}\cup V^{\text{pt}},\qquad N^{\text{osm}}=\bigcup_{\alpha\in L^{\text{st}}}N_\alpha,\qquad V^{\text{pt}}=\{(s,r):r\in\mathcal{R}_{\text{bus}}\cup\mathcal{R}_{\text{train}},\ s\in\mathcal{Z}_r\}$$

A transit node is a stop–line pair, so each line has its own boarding node at
each stop. Stops of different datasets are different nodes even at the same
place; they are linked only through the walking layer. The node-layers are

$$V_M=\{(u,\alpha):\alpha\in L^{\text{st}},\ u\in N_\alpha\}\ \cup\ \{((s,r),\alpha):\alpha\in L^{\text{pt}},\ r\in\mathcal{R}_\alpha,\ s\in\mathcal{Z}_r\}$$

so the network is not node-aligned ($V_M\neq V\times L_1$).

## Edges

$$E_M=E_A\cup E_C,\qquad E_A=\{((u,\alpha),(v,\beta))\in E_M:\alpha=\beta\},\qquad E_C=E_M\setminus E_A=E_C^{\text{acc}}\cup E_C^{\text{park}}$$

**Street segments** ($\alpha\in L^{\text{st}}$; a one-way street gives one
direction only): $E_A^{\alpha}=\{((u,\alpha),(v,\alpha)):(u,v)\in R_\alpha\}$.

**Transit segments** ($\alpha\in L^{\text{pt}}$):

$$E_A^{\alpha}=\{(((s,r),\alpha),((s',r),\alpha)):r\in\mathcal{R}_\alpha,\ \exists j\in\mathcal{J}_r\text{ that calls at }s'\text{ immediately after }s\}$$

**Access couplings**, boarding $\uparrow$ and alighting $\downarrow$, for
$\alpha\in L^{\text{pt}}$:

$$E^{\uparrow}_\alpha=\{((u,\text{walk}),((s,r),\alpha)):u\in\mathcal{N}(s)\},\qquad E^{\downarrow}_\alpha=\{(((s,r),\alpha),(u,\text{walk})):u\in\mathcal{N}(s)\}$$

A stop with $\mathcal{N}(s)=\varnothing$ has no access couplings (multimodalpy
warns and lists them).

**Parking couplings**, from a vehicle layer to the same node on foot:

$$E_C^{\text{park}}=\{((u,\alpha),(u,\text{walk})):\alpha\in\{\text{bike},\text{drive}\},\ u\in N_\alpha\cap N_{\text{walk}}\}$$

There are no other couplings: none from walking to a vehicle layer, none
between bus and train, bike and drive, lines or datasets. A transfer is a path
alight → walk → board, which pays the walk and the new wait.

## Vehicle-state groups

$$g:L_1\to\{\text{none},\text{bike},\text{car}\},\qquad g(\text{walk})=g(\text{bus})=g(\text{train})=\text{none},\quad g(\text{bike})=\text{bike},\quad g(\text{drive})=\text{car}$$

A coupling between two layers exists only between layers of group none, or
from a vehicle layer to walking. With the groups in the order (none, bike, car)
the supra-adjacency matrix is block lower-triangular by group, and the groups
along any path follow the regular language
$(\text{bike}^{*}\mid\text{car}^{*})\ \text{none}^{*}$ (Barrett, Jacob & Marathe
2000), built into the graph so that plain Dijkstra respects it.

## Weights

A **scenario** is $\kappa=(\theta,p)$ with $\theta\in\{\text{length}\}\cup\Theta$,
$\Theta=\{m,md\}$ (mean, median travel time), and $p\in P\cup\{\text{day}\}$.
Each scenario is one weight function over the whole network,
$w_\kappa:E_M\to\mathbb{R}_{\ge0}\cup\{\infty\}$: the columns `length`,
`length_<p>`, `tts_m`, `tts_md`, `tts_m_<p>` and `tts_md_<p>`.

**Street segments** do not depend on the statistic or the period:
$w_{(\text{length},p)}=\lambda_{uv}$, and every time scenario is the travel
time `tts` of the single-mode network, $\lambda_{uv}/v_\alpha(u,v)$ plus the
stop penalties of bike and driving (see the
[Data schema](data-schema.md#travel-time-tts)).

**Transit segments.** The observed times of line $r$ from $s$ to $s'$ in period
$p$ are

$$\mathcal{T}_{ss'r,p}=\big\{\,t^{\text{arr}}_{j,s'}-t^{\text{dep}}_{j,s}\ :\ j\in\mathcal{J}_r \text{ runs on } D,\ s'\text{ follows } s \text{ in } j,\ t^{\text{dep}}_{j,s}\in T_p,\ t^{\text{arr}}_{j,s'}-t^{\text{dep}}_{j,s}\le t_{\max}\,\big\}$$

$$w_{(\theta,p)}=\begin{cases}\theta\big(\mathcal{T}_{ss'r,p}\big)&\mathcal{T}_{ss'r,p}\neq\varnothing\\ \infty&\text{otherwise}\end{cases}\qquad w_{(\text{length},p)}=\begin{cases}\lambda^{\text{shape}}_{ss'r}&\mathcal{T}_{ss'r,p}\neq\varnothing\\ \infty&\text{otherwise}\end{cases}$$

$\lambda^{\text{shape}}_{ss'r}$ is the length along the line's shape between
the two stops, or the straight distance where the feed has no shape. The
length scenario only uses lines that run in the period.

**Headway.** The departures of line $r$ from stop $s$ in period $p$ on $D$, and
the headway:

$$n_{s,r,p}=\big|\{\,j\in\mathcal{J}_r\text{ runs on }D:\ j \text{ departs from } s,\ t^{\text{dep}}_{j,s}\in T_p\,\}\big|,\qquad h_{s,r,p}=\frac{|T_p|}{n_{s,r,p}}$$

counted from the trips themselves, so a circular line that calls twice at a
stop counts each trip once. For the whole day, $|T_{\text{day}}|$ is the hour
range used (`gtfs_hour_range`, otherwise 24 h).

**Access couplings.** The access time is
$a(u,s)=\lVert\mathbf{x}_u-\mathbf{x}_s\rVert/v_{\text{walk}}$, and the wait is
paid on boarding, half the headway (random arrivals; Osuna & Newell 1972,
Spiess & Florian 1989):

$$w_{(\theta,p)}\big((u,\text{walk}),((s,r),\alpha)\big)=\begin{cases}a(u,s)+\tfrac12\,h_{s,r,p}&n_{s,r,p}>0\\ \infty&n_{s,r,p}=0\end{cases},\qquad w_{(\theta,p)}\big(((s,r),\alpha),(u,\text{walk})\big)=a(s,u)$$

and the length scenarios take the walking distance, infinite on boarding where
$n_{s,r,p}=0$.

**Parking couplings:** $w_{(\theta,p)}=c^{\text{park}}_\alpha$ and
$w_{(\text{length},p)}=0$. $c^{\text{park}}_\alpha$ stands for everything
between arriving by vehicle and walking away: search time and the walk from
the parking place (the door-to-door approach of Salonen & Toivonen 2013).
Search times vary widely by place and time of day (Shoup 2021), so set local
values.

**Parallel edges** between the same two node-layers keep the minimum, for each
scenario separately.

## Supra-adjacency matrix

The adjacency tensor of order $2(d+1)=4$ is
$\mathcal{A}^{\kappa}_{uv\alpha\beta}=w_\kappa\big((u,\alpha),(v,\beta)\big)$ for
the edges of $E_M$. Its flattening restricted to $V_M$ is the supra-adjacency
matrix $\mathcal{S}^\kappa$, with the node-layers ordered so that each layer is
contiguous, in the order walk, bus, train, bike, drive (inside a transit layer,
by dataset, line and stop). Layer $\alpha$ occupies rows
$[o_\alpha,\ o_\alpha+|V_\alpha|)$ (`layer_offsets`):

$$\mathcal{S}^\kappa=\begin{pmatrix}\mathcal{S}^\kappa_{\text{walk,walk}}&\mathcal{S}^\kappa_{\text{walk,bus}}&\mathcal{S}^\kappa_{\text{walk,train}}&0&0\\ \mathcal{S}^\kappa_{\text{bus,walk}}&\mathcal{S}^\kappa_{\text{bus,bus}}&0&0&0\\ \mathcal{S}^\kappa_{\text{train,walk}}&0&\mathcal{S}^\kappa_{\text{train,train}}&0&0\\ \mathcal{S}^\kappa_{\text{bike,walk}}&0&0&\mathcal{S}^\kappa_{\text{bike,bike}}&0\\ \mathcal{S}^\kappa_{\text{drive,walk}}&0&0&0&\mathcal{S}^\kappa_{\text{drive,drive}}\end{pmatrix}$$

A missing entry means distance $\infty$ (not 0, as in the tensor), because the
weights are costs; an explicit 0 (a parking length) is an edge. All scenarios
share the same sparsity pattern: one CSR structure with one vector per
scenario, `multimodal/matrix.npz` (see the
[Data schema](data-schema.md#multimodal-network-matrix)).

## Queries

**Origin.** A point $o$ is snapped to the nearest node of a layer,
$u^\alpha_o=\arg\min_{u\in N_\alpha}\lVert\mathbf{x}_u-\mathbf{x}_o\rVert$;
multimodalpy starts at that node at no cost.

**Vehicles at the origin**, $B\subseteq\{\text{bike},\text{drive}\}$
(`vehicles={"driving": "origin"}`), give the sources

$$\Sigma(o)=\{(u^{\text{walk}}_o,\text{walk})\}\cup\{(u^\beta_o,\beta):\beta\in B\}$$

**Vehicles parked elsewhere**, $\Pi=\{(\beta,u_\beta)\}$ with
$u_\beta\in N_\beta\cap N_{\text{walk}}$ (`vehicles={"driving": node}`), add
pick-up couplings for that query only:

$$Q(\Pi)=\{((u_\beta,\text{walk}),(u_\beta,\beta)):(\beta,u_\beta)\in\Pi\},\qquad w_\kappa=c^{\text{pick}}_\beta,\qquad G^{\Pi}_M=(V_M,\ E_M\cup Q(\Pi))$$

**Distances.** For a path $\mathcal{P}=(e_1,\dots,e_n)$ in $G^{\Pi}_M$,
$W_\kappa(\mathcal{P})=\sum_i w_\kappa(e_i)$, and

$$d^\kappa(o,y)=\min_{x\in\Sigma(o)}\ \min_{\mathcal{P}:x\to y}W_\kappa(\mathcal{P})$$

computed with one Dijkstra from all the sources of $\Sigma(o)$ at once.

**Isochrone** with cut-off $\tau$, arriving on foot:
$I^\kappa_\tau(o)=\{\,(u,\text{walk}):d^\kappa(o,(u,\text{walk}))\le\tau\,\}$; the
polygon is drawn from the walking edges reached. **Shortest paths** between
origins $O$ and destinations $Q$ within $\tau$:
$\{(o,q,d^\kappa(o,y_q)):d^\kappa(o,y_q)\le\tau\}$, with $y_q$ the walking node
of $q$.

A private vehicle can only be used from $u^\beta_o$ ($\beta\in B$) or from
$u_\beta$ ($(\beta,u_\beta)\in\Pi$). With positive weights a shortest path never
visits a node-layer twice, so each pick-up coupling is used at most once.

## Classification

In the terms of Kivelä et al. (2014, Table 1): not node-aligned; not
layer-disjoint (the street layers share OSM nodes; the transit layers are
disjoint); layers of unequal size; diagonal couplings in part (parking and
pick-up); not layer-coupled; not categorical; $|L_1|=5$ layers and $d=1$ aspect.

## Assumptions and limits

- **Frequency-based transit**: passengers arrive at random and wait $h/2$, and
  timetables are not synchronised along a path. $h/2$ assumes regular headways
  (Osuna & Newell 1972); at long headways many passengers time their arrival
  instead (Ingvardson et al. 2018).
- **Common lines**: two lines on the same corridor do not combine their
  frequencies (Chriqui & Robillard 1975; Spiess & Florian 1989). Each has its
  own wait and a path takes the better one, so the wait is overestimated where
  several lines serve the same stops; Stewart & Byrd (2023) show that the
  half-headway method understates transit there.
- **Periods are independent scenarios**: there is no clock, so a trip does not
  move from one period into the next (formally, a second ordinal aspect with no
  couplings).
- **Static street speeds**: no congestion, no turn penalties; no vehicle
  capacity or crowding.
- **Parking** is allowed at every node the vehicle layer shares with the
  walking layer, with one cost for the whole area.
- **Trips with several stops** are solved leg by leg. Optimising a whole chain
  needs more aspects, activity and vehicle states (Liao, Arentze & Timmermans
  2014).

Each could become another scenario: a transfer penalty $\pi$ on boarding, a
capped wait $\min(\tfrac12h,\ \omega_{\max})$ for long headways (Ingvardson et
al. 2018), or a perceived-wait multiplier $\mu_w\cdot\tfrac12h$ (Wardman et al.
2026).

## Literature

**Multilayer networks and path constraints**

- Kivelä, M., Arenas, A., Barthelemy, M., Gleeson, J. P., Moreno, Y. &
  Porter, M. A. (2014). Multilayer networks. *Journal of Complex Networks*
  2(3), 203–271.
- Barrett, C., Jacob, R. & Marathe, M. (2000). Formal-language-constrained path
  problems. *SIAM Journal on Computing* 30(3), 809–837.
  doi:10.1137/S0097539798337716.

**Supernetworks, parking and transfer links**

- Arentze, T. A. & Timmermans, H. J. P. (2004). Multistate supernetwork
  approach to modelling multi-activity, multimodal trip chains. *International
  Journal of Geographical Information Science* 18(7).
- Liao, F., Arentze, T. & Timmermans, H. (2014). Multi-state supernetworks:
  recent progress and prospects. *Journal of Traffic and Transportation
  Engineering (English Edition)* 1(1), 13–27.
  doi:10.1016/S2095-7564(15)30085-4.
- Liao, F., Arentze, T., Molin, E., Bothe, W. & Timmermans, H. (2017). Effects
  of land-use transport scenarios on travel patterns: a multi-state
  supernetwork application. *Transportation* 44(1), 1–25.
  doi:10.1007/s11116-015-9616-z.
- Salonen, M. & Toivonen, T. (2013). Modelling travel time in urban networks:
  comparable measures for private car and public transport. *Journal of
  Transport Geography* 31, 143–153.
- Shoup, D. (2021). Pricing curb parking. *Transportation Research Part A*.
  doi:10.1016/j.tra.2021.04.012.

**Waiting time and frequency-based transit**

- Osuna, E. E. & Newell, G. F. (1972). Control strategies for an idealized
  public transportation system. *Transportation Science* 6(1), 52–72.
  doi:10.1287/trsc.6.1.52.
- Chriqui, C. & Robillard, P. (1975). Common bus lines. *Transportation
  Science* 9(2), 115–121. doi:10.1287/trsc.9.2.115.
- Spiess, H. & Florian, M. (1989). Optimal strategies: a new assignment model
  for transit networks. *Transportation Research Part B* 23(2), 83–102.
- Cominetti, R. & Correa, J. (2001). Common-lines and passenger assignment in
  congested transit networks. *Transportation Science* 35(3), 250–267.
- Ingvardson, J. B., Nielsen, O. A., Raveau, S. & Nielsen, B. F. (2018).
  Passenger arrival and waiting time distributions dependent on train service
  frequency and station characteristics: a smart card data analysis.
  *Transportation Research Part C* 90, 292–306.
- Stewart, A. F. & Byrd, A. M. (2023). Half-(head)way there: comparing two
  methods to account for public transport waiting time in accessibility
  indicators. *Environment and Planning B* 50(8), 2187–2202.
  doi:10.1177/23998083221137077.
- Conway, M. W., Byrd, A. & van der Linden, M. (2017). Evidence-based transit
  and land use sketch planning using interactive accessibility methods on
  combined schedule and headway-based networks. *Transportation Research
  Record* 2653, 45–53. doi:10.3141/2653-06.
- Owen, A. & Levinson, D. (2015). Modeling the commute mode share of transit
  using continuous accessibility to jobs. *Transportation Research Part A* 74,
  110–122. doi:10.1016/j.tra.2015.02.002.

**Valuation of walking, waiting and parking time**

- Wardman, M. (2004). Public transport values of time. *Transport Policy*
  11(4), 363–377. doi:10.1016/j.tranpol.2004.05.001.
- Wardman, M., Chintakayala, V. P. K. & de Jong, G. (2016). Values of travel
  time in Europe: review and meta-analysis. *Transportation Research Part A*
  94, 93–111. doi:10.1016/j.tra.2016.08.019.
- Wardman, M., Murphy, P., Ojeda-Cabral, M. et al. (2026). Value of time
  multipliers for walk time, wait time, service headway, displacement time,
  reliability and congested travel time: review and meta-analysis of worldwide
  evidence.
