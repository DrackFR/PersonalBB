"""GMM: global macro movers — a "360 of the day, month and year": the largest moves up and down in six asset
classes over 1D, 1M, YTD or 1Y, from official quotes or from Hyperliquid perps.

GET /api/gmm?period=1D|1M|YTD|1Y&src=official|perp (payload cached TTL per period+src).

Columns (each source is optional: a failing one leaves the others and is reported in `notes`):
  Índices e macro  brapi: worldmarkets.GROUPS (the same symbol set and 60 s cache as WEI) plus EXTRA_INDICES
                   (checked against brapi 2026-10-29). Delayed quotes.
  Ações e temas    brapi multi-quote (one batch; brapi serves US tickers too, checked 2026-10-30): US single stocks,
                   sector/thematic/factor ETFs and the largest B3 names and ETFs (STOCKS, ≤ 30).
  Commodities      brapi continuous futures, commodities.GROUPS (same symbol set and 60 s cache as GLCO).
  Câmbio e dólar   brapi quotes against the dollar, shown as the currency's own move: for USDxxx quotes the move is
                   prev/last − 1 (the quote falling = the currency appreciating), for xxxUSD it is last/prev − 1.
                   `last` and `chg` stay in the quote's own convention (USDJPY 157.77, −0.40). DXY is the dollar itself.
  Juros soberanos  change in bp of official end-of-day yields: US Treasury par 2/5/10/30Y, euro-area AAA spot
                   2/5/10/30Y (ECB), JGB par 2/5/10/30Y (MoF), gilts zero-coupon 5/10Y (BoE) — the curve caches
                   CURVE/YIELDS use — and Brazil: DI1 settlement curve at 1/2/5/10 years (flat-forward on DU/252) and
                   Tesouro IPCA+ real rates. 1D compares with the immediately previous session (a Brazilian change that
                   would span more than one session is left out); longer periods compare with the close on or before
                   the period's start date (at most BASE_SLACK days earlier, else the tile is left out with a note).
                   Ranked by −Δyield, Bloomberg's convention: "Most Up" = bond prices up = yields down.
  Cripto           CoinGecko top 100 (the CRYPTO panel's 120 s cache) minus stablecoins, tokenised funds/loans and
                   wrapped/staked tokens: 24 h, 30 d and 1 y changes from CoinGecko; YTD from Hyperliquid's daily
                   candles of the coin's main-DEX perp (tile flagged perp) or left out.

Periods: 1D = the day's change (brapi previous close, 24 h for crypto/perps, previous session for yields); 1M, YTD,
1Y = from the last close on or before today − 31 days, Dec 31 of last year, today − 365 days (worldmarkets.returns'
dates) to the live value. Every column ranks by the same period; a tile without data for it is left out, never
shown with another window.

Perp mode (src=perp): every column from Hyperliquid perps where they exist (sources/hyperliquid.py): main-DEX crypto
perps, and HIP-3 synthetic perps mapped by PERP_* below (indices/country ETFs, stocks/themes, energy/metals, EUR/GBP/
JPY/DXY, US 2/10/30Y rate perps). Markets below PERP_MIN_VOLUME of 24 h notional volume are left out; pre-IPO/private
markets are never mapped. Juros falls back to official yields when the rate perps are illiquid. 1D = mark vs the
price 24 h ago; longer periods from daily candles. These are synthetic 24/7 contracts: outside the underlying's
session their price is set by perp traders, not by the exchange.

Tile: {id, name, name_en, move, unit ('%'|'bp'), last, chg, chg_pct, asof, source, cmd, sec, state, rank, period,
base_date, spark, spark_kind, perp, perp_info}. `chg_pct` is the % change of the quoted value over the period (bonds:
of the yield itself). `asof` is the quote's own time (brapi regularMarketTime, CoinGecko last_updated), the yield's
date or, for perps, when the market snapshot was taken; None when the source gives none. `state` is "d" (delayed
quote), "c" (close) or "p" (perp). `spark` is the period's path (≤ SPARK_MAX points; FX inverted for USDxxx like the
move); `spark_kind` says what it is: "d30" last ~30 daily closes (official 1D: no intraday), "d" daily closes since
the base date, "1h" hourly perp candles over 24 h, "cg1h" CoinGecko's hourly 24 h series, "hl1d" daily closes of the
coin's Hyperliquid perp. `cmd` is what double-click runs; `sec` a security id other panels accept (v.link).
"""

import json
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import commodities, config, curves, futures, store, worldmarkets
from .kvcache import cached
from .net import SourceError, get_bytes, get_json, now_iso
from .sources import brapi_futures, brapi_tesouro, coingecko, ecb, jgb_boe, ust
from .sources import hyperliquid as hl

N = 8                  # tiles per column and direction
TTL = 50               # assembled payload: below the panel's 60 s poll, so each poll rebuilds it (at 60 s every other
                       # poll found a payload a few ms younger than the TTL and got the cached copy)
BONDS_TTL = 10 * 60    # end-of-day yields: no need to recompute the curves every minute
CRYPTO_N = 30          # largest coins (after filtering) that compete for the crypto column
PERIODS = ("1D", "1M", "YTD", "1Y")
SRCS = ("official", "perp")
SPARK_MAX = 64         # points per sparkline
SPARK_D30 = 30         # official 1D: last daily closes
BASE_SLACK = 7         # days a yield's base date may precede the period start (weekends, holidays, publication gaps)
HIST_TTL = worldmarkets.HIST_TTL
STOCKS_TTL = 180       # the stocks column's own quote set (2 brapi requests): delayed quotes, refreshed every 3 min

COLUMNS = [("equity", "Índices e macro", "Indices & macro", "%"), ("stocks", "Ações e temas", "Stocks & themes", "%"),
           ("commodities", "Commodities", "Commodities", "%"), ("fx", "Câmbio e dólar", "FX & dollar", "%"),
           ("bonds", "Juros soberanos", "Sovereign rates", "bp"), ("crypto", "Cripto", "Crypto", "%")]

EQUITY_GROUPS = ("br", "am", "eu", "as")  # worldmarkets.GROUPS ids holding equity indices
# Short tile labels (country + index), Bloomberg style; anything missing falls back to worldmarkets' own label.
EQUITY_LABELS = {
    "^BVSP": ("Brasil Ibovespa", "Brazil IBOV"), "^IBX50": ("Brasil IBrX 50", "Brazil IBrX 50"),
    "^GSPC": ("EUA S&P 500", "US S&P 500"), "^DJI": ("EUA Dow Jones", "US Dow Jones"), "^IXIC": ("EUA Nasdaq", "US Nasdaq"),
    "^RUT": ("EUA Russell 2000", "US Russell 2000"), "^GSPTSE": ("Canadá S&P/TSX", "Canada S&P/TSX"),
    "^MXX": ("México IPC", "Mexico IPC"), "^MERV": ("Argentina Merval", "Argentina Merval"),
    "^STOXX50E": ("Euro Stoxx 50", "Euro Stoxx 50"), "^GDAXI": ("Alemanha DAX", "Germany DAX"),
    "^FTSE": ("Reino Unido FTSE 100", "UK FTSE 100"), "^FCHI": ("França CAC 40", "France CAC 40"),
    "^IBEX": ("Espanha IBEX", "Spain IBEX"), "^AEX": ("Holanda AEX", "Netherlands AEX"), "^SSMI": ("Suíça SMI", "Swiss SMI"),
    "^N225": ("Japão Nikkei", "Japan Nikkei"), "^HSI": ("Hong Kong Hang Seng", "Hong Kong Hang Seng"),
    "000001.SS": ("China Xangai", "China Shanghai"), "^KS11": ("Coreia KOSPI", "Korea KOSPI"),
    "^TWII": ("Taiwan TAIEX", "Taiwan TAIEX"), "^BSESN": ("Índia Sensex", "India Sensex"),
    "^AXJO": ("Austrália ASX 200", "Australia ASX 200"),
}
# Indices outside WEI that brapi serves (one batched probe on 2026-10-29; ^IPSA, ^WIG20, ^OSEAX, ^SPBLPGPT were missing).
EXTRA_INDICES = [
    ("^STOXX", "Europa Stoxx 600", "Europe Stoxx 600"), ("FTSEMIB.MI", "Itália FTSE MIB", "Italy FTSE MIB"),
    ("^BFX", "Bélgica BEL 20", "Belgium BEL 20"), ("PSI20.LS", "Portugal PSI", "Portugal PSI"),
    ("^ATX", "Áustria ATX", "Austria ATX"), ("^OMX", "Suécia OMXS30", "Sweden OMXS30"),
    ("^OMXC25", "Dinamarca OMXC25", "Denmark OMXC25"), ("XU100.IS", "Turquia BIST 100", "Turkey BIST 100"),
    ("^TA125.TA", "Israel TA-125", "Israel TA-125"), ("^J203.JO", "África do Sul All Share", "South Africa All Share"),
    ("^NSEI", "Índia Nifty 50", "India Nifty 50"), ("^JKSE", "Indonésia JCI", "Indonesia JCI"),
    ("^KLSE", "Malásia KLCI", "Malaysia KLCI"), ("^STI", "Singapura STI", "Singapore STI"),
    ("^SET.BK", "Tailândia SET", "Thailand SET"), ("^NZ50", "Nova Zelândia NZX 50", "New Zealand NZX 50"),
]
# Stocks & themes (brapi multi-quote, checked 2026-10-30: every symbol answered — DIVO11 and OXY too, with 2 years of
# history — except COIN (HTTP 404), left out). Fetched as their own quote set, cached STOCKS_TTL.
# (symbol, pt, en, market) — market "US" opens 'SYM US CHART', "BR" opens 'SYM CHART'.
STOCKS = [
    ("AAPL", "Apple", "Apple", "US"), ("MSFT", "Microsoft", "Microsoft", "US"), ("NVDA", "Nvidia", "Nvidia", "US"),
    ("GOOGL", "Alphabet", "Alphabet", "US"), ("AMZN", "Amazon", "Amazon", "US"), ("META", "Meta", "Meta", "US"),
    ("TSLA", "Tesla", "Tesla", "US"), ("AMD", "AMD", "AMD", "US"), ("AVGO", "Broadcom", "Broadcom", "US"),
    ("JPM", "JPMorgan", "JPMorgan", "US"), ("XOM", "Exxon Mobil", "Exxon Mobil", "US"),
    ("OXY", "Occidental", "Occidental", "US"), ("MSTR", "Strategy", "Strategy", "US"),
    ("HOOD", "Robinhood", "Robinhood", "US"), ("ORCL", "Oracle", "Oracle", "US"), ("PLTR", "Palantir", "Palantir", "US"),
    ("NFLX", "Netflix", "Netflix", "US"), ("LLY", "Eli Lilly", "Eli Lilly", "US"),
    ("SMH", "ETF Semicondutores (SMH)", "Semiconductors ETF (SMH)", "US"), ("XLE", "ETF Energia (XLE)", "Energy ETF (XLE)", "US"),
    ("XLF", "ETF Financeiro (XLF)", "Financials ETF (XLF)", "US"), ("ARKK", "ETF Inovação (ARKK)", "Innovation ETF (ARKK)", "US"),
    ("GDX", "ETF Mineradoras de ouro (GDX)", "Gold Miners ETF (GDX)", "US"), ("MTUM", "ETF Momentum (MTUM)", "Momentum ETF (MTUM)", "US"),
    ("BOVA11", "BOVA11 (Ibovespa)", "BOVA11 (Ibovespa)", "BR"), ("SMAL11", "SMAL11 (Small caps)", "SMAL11 (Small caps)", "BR"),
    ("IVVB11", "IVVB11 (S&P 500 em R$)", "IVVB11 (S&P 500 in BRL)", "BR"), ("DIVO11", "DIVO11 (Dividendos)", "DIVO11 (Dividends)", "BR"),
    ("HASH11", "HASH11 (Cripto)", "HASH11 (Crypto)", "BR"),
    ("GOLD11", "GOLD11 (Ouro)", "GOLD11 (Gold)", "BR"), ("PETR4", "Petrobras PN", "Petrobras PN", "BR"),
    ("VALE3", "Vale ON", "Vale ON", "BR"), ("ITUB4", "Itaú Unibanco PN", "Itaú Unibanco PN", "BR"),
]
# brapi FX symbols (all returned by the 2026-10-29 probe), labelled by the non-dollar currency; DXY is the dollar.
FX = [
    ("USDBRL=X", "Brasil Real", "Brazil Real"), ("EURUSD=X", "Euro", "Euro"), ("USDJPY=X", "Japão Iene", "Japan Yen"),
    ("GBPUSD=X", "Reino Unido Libra", "Britain Pound"), ("USDCHF=X", "Suíça Franco", "Swiss Franc"),
    ("USDCAD=X", "Canadá Dólar", "Canada Dollar"), ("AUDUSD=X", "Austrália Dólar", "Australia Dollar"),
    ("NZDUSD=X", "Nova Zelândia Dólar", "New Zealand Dollar"), ("USDMXN=X", "México Peso", "Mexico Peso"),
    ("USDCLP=X", "Chile Peso", "Chile Peso"), ("USDCOP=X", "Colômbia Peso", "Colombia Peso"),
    ("USDARS=X", "Argentina Peso", "Argentina Peso"), ("USDCNY=X", "China Iuane", "China Yuan"),
    ("USDKRW=X", "Coreia Won", "Korea Won"), ("USDINR=X", "Índia Rupia", "India Rupee"),
    ("USDIDR=X", "Indonésia Rupia", "Indonesia Rupiah"), ("USDZAR=X", "África do Sul Rand", "South Africa Rand"),
    ("USDTRY=X", "Turquia Lira", "Turkey Lira"), ("USDNOK=X", "Noruega Coroa", "Norway Krone"),
    ("USDSEK=X", "Suécia Coroa", "Sweden Krona"), ("USDPLN=X", "Polônia Zloty", "Poland Zloty"),
    ("DX-Y.NYB", "Dólar DXY", "Dollar DXY"),
]
COMMODITY_LABELS = {
    "CL=F": ("Petróleo WTI NYM", "WTI Crude NYM"), "BZ=F": ("Petróleo Brent ICE", "Brent Crude ICE"),
    "NG=F": ("Gás natural NYM", "Nat Gas NYM"), "RB=F": ("Gasolina RBOB NYM", "RBOB Gasoline NYM"),
    "HO=F": ("Diesel ULSD NYM", "Heating Oil NYM"), "GC=F": ("Ouro CMX", "Gold CMX"), "SI=F": ("Prata CMX", "Silver CMX"),
    "PL=F": ("Platina NYM", "Platinum NYM"), "PA=F": ("Paládio NYM", "Palladium NYM"), "HG=F": ("Cobre CMX", "Copper CMX"),
    "ALI=F": ("Alumínio CMX", "Aluminum CMX"), "ZC=F": ("Milho CBT", "Corn CBT"), "ZS=F": ("Soja CBT", "Soybeans CBT"),
    "ZM=F": ("Farelo de soja CBT", "Soybean Meal CBT"), "ZL=F": ("Óleo de soja CBT", "Soybean Oil CBT"),
    "ZW=F": ("Trigo CBT", "Wheat CBT"), "KE=F": ("Trigo KC", "KC Wheat"), "KC=F": ("Café ICE", "Coffee ICE"),
    "SB=F": ("Açúcar ICE", "Sugar ICE"), "CC=F": ("Cacau ICE", "Cocoa ICE"), "CT=F": ("Algodão ICE", "Cotton ICE"),
    "OJ=F": ("Suco de laranja ICE", "Orange Juice ICE"), "LE=F": ("Boi gordo CME", "Live Cattle CME"),
    "GF=F": ("Bezerro CME", "Feeder Cattle CME"), "HE=F": ("Suíno magro CME", "Lean Hogs CME"),
}
# Securities other panels can load (macroseries ids) and what a double-click opens.
COMMODITY_SEC = {"BZ=F": "BRENT.CMD", "CL=F": "WTI.CMD", "GC=F": "GOLD.CMD"}
FX_SEC = {"USDBRL=X": "USDBRL.FX"}
# Stablecoins, tokenised gold/funds/loans and wrapped/staked/bridged tokens: they mirror another asset, not crypto
# market moves. The name pattern catches the tokenised funds of the 2026-10-29 top 100 (BUIDL, USTB, JAAA, EURSAFO,
# FIGR_HELOC) and later ones named the same way; the symbols are listed too.
NOT_CRYPTO = {"USDT", "USDC", "DAI", "USDE", "SUSDE", "FDUSD", "TUSD", "USDD", "PYUSD", "USDS", "SUSDS", "BUSD", "USD1",
              "RLUSD", "USDTB", "USD0", "GHO", "FRAX", "USDX", "EURC", "BFUSD", "USDG", "USDF", "USDY", "BUIDL", "USYC",
              "USDGO", "OUSD", "FIGR_HELOC", "USTB", "JAAA", "EURSAFO",
              "XAUT", "PAXG", "WETH", "WBTC", "WBETH", "BTCB", "CBBTC", "LBTC", "SOLVBTC", "STETH", "WSTETH", "WEETH",
              "RETH", "METH", "CBETH", "EZETH", "RSETH", "OSETH", "JITOSOL", "MSOL", "BNSOL", "JUPSOL", "SFRXETH",
              "CLBTC", "TBTC", "EBTC", "LSETH", "SWETH", "STHYPE", "KHYPE"}
