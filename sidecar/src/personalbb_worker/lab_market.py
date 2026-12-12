"""Market laboratory. Captures require a separate explicit user action, never a backtest toggle."""
from datetime import datetime, timedelta, timezone
import random

from .lab_market_tape import capture, replay, execution
from .lab_market_models import sizing, volatility
from .lab_market_costs import basis, capacity

__all__ = ["TOOLS", "capture"]


def _time(offset=0):
    return (datetime(2026, 1, 15, 13, tzinfo=timezone.utc) + timedelta(seconds=offset)).isoformat().replace("+00:00", "Z")


def _tool(title, description, run, **example):
    return dict(title=title, description=description, run=run, example=example)


def _bars():
    rng = random.Random(741)
    return [{"time": _time(300 * i), "session": "2026-01-15", "opening": i == 0,
             "log_return": round(rng.gauss(0, .001 if i < 36 else .002), 7)} for i in range(64)]


TOOLS = {
    "10": _tool("Livro e fita em replay",
                "Corte por received_at em ISO com fuso. Livro agregado por nível ou bid, ask, bid_qty e ask_qty. "
                "Negócios com time da origem, price, qty e trade_id. Fases auction, halt, resume e disconnect.",
                replay, symbol="TEST3", venue="Exemplo", source="Exemplo", fixture=True,
                gap_seconds=10, bucket_minutes=1, events=[
                    dict(type="auction", received_at=_time(0), seq=1),
                    dict(type="resume", received_at=_time(1), seq=2),
                    dict(type="book", time=_time(1), received_at=_time(1.1), seq=3,
                         bid=99.99, bid_qty=200, ask=100.01, ask_qty=300),
                    dict(type="trade", time=_time(2), received_at=_time(2.1), seq=4,
                         price=100.01, qty=100, trade_id="A", side="buy"),
                    dict(type="halt", received_at=_time(4), seq=5),
                    dict(type="resume", received_at=_time(18), seq=7),
                    dict(type="book", time=_time(19), received_at=_time(19.1), seq=8,
                         bid=100.1, bid_qty=300, ask=100.12, ask_qty=100)]),
    "11": _tool("Custo de execução e oportunidade",
                "Uma ordem buy ou sell, horários ISO com fuso. Custos monetários na moeda da ordem. "
                "Modo actual para fills importados. Em simulated, omita price e informe available em cada oferta. "
                "A fita tape é o recorte para calcular o VWAP.",
                execution, symbol="TEST3", currency="BRL", side="buy", mode="actual", multiplier=1, quantity=100,
                decision_at=_time(), decision_price=100, arrival_at=_time(1), arrival_price=101,
                end_at=_time(5), end_price=103, max_quote_age_ms=1000, order_fee=0,
                fills=[dict(id="A", time=_time(2), quote_at=_time(1.9), qty=60, price=102, fee=1,
                            bid=101, ask=101.5)],
                tape=[dict(time=_time(1.5), price=101, qty=200), dict(time=_time(2.2), price=102, qty=300)]),
    "18": _tool("Capacidade, giro e aluguel",
                "Um corte por rebalanceamento. Pesos, retornos e taxas em frações. Volume em unidades por sessão, "
                "preço e capital na mesma moeda. Aluguel anual com fonte e data. Impacto em pontos-base a 100% do volume.",
                capacity, as_of=_time(), strict=True, hold_days=21, participation=.1, max_age_days=2,
                gross_limit=2, cost_bps=4, impact_bps=32,
                assets=[dict(symbol="TEST3", price=10, volume=100000, lot=100, known_at=_time(-3600),
                             target_weight=.5, prior_weight=0, forward_return=.03),
                        dict(symbol="TEST4", price=20, volume=18000, lot=100, known_at=_time(-3600),
                             target_weight=-.5, prior_weight=0, forward_return=-.01,
                             borrow_qty=1500, borrow_at=_time(-1200), borrow_source="Exemplo", borrow_annual=.08)],
                scenarios=[dict(capital=50000, volume_factor=1, cost_factor=1),
                           dict(capital=200000, volume_factor=1, cost_factor=1),
                           dict(capital=200000, volume_factor=.25, cost_factor=2)]),
    "24": _tool("Base, funding e colateral",
                "Contratos lineares numa só moeda, relógio contínuo. Informe mark antes dos fills. Compra com qty "
                "positiva e venda negativa. Funding settled em amount assinado para a conta. Forecast fica de fora. "
                "Eventos halt, resume e cash são aceitos. Uma plataforma por ponta.",
                basis, symbol="TEST", currency="USDT", contract_type="linear", multiplier=1, spot_venue="Spot A",
                future_venue="Perp B", collateral=1500, margin_rate=.1, max_mark_age_seconds=60, as_of=_time(3610),
                events=[dict(time=_time(), type="mark", leg="spot", mark=100),
                        dict(time=_time(), type="mark", leg="future", mark=102, index=100),
                        dict(time=_time(1), type="fill", leg="spot", id="A", qty=10, price=100.1, fee=.1),
                        dict(time=_time(2), type="fill", leg="future", id="B", qty=-10, price=101.9, fee=.1),
                        dict(time=_time(1800), type="funding", leg="future", id="C", status="forecast", amount=40),
                        dict(time=_time(3600), type="funding", leg="future", id="D", status="settled", amount=1),
                        dict(time=_time(3601), type="mark", leg="spot", mark=104),
                        dict(time=_time(3602), type="mark", leg="future", mark=105, index=104)]),
    "26": _tool("Tamanho e incerteza da vantagem",
                "Retornos líquidos periódicos fora da amostra em fração. Block em períodos. Win_haircut reduz a "
                "probabilidade de acerto em pontos decimais. Loss_factor amplia perdas. Defina o teto antes do teste.",
                sizing, seed=17, horizon=63, paths=200, periods_per_year=252, fixed_exposure=.6, max_exposure=1,
                target_vol=.12, kelly_fraction=.5,
                returns=[dict(time=_time(i*86400), net_return=x, out_of_sample=True)
                         for i, x in enumerate([.01, -.02, .005, .03, -.01, .015, -.01, -.004, .001, .008] * 4)],
                scenarios=[dict(block=1, win_haircut=0, loss_factor=1),
                           dict(block=5, win_haircut=.05, loss_factor=1.25)]),
    "27": _tool("Filtro de volatilidade e previsões",
                "Barras ordenadas com log_return decimal e hora ISO com fuso. Train = barras iniciais úteis, "
                "horizon = barras futuras por alvo. O filtro SV usa partículas. GARCH estimado a partir de 120 barras "
                "de treino com variação, senão usa coeficientes fixos. Marque opening e session.",
                volatility, seed=23, train=20, window=20, horizon=2, particles=128, interval_minutes=5,
                persistence=.95, vol_of_vol=.24, skip_opening=True, bars=_bars()),
}
