"""PersonalBB's LEAN-compatible engine: runs QuantConnect LEAN Python algorithms (`from AlgorithmImports import *`,
`class X(QCAlgorithm)`) on the worker's daily data. Stdlib only.

Ported in spirit from FinceptTerminal's fincept_engine (MIT-licensed strategy engine; most of its framework models
were stubs) and rewritten as a working daily event-driven backtester:

  naming.py       snake_case / PascalCase API bridge     enums.py      LEAN enumerations
  symbols.py      Symbol and LEAN → PersonalBB ids         data.py       TradeBar, Slice, RollingWindow
  indicators.py   LEAN indicators                          consolidators.py  n-bar / calendar / Renko bars
  securities.py   Security, holdings, portfolio            orders.py     orders, tickets, fee models
  scheduling.py   date and time rules                      framework.py  alpha / portfolio / execution / risk models
  frame.py        pandas-lite history frames               mininp.py     numpy stand-in (np)
  algorithm.py    QCAlgorithm                              engine.py     the daily loop, fills, results
  feed.py         data providers                           runner.py     loading and running a strategy file
  imports.py      the AlgorithmImports namespace           catalogue.py  built-in and user strategies
  child.py        subprocess entry used by the worker      strategies/   the runnable built-in strategies
"""

# Bump when engine semantics change: part of the ALGO result cache key, so old results are not served.
ENGINE_VERSION = "1.2"