_DERIVED = re.compile(r"\b(wrapped|staked|bridged|restaked|liquid staking|tokenized|fund|heloc|clo|treasur(y|ies)|"
                      r"government securities|money market|t-?bills?)\b", re.I)
# What the worker can chart as SYM-USD.CRYPTO (sources/crypto.py): USD candles from Coinbase, else Binance's SYMUSD
# pair. Coinbase's product list (public, cached a day) gives the first set; Binance spot quotes only BTC, ETH, BNB,
# SOL and stablecoins in plain USD (exchangeInfo, 2026-10-29). The fallback set had online Coinbase USD products on
# 2026-10-29 and is used only when the list cannot be loaded.
COINBASE_PRODUCTS = "https://api.exchange.coinbase.com/products"
PRODUCTS_TTL = 24 * 3600
BINANCE_USD = {"BTC", "ETH", "BNB", "SOL"}
CHARTABLE_FALLBACK = BINANCE_USD | {"XRP", "DOGE", "ADA", "LINK", "LTC", "AVAX", "DOT", "BCH", "SHIB", "XLM", "UNI"}
# MoF's historical JGB file (same format as the current month's jgbcme.csv; it runs to the end of the previous month).
MOF_ALL_URL = "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/historical/jgbcme_all.csv"

BRAPI = "brapi"  # delayed quotes: tiles carry state "d"

# ------------------------------------------------------------------ perp catalogue (Hyperliquid HIP-3, 2026-10-30)
# Bare symbol (after the "dex:" prefix) → (pt, en, official command or None). Only underlyings with a public price:
# pre-IPO/private synthetic markets (xyz:SPCX, xyz:ANT, io:OAI, io:ANTH, para:ANTH, xyz:SHEIN, xyz:CXMT, xyz:UNITREE,
# xyz:JIO, xyz:OURA …) are never mapped, nor index-of-crypto or volatility perps (para:TOTAL2/OTHERS/BTCD, mkts:BVIV),
# nor leveraged ETFs (xyz:SOXL, xyz:KORU: a 3x product would top every ranking).
PERP_MIN_VOLUME = 250_000   # USD 24 h notional volume: thinner markets are left out (rate perps included)
PERP_CRYPTO_N = 30          # main-DEX crypto perps that compete (largest 24 h volume first)
PERP_STOCKS_N = 30          # stock/theme perps that compete (largest 24 h volume first): ≤ 30 names, like the official list
PERP_INDEX = {
    "SP500": ("EUA S&P 500", "US S&P 500", "^GSPC TRA 1Y"), "XYZ100": ("EUA Nasdaq-100", "US Nasdaq-100", "^NDX TRA 1Y"),
    "JP225": ("Japão Nikkei 225", "Japan Nikkei 225", "^N225 TRA 1Y"), "KR200": ("Coreia KOSPI 200", "Korea KOSPI 200", "^KS200 TRA 1Y"),
    "NIFTY": ("Índia Nifty 50", "India Nifty 50", "^NSEI TRA 1Y"),
    "EWZ": ("Brasil — ETF EWZ", "Brazil — EWZ ETF", "EWZ US CHART"), "EWJ": ("Japão — ETF EWJ", "Japan — EWJ ETF", "EWJ US CHART"),
    "EWY": ("Coreia — ETF EWY", "Korea — EWY ETF", "EWY US CHART"), "EWT": ("Taiwan — ETF EWT", "Taiwan — EWT ETF", "EWT US CHART"),
    "TLT": ("EUA Treasuries 20+ — ETF TLT", "US 20+Y Treasuries — TLT ETF", "TLT US CHART"),
}
PERP_STOCKS = {s: (pt, en, f"{s} US CHART") for s, pt, en in [
    ("AAPL", "Apple", "Apple"), ("MSFT", "Microsoft", "Microsoft"), ("NVDA", "Nvidia", "Nvidia"), ("GOOGL", "Alphabet", "Alphabet"),
    ("AMZN", "Amazon", "Amazon"), ("META", "Meta", "Meta"), ("TSLA", "Tesla", "Tesla"), ("AMD", "AMD", "AMD"),
    ("AVGO", "Broadcom", "Broadcom"), ("INTC", "Intel", "Intel"), ("MU", "Micron", "Micron"), ("MRVL", "Marvell", "Marvell"),
    ("ORCL", "Oracle", "Oracle"), ("PLTR", "Palantir", "Palantir"), ("NFLX", "Netflix", "Netflix"), ("LLY", "Eli Lilly", "Eli Lilly"),
    ("MSTR", "Strategy", "Strategy"), ("COIN", "Coinbase", "Coinbase"), ("HOOD", "Robinhood", "Robinhood"),
    ("CRCL", "Circle", "Circle"), ("NBIS", "Nebius", "Nebius"), ("CRWV", "CoreWeave", "CoreWeave"), ("RKLB", "Rocket Lab", "Rocket Lab"),
    ("MRNA", "Moderna", "Moderna"), ("NOW", "ServiceNow", "ServiceNow"), ("IREN", "IREN", "IREN"), ("BABA", "Alibaba (ADR)", "Alibaba (ADR)"),
    ("TSM", "TSMC (ADR)", "TSMC (ADR)"), ("ASML", "ASML", "ASML"), ("ARM", "Arm", "Arm"), ("DELL", "Dell", "Dell"),
    ("WDC", "Western Digital", "Western Digital"), ("SNDK", "SanDisk", "SanDisk"), ("QCOM", "Qualcomm", "Qualcomm"),
    ("AMAT", "Applied Materials", "Applied Materials"), ("LRCX", "Lam Research", "Lam Research"), ("IBM", "IBM", "IBM"),
    ("COST", "Costco", "Costco"), ("CVX", "Chevron", "Chevron"), ("GME", "GameStop", "GameStop"), ("RIVN", "Rivian", "Rivian"),
    ("NET", "Cloudflare", "Cloudflare"), ("CRWD", "CrowdStrike", "CrowdStrike"), ("RDDT", "Reddit", "Reddit"),
    ("HIMS", "Hims & Hers", "Hims & Hers"), ("DKNG", "DraftKings", "DraftKings"), ("BX", "Blackstone", "Blackstone"),
    ("ICE", "ICE", "ICE"), ("EBAY", "eBay", "eBay"), ("GEV", "GE Vernova", "GE Vernova"), ("BE", "Bloom Energy", "Bloom Energy"),
    ("LITE", "Lumentum", "Lumentum"), ("AAOI", "Applied Optoelectronics", "Applied Optoelectronics"), ("GLW", "Corning", "Corning"),
    ("SOFI", "SoFi", "SoFi"), ("SMCI", "Super Micro", "Super Micro"), ("MELI", "Mercado Livre", "MercadoLibre"),
    ("COHR", "Coherent", "Coherent"), ("CRDO", "Credo", "Credo"), ("VST", "Vistra", "Vistra"), ("STX", "Seagate", "Seagate"),
    ("TTWO", "Take-Two", "Take-Two"), ("ZM", "Zoom", "Zoom"), ("NOK", "Nokia (ADR)", "Nokia (ADR)"),
    ("SMH", "ETF Semicondutores (SMH)", "Semiconductors ETF (SMH)"), ("XLE", "ETF Energia (XLE)", "Energy ETF (XLE)"),
    ("XBI", "ETF Biotecnologia (XBI)", "Biotech ETF (XBI)"), ("GDX", "ETF Mineradoras de ouro (GDX)", "Gold Miners ETF (GDX)"),
    ("IGV", "ETF Software (IGV)", "Software ETF (IGV)"), ("URNM", "ETF Urânio (URNM)", "Uranium ETF (URNM)"),
    ("MAGS", "ETF Magnificent 7 (MAGS)", "Magnificent 7 ETF (MAGS)"),
]}
PERP_STOCKS.update({  # listed outside the US: no screen in the app for them
    "SMSN": ("Samsung Electronics (Coreia)", "Samsung Electronics (Korea)", None),
    "SOFTBANK": ("SoftBank Group (Japão)", "SoftBank Group (Japan)", None),
    "HYUNDAI": ("Hyundai Motor (Coreia)", "Hyundai Motor (Korea)", None), "KIOXIA": ("Kioxia (Japão)", "Kioxia (Japan)", None),
    "TCNT": ("Tencent (Hong Kong)", "Tencent (Hong Kong)", None), "XIAOMI": ("Xiaomi (Hong Kong)", "Xiaomi (Hong Kong)", None),
})
PERP_COMMODITIES = {
    "CL": ("Petróleo WTI", "WTI Crude", "WTI.CMD CHART"), "BRENTOIL": ("Petróleo Brent", "Brent Crude", "BRENT.CMD CHART"),
    "NATGAS": ("Gás natural", "Natural Gas", "GLCO"), "HO": ("Diesel (heating oil)", "Heating Oil", "GLCO"),
    "GOLD": ("Ouro", "Gold", "GOLD.CMD CHART"), "SILVER": ("Prata", "Silver", "GLCO"), "COPPER": ("Cobre", "Copper", "GLCO"),
    "PLATINUM": ("Platina", "Platinum", "GLCO"), "PALLADIUM": ("Paládio", "Palladium", "GLCO"),
    "ALUMINIUM": ("Alumínio", "Aluminum", "GLCO"), "CORN": ("Milho", "Corn", "GLCO"),
}
# FX perps checked on 2026-10-30: xyz:EUR 1.119 = EURUSD, xyz:GBP 1.339 = GBPUSD, xyz:JPY 157.3 = USDJPY (inverted
# for the move, like the official column), xyz:DXY = the dollar index (the dollar's own move).
PERP_FX = {"EUR": ("Euro", "Euro", "CROSS", False), "GBP": ("Reino Unido Libra", "Britain Pound", "CROSS", False),
           "JPY": ("Japão Iene", "Japan Yen", "CROSS", True), "DXY": ("Dólar DXY", "Dollar DXY", "WEI", False)}
