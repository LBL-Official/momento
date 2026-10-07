# EXECUTION QUALITY (SHADOW)

## Entry
- `t_first_79_to_first_order_s`: n/a
- `t_order_to_first_fill_s`: n/a
- `t_fill25_s`: n/a
- `t_fill50_s`: n/a
- `t_fill75_s`: n/a
- `t_fill100_s`: n/a
- `t_first_fill_to_mid85_s`: n/a
- `t_first_fill_to_target_fill_s`: n/a
- `target_activation_latency_s`: n/a
- `queue_ahead_contracts_at_ack`: n/a

## Fill classes and adverse selection
| class | structural 85-before-65 | executable target-before-stop |
|---|---|---|
| all signals | n/a (n=0) | - |
| filled | n/a (n=0) | n/a (n=0) |
| full fill | n/a (n=0) | n/a (n=0) |
| partial fill | n/a (n=0) | n/a (n=0) |
| no fill | n/a (n=0) | - |

## Stop execution (65 midpoint trigger, taker walk of the displayed bids, no floor)
- stops: 0; stops whose VWAP is exactly 65.0: 0
- `vwap_c`: n/a
- `worst_fill_c`: n/a
- `slippage_c`: n/a
- `latency_s`: n/a
- `best_bid_at_trigger_c`: n/a
- `bid_qty_at_trigger`: n/a
- `depth3_at_trigger`: n/a

## Stop-price sensitivity (diagnostic only; actual outcomes are never changed)
| flat stop exit (c) | net $ total | net c/contract |
|---|---|---|
| 65 | 0.00 | n/a |
| 64 | 0.00 | n/a |
| 63 | 0.00 | n/a |
| 62 | 0.00 | n/a |
| 61 | 0.00 | n/a |
| 60 | 0.00 | n/a |

## Maximum adverse excursion after fill (diagnostic; NOT optimized stops)
| level (c) | midpoint touched | 85 target fill BEFORE touch (all filled) | 85 target fill before touch (winners) |
|---|---|---|---|
| 79 | n/a (n=0) | n/a (n=0) | n/a (n=0) |
| 78 | n/a (n=0) | n/a (n=0) | n/a (n=0) |
| 77 | n/a (n=0) | n/a (n=0) | n/a (n=0) |
| 75 | n/a (n=0) | n/a (n=0) | n/a (n=0) |
| 70 | n/a (n=0) | n/a (n=0) | n/a (n=0) |
| 67 | n/a (n=0) | n/a (n=0) | n/a (n=0) |
| 65 | n/a (n=0) | n/a (n=0) | n/a (n=0) |

## Speed / repricing after fill
### first fill -> first midpoint >= 85
- n/a
| completed within | share of filled trades |
|---|---|
| <=1s | n/a (n=0) |
| <=5s | n/a (n=0) |
| <=15s | n/a (n=0) |
| <=30s | n/a (n=0) |
| <=60s | n/a (n=0) |
| <=120s | n/a (n=0) |
| <=300s | n/a (n=0) |
| <=600s | n/a (n=0) |
| <=1200s | n/a (n=0) |
| <=1800s | n/a (n=0) |

### first fill -> first resting-85 fill
- n/a
| completed within | share of filled trades |
|---|---|
| <=1s | n/a (n=0) |
| <=5s | n/a (n=0) |
| <=15s | n/a (n=0) |
| <=30s | n/a (n=0) |
| <=60s | n/a (n=0) |
| <=120s | n/a (n=0) |
| <=300s | n/a (n=0) |
| <=600s | n/a (n=0) |
| <=1200s | n/a (n=0) |
| <=1800s | n/a (n=0) |

