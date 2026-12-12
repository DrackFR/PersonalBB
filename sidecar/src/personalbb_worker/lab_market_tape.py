"""Event-time / receipt-time replay and decision-to-fill attribution. Never sends orders."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from math import isfinite

from . import orderbook
from .lab_market_inputs import check_symbol, choice, flag, integer, iso, label, num, records, when

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _stamp(ms):
    # Epoch arithmetic, not fromtimestamp: that raises OSError for pre-1970 times on Windows.
    try:
        return iso(_EPOCH + timedelta(milliseconds=ms))
    except (OverflowError, TypeError, ValueError):
        raise ValueError("time: horário de origem fora do intervalo aceito.") from None


def _positive(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and isfinite(x) and x > 0


def _now():
    return iso(datetime.now(timezone.utc))


def capture(payload: dict) -> dict:
    """Explicit, opt-in local adapter. Caller persists only the data returned here.

    Only explicit perpetual IDs can use Hyperliquid. Never reinterpret an unavailable B3
    symbol as a crypto contract. MT5 book time is local acquisition time, not exchange time.
    """
    from . import mt5feed

    if payload.get("retention_confirmed") is not True:
        raise ValueError("Confirme que a fonte permite a gravação local antes de capturar.")
    symbol = label(payload, "symbol").upper()
    if not re.fullmatch(r"[A-Z0-9._-]{1,40}", symbol):
        raise ValueError("Símbolo inválido.")
    depth = integer(payload, "depth", 5, hi=20)
    limit = integer(payload, "limit", 40, hi=500)
    mt5 = not (orderbook.is_fixture(symbol) or symbol.endswith(".PERP"))
    if mt5:
        if not mt5feed.serves(symbol):
            raise ValueError("MT5 indisponível para esse símbolo. Para perpétuos, informe o sufixo .PERP.")
        book = mt5feed.book(symbol, depth, strict=True)
        read_book = _now()
        tape = mt5feed.tas(symbol, limit, strict=True)
    else:
        book = orderbook.dom(symbol, depth)
        read_book = _now()
        tape = orderbook.tas(symbol, limit)
    read_tape = _now()
    if not isinstance(book, dict) or not isinstance(tape, dict):
        raise ValueError("A fonte não devolveu livro e fita. Nada foi gravado.")
    # A failed or stale read is reported as such, never as a contract change, and never patched over.
    if any(r.get("stale") or r.get("error") for r in (book, tape)):
        raise ValueError("Fonte em cache vencido ou com falha. Registre a lacuna antes de retomar.")
    if (book.get("venue"), book.get("coin")) != (tape.get("venue"), tape.get("coin")) or not book.get("venue"):
        raise ValueError("O contrato mudou durante a captura. Faça uma nova captura.")
    sides = {side: book.get(side) if isinstance(book.get(side), list) else [] for side in ("bids", "asks")}
    trades = tape.get("trades") if isinstance(tape.get("trades"), list) else []
    source = "MT5" if mt5 else str(book.get("source") or "Hyperliquid")
    resolved = book.get("coin") or symbol
    common = {"symbol": symbol, "venue": book["venue"], "instrument": resolved}
    stamp = book.get("time") if _positive(book.get("time")) else None
    kept = {side: [{"px": lv["px"], "sz": lv["sz"]} for lv in levels[:depth]
                   if isinstance(lv, dict) and _positive(lv.get("px")) and _positive(lv.get("sz"))]
            for side, levels in sides.items()}
    events = [{**common, "type": "book", "received_at": read_book,
               # MT5 book time is local acquisition time: never presented as exchange time.
               "time": None if mt5 or stamp is None else _stamp(stamp),
               "sampled_at": _stamp(stamp) if stamp is not None else None, **kept,
               "omitted_levels": sum(min(len(v), depth) for v in sides.values()) - sum(map(len, kept.values()))}]
    # MT5 has no trade ID. Preserve repeated identical prints using multiplicity within a poll.
    occurrences = Counter()
    dropped = 0
    for tr in reversed(trades[:limit]):
        if not (isinstance(tr, dict) and _positive(tr.get("time")) and _positive(tr.get("px"))
                and _positive(tr.get("sz"))):
            dropped += 1
            continue
        side = tr.get("side") if tr.get("side") in ("buy", "sell") else "unknown"
        key = (tr["time"], tr["px"], tr["sz"], side)
        occurrences[key] += 1
        tid = tr.get("tid")
        events.append({**common, "type": "trade", "time": _stamp(tr["time"]),
                       "received_at": read_tape, "price": tr["px"], "qty": tr["sz"],
                       "side": side, "gap_before": bool(tr.get("gap_before")),
                       "trade_id": str(tid) if tid is not None else f"{key}:{occurrences[key]}",
                       "inferred_id": tid is None})
    return {**common, "source": source, "fixture": bool(book.get("fixture")), "events": events,
            "malformed_trades": dropped, "gap_seconds": 10, "bucket_minutes": 1}


def _levels(r, side):
    if side in r:
        levels = records(r, side, optional=True, limit=200)
    else:
        prefix = side[:-1]
        if r.get(prefix) in (None, ""):
            return []
        return [{"px": num(r, prefix, positive=True), "sz": num(r, prefix + "_qty", positive=True)}]
    out = sorted([{"px": num(lv, "px", positive=True), "sz": num(lv, "sz", positive=True)}
                  for lv in levels], key=lambda lv: lv["px"], reverse=side == "bids")
    if len({lv["px"] for lv in out}) != len(out):
        raise ValueError(f"{side}: nível de preço repetido no mesmo livro.")
    return out


def _partial_buckets(buckets, gaps, step):
    """Mark volume buckets (by source time) that overlap a capture gap (by receipt time).

    Gaps are merged into a sorted disjoint union first, so one forward sweep is exact.
    """
    union = []
    for lo, hi in sorted(gaps):
        if union and lo <= union[-1][1]:
            union[-1][1] = max(union[-1][1], hi)
        else:
            union.append([lo, hi])
    span = timedelta(minutes=step)
    j = 0
    for row in buckets:
        lo = datetime.fromisoformat(row["bucket_utc"].replace("Z", "+00:00"))
        while j < len(union) and union[j][1] < lo:
            j += 1
        row["partial"] = j < len(union) and union[j][0] < lo + span


def replay(data: dict) -> dict:
    """Replay the actual observations in local receipt order; unknown timestamps stay unknown."""
    symbol, venue = label(data, "symbol"), label(data, "venue")
    max_gap = num(data, "gap_seconds", 10, positive=True)
    step = integer(data, "bucket_minutes", 1, hi=1440)
    end = when(data, "as_of") if data.get("as_of") else None
    start = when(data, "from_time") if data.get("from_time") else None
    if start and end and start > end:
        raise ValueError("from_time posterior ao corte.")
    observed = []
    for r in records(data, "events"):
        received = when(r, "received_at")
        if (end is None or received <= end) and (start is None or received >= start):
            check_symbol(data, r)
            observed.append((received, r))
    if not observed:
        raise ValueError("Nenhuma observação disponível no intervalo.")
    ordered = sorted(observed, key=lambda e: e[0])
    frames, levels, issues, trades, volume = [], [], [], {}, defaultdict(lambda: [0.0, 0])
    gaps = []
    phase, last_book, previous, last_seq, open_gap = "unknown", None, None, None, None
    sequence_complete = True
    inferred = duplicated = unidentified = interruptions = 0
    instrument = None
    for received, r in ordered:
        kind = choice(r, "type", ("book", "trade", "auction", "halt", "resume", "disconnect", "gap"))
        origin = when(r) if r.get("time") else None
        resolved = label(r, "instrument", symbol)
        if instrument is not None and instrument != resolved:
            raise ValueError("instrument: o contrato resolvido mudou. Separe os trechos antes do replay.")
        instrument = resolved
        stamp = iso(received)
        breaks, warnings = [], []
        seq = integer(r, "seq", lo=0, hi=10**15) if r.get("seq") not in (None, "") else None
        row = {"received_at": stamp, "time": iso(origin) if origin else None,
               "type": kind, "seq": seq, "latency_ms": None}
        if origin:
            lag = (received - origin).total_seconds() * 1000
            row["latency_ms"] = lag
            if lag < 0:
                # A clock warning, not a data gap: the observation itself is still valid.
                warnings.append("relógio de origem à frente da recepção")
        if kind == "trade":
            if not origin:
                raise ValueError("time: um negócio precisa de horário de origem.")
            price, qty = num(r, "price", positive=True), num(r, "qty", positive=True)
            side = choice(r, "side", ("buy", "sell", "unknown"), "unknown")
            tid = r.get("trade_id")
            if tid not in (None, ""):
                key = (origin.date(), str(tid))
                signature = (origin, price, qty, side)
                if key in trades:
                    if trades[key] != signature:
                        raise ValueError("trade_id: o mesmo identificador de negócio tem dados divergentes.")
                    duplicated += 1
                    continue
                trades[key] = signature
                inferred += int(flag(r, "inferred_id"))
            else:
                unidentified += 1
            bucket = int(origin.timestamp() // (60 * step)) * 60 * step
            cell = volume[_stamp(bucket * 1000)]
            cell[0] += qty
            cell[1] += 1
            row.update(price=price, qty=qty, side=side)
        if open_gap is not None:
            gaps.append((open_gap, received))
            open_gap = None
        if previous and (received - previous).total_seconds() > max_gap:
            breaks.append("intervalo sem captura")
            gaps.append((previous, received))
        if flag(r, "gap_before"):
            breaks.append("lacuna informada pela fonte")
            gaps.append((previous or received, received))
        if seq is None:
            sequence_complete = False
        elif last_seq is not None and seq != last_seq + 1:
            breaks.append("quebra de sequência")
            sequence_complete = False
        last_seq = seq
        previous = received
        if kind in ("gap", "disconnect"):
            breaks.append("interrupção da fonte")
            phase = "unknown"
            interruptions += 1
            open_gap = received
        if breaks:
            # Nothing observed before a break is carried across it.
            last_book = None
        if breaks or warnings:
            issues.append({"received_at": stamp, "issue": ", ".join(breaks + warnings),
                           "breaks_continuity": bool(breaks)})
        if kind in ("halt", "auction", "resume"):
            phase = "open" if kind == "resume" else kind
            last_book = None
        if kind == "book":
            view = orderbook.book_view({k: _levels(r, k) for k in ("bids", "asks")}, depth=200)
            last_book = {k: view[k] for k in ("best_bid", "best_ask", "spread", "spread_bps", "imbalance",
                                              "bid_total", "ask_total", "crossed")}
            last_book["book_received_at"] = stamp
            last_book["sampled_at"] = iso(when(r, "sampled_at")) if r.get("sampled_at") else None
            last_book["_at"] = received
            for side in ("bids", "asks"):
                for i, lv in enumerate(view[side], 1):
                    levels.append({"frame": len(frames) + 1, "side": side, "level": i, "price": lv["px"],
                                   "qty": lv["sz"], "cum_qty": lv["cum"]})
            if len(levels) > 30_000:
                raise ValueError("events: mais de 30 mil níveis no intervalo. Selecione um trecho menor.")
        row.update(phase=phase, gap=bool(breaks), book_observed=kind == "book",
                   book_basis="observado" if kind == "book" else "último observado" if last_book else None)
        if last_book:
            row.update({k: v for k, v in last_book.items() if k != "_at"})
            row["book_age_ms"] = (received - last_book["_at"]).total_seconds() * 1000
            if phase in ("auction", "halt"):
                # Auction or halted books are not a continuous market: no spread or imbalance conclusions.
                row.update(spread=None, spread_bps=None, imbalance=None)
        frames.append(row)
    if open_gap is not None:
        gaps.append((open_gap, datetime.max.replace(tzinfo=timezone.utc)))
    cum = 0
    buckets = []
    for bucket, (qty, count) in sorted(volume.items()):
        cum += qty
        buckets.append({"bucket_utc": bucket, "volume": qty, "trades": count, "cumulative": cum})
    _partial_buckets(buckets, gaps, step)
    total = cum or None
    for row in buckets:
        row["share"] = row["cumulative"] / total if total else None
    breaks = sum(x["breaks_continuity"] for x in issues)
    return {"symbol": symbol, "venue": venue, "instrument": instrument, "fixture": flag(data, "fixture"),
            "source": data.get("source") or "import", "events_used": len(frames),
            "continuity_breaks": breaks, "interruptions": interruptions,
            "partial_buckets": sum(b["partial"] for b in buckets),
            "duplicates_removed": duplicated, "inferred_ids": inferred, "trades_without_id": unidentified,
            "continuous_sequence": sequence_complete and not breaks, "queue_observable": False,
            "queue_position": None,
            "queue_reason": "Fotografias agregadas por nível não identificam ordens, fila nem cancelamentos."
                            + ("" if sequence_complete else " Faltam números de sequência contínuos."),
            "replay": frames, "depth": levels, "volume": buckets, "gaps": issues,
            "interpretation": "Linhas com book_basis 'observado' vêm de uma fotografia do livro. 'Último "
                              "observado' repete a fotografia anterior, com sua idade em book_age_ms. Depois de "
                              "lacuna, desconexão, leilão ou suspensão nada é carregado até um novo livro. Em "
                              "leilão ou suspensão não há spread nem desequilíbrio. Baldes de volume com partial "
                              "podem estar incompletos.",
            "notice": "Instantâneos agregados. Fila e cancelamentos individuais não são identificáveis. O pregão "
                      "só muda de fase quando há evento explícito. Volume por hora da origem, lacunas por hora "
                      "de recepção. Sem ID da fonte, a deduplicação é aproximada."}


def execution(data: dict) -> dict:
    """Signed costs in quote currency. Positive means worse execution on either side."""
    symbol = label(data, "symbol")
    side = choice(data, "side", ("buy", "sell"))
    sign = 1 if side == "buy" else -1
    currency = label(data, "currency")
    qty = num(data, "quantity", positive=True)
    mult = num(data, "multiplier", 1, positive=True)
    begin, arrival, end = (when(data, k) for k in ("decision_at", "arrival_at", "end_at"))
    if not begin <= arrival <= end:
        raise ValueError("decision_at, arrival_at, end_at: a decisão vem antes da chegada e do encerramento.")
    decision, arrival_price, end_price = (num(data, k, positive=True) for k in
                                          ("decision_price", "arrival_price", "end_price"))
    mode = choice(data, "mode", ("actual", "simulated"), "actual")
    max_age = num(data, "max_quote_age_ms", 1000, lo=0)
    seen = set()
    fills = []
    done = notional = spread = slippage = 0.0
    fees = num(data, "order_fee", 0, lo=0)
    for row in sorted(records(data, "fills", optional=True), key=when):
        check_symbol(data, row)
        ts = when(row)
        if ts < begin:
            raise ValueError("fills.time: execução anterior à decisão (sinal).")
        if not arrival <= ts <= end:
            raise ValueError("fills.time: execução fora do intervalo entre chegada e encerramento.")
        if row.get("id") not in (None, ""):
            fill_id = str(row["id"])
            if fill_id in seen:
                raise ValueError("fills.id: execução repetida.")
            seen.add(fill_id)
        n = num(row, "qty", positive=True)
        if done + n > qty * (1 + 1e-12):
            raise ValueError("fills.qty: quantidade executada excede a ordem.")
        if row.get("side") and choice(row, "side", ("buy", "sell")) != side:
            raise ValueError("fills.side: lado da execução diverge da ordem.")
        quote = when(row, "quote_at")
        bid, ask = num(row, "bid", positive=True), num(row, "ask", positive=True)
        if bid > ask:
            raise ValueError("fills.bid: livro cruzado na execução.")
        if quote > ts:
            raise ValueError("fills.quote_at: cotação posterior à execução.")
        if (ts - quote).total_seconds() * 1000 > max_age or flag(row, "stale"):
            raise ValueError("fills.quote_at: cotação vencida (mais antiga que max_quote_age_ms).")
        touch = ask if sign == 1 else bid
        if mode == "simulated":
            if quote < arrival or flag(row, "halted"):
                raise ValueError("fills.quote_at: na simulação, cotação anterior à chegada ou mercado suspenso.")
            if (quote, touch) in seen:
                raise ValueError("fills.quote_at: reutilização de liquidez da mesma fotografia.")
            seen.add((quote, touch))
            if n > num(row, "available", positive=True):
                raise ValueError("fills.available: simulação excede a quantidade observada.")
            if "price" in row and num(row, "price", positive=True) != touch:
                raise ValueError("fills.price: a simulação executa no melhor preço do lado oposto.")
            price = touch
        else:
            price = num(row, "price", positive=True)
        midpoint = (bid + ask) / 2
        sp = sign * (touch - midpoint) * mult * n
        slip = sign * (price - touch) * mult * n
        fee = num(row, "fee", 0, lo=0)
        done += n
        notional += price * n
        fees += fee
        spread += sp
        slippage += slip
        fills.append({"time": iso(ts), "qty": n, "price": price, "mid": midpoint, "spread_cost": sp,
                      "slippage": slip, "fee": fee, "market_move": sign * (midpoint - arrival_price) * mult * n})
    remaining = max(0.0, qty - done)
    delay = sign * done * mult * (arrival_price - decision)
    move = sum(f["market_move"] for f in fills)
    opportunity = sign * remaining * mult * (end_price - decision)
    shortfall = sign * mult * (notional - done * decision) + opportunity + fees
    tape_qty = tape_cash = 0.0
    has_gap = False
    ids = set()
    for tr in records(data, "tape", optional=True):
        if tr.get("type", "trade") != "trade":
            if tr.get("type") in ("gap", "disconnect") and arrival <= when(tr, "received_at") <= end:
                has_gap = True
            continue
        stamp = when(tr)
        if not arrival <= stamp <= end:
            continue
        check_symbol(data, tr)
        if tr.get("trade_id") not in (None, ""):
            key = (stamp.date(), str(tr["trade_id"]))
            if key in ids:
                continue
            ids.add(key)
        has_gap |= flag(tr, "gap_before")
        v = num(tr, "qty", positive=True)
        tape_qty += v
        tape_cash += v * num(tr, "price", positive=True)
    vwap = tape_cash / tape_qty if tape_qty else None
    residual = shortfall - (delay + move + spread + slippage + opportunity + fees)
    if abs(residual) <= 1e-9 * max(1.0, abs(shortfall)):
        residual = 0.0
    return {"symbol": symbol, "side": side, "currency": currency, "mode": mode, "filled": done,
            "remaining": remaining, "avg_price": notional / done if done else None,
            "observed_vwap": vwap, "observed_volume": tape_qty, "tape_gap": has_gap,
            "cost_vs_vwap": sign * mult * (notional - done * vwap) if vwap and done and not has_gap else None,
            "delay": delay, "market_move": move, "spread": spread, "slippage": slippage,
            "opportunity": opportunity, "fees": fees, "shortfall": shortfall,
            "shortfall_bps": shortfall / (decision * qty * mult) * 1e4,
            "residual": residual, "executions": fills,
            "interpretation": "Déficit de implementação contra o preço da decisão: atraso (decisão até a chegada, "
                              "parte executada) + movimento do meio até cada execução + meio spread + deslizamento "
                              "além do melhor preço + despesas + oportunidade da parte não executada ao preço de "
                              "encerramento. A soma fecha o total; residual mostra a diferença numérica.",
            "notice": "Custo positivo é desfavorável, na moeda da ordem e com multiplicador. VWAP considera só a "
                      "fita fornecida entre a chegada e o encerramento, inclusive, e some se houver lacuna. "
                      "Comparação com VWAP sem despesas."}