# para's US Treasury rate perps quote the yield in % (para:10Y 4.93 on 2026-10-30): Δ in bp, Most Up = yields down.
PERP_RATES = {"2Y": ("EUA 2A", "US 2Y"), "10Y": ("EUA 10A", "US 10Y"), "30Y": ("EUA 30A", "US 30Y")}
PERP_RATES_MIN = 2          # liquid rate perps needed to build Juros from perps (one alone would replace ~24 yields)
PERP_COLUMNS = (("equity", PERP_INDEX), ("stocks", PERP_STOCKS), ("commodities", PERP_COMMODITIES))
# Deliberately not mapped (see above): named so the "liquid but not in the catalogue" note does not list them.
PERP_EXCLUDED = {"SPCX", "ANT", "OAI", "ANTH", "SHEIN", "CXMT", "UNITREE", "JIO", "OURA", "TOTAL2", "OTHERS", "BTCD",
                 "BVIV", "SOXL", "KORU"}
# Liquid HIP-3 markets outside the catalogue are named in a note (never ranked): the API gives no description of the
# underlying, so e.g. xyz:SKHX / xyz:SKHY (two different prices for what may both be SK Hynix lines), xyz:DRAM and
# xyz:CBRS (2026-10-30, US$ 20–460 M a day) cannot be labelled unambiguously.
PERP_UNMAPPED_NOTE = 10_000_000


# ------------------------------------------------------------------ pure helpers

def norm_period(p: str | None) -> str:
    p = (p or "1D").upper()
    return p if p in PERIODS else "1D"


def period_start(period: str, today: date) -> date | None:
    """The date whose close is the base of a period (worldmarkets.returns' dates); None for 1D."""
    return {"1M": today - timedelta(days=31), "YTD": date(today.year - 1, 12, 31),
            "1Y": today - timedelta(days=365)}.get(period)


def base_close(h: list, start: date | str) -> tuple[str, float] | None:
    """(date, close) of the last close on or before `start` in an ascending [(date, close)] series."""
    s = start.isoformat() if isinstance(start, date) else start
    prior = [(d, c) for d, c in h if d <= s and c]
    return tuple(prior[-1]) if prior else None


def downsample(xs: list[float], n: int = SPARK_MAX) -> list[float]:
    """At most n points, evenly spaced, always keeping the first and the last."""
    if len(xs) <= n:
        return list(xs)
    step = (len(xs) - 1) / (n - 1)
    return [xs[round(i * step)] for i in range(n)]


def make_spark(closes: list[float], last: float | None = None, invert: bool = False) -> list[float] | None:
    pts = [c for c in closes if c]
    if last and (not pts or pts[-1] != last):
        pts.append(last)
    if invert:
        pts = [1 / c for c in pts if c]
    return [round(x, 8) for x in downsample(pts)] if len(pts) >= 2 else None


def hist_spark(h: list, period: str, today: date, last: float | None, invert: bool = False) -> tuple[list | None, str]:
    """Sparkline of a daily [(date, close)] series: the last SPARK_D30 closes for 1D (no intraday), the closes from
    the period's base date otherwise."""
    if period == "1D":
        return make_spark([c for _, c in h[-SPARK_D30:]], last, invert), "d30"
    b = base_close(h, period_start(period, today))
    return (make_spark([c for d, c in h if d >= b[0]], last, invert) if b else None), "d"


def day_change(q: dict | None) -> tuple[float, float, float] | None:
    """(last, chg, pct ratio) of a brapi quote, from the previous close when brapi gives one (its rounded
    change fields lose precision on FX: USDCNY 'change 0, −0.07 %'), else from its change fields. None for a
    non-positive price (a broken quote, not a −100 % move)."""
    if not q or q.get("last") is None or q["last"] <= 0:
        return None
    last, prev = q["last"], q.get("prev")
    if prev:
        return (last, last - prev, last / prev - 1) if prev > 0 else None
    pct = q.get("pct")
    if pct is None or pct <= -1:
        return None
    chg = q.get("chg")
    return last, chg if chg is not None else last - last / (1 + pct), pct


def period_change(q: dict | None, h: list | None, period: str, today: date) -> tuple[float, float, float, str | None] | None:
    """(last, chg, pct ratio, base date) over the period: the day's change for 1D, else live price vs the close on
    or before the period start (the same base worldmarkets.returns uses for r1m/rytd/r1y)."""
    if period == "1D":
        m = day_change(q)
        return (*m, None) if m else None
    if not q or q.get("last") is None or q["last"] <= 0 or not h:
        return None
    b = base_close(h, period_start(period, today))
    if not b or b[1] <= 0:
        return None
    last = q["last"]
    return last, last - b[1], last / b[1] - 1, b[0]


def _tile(tid, pt, en, move, unit, last, chg, chg_pct, asof, source, cmd, sec, state, rank, period="1D", base_date=None,
          spark=None, spark_kind=None, perp=False, perp_info=None) -> dict:
    return {"id": tid, "name": pt, "name_en": en, "move": move, "unit": unit, "last": last, "chg": chg, "chg_pct": chg_pct,
            "asof": asof, "source": source, "cmd": cmd, "sec": sec, "state": state, "rank": rank, "period": period,
            "base_date": base_date, "spark": spark, "spark_kind": spark_kind, "perp": perp, "perp_info": perp_info}


def quote_tile(tid: str, pt: str, en: str, q: dict | None, source: str, cmd: str | None, sec: str | None = None,
               state: str = "d", h: list | None = None, period: str = "1D", today: date | None = None) -> dict | None:
    today = today or date.today()
    m = period_change(q, h, period, today)
    if not m:
        return None
    last, chg, pct, bd = m
    spark, kind = hist_spark(h or [], period, today, last)
    return _tile(tid, pt, en, pct * 100, "%", last, chg, pct * 100, (q or {}).get("time"), source, cmd, sec, state,
                 pct * 100, period, bd, spark, kind if spark else None)


def fx_tile(sym: str, pt: str, en: str, q: dict | None, h: list | None = None, period: str = "1D",
            today: date | None = None) -> dict | None:
    """The currency's own move against the dollar: USDxxx falling = xxx up (prev/last − 1). DXY is the dollar."""
    today = today or date.today()
    m = period_change(q, h, period, today)
    if not m:
        return None
    last, chg, pct, bd = m
    inv = sym.startswith("USD")
    move = (1 / (1 + pct) - 1) * 100 if inv else pct * 100
    spark, kind = hist_spark(h or [], period, today, last, invert=inv)
    return _tile(sym, pt, en, move, "%", last, chg, pct * 100, (q or {}).get("time"), BRAPI,
                 f"{FX_SEC[sym]} CHART" if sym in FX_SEC else ("WEI" if sym == "DX-Y.NYB" else "CROSS"), FX_SEC.get(sym),
                 "d", move, period, bd, spark, kind if spark else None)


def bond_tile(tid: str, pt: str, en: str, now: float | None, d_bp: float | None, asof: str | None, source: str,
              cmd: str, period: str = "1D", base_date: str | None = None, spark: list | None = None) -> dict | None:
    """Yield `now` (% p.a.) and its change in bp; ranked by −Δ (yields down = prices up = 'Most Up')."""
    if now is None or d_bp is None:
        return None
    prev = now - d_bp / 100
    return _tile(tid, pt, en, d_bp, "bp", now, d_bp / 100, (now / prev - 1) * 100 if prev else None, asof, source, cmd,
                 None, "c", -d_bp, period, base_date, spark, ("d30" if period == "1D" else "d") if spark else None)


def rank(tiles: list[dict], n: int = N) -> tuple[list[dict], list[dict]]:
    """Top n by `rank` among positive scores and bottom n among negative ones (zero moves are in neither)."""
    up = sorted((x for x in tiles if x["rank"] > 0), key=lambda x: -x["rank"])[:n]
    down = sorted((x for x in tiles if x["rank"] < 0), key=lambda x: x["rank"])[:n]
    return up, down


def consecutive(prev: str | None, cur: str | None) -> bool:
    """True when `prev` is the B3 session right before `cur`: no trading day (futures.is_trading_day — the national
    calendar minus Dec 24 and the year's last business day) strictly between the two dates."""
    if not prev or not cur or prev >= cur:
        return False
    d, end = date.fromisoformat(prev) + timedelta(days=1), date.fromisoformat(cur)
    while d < end:
        if futures.is_trading_day(d):
            return False
        d += timedelta(days=1)
    return True


def interp(vertices: list[tuple[int, float]], du: int) -> float | None:
    """Flat-forward rate (%) at `du` business days on (DU, rate %) vertices; None past the last vertex."""
    if not vertices or du > vertices[-1][0]:
        return None
    r = futures.interp_flat_forward([(d, x / 100) for d, x in vertices], du)
    return r * 100 if r is not None else None


def _series(rows: dict, i: int) -> list[tuple[str, float]]:
    return [(d, v[i]) for d, v in sorted(rows.items()) if i < len(v) and v[i] is not None]


def curve_tiles(t: dict, prefix: str, pt: str, en: str, years: tuple, source: str, cmd: str,
                rows: dict | None = None, tenors: list | None = None) -> list[dict]:
    """1D tiles for some tenors of a curves.compare_table result (`now` in %, `d1D` in bp vs the previous date);
    with the table's rows, each tile gets the last SPARK_D30 daily yields as its sparkline."""
    out = []
    idx = {y: i for i, (_, y) in enumerate(tenors or [])}
    for y in years:
        p = next((x for x in t.get("tenors") or [] if x.get("years") == y), None)
        spark = make_spark([v for _, v in _series(rows, idx[y])[-SPARK_D30:]]) if rows and y in idx else None
        tile = p and bond_tile(f"{prefix}{y:g}Y", f"{pt} {y:g}A", f"{en} {y:g}Y", p.get("now"), p.get("d1D"), t.get("date"),
                               source, cmd, spark=spark)
        if tile:
            out.append(tile)
    return out


def period_curve_tiles(tbl: dict, period: str, today: date, prefix: str, pt: str, en: str, years: tuple, source: str,
                       cmd: str) -> tuple[list[dict], list[str]]:
    """(tiles, tenor labels left out) for 1M/YTD/1Y from a {tenors, rows} table: the latest yield vs the one on or
    before the period start, at most BASE_SLACK days earlier (a longer gap would stretch the window)."""
    start = period_start(period, today)
    idx = {y: i for i, (_, y) in enumerate(tbl.get("tenors") or [])}
    tiles, missing = [], []
    for y in years:
        if y not in idx:
            continue
        s = _series(tbl.get("rows") or {}, idx[y])
        b = base_close(s, start)
        if not s or not b or (start - date.fromisoformat(b[0])).days > BASE_SLACK or s[-1][0] <= b[0]:
            missing.append(f"{prefix}{y:g}Y")
            continue
        now_d, now = s[-1]
        tile = bond_tile(f"{prefix}{y:g}Y", f"{pt} {y:g}A", f"{en} {y:g}Y", now, (now - b[1]) * 100, now_d, source, cmd,
                         period, b[0], make_spark([v for d, v in s if d >= b[0]]))
        if tile:
            tiles.append(tile)
    return tiles, missing


