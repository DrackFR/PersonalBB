"""Capital-constrained fills and event-sourced linear spot/perpetual P&L."""

from __future__ import annotations

import math
from datetime import datetime
from collections import defaultdict

from .lab_market_inputs import check_symbol, choice, flag, iso, label, num, records, when


def capacity(data: dict) -> dict:
    """One dated rebalance per call. Forward returns are used only after the fills are fixed."""
    at = when(data, "as_of")
    days = num(data, "hold_days", positive=True, hi=3650)
    participation = num(data, "participation", lo=0, hi=1)
    max_age = num(data, "max_age_days", 1, lo=0, hi=365)
    gross_cap = num(data, "gross_limit", 2, positive=True, hi=100)
    cost = num(data, "cost_bps", lo=0, hi=10000)
    impact = num(data, "impact_bps", lo=0, hi=10000)
    strict = flag(data, "strict", True)
    names, universe = set(), []
    for r in records(data, "assets", limit=2000):
        sym = label(r, "symbol").upper()
        if sym in names:
            raise ValueError(f"assets.symbol: {sym} repetido. Consolide os lotes do mesmo instrumento.")
        names.add(sym)
        price = num(r, "price", positive=True)
        adv = num(r, "volume", lo=0)
        observed = when(r, "known_at")
        if not 0 <= (at - observed).total_seconds() <= max_age * 86400:
            raise ValueError(f"assets.known_at: {sym} com preço ou volume posterior ao corte ou vencido.")
        wt = num(r, "target_weight", lo=-100, hi=100)
        prev = num(r, "prior_weight", 0, lo=-100, hi=100)
        lot = num(r, "lot", 1, positive=True)
        available = rate = 0.0
        status = "long_only"
        if min(prev, wt) < 0:
            verified = (all(r.get(k) not in (None, "") for k in
                            ("borrow_at", "borrow_source", "borrow_qty", "borrow_annual"))
                        and 0 <= (at - when(r, "borrow_at")).total_seconds() <= max_age * 86400)
            if verified:
                label(r, "borrow_source")
                available = num(r, "borrow_qty", lo=0)
                rate = num(r, "borrow_annual", lo=0, hi=100)
                status = "verified" if available > 0 else "unavailable"
            elif strict:
                status = "excluded"
            else:
                available = num(r, "assumed_borrow_qty", lo=0)
                rate = num(r, "assumed_borrow_annual", lo=0, hi=100)
                status = "assumed"
        universe.append((sym, price, adv, wt, prev, lot, available, rate, status,
                         num(r, "forward_return", lo=-1, hi=1000)))
    if max(sum(abs(u[k]) for u in universe) for k in (3, 4)) > gross_cap + 1e-10:
        raise ValueError("A exposição bruta inicial ou desejada excede o limite.")
    scenarios, details = [], []
    cases = records(data, "scenarios", limit=100)
    if len(cases) * len(universe) > 20000:
        raise ValueError("Reduza a matriz de cenários para até 20 mil linhas.")
    for i, sc in enumerate(cases, 1):
        capital = num(sc, "capital", positive=True)
        liquidity = num(sc, "volume_factor", 1, lo=0, hi=100)
        cost_factor = num(sc, "cost_factor", 1, lo=0, hi=100)
        borrowed = gross = executed = demand = carry = friction = before_cost = theoretical = 0.0
        count = 0
        for sym, price, adv, wt, prev, lot, available, rate, status, ret in universe:
            initial = math.trunc(prev * capital / (price * lot)) * lot
            target = math.trunc(wt * capital / (price * lot)) * lot
            vol = adv * liquidity
            borrow_limit = math.floor(available / lot) * lot
            if -initial > borrow_limit:
                raise ValueError(f"assets.prior_weight: {sym} vendido sem aluguel verificável que cubra o saldo.")
            wanted = target - initial
            eligible_delta = max(target, -borrow_limit) - initial
            max_fill = math.floor(vol * participation / lot) * lot
            fill = max(-max_fill, min(eligible_delta, max_fill))
            end_qty = initial + fill
            traded = abs(fill) * price
            rate_traded = abs(fill) / vol if vol else 0.0
            trading_cost = traded * (cost + impact * math.sqrt(rate_traded)) * cost_factor / 10000
            borrow_cash = max(-end_qty, 0) * price * rate * days / 365
            executed += traded
            demand += abs(wanted) * price
            gross += abs(end_qty) * price
            borrowed += max(0, -end_qty) * price
            carry += borrow_cash
            friction += trading_cost
            before_cost += end_qty * price * ret
            theoretical += wt * capital * ret
            count += abs(fill - wanted) > 1e-10
            details.append({"case": i, "symbol": sym, "initial": initial, "target": target,
                            "executed_delta": fill, "unfilled_delta": wanted - fill, "final": end_qty,
                            "participation": rate_traded, "borrow": status, "borrow_cost": borrow_cash,
                            "trading_cost": trading_cost, "pnl": end_qty * price * ret - borrow_cash - trading_cost})
        # Partial unwinds can push the final gross above the cap even if both endpoints fit.
        within_limit = gross <= gross_cap * capital + 1e-8
        net = (before_cost - carry - friction) / capital
        # Cost sensitivity: does the sign of the net result depend on the trading-cost assumption?
        free = (before_cost - carry) / capital
        doubled = (before_cost - carry - 2 * friction) / capital
        sensitive = within_limit and (free > 0) != (doubled > 0)
        scenarios.append({"case": i, "capital": capital, "volume_factor": liquidity, "cost_factor": cost_factor,
                          "gross_exposure": gross / capital, "short_exposure": borrowed / capital,
                          "turnover": executed / capital, "fill_rate": executed / demand if demand else None,
                          "incomplete": count, "target_return": theoretical / capital,
                          "filled_gross_return": before_cost / capital, "trading_cost": friction,
                          "borrow_cost": carry, "net_return": net if within_limit else None,
                          "net_return_zero_cost": free if within_limit else None,
                          "net_return_double_cost": doubled if within_limit else None,
                          "cost_sensitive": sensitive, "within_limit": within_limit,
                          "break_even_extra_bps": net * capital / executed * 10000 if executed and within_limit else None})
    profitable = [s["capital"] for s in scenarios if s["net_return"] is not None and s["net_return"] > 0]
    sensitive = [s["capital"] for s in scenarios if s["cost_sensitive"]]
    excluded = sorted({d["symbol"] for d in details if d["borrow"] == "excluded"})
    assumed = sorted({d["symbol"] for d in details if d["borrow"] == "assumed"})
    return {"as_of": iso(at), "strict": strict, "largest_positive_case": max(profitable, default=None),
            "cost_sensitive_from": min(sensitive, default=None), "cost_sensitive_to": max(sensitive, default=None),
            "excluded_shorts": ", ".join(excluded), "assumed_borrow": ", ".join(assumed),
            "scenarios": scenarios, "positions": details,
            "interpretation": "Cada cenário refaz as ordens com lote, teto de participação e aluguel verificado. "
                              "cost_sensitive marca o capital em que o sinal do resultado líquido muda entre custo "
                              "de negociação zero e o dobro do informado; cost_sensitive_from e _to delimitam essa "
                              "faixa entre os cenários testados. Vendas sem aluguel com fonte, data e quantidade "
                              "ficam fora no modo estrito.",
            "notice": "Um rebalanceamento por corte. Posição inicial já marcada pelos pesos. Giro bruto, aluguel "
                      "simples em 365 dias, impacto proporcional à raiz da participação. O retorno futuro serve "
                      "apenas para avaliação. O maior caso positivo testado não garante capacidade futura."}


