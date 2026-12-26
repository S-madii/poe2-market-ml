"""Multi-hop currency conversion chains (chain finder).

A chain is a loop of Currency Exchange trades — Chaos -> Exalted ->
Regal -> Chaos — that ends with more of the starting currency than
it began with. The Flip Finder only finds single-step recipes; this
module prices loops.

Honesty rules, in order of importance:

1. Mid prices cannot show a profit. Every item has one poe.ninja
   mid price, so a loop priced at mids telescopes to exactly zero
   gross margin: rate(A->B) = price(A)/price(B), and the product
   around any cycle is 1. Only a leg executed better than the mid —
   a real listing on the exchange — can make a loop pay. The live
   search below therefore never claims a profit from mids alone; it
   evaluates the loops and shows them losing by the gold fees, which
   is the true answer at live mid-prices. A loop the user prices with
   rates they read in the exchange window ("your rates") is evaluated
   on those rates instead, and labelled as such.
2. Gold fees are charged on every hop, with the same rough estimator
   the Flip Finder uses, and shown in Gold — never converted into
   Exalts and deducted, because no Gold->Ex rate exists. A loop whose
   gold fee is huge next to its Ex profit is not called profitable.
3. Stock depth limits every loop: a chain is only as big as its
   thinnest leg. ``max_start_amount`` is the largest starting amount
   that keeps every leg within that leg's daily traded volume, and
   the limiting leg is named.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from poe2_market_ml.data.fetcher import MarketItem
from poe2_market_ml.domain.planner import _estimate_gold_fee

CHAIN_MIN_HOPS = 2
CHAIN_MAX_HOPS = 4
CHAIN_UNIVERSE_TOP_N = 12       # top currencies by daily volume bound the search
CHAIN_MIN_VOLUME_DIVINE = 1.0   # a loop leg must be liquid to be tradable
CHAIN_TOP_N = 8
# Mirror of Flip.rank_score: a loop whose estimated Gold fee is more
# than this many Gold per Ex of profit is not called profitable — the
# fee would eat the gain before it ever lands.
GOLD_PER_EX_LIMIT = 5000.0


@dataclass
class ChainHop:
    from_id: str
    from_name: str
    to_id: str
    to_name: str
    rate: float            # units of "to" per 1 unit of "from"
    amount_in: float
    amount_out: float

    @property
    def give_per_get(self) -> float:
        """The rate as the exchange window shows it: units of "from"
        per 1 unit of "to" (e.g. 18 Regal per 1 Chaos)."""
        return 1.0 / self.rate if self.rate > 0 else 0.0


@dataclass
class Chain:
    hops: list[ChainHop]
    start_id: str
    start_name: str
    start_amount: float
    end_amount: float
    gross_pct: float        # (end / start - 1) * 100, before gold fees
    profit_ex: float        # (end - start) in Exalted Orbs, before gold fees
    est_gold_fee: int       # estimated total Gold fee, all hops
    limiting_leg: str       # "A -> B" of the thinnest leg, or "" when unknown
    max_start_amount: float | None  # largest start amount the volumes support
    profitable: bool
    verdict: str
    basis: str              # "live mid-prices" or "your rates"

    @property
    def loop_text(self) -> str:
        return " → ".join([self.start_name] + [h.to_name for h in self.hops])


def _gold_fee_for_hop(amount_in: float, from_item: MarketItem) -> int:
    """One exchange trade's Gold fee, rough estimate (see planner).

    Each hop is one trade, so input_qty is 1 trade; the cost is the
    Ex value moving through the hop."""
    return _estimate_gold_fee(1, amount_in * from_item.exalt_value, "Chain")


def evaluate_loop(legs: list[tuple[str, str, float]], start_amount: float,
                  by_id: dict[str, MarketItem], basis: str) -> Chain | None:
    """Price one loop. ``legs`` is [(from_id, to_id, rate)] with rate =
    units of "to" per 1 unit of "from", in order, closing back to the
    start. Returns None when the loop is not a valid simple cycle
    (unknown item, non-positive rate, a leg that does not continue the
    chain, a repeated currency, or a non-positive start amount)."""
    if not legs or start_amount <= 0:
        return None
    if legs[0][0] != legs[-1][1]:
        return None
    seen: set[str] = set()
    for frm, to, _rate in legs:
        if frm in seen:
            return None
        seen.add(frm)
        if to not in by_id or frm not in by_id:
            return None
    for _frm, _to, rate in legs:
        if rate <= 0:
            return None
    for (frm, _to, _r), (_f2, to2, _r2) in zip(legs, legs[1:]):
        if _to != _f2:
            return None
    # A repeated intermediate currency is not a simple cycle.
    if len({to for _f, to, _r in legs}) != len(legs):
        return None

    hops: list[ChainHop] = []
    amount = start_amount
    fee = 0
    # Largest start amount the daily volumes support: for leg i, the
    # Divine value flowing through it is (cumulative product so far) x
    # the output item's Divine price, per unit of start currency. The
    # leg caps the start amount at its daily volume divided by that.
    max_start: float | None = None
    limiting = ""
    product = 1.0
    for frm, to, rate in legs:
        from_item, to_item = by_id[frm], by_id[to]
        amount_in = amount
        amount_out = amount_in * rate
        product *= rate
        fee += _gold_fee_for_hop(amount_in, from_item)
        hops.append(ChainHop(frm, from_item.name, to, to_item.name, rate, amount_in, amount_out))
        if to_item.volume_divine > 0 and to_item.primary_value_divine > 0:
            per_start = product * to_item.primary_value_divine
            if per_start > 0:
                cap = to_item.volume_divine / per_start
                if max_start is None or cap < max_start:
                    max_start = cap
                    limiting = f"{from_item.name} → {to_item.name}"
        amount = amount_out

    start_item = by_id[legs[0][0]]
    gross_pct = (amount / start_amount - 1.0) * 100.0 if start_amount > 0 else 0.0
    profit_ex = (amount - start_amount) * start_item.exalt_value
    if profit_ex > 0:
        gold_per_ex = fee / profit_ex
        if gold_per_ex > GOLD_PER_EX_LIMIT:
            profitable = False
            verdict = (f"Pays {profit_ex:.2f} Ex on paper, but the ~{fee:,} gold fee "
                       f"({gold_per_ex:,.0f} gold per Ex) eats it — verify in-game")
        else:
            profitable = True
            verdict = (f"Pays at these rates — +{profit_ex:.2f} Ex, "
                       f"with ~{fee:,} gold in fees on top")
    else:
        profitable = False
        verdict = (f"Loses money — ends with {amount:.2f} {start_item.name} "
                   f"vs {start_amount:.2f} in ({gross_pct:+.1f}%), plus ~{fee:,} gold in fees")
    return Chain(
        hops=hops,
        start_id=legs[0][0],
        start_name=start_item.name,
        start_amount=start_amount,
        end_amount=amount,
        gross_pct=gross_pct,
        profit_ex=profit_ex,
        est_gold_fee=fee,
        limiting_leg=limiting,
        max_start_amount=max_start,
        profitable=profitable,
        verdict=verdict,
        basis=basis,
    )


def live_rate(from_item: MarketItem, to_item: MarketItem) -> float:
    """Units of ``to`` per 1 unit of ``from`` at poe.ninja mid-prices."""
    if to_item.exalt_value <= 0:
        return 0.0
    return from_item.exalt_value / to_item.exalt_value


def evaluate_named_loop(items: list[MarketItem], names: list[str],
                        start_amount: float = 1.0) -> Chain | None:
    """Price one named loop at live mid-prices, e.g. ["Chaos Orb",
    "Exalted Orb", "Regal Orb", "Chaos Orb"]. Returns None when a
    name is not a known item or the loop is not a simple cycle."""
    by_name = {it.name: it for it in items}
    by_id = {it.item_id: it for it in items}
    if len(names) < 3 or names[0] != names[-1]:
        return None
    legs: list[tuple[str, str, float]] = []
    for a, b in zip(names[:-1], names[1:]):
        ia, ib = by_name.get(a), by_name.get(b)
        if ia is None or ib is None:
            return None
        legs.append((ia.item_id, ib.item_id, live_rate(ia, ib)))
    return evaluate_loop(legs, start_amount, by_id, "live mid-prices")


def evaluate_user_loop(by_id: dict[str, MarketItem], start_id: str,
                       hop_targets: list[str], rates: list[float],
                       start_amount: float = 1.0) -> Chain | None:
    """Price a loop from rates the user read in the exchange window.

    ``hop_targets`` are the currencies each hop buys, in order; the
    last hop returns to the start. ``rates`` are get-per-give — units
    of the target currency per 1 unit of the source currency, the way
    the user reads them ("1 Chaos is 16 Ex" -> 16, "1 Ex is 1.9
    Regal" -> 1.9, "18 Regal is 1 Chaos" -> 1/18). Returns None for an
    invalid loop (unknown currency, repeated currency, a rate <= 0)."""
    if len(hop_targets) != len(rates) or not hop_targets:
        return None
    if start_id not in by_id:
        return None
    if any(t not in by_id for t in hop_targets):
        return None
    if any(r <= 0 for r in rates):
        return None
    path = [start_id] + hop_targets
    if path[-1] != start_id:
        return None
    legs: list[tuple[str, str, float]] = []
    for frm, to, rate in zip(path[:-1], path[1:], rates):
        legs.append((frm, to, rate))
    return evaluate_loop(legs, start_amount, by_id, "your rates")


def _universe(items: list[MarketItem]) -> list[MarketItem]:
    """Liquid currencies, top by daily volume — the only legs worth
    trading. A loop through a currency nobody trades cannot fill."""
    liquid = [it for it in items
              if it.category == "Currency" and it.volume_divine >= CHAIN_MIN_VOLUME_DIVINE
              and it.exalt_value > 0 and it.primary_value_divine > 0]
    liquid.sort(key=lambda it: it.volume_divine, reverse=True)
    return liquid[:CHAIN_UNIVERSE_TOP_N]


def _cycles(nodes: list[str], max_hops: int) -> list[list[str]]:
    """All simple cycles (as node lists, start repeated at the end)
    of length 2..max_hops, deduplicated by canonical rotation."""
    out: list[list[str]] = []
    seen: set[tuple[str, ...]] = set()

    def visit(path: list[str]) -> None:
        if len(path) >= 2:
            cyc = path + [path[0]]
            # Canonical rotation: start at the smallest node id.
            core = path
            k = core.index(min(core))
            canon = tuple(core[k:] + core[:k])
            if canon not in seen:
                seen.add(canon)
                out.append(cyc)
        if len(path) >= max_hops:
            return
        for n in nodes:
            if n not in path:
                visit(path + [n])

    for start in nodes:
        visit([start])
    return out


def diversify_chains(chains: list[Chain], limit: int = 5) -> list[Chain]:
    """Pick the rows for the live table out of a ranked list.

    At mid-prices every loop's gross margin is ~0% by construction,
    so the ranked list is a tie almost all the way down and the
    tie-break (most liquid start currency first) fills the whole top
    of the table with 2-hop loops starting at Chaos Orb — five rows
    that all read "1 Chaos Orb in, 1.00 Chaos Orb out". The table
    shows one best loop per start currency instead (the first, i.e.
    cheapest to test, for each start), then fills any remaining slots
    from the ranked list in order. The result is ranked by the
    biggest size the volumes support first — the loops anyone could
    actually trade — then by the lowest gold fee. No math changes:
    the gross margins, fees and verdicts are exactly as evaluated."""
    picked: list[Chain] = []
    seen: set[str] = set()
    for chain in chains:
        if chain.start_id not in seen:
            picked.append(chain)
            seen.add(chain.start_id)
        if len(picked) >= limit:
            break
    if len(picked) < limit:
        have = {c.loop_text for c in picked}
        for chain in chains:
            if chain.loop_text not in have:
                picked.append(chain)
                have.add(chain.loop_text)
            if len(picked) >= limit:
                break
    picked.sort(key=lambda c: (-(c.max_start_amount or 0.0), c.est_gold_fee))
    return picked


def find_chains(items: list[MarketItem], start_amount: float = 1.0,
                max_hops: int = CHAIN_MAX_HOPS, top_n: int | None = CHAIN_TOP_N) -> list[Chain]:
    """Evaluate every 2..max_hops loop over the liquid currencies at
    live mid-prices, best first. At mid-prices every loop's gross
    margin is ~0% by construction (see the module docstring), so the
    list reads as the honest answer: no loop pays at mid-prices, and
    each row shows how much the gold fees lose. The ranking alone
    would fill the top of the table with 2-hop loops starting at the
    most liquid currency, so the table presents the list through
    diversify_chains (one best loop per start currency) instead.
    top_n=None returns every evaluated loop: each cycle is recorded
    starting at its most liquid member, so a capped list can hold a
    single start currency and leave diversify nothing to diversify."""
    nodes = _universe(items)
    if len(nodes) < 2:
        return []
    by_id = {it.item_id: it for it in items}
    node_ids = [it.item_id for it in nodes]
    found: list[Chain] = []
    for cyc in _cycles(node_ids, max(2, min(max_hops, CHAIN_MAX_HOPS))):
        legs: list[tuple[str, str, float]] = []
        for a, b in zip(cyc[:-1], cyc[1:]):
            legs.append((a, b, live_rate(by_id[a], by_id[b])))
        chain = evaluate_loop(legs, start_amount, by_id, "live mid-prices")
        if chain is not None:
            found.append(chain)
    # Gross margins at mid-prices are ~0% by construction, so round
    # the key to kill float noise (1e-13 differences are not a ranking).
    # Among the ties, the most liquid loops first — those are the ones
    # anyone could actually trade — then the cheapest to test.
    found.sort(key=lambda c: (c.profitable, round(c.gross_pct, 6),
                              by_id[c.start_id].volume_divine, -c.est_gold_fee),
               reverse=True)
    return found if top_n is None else found[:top_n]