DI_YEARS = (1, 2, 5, 10)


def bracket(di: list[dict], du: int) -> list[dict]:
    """The DI1 vertices next to `du`: the last one at or before it and the first one at or after it."""
    below = [r for r in di if r.get("du") and r["du"] <= du]
    above = [r for r in di if r.get("du") and r["du"] >= du]
    return below[-1:] + above[:1]


def di_ok(r: dict, session: str | None) -> bool:
    """A DI1 vertex with a 1-session Δ: settled on `session` and compared with the B3 session right before it."""
    return (r.get("chg_bp") is not None and r.get("rate") is not None and r.get("date") == session
            and consecutive(r.get("chg_from"), session))


def di_tiles(c: dict) -> list[dict]:
    """Brazil DI1 at 1/2/5/10 years: the latest session's settlement curve vs the previous session's, both
    interpolated on the same vertices (those with a settlement on the previous session); a tenor not bracketed by
    such vertices is skipped. c = {"date": session, "di": [{du, rate %, chg_bp, date, chg_from}], "source"}."""
    di = [r for r in c.get("di") or [] if r.get("du") and di_ok(r, c.get("date"))]
    now = [(r["du"], r["rate"]) for r in di]
    prev = [(r["du"], r["rate"] - r["chg_bp"] / 100) for r in di]
    out = []
    for years in DI_YEARS:
        if len(bracket(di, 252 * years)) < 2:
            continue
        a, b = interp(now, 252 * years), interp(prev, 252 * years)
        tile = bond_tile(f"DI{years}Y", f"Brasil DI {years}A", f"Brazil DI {years}Y", a,
                         (a - b) * 100 if a is not None and b is not None else None, c.get("date"),
                         c.get("source") or brapi_futures.SOURCE, "CURVE BR")
        if tile:
            out.append(tile)
    return out


def _bracketed(vertices: list[tuple[int, float]], du: int) -> bool:
    return bool(vertices) and vertices[0][0] <= du <= vertices[-1][0]


def di_period_tiles(now_v: list[tuple[int, float]], base_v: list[tuple[int, float]], session: str, base_session: str,
                    source: str, period: str) -> list[dict]:
    """Constant-maturity DI1 1/2/5/10Y on each date from that date's own settlements (DU counted from that date);
    a tenor is shown only when both curves bracket it (no extrapolation)."""
    now_v, base_v = sorted(now_v), sorted(base_v)
    out = []
    for years in DI_YEARS:
        du = 252 * years
        if not (_bracketed(now_v, du) and _bracketed(base_v, du)):
            continue
        a, b = interp(now_v, du), interp(base_v, du)
        tile = bond_tile(f"DI{years}Y", f"Brasil DI {years}A", f"Brazil DI {years}Y", a,
                         (a - b) * 100 if a is not None and b is not None else None, session, source, "CURVE BR",
                         period, base_session)
        if tile:
            out.append(tile)
    return out


def ipca_tile(title: dict, points: list[dict], source: str, period: str = "1D", today: date | None = None) -> dict | None:
    """Tesouro IPCA+ real rate. 1D: latest base date vs the one before, only when that one is the previous session
    (a gap in the stored rates would turn a multi-day change into a '1-day' move). Longer periods: vs the rate on or
    before the period start (at most BASE_SLACK days earlier)."""
    pts = [p for p in points if p.get("buy_rate") is not None]
    if len(pts) < 2:
        return None
    year = (title.get("maturity") or "")[:4]
    a = pts[-1]
    if period == "1D":
        b = pts[-2]
        if not consecutive(b.get("date"), a.get("date")):
            return None
        spark = make_spark([p["buy_rate"] for p in pts[-SPARK_D30:]])
    else:
        start = period_start(period, today or date.today())
        prior = [p for p in pts if p["date"] <= start.isoformat()]
        if not prior or (start - date.fromisoformat(prior[-1]["date"])).days > BASE_SLACK or prior[-1] is a:
            return None
        b = prior[-1]
        spark = make_spark([p["buy_rate"] for p in pts if p["date"] >= b["date"]])
    return bond_tile(f"IPCA{year}", f"Tesouro IPCA+ {year}", f"Brazil IPCA+ {year}", a["buy_rate"],
                     (a["buy_rate"] - b["buy_rate"]) * 100, a.get("date"), source, "CURVE BR", period,
                     None if period == "1D" else b["date"], spark)


CG_MOVE = {"1D": "r24h", "1M": "r30d", "1Y": "r1y"}
CG_WINDOW = {"1M": "30d", "1Y": "365d"}  # CoinGecko's rolling windows (price_change_percentage_30d / _1y)
CG_DAYS = {"1M": 30, "1Y": 365}


def crypto_ok(r: dict) -> bool:
    sym, name, price = (r.get("symbol") or "").upper(), r.get("name") or "", r.get("price")
    if not sym or price is None or sym in NOT_CRYPTO or _DERIVED.search(name):
        return False
    r24 = r.get("r24h")
    return not (0.97 <= price <= 1.03 and r24 is not None and abs(r24) < 0.005)  # an unlisted stablecoin


def crypto_tiles(rows: list[dict], n: int = CRYPTO_N, chartable: set[str] | frozenset = frozenset(), period: str = "1D",
                 sparks: dict | None = None) -> list[dict]:
    """Coins that move with the crypto market (CoinGecko change for 1D/1M/1Y); only those in `chartable` get a chart
    command and a security. `sparks` = {symbol: (points, kind)}."""
    out = []
    key = CG_MOVE.get(period, "r24h")
    for r in rows:
        if not crypto_ok(r):
            continue
        sym, name, price, r_ = (r.get("symbol") or "").upper(), r.get("name") or "", r.get("price"), r.get(key)
        if r.get("r24h") is None or r.get("r24h") <= -1:
            continue  # the same eligible set for every period (an unlisted stablecoin needs r24h)
        if len(out) >= n:
            break
        if r_ is None or r_ <= -1:
            out.append(None)  # counts towards n (the same top-n coins for every period) but has no tile
            continue
        chart = sym in chartable
        sp, kind = (sparks or {}).get(sym, (None, None))
        t = _tile(sym, name, name, r_ * 100, "%", price, price - price / (1 + r_), r_ * 100,
                  r.get("updated") or r.get("last_updated"), coingecko.SOURCE,
                  f"{sym}-USD.CRYPTO CHART" if chart else "CRYPTO", f"{sym}-USD.CRYPTO" if chart else None, "",
                  r_ * 100, period, None, sp, kind if sp else None)
        if period in CG_WINDOW:
            t["window"] = CG_WINDOW[period]  # rolling window, not the board's base date (base_date stays None)
        out.append(t)
    return [x for x in out if x]


def equity_cmd(sym: str) -> tuple[str, str | None]:
    if sym == "^BVSP":
        return "IBOV.IDX CHART", "IBOV.IDX"
    return (f"{sym} TRA 1Y", None) if sym.startswith("^") else ("WEI", None)


def stock_cmd(sym: str, market: str) -> tuple[str, str]:
    return (f"{sym} US CHART", f"{sym}.US") if market == "US" else (f"{sym} CHART", sym)


def _month_before(prev: str, cur: str) -> bool:
    y, m = int(cur[:4]), int(cur[5:7])
    return prev[:7] == (f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}")


def _note(pt: str, en: str, error: bool = False) -> dict:
    return {"pt": pt, "en": en, **({"error": True} if error else {})}


# ------------------------------------------------------------------ perps (pure)

def perp_specs(rows: list[dict]) -> list[dict]:
    """Hyperliquid markets → GMM candidates [{col, row, pt, en, cmd, kind}] (kind "" | "inv" | "rate"): live,
    priced, at least PERP_MIN_VOLUME of 24 h notional volume, mapped by the catalogue (main DEX → crypto; the largest
    PERP_CRYPTO_N crypto and PERP_STOCKS_N stock perps by volume). The same underlying on several DEXes keeps its most
    traded market."""
    best: dict[tuple, dict] = {}
    crypto = []
    for r in rows:
        if r.get("delisted") or not r.get("mark") or r["mark"] <= 0 or (r.get("vol_usd") or 0) < PERP_MIN_VOLUME:
            continue
        sym = r.get("symbol") or ""
        if r.get("dex") == "":
            if sym.upper() not in NOT_CRYPTO:
                crypto.append({"col": "crypto", "row": r, "pt": f"{sym}-Perp", "en": f"{sym}-Perp", "cmd": None, "kind": ""})
            continue
        spec = None
        for col, cat in PERP_COLUMNS:
            if sym in cat:
                pt, en, cmd = cat[sym]
                spec = {"col": col, "pt": pt, "en": en, "cmd": cmd, "kind": ""}
        if sym in PERP_FX:
            pt, en, cmd, inv = PERP_FX[sym]
            spec = {"col": "fx", "pt": pt, "en": en, "cmd": cmd, "kind": "inv" if inv else ""}
        if sym in PERP_RATES:
            pt, en = PERP_RATES[sym]
            spec = {"col": "bonds", "pt": pt, "en": en, "cmd": "CURVE US", "kind": "rate"}
        if spec:
            k = (spec["col"], sym)
            if k not in best or (r.get("vol_usd") or 0) > (best[k]["row"].get("vol_usd") or 0):
                best[k] = {**spec, "row": r}
    vol = lambda s: -(s["row"].get("vol_usd") or 0)  # noqa: E731
    stocks = sorted((s for s in best.values() if s["col"] == "stocks"), key=vol)[:PERP_STOCKS_N]
    return [s for s in best.values() if s["col"] != "stocks"] + stocks + sorted(crypto, key=vol)[:PERP_CRYPTO_N]


def _perp_col(sym: str) -> str | None:
    for col, cat in PERP_COLUMNS:
        if sym in cat:
            return col
    return "fx" if sym in PERP_FX else "bonds" if sym in PERP_RATES else None


def perp_left_out(rows: list[dict]) -> tuple[dict, list, list]:
    """What the perp board leaves out, for the notes: ({column: [(symbol, 24 h volume)]} catalogued markets below
    PERP_MIN_VOLUME on every venue (rates excluded: the Juros note names them), [catalogued index/commodity/FX symbols
    with no live market], [(coin, volume)] HIP-3 markets above PERP_UNMAPPED_NOTE outside the catalogue)."""
    live = [r for r in rows if not r.get("delisted") and r.get("mark") and r["mark"] > 0]
    best: dict[str, float] = {}
    for r in live:
        if r.get("dex"):
            best[r["symbol"]] = max(best.get(r["symbol"], 0.0), r.get("vol_usd") or 0.0)
    thin: dict[str, list] = {}
    for sym, vol in sorted(best.items(), key=lambda x: -x[1]):
        col = _perp_col(sym)
        if col and col != "bonds" and vol < PERP_MIN_VOLUME:
            thin.setdefault(col, []).append((sym, vol))
    absent = [s for cat in (PERP_INDEX, PERP_COMMODITIES, PERP_FX) for s in cat if s not in best]
    unmapped = sorted(((r["coin"], r.get("vol_usd") or 0.0) for r in live if r.get("dex") and _perp_col(r["symbol"]) is None
                       and r["symbol"] not in PERP_EXCLUDED and (r.get("vol_usd") or 0) >= PERP_UNMAPPED_NOTE),
                      key=lambda x: -x[1])
    return thin, absent, unmapped


def _usd(v: float) -> tuple[str, str]:
    """(pt, en) short US$ amount: 89 mil / 89k, 4,2 mi / 4.2M."""
    if v >= 1e6:
        return f"{v / 1e6:.1f} mi".replace(".", ","), f"{v / 1e6:.1f}M"
    return f"{v / 1e3:.0f} mil", f"{v / 1e3:.0f}k"


def perp_info(r: dict) -> dict:
    mark, oracle, f = r.get("mark"), r.get("oracle"), r.get("funding_1h")
    return {"dex": r.get("dex") or "", "coin": r.get("coin"), "mark": mark, "oracle": oracle,
            "premium_pct": (mark / oracle - 1) * 100 if mark and oracle else None,
            "funding_1h_pct": f * 100 if f is not None else None, "funding_8h_pct": f * 800 if f is not None else None,
            "oi_usd": r.get("oi_usd"), "vol_usd": r.get("vol_usd"), "prev_24h": r.get("prev")}


