# Within-train trajectory features

`railnet.trajectory` adds causal features for a train's own recent motion, complementing the station-network context that excludes focal-train events.

At a completed observed origin departure, consider up to three preceding **scheduled** stops of the same service/date. For each, include the reconstructed departure delay, elapsed time since departure, and change in delay since that departure. Only valid completed departures strictly earlier than the issue time minus a two-minute buffer qualify. Unknown/cancelled events and unavailable history remain missing, and the feature extractor never searches forward for replacements. Include known preceding-observation count and mean, plus origin arrival delay, observed dwell, and dwell delay change when the reconstructed arrival precedes the same cutoff.

The origin departure itself is the current observation, as in v0.6/v0.7. Join features by service date, service identity and origin stop ID; reject a missing or inconsistent issue observation rather than silently attaching features to a different train. The features are identical for forecasts sharing an origin even when their horizons differ.

Regression tests check future-outcome isolation, strict event-time boundaries, cancelled observations, dwell arithmetic, input alignment and service boundaries.

## Matched model experiment

The [v0.8 trajectory ablation](TRAJECTORY_ABLATION.md) compares matched timetable, graph, trajectory and combined models on a separate historical period. Use the same model budget and report incremental MAE and uncertainty improvements by horizon. Do not select based on an already inspected test period.

These features are derived from finalized archives, not a timestamped real-time feed. The two-minute availability buffer is a modeling assumption. The extractor is integrated into the v0.8 research training and [replay](REPLAY.md) pipeline, but it is not validated for live use.
