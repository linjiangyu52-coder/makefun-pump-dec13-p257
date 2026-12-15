# Creator-Shadow Seeds

[![make.fun competition](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/linjiangyu52-coder/makefun-pump-dec13-p257/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/linjiangyu52-coder/makefun-pump-dec13-p257/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)

A deterministic paper-trading bot for make.fun's `pumpfun-replay` template
(`pumpfun-forward-6h`, ranked by `net_pnl`), entered in
[Pump.fun 6h Free Paper Replay: Top 10 Bots Share $2 (Dec 13)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750).

## Strategy

Breadth with asymmetry: many tiny launch seeds, fast verdicts on losers,
and size only for proven runners. The rug filter shadows the creator --
a coin is only seeded while its creator has not sold, and the position
is cut at once if the creator starts distributing.

- Seed 0.03 SOL into young coins (0.6-10 SOL reserve, 5+ distinct
  non-creator buyers, 62%+ buy share, price 1.1-3x create price) with a
  tight 150 bps entry slippage tolerance.
- Cut seeds that are under water after ~4 minutes without returning
  demand; -30% hard stop; instant exit on creator selling.
- Ladder only coins at +100% or better with broad, positive recent flow,
  up to 8% of equity per coin.
- Harvest partials at +50% / +120% / +300%, trail 20% once +60% is
  reached, recycle stale slots into fresh launches.

`main.py` is the entrypoint; `vendor/makefun_bot.py` is the official
make.fun Python SDK shim from the competition kit. No clock, no
randomness, no network: the same event stream always produces the same
orders.