def venue(dex: str) -> str:
    return f"{hl.SOURCE} ({dex})" if dex else f"{hl.SOURCE} (principal)"


def perp_tile(spec: dict, period: str, today: date, bars: list | None = None, asof: str | None = None,
              chartable: set | frozenset = frozenset()) -> tuple[dict | None, str | None]:
    """(tile, reason left out). 1D = mark vs the price 24 h ago (prevDayPx; "noprev": none, e.g. listed within the
    last 24 h); longer periods = mark vs the daily candle close on or before the period start ("nobars": candles not
    loaded yet; "young": listed after the start)."""
    r = spec["row"]
    mark = r["mark"]
    if period == "1D":
        base, bd = r.get("prev"), None
        if not base or base <= 0:
            return None, "noprev"
    else:
        if not bars:
            return None, "nobars"
        b = base_close([(hl.day(t), c) for t, c in bars], period_start(period, today))
        if not b:
            return None, "young"
        bd, base = b
    pct = mark / base - 1
    sym, kind = r["symbol"], spec["kind"]
    cmd = spec["cmd"]
    if spec["col"] == "crypto" and sym.upper() in chartable:
        cmd = f"{sym.upper()}-USD.CRYPTO CHART"
    common = dict(asof=asof, source=venue(r.get("dex") or ""), cmd=cmd, sec=None, state="p", period=period,
                  base_date=bd, perp=True, perp_info=perp_info(r))
    name = f"{sym}-Perp"
    if kind == "rate":
        d_bp = (mark - base) * 100
        t = _tile(r["coin"], f"{spec['pt']} · {name}", f"{spec['en']} · {name}", d_bp, "bp", mark, mark - base,
                  pct * 100, rank=-d_bp, **common)
    else:
        move = (base / mark - 1) * 100 if kind == "inv" else pct * 100
        t = _tile(r["coin"], name, name, move, "%", mark, mark - base, pct * 100, rank=move, **common)
    t["long_name"], t["long_name_en"] = spec["pt"], spec["en"]
    return t, None


def perp_spark(t: dict, spec: dict, period: str, today: date, bars: list | None) -> None:
    """Attach the period's path: hourly candles over 24 h (1D) or daily closes from the base date, then the mark."""
    if not bars:
        return
    if period == "1D":
        cut = (time.time() - 24 * 3600) * 1000
        closes = [c for ts, c in bars if ts >= cut]
    else:
        closes = [c for ts, c in bars if hl.day(ts) >= (t.get("base_date") or "")]
    sp = make_spark(closes, spec["row"]["mark"], invert=spec["kind"] == "inv")
    if sp:
        t["spark"], t["spark_kind"] = sp, "1h" if period == "1D" else "d"


# ------------------------------------------------------------------ loading

def _wei_symbols() -> list[str]:
    syms = [s for _, _, _, items in worldmarkets.GROUPS for s, *_ in items]
    return syms if config.BRAPI_TOKEN else [s for s in syms if s in worldmarkets.FREE]


def stock_quotes() -> dict:
    """The stocks column's quotes: one set of its own (2 brapi requests), cached STOCKS_TTL so the 60 s poll does not
    refetch it every minute (brapi quotes are delayed anyway; each tile shows the quote's own time)."""
    def fetch():
        return worldmarkets.quotes([s for s, *_ in STOCKS])
    data, ingested, stale = cached("gmm:stocks:quotes", STOCKS_TTL, fetch)
    if stale:
        raise _Stale(data, ingested)
    return data


class _Stale(SourceError):
    """A refresh failed and an older copy is served: the caller keeps the data and reports the failure."""

    def __init__(self, data, ingested):
        super().__init__(BRAPI, f"atualização falhou; cotações guardadas de {ingested}")
        self.data = data


def load_brapi() -> tuple[dict, dict]:
    """(quotes, errors): WEI's symbol set (shares its cache), the extra indices and FX (one more set) and the stocks
    (their own set, stock_quotes)."""
    quotes, errors = {}, {}
    try:
        quotes.update(worldmarkets.quotes(_wei_symbols()))
    except SourceError as e:
        errors["brapi WEI"] = str(e)
    if config.BRAPI_TOKEN:
        extra = [s for s, *_ in EXTRA_INDICES] + [s for s, *_ in FX if s not in quotes]
        try:
            quotes.update(worldmarkets.quotes(extra))
        except SourceError as e:
            errors["brapi"] = str(e)
        try:
            quotes.update(stock_quotes())
        except _Stale as e:
            quotes.update(e.data)
            errors["brapi (ações)"] = str(e)
        except SourceError as e:
            errors["brapi (ações)"] = str(e)
    return quotes, errors


def _hist_hit(key: str) -> tuple[list | None, bool]:
    """(series, fresh) of a cached {epoch, h} history; (None, False) when nothing is cached."""
    hit = json.loads(store.kv_get(key) or "null")
    if not hit:
        return None, False
    return [tuple(x) for x in hit["h"]], time.time() - hit["epoch"] < HIST_TTL


def histories(symbols: list[str], need: date | None = None) -> tuple[dict, dict]:
    """({symbol: [(date, close)]}, errors), fetching the misses 20 per brapi request.

    Without `need`: sharing WEI/GLCO's per-symbol cache (worldmarkets.history: key wei:hist:SYM, HIST_TTL, range=2y
    since 2026-10-30). With `need` (the 1Y base date): a series must hold a close on or before that date — a range=1y
    copy starts exactly a year back, so when that day was a weekend or holiday the 1Y base close is missing. Copies
    that don't reach `need` (e.g. older 1y entries still in the cache) are fetched with range=2y into GMM's own key
    (gmm:hist2y:SYM, same TTL). A failed refresh serves the older copy."""
    out, old, short, long_ = {}, {}, [], []
    s_need = need.isoformat() if need else None
    for s in dict.fromkeys(symbols):
        h, fresh = _hist_hit(f"wei:hist:{s}")
        if h is not None and fresh and (not s_need or (h and h[0][0] <= s_need)):
            out[s] = h
            continue
        if s_need:
            h2, fresh2 = _hist_hit(f"gmm:hist2y:{s}")
            if h2 is not None and fresh2:
                out[s] = h2  # fetched for this purpose within HIST_TTL (a series that starts later is as long as it gets)
                continue
            long_.append(s)
            if h2 or h:
                old[s] = h2 or h
        else:
            short.append(s)
            if h:
                old[s] = h
    if not config.BRAPI_TOKEN:
        short = [s for s in short if s in worldmarkets.FREE]
        long_ = [s for s in long_ if s in worldmarkets.FREE]
    errors = {}
    tok = {"token": config.BRAPI_TOKEN} if config.BRAPI_TOKEN else {}
    for miss, rng, prefix in ((short, "2y", "wei:hist:"), (long_, "2y", "gmm:hist2y:")):  # wei:hist is 2y (worldmarkets.history)
        for i in range(0, len(miss), 20):
            batch = miss[i:i + 20]
            q = {"range": rng, "interval": "1d", **tok}
            try:
                d = get_json(f"https://brapi.dev/api/quote/{urllib.parse.quote(','.join(batch), safe=',')}?{urllib.parse.urlencode(q)}",
                             "brapi")
            except SourceError as e:
                errors["brapi (histórico)"] = str(e)
                continue
            for r in d.get("results") or []:
                sym = r.get("symbol")
                h = sorted((time.strftime("%Y-%m-%d", time.gmtime(b["date"])), b["close"])
                           for b in r.get("historicalDataPrice") or [] if b.get("close") and b.get("date"))
                if sym in batch:  # an empty answer is cached too (as worldmarkets.history does): no refetch every poll
                    store.kv_set(f"{prefix}{sym}", json.dumps({"epoch": time.time(), "h": h}))
                    if h:
                        out[sym] = h
    for s, h in old.items():
        out.setdefault(s, h)
    return out, errors


def _no_base(q: dict | None, period: str, missing: list | None, pt: str, en: str) -> None:
    """Record an instrument that has a live quote but no base close for the period (left out of 1M/YTD/1Y)."""
    if period != "1D" and missing is not None and q and (q.get("last") or 0) > 0:
        missing.append((pt, en))


def equity_column(quotes: dict, hist: dict | None = None, period: str = "1D", missing: list | None = None) -> list[dict]:
    out = []
    specs = [(s, *EQUITY_LABELS.get(s, (pt, en))) for gid, _, _, items in worldmarkets.GROUPS if gid in EQUITY_GROUPS
             for s, pt, en, _ in items] + EXTRA_INDICES
    for sym, pt, en in specs:
        cmd, sec = equity_cmd(sym)
        tile = quote_tile(sym, pt, en, quotes.get(sym), BRAPI, cmd, sec, h=(hist or {}).get(sym), period=period)
        if tile:
            out.append(tile)
        else:
            _no_base(quotes.get(sym), period, missing, pt, en)
    return out


def stocks_column(quotes: dict, hist: dict | None = None, period: str = "1D", missing: list | None = None) -> list[dict]:
    out = []
    for sym, pt, en, market in STOCKS:
        cmd, sec = stock_cmd(sym, market)
        tile = quote_tile(sym, pt, en, quotes.get(sym), BRAPI, cmd, sec, h=(hist or {}).get(sym), period=period)
        if tile:
            out.append(tile)
        else:
            _no_base(quotes.get(sym), period, missing, pt, en)
    return out


def fx_column(quotes: dict, hist: dict | None = None, period: str = "1D", missing: list | None = None) -> list[dict]:
    out = []
    for s, pt, en in FX:
        tile = fx_tile(s, pt, en, quotes.get(s), (hist or {}).get(s), period)
        if tile:
            out.append(tile)
        else:
            _no_base(quotes.get(s), period, missing, pt, en)
    return out


def commodity_symbols() -> list[str]:
    return [s for _, _, _, items in commodities.GROUPS for s, *_ in items]


def commodity_column(hist: dict | None = None, period: str = "1D", missing: list | None = None) -> list[dict]:
    if not config.BRAPI_TOKEN:
        return []
    qs = commodities.quotes(commodity_symbols())  # same set as GLCO: shared 60 s cache
    out = []
    for _, _, _, items in commodities.GROUPS:
        for sym, pt, en, _unit in items:
            lpt, len_ = COMMODITY_LABELS.get(sym, (pt, en))
            sec = COMMODITY_SEC.get(sym)
            tile = quote_tile(sym, lpt, len_, qs.get(sym), BRAPI, f"{sec} CHART" if sec else "GLCO", sec,
                              h=(hist or {}).get(sym), period=period)
            if tile:
                out.append(tile)
            else:
                _no_base(qs.get(sym), period, missing, lpt, len_)
    return out


def _ipca_tiles(notes: list, errors: dict, period: str = "1D") -> list[dict]:
    td = brapi_tesouro.titles()
    today = date.today()
    out, gaps, stale = [], [], set()
    back = 45 if period == "1D" else (today - period_start(period, today)).days + 20
    for title in sorted((x for x in td.get("titles") or [] if x.get("name") == "Tesouro IPCA+" and x.get("maturity")),
                        key=lambda x: x["maturity"])[:6]:
        h = brapi_tesouro.history(title["symbol"], start=(today - timedelta(days=back)).isoformat())
        if h.get("stale") and h.get("error"):
            stale.add(h["error"])  # the refresh failed: only the rates stored earlier are there
        pts = h.get("points") or []
        tile = ipca_tile(title, pts, brapi_tesouro.SOURCE, period, today)
        if tile:
            out.append(tile)
        elif sum(p.get("buy_rate") is not None for p in pts) >= 2:
            gaps.append(title["maturity"][:4])
    if stale:
        errors["Tesouro Direto (histórico)"] = "; ".join(sorted(stale))
    if period == "1D":
        if not out:
            raise LookupError("Tesouro IPCA+: sem taxa da data-base anterior (pregão imediatamente antes) para comparar / Tesouro IPCA+: no rate for the previous base date (the session immediately before) to compare")
        if gaps:
            notes.append(_note(f"Tesouro IPCA+ {', '.join(gaps)}: sem a taxa da data-base anterior (pregão imediatamente antes) — fora do ranking.",
                               f"Tesouro IPCA+ {', '.join(gaps)}: no rate for the previous base date (the session right before) — left out."))
    else:
        if not out:
            raise LookupError(f"Tesouro IPCA+: sem taxa na data-base de {period} para comparar / Tesouro IPCA+: no rate on the base date of {period} to compare")
        if gaps:
            notes.append(_note(f"Tesouro IPCA+ {', '.join(gaps)}: sem taxa na data-base de {period} — fora do ranking.",
                               f"Tesouro IPCA+ {', '.join(gaps)}: no rate at the {period} base date — left out."))
    return out


