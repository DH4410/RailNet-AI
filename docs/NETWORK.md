# Network-aware delay forecasting: research foundation

## References and design decisions

- [RIDE: An Open Dataset and Benchmark for Train Delay Prediction](https://github.com/orailix/ride) (Elliker et al., 2026, [preprint](https://arxiv.org/abs/2606.05070)): shared evaluation data and baselines from translation/persistence to XGBoost, recurrent models, transformers and graph neural networks. Its Belgian network and evaluation population differ from RailNet, so reported accuracy cannot be compared directly.
- [Railway Delay Prediction with Spatial-Temporal Graph Convolutional Networks](https://github.com/LIRA-illinois/raildelays-public) (Heglund et al., ITSC 2020): motivation for station-neighborhood information rather than independent trains.
- [Uncertainty-aware train delay prediction](https://github.com/mie-lab/train_delay) (Spanninger, Wiedemann and Corman, 2024): motivation for evaluating forecasts and uncertainty at varying horizons; original training data are not public.

These references inspire a new implementation; no third-party source code has been copied. Before training a full GNN, establish whether a lightweight graph-informed model beats an otherwise identical non-graph model.

## Implemented primitives

`railnet.network.fit_topology` builds an undirected adjacency proxy from scheduled, valid consecutive stops in **training dates only**, ranked by frequency, with at most four neighbors per station. The graph reflects scheduled service connections, not physical tracks, switches, train paths, platform conflicts or infrastructure capacity.

`observed_departures` reconstructs known completed departure events, using scheduled departure plus recorded delay. Missing/cancelled departures are not considered observed.

`context_features` estimates origin/target station and neighbor departure counts, clipped mean delays and fractions delayed >=5 min over the preceding 15 and 60 minutes. The cutoff is strictly before issue time by a two-minute buffer. It excludes all observations of the focal train service by date and identifier, even if an anomalously early reconstructed downstream event exists. Zero observations produce a support count of zero and missing statistics, not an assumed zero delay. Delay clipping applies only to context features, not evaluation labels.

The implementation indexes per-station time windows with binary searches and prefix sums, and subtracts focal service contributions. Tests check strict cutoff boundaries, timezone handling, missing support, training-only topology and focal-service exclusion.

## Completed experiment and follow-up

The [December 2025 ablation](NETWORK_RESULTS_2025_12.md) completed on a separately frozen archive period. Graph features improved five-stop MAE modestly but had mixed shorter-horizon results. The [v0.8 experiment](TRAJECTORY_ABLATION.md) extends this work to within-train trajectory. Choose a denser context-service sample than forecast-target sample. Compare identical residual regressors using: timetable/current delay only; local station history added; and graph-neighbor history added. Report sample density, support, MAE by horizon and initially delayed trains, paired temporal-block confidence intervals, and interval calibration. Train-only topology and issue-time filters are mandatory. Only promote a graph model if it demonstrates improvement against strong baselines.

Archived event times and finalized timetables are proxies for actual information available to a live system. The latency buffer is a modeling assumption, not measured provider latency. A live data ingestion system with observation timestamps and feed freshness auditing is still required. This feature extractor is used by matched CatBoost models, not a trained graph neural network or deployed predictor.