def basis(data: dict) -> dict:
    """Cash-settled, linear contracts only; positive quantity buys, settled cash is signed to the account.

    For each leg, at fill j, execution = delta-position * (mark_j - fill_j).
    On each mark update, the old position earns position * delta-mark. This telescopes to
    final marked value less signed fill cash independently of execution and funding timing.
    """
    symbol = label(data, "symbol")
    currency = label(data, "currency")
    choice(data, "contract_type", ("linear",), "linear")
    collateral = num(data, "collateral", positive=True)
    multiplier = num(data, "multiplier", 1, positive=True)
    margin_rate = num(data, "margin_rate", lo=0, hi=1)
    max_age = num(data, "max_mark_age_seconds", 120, lo=0)
    end = when(data, "as_of")
    venues = {leg: label(data, leg + "_venue") for leg in ("spot", "future")}
    qty = dict.fromkeys(venues, 0.0)
    marks, last, down = {}, {}, set()
    movement = dict.fromkeys(venues, 0.0)
    execution = dict.fromkeys(venues, 0.0)
    cash = defaultdict(float)
    funding = fees = other = principal = 0.0
    results, ignored = [], []
    seen = set()
    index = None
    index_time = None
    interruptions = 0
    min_buffer = None
    first_shortfall = None

    def snapshot(ts):
        stale = [leg for leg in venues if qty[leg] and
                 (leg in down or (ts - last[leg]).total_seconds() > max_age)]
        marked = sum(qty[k] * marks.get(k, 0) for k in venues)
        pnl = marked - principal + funding + other - fees
        margin = abs(qty["future"]) * marks.get("future", 0) * margin_rate
        free = collateral - qty["spot"] * marks.get("spot", 0) + pnl - margin
        basis_px = None
        if all(k in marks and k not in down and (ts - last[k]).total_seconds() <= max_age for k in venues):
            basis_px = marks["future"] - marks["spot"]
        return {"time": iso(ts), "spot_qty": qty["spot"], "future_base_qty": qty["future"],
                "open_delta": qty["spot"] + qty["future"], "basis": basis_px,
                "index": index if index_time and (ts - index_time).total_seconds() <= max_age else None,
                "funding_settled": funding, "fees": fees, "other_cash": other, "stale_legs": ", ".join(stale),
                "margin_required": margin if "future" not in stale else None,
                "free_collateral": free if not stale else None, "net_pnl": pnl if not stale else None}

    for row in sorted(records(data, "events"), key=when):
        ts = when(row)
        if ts > end:
            break
        kind = choice(row, "type", ("mark", "fill", "funding", "cash", "halt", "resume"))
        leg = choice(row, "leg", ("spot", "future"))
        venue = venues[leg]
        check_symbol({"symbol": symbol, "currency": currency, "venue": venue}, row)
        if kind == "funding" and str(row.get("status", "")).strip().lower() in ("forecast", "predicted",
                                                                                "estimated", "prevista"):
            ignored.append({"time": iso(ts), "id": label(row, "id"), "reason": "forecast"})
            continue
        if kind in ("cash", "fill", "funding"):
            token = (leg, kind, label(row, "id"))
            if token in seen:
                raise ValueError("events.id: evento repetido na mesma ponta e categoria.")
            seen.add(token)
        if kind in ("halt", "resume"):
            if kind == "halt":
                interruptions += 1
                down.add(leg)
            else:
                down.discard(leg)
                # No valid mark after reopening until a new one arrives.
                if leg in last:
                    last[leg] = datetime.min.replace(tzinfo=ts.tzinfo)
        elif kind == "mark":
            if leg in down:
                raise ValueError("events.mark: marcação recebida durante interrupção da ponta.")
            px = num(row, "mark", positive=True)
            if leg in marks:
                movement[leg] += qty[leg] * (px - marks[leg])
            marks[leg] = px
            last[leg] = ts
            if row.get("index") not in ("", None):
                index, index_time = num(row, "index", positive=True), ts
        elif kind == "fill":
            if leg in down or leg not in last or (ts - last[leg]).total_seconds() > max_age:
                raise ValueError("events.time: execução sem marcação recente e válida da ponta.")
            price = num(row, "price", positive=True)
            amount = num(row, "qty") * (multiplier if leg == "future" else 1)
            if not amount or (leg == "spot" and qty[leg] + amount < -1e-10):
                raise ValueError("events.qty: quantidade nula ou venda descoberta no mercado à vista.")
            fee = num(row, "fee", lo=0)
            execution[leg] += amount * (marks[leg] - price)
            qty[leg] += amount
            if abs(qty[leg]) < 1e-12:
                qty[leg] = 0.0
            fees += fee
            principal += amount * price
            cash[leg] -= fee
        elif kind == "funding":
            if leg != "future":
                raise ValueError("events.leg: funding só existe na ponta future.")
            choice(row, "status", ("settled",))
            paid = num(row, "amount")
            cash[leg] += paid
            funding += paid
        elif kind == "cash":
            amount = num(row, "amount")
            cash[leg] += amount
            other += amount
        state = snapshot(ts)
        if state["free_collateral"] is not None:
            val = state["free_collateral"]
            min_buffer = val if min_buffer is None else min(min_buffer, val)
            if val < 0 and first_shortfall is None:
                first_shortfall = iso(ts)
        results.append({**state, "venue": venue, "leg": leg, "type": kind, "event_id": row.get("id"),
                        "mark": marks.get(leg), "interrupted": bool(down)})
    if not results:
        raise ValueError("Não há eventos realizados antes do corte.")
    final = snapshot(end)
    pnl = final["net_pnl"]
    attribution = [{"leg": k, "venue": v, "marked_move": movement[k], "execution": execution[k],
                    "cash_less_fees": cash[k], "pnl_at_last_mark": movement[k] + execution[k] + cash[k]}
                   for k, v in venues.items()]
    if final["free_collateral"] is not None and final["free_collateral"] < 0 and first_shortfall is None:
        first_shortfall = iso(end)
    # Components of the net P&L: marked move of both legs (basis and any open delta), execution versus mark,
    # settled funding, other cash and fees. They add up to net_pnl when both legs have valid marks.
    move = sum(movement.values())
    exe = sum(execution.values())
    parts = move + exe + funding + other - fees
    return {"symbol": symbol, "currency": currency, "calendar": "24/7 UTC", **final,
            "basis_and_delta_pnl": move, "execution_vs_mark": exe,
            "return_on_collateral": pnl / collateral if pnl is not None else None,
            "reconciliation": pnl - parts if pnl is not None else None,
            "minimum_free_collateral": min_buffer, "margin_shortfall": first_shortfall is not None,
            "first_shortfall_at": first_shortfall, "interruptions": interruptions,
            "attribution": attribution, "ledger": results, "ignored": ignored,
            "interpretation": "net_pnl = basis_and_delta_pnl + execution_vs_mark + funding_settled + other_cash "
                              "- fees; reconciliation mostra a diferença. Funding previsto aparece só em ignored e "
                              "nunca entra no resultado. Com uma ponta suspensa ou sem marca recente, o resultado "
                              "aberto fica vazio até nova marcação. margin_shortfall indica colateral livre negativo.",
            "notice": "Contratos lineares em uma moeda. Funding entra pelo caixa confirmado, inclusive em pausas. "
                      "Margem por taxa fixa sobre a marca, colateral consolidado sem simular liquidações ou "
                      "transferências entre plataformas. A ponta interrompida ou vencida bloqueia o resultado aberto."}