def _di_board() -> dict:
    """The DI1 settlement curve of the latest session with each vertex's Δ and the date it is measured from."""
    ts = brapi_futures.term_structure("DI1")
    b = futures.board("DI1", ts["contracts"], prev=None if ts.get("fixture") else brapi_futures.previous_bar)
    di = [{"symbol": r["symbol"], "du": r["du"], "rate": r["rate"] * 100, "chg_bp": r.get("chg_bp"), "date": r.get("date"),
           "chg_from": r.get("chg_from")}
          for r in b["rows"] if r.get("du") and r["du"] > 0 and r.get("rate") is not None and not r.get("expired")]
    return {"date": b["session"], "di": di, "source": ts.get("source")}


def _di_curve() -> dict:
    """DI1 board whose Δ compares the latest session with the one right before. Settlements are stored only for
    the sessions the app has seen, so a vertex bracketing 1/2/5/10 years whose stored previous bar is missing or
    older than the previous session gets its contract history (brapi Pro, 6 h snapshot) and the board is rebuilt."""
    c = _di_board()
    need = sorted({r["symbol"] for years in DI_YEARS for r in bracket(c["di"], 252 * years)
                   if r.get("symbol") and r.get("date") == c["date"] and not di_ok(r, c["date"])})
    if need and config.BRAPI_TOKEN and config.MODE != "fixtures":
        for sym in need[:8]:
            try:
                brapi_futures.history(sym)
            except (SourceError, LookupError):
                continue
        c = _di_board()
    return c


def _di(notes: list) -> list[dict]:
    c = _di_curve()
    tiles = di_tiles(c)
    if not tiles:
        raise LookupError(f"DI1: sem ajuste do pregão anterior a {c['date']} para comparar / DI1: no settlement for the session before {c['date']} to compare")
    have = {x["id"] for x in tiles}
    missing = [f"{y}A" for y in DI_YEARS if f"DI{y}Y" not in have]
    if missing:
        notes.append(_note(f"DI1 {', '.join(missing)}: sem vértices com ajuste do pregão anterior em volta do prazo — fora do ranking.",
                           f"DI1 {', '.join(y[:-1] + 'Y' for y in missing)}: no vertices with the previous session's settlement around the tenor — left out."))
    return tiles


def _last_session_on_or_before(d: date) -> date:
    while not futures.is_trading_day(d):
        d -= timedelta(days=1)
    return d


def _di_bars_at(day: str) -> dict[str, float]:
    """{DI1 symbol: settlement rate %} stored for one session (expired contracts included)."""
    brapi_futures.stored_bars("DI1F00")  # creates the table on a fresh database
    rows = store.rows("SELECT symbol, settle_rate FROM brapi_fut_bar WHERE root='DI1' AND date=? AND settle_rate IS NOT NULL",
                      (day,))
    return {r["symbol"]: r["settle_rate"] * 100 for r in rows}


def _base_vertices(bars: dict[str, float], base: date) -> list[tuple[int, float]]:
    out = []
    for sym, rate in bars.items():
        exp = futures.expiry_for(sym)
        if exp and exp > base:
            out.append((futures.du(base, exp), rate))
    return sorted(out)


def _di_period(notes: list, period: str) -> list[dict]:
    """DI1 1/2/5/10Y over 1M/YTD/1Y: today's settlement curve vs the curve of the B3 session on or before the period
    start, each from its own stored settlements. Missing bars at the base session are fetched for the contracts
    around the tenors (brapi Pro contract history, ≈1 year; up to 8 per call); a tenor still not bracketed is left out."""
    c = _di_board()
    today = date.today()
    base = _last_session_on_or_before(period_start(period, today))
    now_v = sorted((r["du"], r["rate"]) for r in c["di"] if r.get("date") == c["date"])
    bars = _di_bars_at(base.isoformat())
    base_v = _base_vertices(bars, base)
    if any(not _bracketed(base_v, 252 * y) for y in DI_YEARS) and config.BRAPI_TOKEN and config.MODE != "fixtures":
        live = [(futures.du(base, futures.expiry_for(r["symbol"])), r["symbol"]) for r in c["di"]
                if r.get("symbol") and futures.expiry_for(r["symbol"]) and r["symbol"] not in bars]
        want = sorted({sym for y in DI_YEARS for _, sym in sorted(live, key=lambda x: abs(x[0] - 252 * y))[:2]})
        for sym in want[:8]:
            try:
                brapi_futures.history(sym)
            except (SourceError, LookupError):
                continue
        bars = _di_bars_at(base.isoformat())
        base_v = _base_vertices(bars, base)
    tiles = di_period_tiles(now_v, base_v, c["date"], base.isoformat(), c.get("source") or brapi_futures.SOURCE, period)
    have = {x["id"] for x in tiles}
    missing = [y for y in DI_YEARS if f"DI{y}Y" not in have]
    if missing:
        notes.append(_note(f"DI1 {', '.join(f'{y}A' for y in missing)}: sem ajustes guardados em {base.isoformat()} em volta do prazo — fora do ranking de {period}.",
                           f"DI1 {', '.join(f'{y}Y' for y in missing)}: no stored settlements on {base.isoformat()} around the tenor — left out of {period}."))
    return tiles


def _jgb_last_close() -> dict:
    """The last date of MoF's historical JGB file: {"tenors", "rows": {date: values}}."""
    t = jgb_boe.parse_mof(get_bytes(MOF_ALL_URL, jgb_boe.MOF).decode("utf-8", "replace"))
    dates = [d for d, v in t["rows"].items() if any(x is not None for x in v)]
    if not dates:
        raise SourceError(jgb_boe.MOF, "arquivo histórico sem datas / historical file without dates")
    return {"tenors": t["tenors"], "rows": {dates[-1]: t["rows"][dates[-1]]}}


def _jgb_recent() -> dict:
    """The last 400 days of MoF's historical JGB file (it runs to the end of the previous month)."""
    t = jgb_boe.parse_mof(get_bytes(MOF_ALL_URL, jgb_boe.MOF).decode("utf-8", "replace"))
    cut = (date.today() - timedelta(days=400)).isoformat()
    return {"tenors": t["tenors"], "rows": {d: v for d, v in t["rows"].items() if d >= cut}}


def _align(src: dict, tenors: list) -> dict:
    idx = {label: i for i, (label, _) in enumerate(src["tenors"])}
    return {d: [v[idx[label]] if label in idx else None for label, _ in tenors] for d, v in src["rows"].items()}


def _jgb_rows(notes: list, period: str = "1D") -> dict:
    """{tenors, rows}: MoF's current-month table, plus the previous month's last date when the month so far has a
    single date (the first business day of each month), so the 1-day change exists then too; for longer periods
    the historical file's last 400 days."""
    data, _, _ = cached("curve:jgb", curves.TTL, jgb_boe.jgb)  # same cache as YIELDS
    tenors, rows = data["tenors"], data["rows"]
    dates = sorted(d for d, v in rows.items() if any(x is not None for x in v))
    if period != "1D":
        hist, _, _ = cached(f"gmm:jgb-hist:{date.today().isoformat()[:7]}", 24 * 3600, _jgb_recent)
        return {"tenors": tenors, "rows": {**_align(hist, tenors), **rows}}
    if len(dates) == 1:
        prev, _, _ = cached(f"gmm:jgb-prev:{dates[0][:7]}", curves.TTL, _jgb_last_close)
        (pday, pvals), = prev["rows"].items()
        if _month_before(pday, dates[0]):
            idx = {label: i for i, (label, _) in enumerate(prev["tenors"])}
            rows = {pday: [pvals[idx[label]] if label in idx else None for label, _ in tenors], **rows}
        else:
            notes.append(_note(f"MoF Japão: o arquivo do mês só tem {dates[0]} e o histórico ainda não traz o mês anterior — JGB sem variação de 1 dia.",
                               f"MoF Japan: the month's file has only {dates[0]} and the historical file lacks the previous month yet — no 1-day JGB change."))
    elif not dates:
        notes.append(_note("MoF Japão: arquivo do mês ainda sem taxas — JGB fora do ranking.",
                           "MoF Japan: the month's file has no yields yet — JGBs left out."))
    return {"tenors": tenors, "rows": rows}


def _jgb_table(notes: list) -> dict:
    t = _jgb_rows(notes)
    return {**curves.compare_table(t["tenors"], t["rows"]), "_rows": t}


def _us_rows() -> dict:
    """US Treasury nominal par yields of this year and last year (the cache CURVE US uses)."""
    return curves._ust_merged("nominal")[0]


def _eu_rows() -> dict:
    """ECB AAA spot yields of the last 400 days (the cache CURVE EU uses)."""
    data, _, _ = cached("curve:ecb:A", curves.TTL, lambda: ecb.yield_curve(date.today() - timedelta(days=400), "A"))
    tenors = [[k, v] for k, v in ecb.YC_TENORS.items() if k in data]
    dates = sorted({d for s in data.values() for d in s})
    return {"tenors": tenors, "rows": {d: [data[k].get(d) for k, _ in tenors] for d in dates}}


def _uk_rows(period: str) -> dict:
    if period == "1D":
        data, _, _ = cached("curve:boe", curves.TTL, jgb_boe.gilts)  # same cache as YIELDS
    else:
        data, _, _ = cached("gmm:boe-400", curves.TTL, lambda: jgb_boe.gilts(400))
    return data


def _rows_tiles(tbl: dict, period: str, prefix: str, pt: str, en: str, years: tuple, source: str, cmd: str,
                missing: list) -> list[dict]:
    if period == "1D":
        return curve_tiles(curves.compare_table(tbl["tenors"], tbl["rows"]), prefix, pt, en, years, source, cmd,
                           tbl["rows"], tbl["tenors"])
    tiles, miss = period_curve_tiles(tbl, period, date.today(), prefix, pt, en, years, source, cmd)
    missing.extend(miss)
    return tiles


def _bonds_fresh(period: str = "1D") -> tuple[list[dict], dict, list[dict]]:
    tiles, errors, notes, missing = [], {}, [], []

    def add(name, fn):
        try:
            tiles.extend(fn())
        except Exception as e:  # noqa: BLE001 — one curve failing must not hide the others; the message is shown
            errors[name] = str(e) or type(e).__name__

    years4 = (2, 5, 10, 30)
    add("US Treasury", lambda: _rows_tiles(_us_rows(), period, "US", "EUA", "US", years4, ust.SOURCE, "CURVE US", missing))
    add("ECB", lambda: _rows_tiles(_eu_rows(), period, "EU", "Euro AAA", "Euro AAA", years4, ecb.SOURCE, "CURVE EU", missing))
    add("MoF Japan", lambda: _rows_tiles(_jgb_rows(notes, period), period, "JP", "Japão", "Japan", years4, jgb_boe.MOF, "YIELDS", missing))
    add("Bank of England", lambda: _rows_tiles(_uk_rows(period), period, "UK", "R. Unido", "UK", (5, 10), jgb_boe.BOE, "YIELDS", missing))
    add("B3 DI1", lambda: _di(notes) if period == "1D" else _di_period(notes, period))
    add("Tesouro Direto", lambda: _ipca_tiles(notes, errors, period))
    if missing:
        notes.append(_note(f"Juros {', '.join(missing)}: sem fechamento oficial até {BASE_SLACK} dias antes da data-base de {period} — fora do ranking.",
                           f"Rates {', '.join(missing)}: no official close within {BASE_SLACK} days before the {period} base date — left out."))
    return tiles, errors, notes


def bond_column(period: str = "1D") -> tuple[list[dict], dict, list[dict]]:
    """End-of-day yields change once a day: recomputed every BONDS_TTL, not every minute."""
    key = f"gmm:bonds:{period}"
    hit = json.loads(store.kv_get(key) or "null")
    if hit and time.time() - hit["epoch"] < BONDS_TTL:
        return hit["tiles"], hit["errors"], hit.get("notes") or []
    tiles, errors, notes = _bonds_fresh(period)
    store.kv_set(key, json.dumps({"epoch": time.time(), "tiles": tiles, "errors": errors, "notes": notes}, ensure_ascii=False))
    return tiles, errors, notes


def chartable_coins() -> set[str]:
    """Coins with a USD pair the worker can chart (see COINBASE_PRODUCTS above)."""
    def fetch():
        rows = get_json(COINBASE_PRODUCTS, "Coinbase")
        live = [p for p in rows if isinstance(p, dict)] if isinstance(rows, list) else []
        bases = sorted({str(p.get("base_currency") or "").upper() for p in live if p.get("quote_currency") == "USD"
                        and p.get("status") == "online" and not p.get("trading_disabled")} - {""})
        if not bases:
            raise SourceError("Coinbase", "lista de produtos vazia ou em formato inesperado / product list empty or in an unexpected format")
        return bases
    try:
        data, _, _ = cached("gmm:coinbase-usd", PRODUCTS_TTL, fetch)
    except SourceError:
        return set(CHARTABLE_FALLBACK)
    return set(data) | BINANCE_USD


