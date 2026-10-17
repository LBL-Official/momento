# First-Passage Score Statistics

Label version `q2-labels-1.1.0` (`q2_path_labels.payload.first_passage_pairs`). For the Q2 margin change `M(t) = margin(t) − margin(Q2 12:00)` and pairs (upper, lower) ∈ {(3,−3), (5,−5), (8,−8), (10,−10), (5,−3), (3,−5), (8,−5), (5,−8)}:

- `first` — `upper`, `lower` or `neither` before halftime;
- `t_s` — elapsed Q2 seconds at the first crossing;
- `overshoot` — points beyond the threshold at the crossing (a three-pointer can jump past it);
- `crossing_event` — action type, points and team of the event that crossed.

Single-threshold first times (`time_to_threshold_s`) and the full ordering of first passages (`first_passage_ordering`) are kept from version 1.0. Exact event order is preserved; nothing is inferred from minute bars.

These are basketball-score first passages. They are not win-probability first passages, not Kalshi price first passages and not executable bid/ask first passages; they establish nothing about trading profitability.
