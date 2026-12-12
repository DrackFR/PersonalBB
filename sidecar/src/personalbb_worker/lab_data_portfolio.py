"""Counterfactual portfolios (13), fund-redemption propagation (19). No live orders or ledger mutation."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date
from graphlib import CycleError, TopologicalSorter

from .lab_data_common import day, effective, field, flag, number, rows, unique


def choices(data):
    """Replay frozen weights vs decisions vs recorded fills, all receiving identical external cash flows.

    Session order: deposit, cash carry and dividends on opening holdings, trades at supplied prices,
    mark to close. Counterfactuals retain fractional shares to isolate the effect of execution.
    """
    sessions, prices = {}, {}
    for row in rows(data, "sessions", required=True, limit=5000):
        unique(sessions, day(row, "date"), row)
    for r in rows(data, "prices", required=True):
        unique(prices, (day(r, "date"), field(r, "ticker")), r)
    proxies = defaultdict(list)
    for r in rows(data, "proxies"):
        proxies[field(r, "ticker")].append(r)
    proxy_log = {}

    def quote(at, ticker):
        r = prices.get((at, ticker))
        factor = 1
        if r is None:
            links = [p for p in proxies[ticker] if effective(p, at, at)]
            if len(links) != 1:
                raise ValueError(f"prices: {at} {ticker} sem preço nem proxy único conhecido na data")
            p = links[0]
            source = field(p, "proxy")
            factor = number(p, "ratio", lo=1e-12)
            r = prices.get((at, source))
            if r is None:
                raise ValueError(f"prices: {at} {source} sem preço do proxy")
            proxy_log[(at, ticker)] = dict(date=at.isoformat(), ticker=ticker, proxy=source, ratio=factor,
                                           known=p["known"], source=field(p, "source"))
        return number(r, "close", lo=1e-12) * factor, number(r, "dividend", 0) * factor

    allocations = defaultdict(dict)
    for r in rows(data, "policy", required=True):
        at = day(r, "date")
        if at not in sessions or day(r, "known") > at:
            raise ValueError("policy: data fora de sessions ou peso conhecido (known) só depois do rebalanceamento")
        unique(allocations[at], field(r, "ticker"), number(r, "weight", lo=0, hi=1))
    if any(math.fsum(w.values()) > 1 + 1e-10 for w in allocations.values()):
        raise ValueError("policy: pesos somam mais de 100% numa data")
    orders = defaultdict(list)
    ids = {}
    for r in rows(data, "orders", required=True):
        ticker = field(r, "ticker")
        unique(ids, field(r, "id"), r)
        decision, fill = day(r, "decision"), day(r, "fill")
        if decision not in sessions or fill not in sessions or fill < decision:
            raise ValueError("orders: decision e fill devem ser sessões, com fill igual ou posterior")
        target = number(r, "qty")
        executed = number(r, "filled_qty", target)
        if not target or executed * target < 0 or abs(executed) > abs(target):
            raise ValueError("filled_qty: incompatível com qty (sinal ou tamanho)")
        orders[decision].append(("ideal", ticker, target, number(r, "decision_price", lo=1e-12), 0))
        px = number(r, "fill_price", lo=1e-12)
        orders[fill].append(("delayed", ticker, target, px, 0))
        orders[fill].append(("gross", ticker, executed, px, 0))
        orders[fill].append(("actual", ticker, executed, px, number(r, "fees", 0, lo=0)))

    books = ("policy", "ideal", "delayed", "gross", "actual")
    positions = {b: defaultdict(float) for b in books}
    cash, income, carry, fees = (dict.fromkeys(books, 0.0) for _ in range(4))
    snapshots, end_positions = [], []
    net = 0
    for at, rec in sorted(sessions.items()):
        flow = number(rec, "flow", 0, lo=-1e15, hi=1e15)
        net += flow
        cash_rate = number(rec, "cash_return", 0, lo=-1, hi=1)
        for b in books:
            interest = cash[b] * cash_rate
            div = math.fsum(q * quote(at, t)[1] for t, q in positions[b].items() if q)
            carry[b] += interest
            income[b] += div
            cash[b] += flow + div + interest
        if at in allocations:
            total = cash["policy"] + math.fsum(q * quote(at, t)[0] for t, q in positions["policy"].items() if q)
            positions["policy"] = defaultdict(float, {t: total * w / quote(at, t)[0] for t, w in allocations[at].items()})
            cash["policy"] = total * (1 - math.fsum(allocations[at].values()))
        for book, ticker, qty, px, fee in orders.get(at, []):
            cash[book] -= qty * px + fee
            positions[book][ticker] += qty
            fees[book] += fee
        values = {}
        for b in books:
            values[b] = cash[b] + math.fsum(q * quote(at, t)[0] for t, q in positions[b].items() if q)
        snapshots.append(dict(date=at.isoformat(), **values, net_flows=net, cash_actual=cash["actual"],
                              cash_policy=cash["policy"], cash_ideal=cash["ideal"],
                              borrowed_cash=any(x < -1e-7 for x in cash.values())))
    for b in books:
        end_positions.append(dict(book=b, value=values[b], cash=cash[b], stock=values[b] - cash[b],
                                  dividends=income[b], carry=carry[b], fees=fees[b]))
    attribution = []
    for name, before, after in zip(("alocação", "atraso/preço", "quantidade/caixa", "custos"), books, books[1:]):
        diff = values[after] - values[before]
        dividend = income[after] - income[before]
        interest = carry[after] - carry[before]
        expenses = fees[before] - fees[after]
        attribution.append(dict(effect=name, total=diff, dividends=dividend, cash_carry=interest,
                                expenses=expenses, price_effect=diff - dividend - interest - expenses))
    delta = values["actual"] - values["policy"]
    return {"currency": field(data, "currency"), "difference": delta,
            "residual": delta - math.fsum(r["total"] for r in attribution),
            "attribution": attribution, "books": end_positions, "history": snapshots,
            "proxies_used": list(proxy_log.values()),
            "interpretation": "Ponte sequencial em moeda. Dividendos e juros já integram os efeitos. "
                              "Caixa negativo usa a taxa de caixa informada. Quantidades fracionárias na política."}


def fund_pressure(data):
    """Value-weighted fund DAG. Direct redemption rates apply only to units not held by other modeled funds."""
    cutoff = day(data, "asof")
    funds, assets, adv = {}, defaultdict(dict), {}
    for r in rows(data, "funds", required=True):
        name = field(r, "fund")
        known, at = day(r, "known"), day(r, "date")
        if at > known or known > cutoff:
            raise ValueError(f"funds: {name} com known antes de date ou depois de asof")
        nav = number(r, "nav", lo=1e-9)
        cash = number(r, "cash", lo=0, hi=nav) if r.get("cash") not in ("", None) else None
        unique(funds, name, dict(fund=name, nav=nav, cash=cash, date=at.isoformat(), known=known.isoformat(),
                                age_days=(cutoff - at).days, redemption=number(r, "redemption", lo=0, hi=1)))
    for r in rows(data, "volume"):
        if day(r, "known") <= cutoff:
            unique(adv, field(r, "asset"), number(r, "adv", lo=0))
    parents = {f: set() for f in funds}
    held = defaultdict(float)
    for r in rows(data, "holdings", required=True):
        name, asset = field(r, "fund"), field(r, "asset")
        if name not in funds:
            raise ValueError(f"holdings: fundo {name} sem linha em funds")
        if r.get("known") and day(r, "known") > cutoff:
            raise ValueError(f"holdings: posição em {asset} conhecida depois de asof")
        value = number(r, "value", lo=0)
        nested = flag(r, "is_fund")
        if nested:
            if asset not in funds:
                raise ValueError(f"holdings: fundo investido {asset} sem linha em funds")
            parents[asset].add(name)
            held[asset] += value
        if not nested and asset in funds:
            raise ValueError("is_fund: cota de fundo modelado deve ser marcada com is_fund")
        unique(assets[name], asset, (value, nested, flag(r, "inferred")))
    for name, f in funds.items():
        invested = math.fsum(v[0] for v in assets[name].values())
        nav = f["nav"]
        tol = max(0.01, nav * 1e-9)
        if held[name] > nav + tol or invested + (f["cash"] or 0) > nav + tol:
            raise ValueError(f"holdings: posições de {name} excedem o PL")
        f.update(outside_nav=max(0, nav - held[name]), investments=invested,
                 unmapped=max(0, nav - invested - (f["cash"] or 0)))
    try:
        order = list(TopologicalSorter(parents).static_order())
    except CycleError as exc:
        raise ValueError("holdings: ciclo de cotas entre fundos") from exc
    totals = defaultdict(lambda: defaultdict(float))
    audit = []
    dates = defaultdict(set)
    for mode in ("proportional", "cash_first"):
        transmitted, dated = defaultdict(float), defaultdict(set)
        for name in order:
            f = funds[name]
            request = min(f["nav"], f["outside_nav"] * f["redemption"] + transmitted[name])
            # Unknown cash: bounding assumption that all remaining unidentified assets can be used first.
            liquid = f["cash"] if f["cash"] is not None else f["unmapped"]
            if mode == "proportional":
                ratio = request / f["nav"]
            else:
                ratio = max(0, request - liquid) / (f["nav"] - liquid) if f["nav"] > liquid else 0
            audit.append(dict(scenario=mode, fund=name, redeemed=request, from_funds=transmitted[name],
                              sale_fraction=ratio, assumed_max_cash=f["cash"] is None,
                              cash_used=min(liquid, request) if mode == "cash_first" else
                              (f["cash"] * ratio if f["cash"] is not None else None)))
            for asset, (value, nested, inferred) in assets[name].items():
                if nested:
                    transmitted[asset] += value * ratio
                    if value * ratio > 0:
                        dated[asset].update(dated[name] | {f["date"]})
                else:
                    totals[asset][mode] += value * ratio
                    totals[asset][mode + ("_inferred" if inferred else "_published")] += value * ratio
                    if value * ratio > 0:
                        # The look-through inherits the oldest portfolio date on the path to the asset.
                        dates[asset].update(dated[name] | {f["date"]})
    result = []
    for ticker, v in sorted(totals.items()):
        liquidity = adv.get(ticker)
        low, high = v["cash_first"], v["proportional"]
        oldest = min(dates[ticker]) if dates[ticker] else None
        result.append(dict(asset=ticker, cash_first=low, proportional=high,
                           published_sales=v["proportional_published"], inferred_sales=v["proportional_inferred"],
                           published_cash_first=v["cash_first_published"], inferred_cash_first=v["cash_first_inferred"],
                           adv=liquidity, low_days=low / liquidity if liquidity else None,
                           high_days=high / liquidity if liquidity else None,
                           oldest_position=oldest,
                           lag_days=(cutoff - date.fromisoformat(oldest)).days if oldest else None))
    return {"pressure": result, "funds": list(funds.values()), "transmission": audit,
            "interpretation": "Banda entre cash_first (fundo usa caixa antes de vender) e proportional (vende tudo na "
                              "mesma proporção). Resgate aplicado só ao PL externo; cotas são repassadas ao fundo "
                              "investido, sem dupla contagem. Caixa desconhecido usa o máximo não mapeado. lag_days é a "
                              "idade da carteira mais antiga usada. Valores e volume na mesma moeda. Cenários, não projeções."}