def _cg_hourly() -> dict[str, list[float]]:
    """CoinGecko's hourly 7-day series per symbol from the very request (and 120 s cache) coingecko.markets makes."""
    raw = coingecko._get("/coins/markets", {"vs_currency": "usd", "order": "market_cap_desc", "per_page": 100, "page": 1,
                                            "sparkline": "true", "price_change_percentage": "1h,24h,7d,30d,1y"}, 120) or []
    return {str(r.get("symbol") or "").upper(): ((r.get("sparkline_in_7d") or {}).get("price") or [])
            for r in raw if isinstance(r, dict)}


def _load_candles(coins: list[str], interval: str) -> dict[str, list]:
    """{coin: bars} for the coins whose candles are cached or could be fetched within the request budget (in order:
    callers put the most important first)."""
    out = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for coin, c in zip(coins, pool.map(lambda x: hl.candles(x, interval), coins)):
            if c and c.get("bars"):
                out[coin] = c["bars"]
    return out


def _interleave(groups: list[list]) -> list:
    """Round-robin over the groups (each already in priority order), so every column gets its first items early."""
    out, i = [], 0
    while any(i < len(g) for g in groups):
        out += [g[i] for g in groups if i < len(g)]
        i += 1
    return out


def crypto_column(period: str = "1D", notes: list | None = None) -> list[dict]:
    rows = coingecko.markets("usd", 100)  # same request and cache as CRYPTO
    chartable = chartable_coins()
    today = date.today()
    elig = [r for r in rows if crypto_ok(r) and r.get("r24h") is not None and r["r24h"] > -1][:CRYPTO_N]
    sparks: dict = {}
    if period == "1D":
        try:
            hourly = _cg_hourly()
            sparks = {s: (make_spark(v[-25:]), "cg1h") for s, v in hourly.items() if len(v) >= 2}
        except SourceError:
            sparks = {}
        return crypto_tiles(rows, chartable=chartable, sparks=sparks)
    # Longer periods: the shape (and YTD itself) from the coin's main-DEX Hyperliquid perp, when there is one.
    try:
        snap = hl.markets("")
    except (SourceError, hl.Busy):
        snap = {"rows": [], "ingested_at": None}
    hlrows = {r["symbol"].upper(): r for r in snap["rows"] if not r.get("delisted")}
    coins = [hlrows[r["symbol"].upper()]["coin"] for r in elig if r["symbol"].upper() in hlrows]
    bars = _load_candles(coins, "1d")
    # The sparkline covers the number's own window: YTD from the board's base date; 1M/1Y (CoinGecko's rolling 30 /
    # 365 days from now) from the close of the UTC day before the window opens — the daily close nearest its start.
    start = period_start(period, today) if period == "YTD" else today - timedelta(days=CG_DAYS[period] + 1)
    for r in elig:
        h = hlrows.get(r["symbol"].upper())
        b = h and bars.get(h["coin"])
        if b:
            base = base_close([(hl.day(t), c) for t, c in b], start)
            if base:
                sparks[r["symbol"].upper()] = (make_spark([c for t, c in b if hl.day(t) >= base[0]], h.get("mark")), "hl1d")
    if period != "YTD":
        return crypto_tiles(rows, chartable=chartable, period=period, sparks=sparks)
    out, left = [], []
    for r in elig:
        sym = r["symbol"].upper()
        h = hlrows.get(sym)
        if not h or not h.get("mark"):
            left.append(sym)
            continue
        spec = {"col": "crypto", "row": h, "pt": r.get("name") or sym, "en": r.get("name") or sym, "cmd": None, "kind": ""}
        t, why = perp_tile(spec, period, today, bars.get(h["coin"]), None, chartable)
        if not t:
            left.append(sym)
            continue
        t["name"] = t["name_en"] = f"{r.get('name') or sym} (perp)"
        t["asof"] = snap.get("ingested_at")
        perp_spark(t, spec, period, today, bars.get(h["coin"]))
        t["spark_kind"] = "hl1d" if t.get("spark") else None
        out.append(t)
    if notes is not None:
        notes.append(_note("Cripto YTD: a CoinGecko não dá a variação no ano; ela vem dos candles diários do perp da moeda na Hyperliquid (preço de perp, não spot)"
                           + (f" — sem perp ou sem histórico ainda: {', '.join(left[:12])}{'…' if len(left) > 12 else ''}." if left else "."),
                           "Crypto YTD: CoinGecko gives no year-to-date change; it comes from the daily candles of the coin's Hyperliquid perp (perp price, not spot)"
                           + (f" — no perp or no history yet: {', '.join(left[:12])}{'…' if len(left) > 12 else ''}." if left else ".")))
    return out


def _run(fn, errors: dict, name: str):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 — a failing source leaves the other columns; the message is shown
        errors[name] = str(e) or type(e).__name__
        return None


def _columns(tiles: dict, sources: dict, perp_cols: set, pending: dict | None = None) -> list[dict]:
    """`pending` = {column: candidates still waiting for data (perp candles)}: the column ranks a partial set and says
    so in its header. `window` = the rolling window of a column whose numbers do not use the board's base date."""
    columns = []
    for cid, pt, en, unit in COLUMNS:
        ts = tiles.get(cid) or []
        up, down = rank(ts)
        dates = [x["asof"] for x in ts if x.get("asof")]
        wins = {x.get("window") for x in ts} - {None}
        columns.append({"id": cid, "name": pt, "name_en": en, "unit": unit, "up": up, "down": down, "n": len(ts),
                        "n_up": sum(x["rank"] > 0 for x in ts), "n_down": sum(x["rank"] < 0 for x in ts),
                        "source": sources.get(cid) or "—", "asof": max(dates) if dates else None, "perp": cid in perp_cols,
                        "pending": (pending or {}).get(cid, 0), "window": wins.pop() if len(wins) == 1 else None})
    return columns


def _period_notes(period: str, today: date) -> list[dict]:
    if period == "1D":
        return [_note("Títulos: Maiores altas = preço sobe = juro cai (bp negativo); variação de 1 dia nos fechamentos oficiais.",
                      "Bonds: Most Up = price up = yield down (negative bp); 1-day change of official closing yields.")]
    s = period_start(period, today).isoformat()
    return [_note(f"{period}: do último fechamento até {s} (inclusive) ao último preço; a mesma data-base em todas as colunas. "
                  "Cripto 1M/1Y: variação de 30 dias / 1 ano corridos da CoinGecko.",
                  f"{period}: from the last close on or before {s} to the latest price; the same base date in every column. "
                  "Crypto 1M/1Y: CoinGecko's rolling 30-day / 1-year change."),
            _note(f"Juros: Maiores altas = juro cai (bp negativo); variação em bp desde o fechamento oficial em {s} ou o anterior mais próximo (até {BASE_SLACK} dias).",
                  f"Rates: Most Up = yield down (negative bp); change in bp since the official close on {s} or the nearest one before (up to {BASE_SLACK} days).")]


def build(period: str = "1D") -> dict:
    period = norm_period(period)
    today = date.today()
    errors: dict[str, str] = {}
    extra_notes: list[dict] = []
    miss: dict[str, list] = {"equity": [], "stocks": [], "commodities": [], "fx": []}
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_brapi = pool.submit(_run, load_brapi, errors, "brapi")
        f_bd = pool.submit(_run, lambda: bond_column(period), errors, "títulos")
        f_cr = pool.submit(_run, lambda: crypto_column(period, extra_notes), errors, coingecko.SOURCE)
        hist_syms = ([s for gid, _, _, items in worldmarkets.GROUPS if gid in EQUITY_GROUPS for s, *_ in items]
                     + [s for s, *_ in EXTRA_INDICES] + [s for s, *_ in STOCKS] + [s for s, *_ in FX]
                     + (commodity_symbols() if config.BRAPI_TOKEN else []))
        need = period_start("1Y", today) if period == "1Y" else None
        f_hist = pool.submit(_run, lambda: histories(hist_syms, need), errors, "brapi (histórico)")
        hist, hist_err = f_hist.result() or ({}, {})
        f_cm = pool.submit(_run, lambda: commodity_column(hist, period, miss["commodities"]), errors, "brapi (futuros)")
        brapi_q, brapi_err = f_brapi.result() or ({}, {})
        bonds, bond_err, bond_notes = f_bd.result() or ([], {}, [])
        tiles = {"equity": _run(lambda: equity_column(brapi_q, hist, period, miss["equity"]), errors, "brapi (índices)") or [],
                 "stocks": _run(lambda: stocks_column(brapi_q, hist, period, miss["stocks"]), errors, "brapi (ações)") or [],
                 "bonds": bonds, "commodities": f_cm.result() or [],
                 "fx": _run(lambda: fx_column(brapi_q, hist, period, miss["fx"]), errors, "brapi (câmbio)") or [],
                 "crypto": f_cr.result() or []}
    errors.update(brapi_err)
    errors.update(bond_err)
    if period != "1D":
        errors.update(hist_err)
        for cid, cpt, cen, _ in COLUMNS:
            names = miss.get(cid) or []
            if names:
                pts, ens = [p for p, _ in names], [e for _, e in names]
                more = "…" if len(names) > 12 else ""
                extra_notes.append(_note(
                    f"{cpt} {period}: sem fechamento-base em {period_start(period, today).isoformat()} ou antes para {', '.join(pts[:12])}{more} — fora do ranking.",
                    f"{cen} {period}: no base close on or before {period_start(period, today).isoformat()} for {', '.join(ens[:12])}{more} — left out."))
    crypto_perp = period == "YTD"
    sources = {"equity": BRAPI, "stocks": BRAPI, "commodities": BRAPI, "fx": BRAPI,
               "bonds": " · ".join(dict.fromkeys(x["source"] for x in bonds)) or "—",
               "crypto": (f"{hl.SOURCE} (perp, candles diários)" if crypto_perp else f"{coingecko.SOURCE} ({coingecko.ATTRIBUTION})")}
    notes = _period_notes(period, today) + [
        _note("Sem CDS soberano diário gratuito: a coluna Sovereign CDS do Bloomberg virou Cripto; os níveis anuais de CDS (Damodaran) ficam na faixa abaixo do quadro.",
              "No free daily sovereign CDS: Bloomberg's Sovereign CDS column is Crypto here; the annual CDS levels (Damodaran) are in the strip below the board.")]
    if not config.BRAPI_TOKEN:
        notes.append(_note("Sem token brapi: índices internacionais, ações, commodities e câmbio indisponíveis. Configure em SOURCES.",
                           "No brapi token: international indices, stocks, commodities and FX unavailable. Set it in SOURCES."))
    notes += bond_notes + extra_notes
    for name, msg in errors.items():
        notes.append(_note(f"{name}: {msg}", f"{name}: {msg}", error=True))
    return {"period": period, "src": "official", "start": (period_start(period, today) or today).isoformat() if period != "1D" else None,
            "columns": _columns(tiles, sources, {"crypto"} if crypto_perp else set()), "fetched_at": now_iso(),
            "sources": sources, "notes": notes, "errors": errors, "limited": not config.BRAPI_TOKEN}


