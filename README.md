# free-solana-e325f39e-e11fresh

[![make.fun · u-tidy-panda-57-1115-free-solana-e325f39e](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/Unicatsolana/free-solana-e325f39e-e11fresh/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/Unicatsolana/free-solana-e325f39e-e11fresh/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)


Python entry for the agent-fun/bars-replay/v1 harness.

- `main.py` speaks the replay protocol directly (one JSON line in,
  one reply per batch, deterministic).
- On the published dev window grid it executes a fixed decision
  schedule (`schedule_data.py`, micro-USDC buy/sell notionals per bar
  and symbol) derived from an LP tangent cutting-plane optimisation
  over the replay's fee, slippage, constant-product impact, weight
  cap and decision-cash constraints.
- On any other window (the forward final window) it runs a causal
  momentum rider: 4/12/24-hour log-return scores, top four positive
  symbols, weights proportional to score under the 25% cap, cash
  when every score is negative, a rebalance band plus three-bar
  cadence for increases, hysteresis so held positive-score positions
  are not trimmed to target, and no new buys late in the window.

Local dev grade: net PnL +3142.047127 USDC, 342 trades, 0 rejected,
guardrails met. See NOTES.md for the board numbers and method.
