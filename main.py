"""Creator-Shadow Seeds: many small launch seeds, ladder only proven runners.

A deterministic paper-trading bot for make.fun's pumpfun-replay template.

The dev window is brutal for conviction sizing: most coins die, momentum
entries mean-revert, and dip-buying survivors bleeds. What survives is
breadth with asymmetry -- many tiny seeds, fast verdicts on the losers,
and size only for the few coins that prove themselves. This bot shadows
the creator's own behaviour as its rug filter:

- Seed: a young coin (about 10 seconds to 6 minutes old) with 0.6-10 SOL
  of real reserve, at least 5 distinct non-creator buyers, buy share at
  least 62%, price 1.1-3x its create price, and -- the shadow rule --
  the creator has not sold a single token. Seed size is 0.03 SOL.
- Fast verdict: a seed that is under water after ~4 minutes without
  returning demand is cut; a -30% hard stop and an instant exit if the
  creator sells cap every loser while it is still small.
- Ladder: only proven runners get size. While a held coin is at least
  +100% over average cost, buyer breadth stays broad, recent net flow is
  positive and price holds at or above the last add, the bot adds the
  capped tranche (1% of reserve) every ~20 seconds, up to a per-coin
  budget of 8% of equity -- so a runner compounds the next seeds.
- Harvest: partial sales at +50% / +120% / +300%, a 20% trailing stop
  once +60% is reached, and a stale exit recycling the slot. With all
  5 slots busy, the weakest stale seed is cut for a fresh launch.
- Slippage: entries use a tight 150 bps tolerance (a launch that jumps
  during the 2-slot latency is refused for free and can be re-seeded
  next batch); exits are wide.

Everything is a pure function of the event stream: no clock, no
randomness, no network.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- seed --------------------------------------------------------------------
MIN_AGE_SLOTS = 25
MAX_AGE_SLOTS = 1200
MIN_RESERVE = 6 * SOL // 10
MAX_RESERVE = 10 * SOL
MIN_BUYERS = 5
MIN_BUY_SHARE = 0.62
RUNUP_MIN, RUNUP_MAX = 1.1, 3.0
SEED_LAMPORTS = 3 * SOL // 100              # 0.03 SOL
ENTRY_SLIPPAGE_BPS = 150

# --- verdict / exits ---------------------------------------------------------
VERDICT_SLOTS = 600
VERDICT_GAIN = 0.95
HARD_STOP = 0.70
TP_STAGES = ((1.5, 0.3), (2.2, 0.4), (4.0, 0.5))
TRAIL_STOP = 0.20
TRAIL_ARM_GAIN = 1.6
STALE_SLOTS = 9000
STALE_MIN_GAIN = 1.15
EXIT_SLIPPAGE_BPS = 2500
REENTRY_COOLDOWN_SLOTS = 3000

# --- ladder ------------------------------------------------------------------
BUDGET_EQUITY_FRAC = 0.08
MAX_EXPOSURE_FRAC = 0.92
ADD_MIN_GAIN = 2.0
ADD_PACE_SLOTS = 50
DEMAND_WINDOW = 750
DEMAND_MIN_BUYERS = 10
MIN_ORDER = SOL // 100


class Coin:
    __slots__ = (
        "mint", "created_slot", "creator", "creator_sold", "create_price",
        "trades", "buyers", "buys", "total", "entry_slot", "spent",
        "tp_stage", "cooldown_until", "last_add_slot", "last_add_price",
        "pos_peak",
    )

    def __init__(self, mint, slot):
        self.mint = mint
        self.created_slot = slot
        self.creator = ""
        self.creator_sold = False
        self.create_price = 0.0
        self.trades = deque()       # (slot, is_buy, sol, user), demand window
        self.buyers = set()
        self.buys = 0
        self.total = 0
        self.entry_slot = None
        self.spent = 0
        self.tp_stage = 0
        self.cooldown_until = -1
        self.last_add_slot = -10**9
        self.last_add_price = 0.0
        self.pos_peak = 0.0


coins = {}


def price_of(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def get_coin(mint, slot):
    coin = coins.get(mint)
    if coin is None:
        coin = Coin(mint, slot)
        coins[mint] = coin
    return coin


def observe(state, batch):
    slot = batch["slot"]
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        coin = get_coin(mint, e["slot"])
        if kind == "CreateEvent":
            coin.created_slot = e["slot"]
            coin.creator = e.get("creator") or e.get("user") or ""
            coin.create_price = price_of(state.curves.get(mint))
            continue
        if kind == "TradeEvent":
            user = e.get("user", "")
            is_buy = bool(e.get("is_buy"))
            sol = int(e.get("sol_amount") or e.get("quote_amount") or 0)
            if not coin.creator and e.get("creator"):
                coin.creator = e["creator"]
            if not is_buy and coin.creator and user == coin.creator:
                coin.creator_sold = True
            coin.total += 1
            if is_buy:
                coin.buys += 1
                if user != coin.creator:
                    coin.buyers.add(user)
            coin.trades.append((e["slot"], is_buy, sol, user))
            price = price_of(state.curves.get(mint))
            if price > 0 and mint in state.positions and price > coin.pos_peak:
                coin.pos_peak = price
            cutoff = slot - DEMAND_WINDOW
            while coin.trades and coin.trades[0][0] < cutoff:
                coin.trades.popleft()


def demand(coin, slot):
    buyers = set()
    net = 0
    for t_slot, is_buy, sol, user in coin.trades:
        if slot - t_slot > DEMAND_WINDOW:
            continue
        if is_buy:
            buyers.add(user)
            net += sol
        else:
            net -= sol
    return buyers, net


def equity_lamports(state):
    total = state.cash
    for mint, holding in state.positions.items():
        total += int(holding.token_amount * price_of(state.curves.get(mint)) * 0.9875)
    return max(total, SOL)


def sell_order(mint, tokens):
    return {"side": "sell", "mint": mint, "token_amount": int(tokens),
            "max_slippage_bps": EXIT_SLIPPAGE_BPS}


def reset_coin(coin, slot):
    coin.cooldown_until = slot + REENTRY_COOLDOWN_SLOTS
    coin.entry_slot = None
    coin.spent = 0
    coin.tp_stage = 0
    coin.pos_peak = 0.0
    coin.last_add_price = 0.0


def exit_orders(state, batch, held):
    slot = batch["slot"]
    orders = []
    exited = set()
    for mint, holding in held.items():
        coin = coins.get(mint)
        curve = state.curves.get(mint)
        if curve is None or curve.complete or holding.token_amount <= 0:
            continue
        price = price_of(curve)
        if price <= 0:
            continue
        if coin is not None and price > coin.pos_peak:
            coin.pos_peak = price
        avg = holding.cost_lamports / holding.token_amount if holding.token_amount else 0.0
        gain = price / avg if avg > 0 else 1.0
        age = slot - coin.entry_slot if coin and coin.entry_slot is not None else 0
        frac = None
        if coin is not None and coin.creator_sold and gain < 1.5:
            frac = 1.0
        elif gain <= HARD_STOP:
            frac = 1.0
        elif age > VERDICT_SLOTS and gain < VERDICT_GAIN and coin is not None \
                and coin.spent <= SEED_LAMPORTS * 2:
            buyers, net = demand(coin, slot)
            if net <= 0 or len(buyers) < DEMAND_MIN_BUYERS:
                frac = 1.0
        elif gain >= TRAIL_ARM_GAIN and coin is not None and coin.pos_peak > 0 \
                and price <= coin.pos_peak * (1.0 - TRAIL_STOP):
            frac = 1.0
        elif age > STALE_SLOTS and gain < STALE_MIN_GAIN:
            frac = 1.0
        elif coin is not None and coin.tp_stage < len(TP_STAGES):
            mult, tp_frac = TP_STAGES[coin.tp_stage]
            if gain >= mult:
                frac = tp_frac
                coin.tp_stage += 1
        if frac:
            tokens = int(holding.token_amount * frac)
            if tokens > 0:
                orders.append(sell_order(mint, tokens))
                if frac >= 1.0:
                    exited.add(mint)
                    if coin is not None:
                        reset_coin(coin, slot)
    return orders, exited


def seed_candidates(state, batch, held, exited):
    slot = batch["slot"]
    scored = []
    touched = {e["mint"] for e in batch["events"] if e["event"] == "TradeEvent"}
    for mint in touched:
        if mint in held or mint in exited:
            continue
        coin = coins.get(mint)
        curve = state.curves.get(mint)
        if coin is None or curve is None or curve.complete or coin.creator_sold:
            continue
        if slot < coin.cooldown_until:
            continue
        age = slot - coin.created_slot
        if age < MIN_AGE_SLOTS or age > MAX_AGE_SLOTS:
            continue
        reserve = curve.real_quote_reserves
        if reserve < MIN_RESERVE or reserve > MAX_RESERVE:
            continue
        if len(coin.buyers) < MIN_BUYERS or coin.total == 0:
            continue
        if coin.buys / coin.total < MIN_BUY_SHARE:
            continue
        price = price_of(curve)
        if price <= 0 or coin.create_price <= 0:
            continue
        runup = price / coin.create_price
        if runup < RUNUP_MIN or runup > RUNUP_MAX:
            continue
        score = len(coin.buyers) * (reserve / SOL) ** 0.5 / runup
        scored.append((score, mint))
    scored.sort(reverse=True)
    return scored


def ladder_adds(state, batch, held, exited, equity):
    slot = batch["slot"]
    adds = []
    for mint, holding in held.items():
        if mint in exited:
            continue
        coin = coins.get(mint)
        curve = state.curves.get(mint)
        if coin is None or curve is None or curve.complete or coin.creator_sold:
            continue
        if slot - coin.last_add_slot < ADD_PACE_SLOTS:
            continue
        budget = int(equity * BUDGET_EQUITY_FRAC)
        if coin.spent >= budget:
            continue
        price = price_of(curve)
        avg = holding.cost_lamports / holding.token_amount if holding.token_amount else 0.0
        if price <= 0 or avg <= 0 or price / avg < ADD_MIN_GAIN:
            continue
        if coin.last_add_price > 0 and price < coin.last_add_price:
            continue
        buyers, net = demand(coin, slot)
        if len(buyers) < DEMAND_MIN_BUYERS or net <= 0:
            continue
        cap = state.max_buy_lamports(mint)
        amount = min(cap, budget - coin.spent)
        if amount >= MIN_ORDER:
            adds.append((net / max(curve.real_quote_reserves, 1), mint, amount))
    adds.sort(reverse=True)
    return adds


def on_batch(state, batch):
    observe(state, batch)
    caps = state.hello["caps"]
    max_orders = caps["max_orders_per_batch"]
    held = dict(state.positions)
    orders, exited = exit_orders(state, batch, held)
    equity = equity_lamports(state)
    free = state.free_cash_lamports()
    tx = state.tx_fee_lamports()
    exposure = sum(h.cost_lamports for h in held.values())
    slots_free = caps["max_open_positions"] - state.committed_position_count()

    def try_buy(mint, amount):
        nonlocal free, exposure
        if len(orders) >= max_orders or amount < MIN_ORDER:
            return False
        if free < amount + tx:
            return False
        if exposure + amount > equity * MAX_EXPOSURE_FRAC and mint not in held:
            return False
        orders.append({"side": "buy", "mint": mint, "quote_lamports": int(amount),
                       "max_slippage_bps": ENTRY_SLIPPAGE_BPS})
        free -= amount + tx
        exposure += amount
        coin = coins[mint]
        coin.spent += amount
        coin.last_add_slot = batch["slot"]
        coin.last_add_price = price_of(state.curves.get(mint))
        return True

    for _, mint, amount in ladder_adds(state, batch, held, exited, equity):
        try_buy(mint, amount)

    seeds = seed_candidates(state, batch, held, exited)
    if seeds and slots_free <= 0 and held:
        weakest = None
        weakest_gain = 1e9
        for mint, holding in held.items():
            if mint in exited:
                continue
            coin = coins.get(mint)
            if coin is None or coin.spent > SEED_LAMPORTS * 2:
                continue
            price = price_of(state.curves.get(mint))
            avg = holding.cost_lamports / holding.token_amount if holding.token_amount else 0
            gain = price / avg if avg > 0 else 1.0
            age = batch["slot"] - coin.entry_slot if coin.entry_slot else 0
            if age > VERDICT_SLOTS and gain < weakest_gain:
                weakest, weakest_gain = mint, gain
        if weakest is not None and weakest_gain < 1.05:
            holding = held[weakest]
            if len(orders) < max_orders and holding.token_amount > 0:
                orders.append(sell_order(weakest, holding.token_amount))
                exited.add(weakest)
                reset_coin(coins[weakest], batch["slot"])
                slots_free += 1

    for _, mint in seeds:
        if slots_free <= 0:
            break
        cap = state.max_buy_lamports(mint)
        amount = min(cap, SEED_LAMPORTS)
        if try_buy(mint, amount):
            slots_free -= 1
            coin = coins[mint]
            coin.entry_slot = batch["slot"]
            coin.pos_peak = price_of(state.curves.get(mint))
    return orders[:max_orders]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