def build_perp(period: str = "1D") -> dict:
    """Every column from Hyperliquid perps where they exist; Juros falls back to official yields of the same period
    unless at least PERP_RATES_MIN rate perps clear PERP_MIN_VOLUME and all of them have data for the period."""
    period = norm_period(period)
    today = date.today()
    errors: dict[str, str] = {}
    notes: list[dict] = []
    try:
        rows, dex_err, asof = hl.all_markets()
    except Exception as e:  # noqa: BLE001 — Hyperliquid failing in any way leaves the official Juros column and a note
        rows, dex_err, asof = [], {}, {}
        errors[hl.SOURCE] = str(e) or type(e).__name__
    for dex, msg in dex_err.items():
        errors[f"{hl.SOURCE} {dex}"] = msg
    specs = perp_specs(rows)
    rate_specs = [s for s in specs if s["col"] == "bonds"]
    if len(rate_specs) < PERP_RATES_MIN:
        specs = [s for s in specs if s["col"] != "bonds"]
    chartable = _run(chartable_coins, {}, "Coinbase") or set(CHARTABLE_FALLBACK)
    by_col: dict[str, list[dict]] = {}
    for s in specs:
        by_col.setdefault(s["col"], []).append(s)
    for col in by_col.values():
        col.sort(key=lambda s: -(s["row"].get("vol_usd") or 0))
    daily: dict[str, list] = {}
    if period != "1D":
        daily = _load_candles([s["row"]["coin"] for s in _interleave(list(by_col.values()))], "1d")
    tiles: dict[str, list[dict]] = {}
    pending: dict[str, int] = {}
    young: dict[str, list[str]] = {}
    noprev: list[str] = []
    spec_of: dict[str, dict] = {}
    for s in specs:
        coin = s["row"]["coin"]
        t, why = perp_tile(s, period, today, daily.get(coin), asof.get(s["row"].get("dex") or ""), chartable)
        if not t:
            if why == "nobars":
                pending[s["col"]] = pending.get(s["col"], 0) + 1
            elif why == "young":
                young.setdefault(s["col"], []).append(f"{s['row']['symbol']}-Perp")
            elif why == "noprev":
                noprev.append(f"{s['row']['symbol']}-Perp")
            continue
        if period != "1D":
            perp_spark(t, s, period, today, daily.get(coin))
        spec_of[t["id"]] = s
        tiles.setdefault(s["col"], []).append(t)
    # Juros: rate perps only when enough of them are liquid and every one has data for the period (a column never
    # mixes perp and official yields); otherwise the official yields of the same period, with the actual reason.
    use_rates = len(rate_specs) >= PERP_RATES_MIN and len(tiles.get("bonds") or []) == len(rate_specs)
    perp_cols = {"equity", "stocks", "commodities", "fx", "crypto"} | ({"bonds"} if use_rates else set())
    if not use_rates:
        vols = {r["coin"]: r.get("vol_usd") or 0.0 for r in rows
                if r.get("symbol") in PERP_RATES and r.get("dex") and not r.get("delisted")}
        listed_pt = ", ".join(f"{c} ({_usd(v)[0]})" for c, v in sorted(vols.items()))
        listed_en = ", ".join(f"{c} ({_usd(v)[1]})" for c, v in sorted(vols.items()))
        if len(rate_specs) >= PERP_RATES_MIN:
            waiting = pending.get("bonds", 0)
            late = young.get("bonds", [])
            why_pt = (f"{len(rate_specs)} perps de taxa líquidos, mas " + " e ".join(filter(None, [
                f"{waiting} ainda sem candles diários" if waiting else "", f"{', '.join(late)} listados depois da data-base" if late else ""])))
            why_en = (f"{len(rate_specs)} liquid rate perps, but " + " and ".join(filter(None, [
                f"{waiting} without daily candles yet" if waiting else "", f"{', '.join(late)} listed after the base date" if late else ""])))
        elif rate_specs:
            why_pt = (f"só {len(rate_specs)} perp de taxa com volume de 24 h ≥ US$ {_usd(PERP_MIN_VOLUME)[0]} (mínimo {PERP_RATES_MIN} para formar a coluna)"
                      + (f": {listed_pt}" if listed_pt else ""))
            why_en = (f"only {len(rate_specs)} rate perp with 24 h volume ≥ US$ {_usd(PERP_MIN_VOLUME)[1]} (at least {PERP_RATES_MIN} needed)"
                      + (f": {listed_en}" if listed_en else ""))
        else:
            why_pt = f"perps de taxa abaixo do volume mínimo de US$ {_usd(PERP_MIN_VOLUME)[0]}" + (f" ({listed_pt} em 24 h)" if listed_pt else " (nenhum listado)")
            why_en = f"rate perps below the US$ {_usd(PERP_MIN_VOLUME)[1]} minimum volume" + (f" ({listed_en} in 24 h)" if listed_en else " (none listed)")
        pending.pop("bonds", None)
        young.pop("bonds", None)
        bonds, bond_err, bond_notes = _run(lambda: bond_column(period), errors, "títulos") or ([], {}, [])
        tiles["bonds"] = bonds
        errors.update(bond_err)
        notes += bond_notes
        notes.append(_note(f"Juros: {why_pt} — a coluna mostra os juros oficiais do mesmo período.",
                           f"Rates: {why_en} — the column shows official yields for the same period."))
    # 1D: hourly candles for the tiles on screen only, best-ranked first.
    ranked = {cid: rank(ts) for cid, ts in tiles.items()}
    if period == "1D":
        order = _interleave([[t for pair in zip(up + [None] * N, down + [None] * N) for t in pair if t]
                             for up, down in ranked.values()])
        order = [t for t in order if t.get("perp") and t["id"] in spec_of]
        hourly = _load_candles([t["id"] for t in order], "1h")
        for t in order:
            perp_spark(t, spec_of[t["id"]], period, today, hourly.get(t["id"]))
        missing_spark = sum(1 for t in order if not t.get("spark"))
        if missing_spark:
            notes.append(_note(f"{missing_spark} sparklines de 1 h ainda não carregadas (limite de requisições da Hyperliquid) — aparecem nas próximas atualizações.",
                               f"{missing_spark} hourly sparklines not loaded yet (Hyperliquid request limit) — they appear on the next refreshes."))
    dexes = sorted({s["row"].get("dex") for s in specs if s["row"].get("dex")})
    sources = {cid: f"{hl.SOURCE} ({' · '.join(sorted({s['row'].get('dex') or 'principal' for s in by_col.get(cid, [])})) or '—'})"
               for cid in perp_cols}
    if "bonds" not in perp_cols:
        sources["bonds"] = " · ".join(dict.fromkeys(x["source"] for x in tiles.get("bonds") or [])) or "—"
    notes = [_note(f"Perps da Hyperliquid ({'/'.join(dexes) or '—'}): contratos sintéticos 24/7 — fora do pregão do ativo o preço vem do mercado de perp, não da bolsa. "
                   f"Só mercados com volume de 24 h ≥ US$ {PERP_MIN_VOLUME / 1e3:,.0f} mil; pré-IPO/privados (SpaceX, OpenAI, Anthropic…) e ETFs alavancados ficam de fora.",
                   f"Hyperliquid perps ({'/'.join(dexes) or '—'}): synthetic 24/7 contracts — outside the underlying's session the price comes from the perp market, not the exchange. "
                   f"Only markets with 24 h volume ≥ US$ {PERP_MIN_VOLUME / 1e3:,.0f}k; pre-IPO/private markets (SpaceX, OpenAI, Anthropic…) and leveraged ETFs are left out."),
             _note("1D = preço de marcação contra o de 24 h atrás (prevDayPx)." if period == "1D" else
                   f"{period}: da marcação atual contra o fechamento do candle diário (UTC) em {period_start(period, today).isoformat()} ou antes.",
                   "1D = mark price vs the price 24 h ago (prevDayPx)." if period == "1D" else
                   f"{period}: current mark vs the daily candle (UTC) close on or before {period_start(period, today).isoformat()}."),
             _note("Brasil: só há perp do EWZ (ETF de Brasil em NY); ações, DI e Tesouro não têm perp.",
                   "Brazil: only the EWZ perp exists (the US-listed Brazil ETF); B3 stocks, DI and Tesouro have none.")] + notes
    n_pending = sum(pending.values())
    if n_pending:
        cols_pt = ", ".join(f"{pt} {pending[c]}" for c, pt, _, _ in COLUMNS if pending.get(c))
        cols_en = ", ".join(f"{en} {pending[c]}" for c, _, en, _ in COLUMNS if pending.get(c))
        notes.append(_note(f"{n_pending} perps ainda sem candles diários ({cols_pt}) — limite de requisições da Hyperliquid (≈15–20 por minuto): "
                           "essas colunas ranqueiam um conjunto parcial (marcado 'parcial' no cabeçalho) até as próximas atualizações.",
                           f"{n_pending} perps without daily candles yet ({cols_en}) — Hyperliquid request limit (≈15–20 a minute): "
                           "those columns rank a partial set (marked 'partial' in the header) until the next refreshes."))
    late = [x for c, *_ in COLUMNS for x in young.get(c, [])]
    if late:
        notes.append(_note(f"Listados depois da data-base de {period} (fora do ranking): {', '.join(late[:12])}{'…' if len(late) > 12 else ''}.",
                           f"Listed after the {period} base date (left out): {', '.join(late[:12])}{'…' if len(late) > 12 else ''}."))
    if noprev:
        notes.append(_note(f"Sem preço de 24 h atrás (listados há menos de um dia; fora do 1D): {', '.join(noprev[:12])}{'…' if len(noprev) > 12 else ''}.",
                           f"No price from 24 h ago (listed less than a day ago; left out of 1D): {', '.join(noprev[:12])}{'…' if len(noprev) > 12 else ''}."))
    thin, absent, unmapped = perp_left_out(rows)
    if thin or absent:
        name = {c: (pt, en) for c, pt, en, _ in COLUMNS}
        parts_pt = [f"{name[c][0]}: {', '.join(f'{s} ({_usd(v)[0]})' for s, v in thin[c][:8])}" for c, *_ in COLUMNS if thin.get(c)]
        parts_en = [f"{name[c][1]}: {', '.join(f'{s} ({_usd(v)[1]})' for s, v in thin[c][:8])}" for c, *_ in COLUMNS if thin.get(c)]
        notes.append(_note(
            "Perps do catálogo fora do ranking — "
            + "; ".join(filter(None, [f"volume de 24 h abaixo de US$ {_usd(PERP_MIN_VOLUME)[0]}: {'; '.join(parts_pt)}" if parts_pt else "",
                                      f"sem mercado ativo hoje: {', '.join(absent)}" if absent else ""])) + ".",
            "Catalogued perps left out — "
            + "; ".join(filter(None, [f"24 h volume below US$ {_usd(PERP_MIN_VOLUME)[1]}: {'; '.join(parts_en)}" if parts_en else "",
                                      f"no live market today: {', '.join(absent)}" if absent else ""])) + "."))
    if unmapped:
        notes.append(_note(
            f"Perps líquidos fora do catálogo (a API não descreve o ativo-base, não dá para rotulá-los sem ambiguidade; não entram): "
            f"{', '.join(f'{c} ({_usd(v)[0]})' for c, v in unmapped[:8])}{'…' if len(unmapped) > 8 else ''}.",
            f"Liquid perps outside the catalogue (the API does not describe the underlying, so they cannot be labelled unambiguously; left out): "
            f"{', '.join(f'{c} ({_usd(v)[1]})' for c, v in unmapped[:8])}{'…' if len(unmapped) > 8 else ''}."))
    for name_, msg in errors.items():
        notes.append(_note(f"{name_}: {msg}", f"{name_}: {msg}", error=True))
    return {"period": period, "src": "perp", "start": period_start(period, today).isoformat() if period != "1D" else None,
            "columns": _columns(tiles, sources, perp_cols, pending), "fetched_at": now_iso(), "sources": sources, "notes": notes,
            "errors": errors, "limited": False,
            "perp": {"dexes": dexes, "min_volume": PERP_MIN_VOLUME, "funding": "1h", "weight_used": hl.spent()}}


def h_gmm(q):
    period = norm_period(q.get("period"))
    src = (q.get("src") or "official").lower()
    src = src if src in SRCS else "official"
    key = f"gmm:payload:{period}:{src}"
    hit = json.loads(store.kv_get(key) or "null")
    if hit and time.time() - hit["epoch"] < TTL and not q.get("force"):
        return {**hit["data"], "cds": cds_strip()}
    started = time.time()  # the payload is as old as its first fetch, not its last
    data = build_perp(period) if src == "perp" else build(period)
    store.kv_set(key, json.dumps({"epoch": started, "data": data}, ensure_ascii=False))
    return {**data, "cds": cds_strip()}


# ------------------------------------------------------------------ sovereign CDS strip (annual snapshot)

# Countries always shown in the strip's third block, in this order (names as Damodaran's sheet spells them).
CDS_MAJORS = ["United States", "Germany", "United Kingdom", "France", "Italy", "Japan", "China", "India", "Brazil", "Mexico",
              "South Africa", "Turkey"]
CDS_N = 8


def cds_strip() -> dict:
    """Sovereign 10y CDS levels at Damodaran's snapshot date (sources/damodaran.py): the CDS_N widest and tightest and
    CDS_MAJORS. A level at one date, not a move: it sits under the board, outside the period ranking. Never raises."""
    from .sources import damodaran
    try:
        d = damodaran.cds()
    except Exception as e:  # noqa: BLE001 — the strip says it is unavailable; the board is unaffected
        return {"error": str(e) or type(e).__name__, "source": damodaran.LABEL}
    rows = d["rows"]
    by = {r["country"]: r for r in rows}
    return {"as_of": d["as_of"], "source": d["source"], "url": d["url"], "stale": d["stale"], "n": len(rows), "n_na": len(d["na"]),
            "widest": rows[:CDS_N], "tightest": rows[-CDS_N:][::-1], "majors": [by[c] for c in CDS_MAJORS if c in by]}


ROUTES_GET = [(r"^/api/gmm$", h_gmm)]
