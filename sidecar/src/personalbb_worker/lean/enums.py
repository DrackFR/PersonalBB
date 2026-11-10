"""LEAN enumerations (both spellings: Resolution.DAILY and Resolution.Daily). Values follow LEAN's ordering where an
algorithm could compare them (Resolution.TICK < … < Resolution.DAILY)."""

from .naming import dual_enum

Resolution = dual_enum("Resolution", ["TICK", "SECOND", "MINUTE", "HOUR", "DAILY"])
SecurityType = dual_enum("SecurityType", ["BASE", "EQUITY", "OPTION", "COMMODITY", "FOREX", "FUTURE", "CFD", "CRYPTO",
                                          "FUTURE_OPTION", "INDEX", "INDEX_OPTION", "CRYPTO_FUTURE"])
OrderType = dual_enum("OrderType", ["MARKET", "LIMIT", "STOP_MARKET", "STOP_LIMIT", "MARKET_ON_OPEN", "MARKET_ON_CLOSE",
                                    "OPTION_EXERCISE", "LIMIT_IF_TOUCHED", "COMBO_MARKET", "COMBO_LIMIT",
                                    "COMBO_LEG_LIMIT", "TRAILING_STOP"])
OrderStatus = dual_enum("OrderStatus", ["NEW", "SUBMITTED", "PARTIALLY_FILLED", "FILLED", "CANCELED", "NONE", "INVALID",
                                        "CANCEL_PENDING", "UPDATE_SUBMITTED"])
OrderDirection = dual_enum("OrderDirection", ["BUY", "SELL", "HOLD"])
OrderPosition = dual_enum("OrderPosition", ["BUY_TO_OPEN", "BUY_TO_CLOSE", "SELL_TO_OPEN", "SELL_TO_CLOSE"])
InsightDirection = dual_enum("InsightDirection", ["DOWN", "FLAT", "UP"], start=-1)
InsightType = dual_enum("InsightType", ["PRICE", "VOLATILITY"])
InsightScoreType = dual_enum("InsightScoreType", ["DIRECTION", "MAGNITUDE"])
MovingAverageType = dual_enum("MovingAverageType", ["SIMPLE", "EXPONENTIAL", "WILDERS", "LINEAR_WEIGHTED_MOVING_AVERAGE",
                                                    "DOUBLE_EXPONENTIAL", "TRIPLE_EXPONENTIAL", "TRIANGULAR", "T3",
                                                    "KAMA", "HULL", "ALMA", "ZLEMA", "MGD", "DEMA", "TEMA", "LWMA"])
DataNormalizationMode = dual_enum("DataNormalizationMode", ["RAW", "ADJUSTED", "SPLIT_ADJUSTED", "TOTAL_RETURN",
                                                            "FORWARD_PANAMA_CANAL", "BACKWARDS_PANAMA_CANAL",
                                                            "BACKWARDS_RATIO", "SCALED_RAW"])
TimeInForce = dual_enum("TimeInForce", ["GOOD_TIL_CANCELED", "DAY", "GOOD_TIL_DATE"])
AccountType = dual_enum("AccountType", ["MARGIN", "CASH"])
BrokerageName = dual_enum("BrokerageName", [
    "DEFAULT", "QUANT_CONNECT_BROKERAGE", "INTERACTIVE_BROKERS_BROKERAGE", "TRADIER_BROKERAGE", "OANDA_BROKERAGE",
    "FXCM_BROKERAGE", "BITFINEX", "BINANCE", "GDAX", "COINBASE", "ALPACA", "BYBIT", "KRAKEN", "FTX", "SAMCO", "ZERODHA",
    "AXOS", "TRADING_TECHNOLOGIES", "WOLVERINE", "ATREYU", "TERMINAL_LINK", "CHARLES_SCHWAB", "BINANCE_US",
    "BINANCE_FUTURES", "BINANCE_COIN_FUTURES", "EXANTE", "RBI", "EZE", "TASTYTRADE", "TRADE_STATION", "INTERACTIVE_BROKERS_FIX"])
DayOfWeek = dual_enum("DayOfWeek", ["SUNDAY", "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY"])
PortfolioBias = dual_enum("PortfolioBias", ["SHORT", "LONG_SHORT", "LONG"], start=-1)
SettlementType = dual_enum("SettlementType", ["PHYSICAL_DELIVERY", "CASH"])
PositionSide = dual_enum("PositionSide", ["SHORT", "NONE", "LONG"], start=-1)
TickType = dual_enum("TickType", ["TRADE", "QUOTE", "OPEN_INTEREST"])
AlgorithmStatus = dual_enum("AlgorithmStatus", ["DEPLOYING", "RUNNING", "STOPPED", "LIQUIDATED", "DELETED", "COMPLETED",
                                                "RUNTIME_ERROR", "INVALID", "LOGGING_IN", "INITIALIZING", "HISTORY"])
SeriesType = dual_enum("SeriesType", ["LINE", "SCATTER", "CANDLE", "BAR", "FLAG", "STACKED_AREA", "PIE", "TREEMAP",
                                      "HEATMAP", "SCATTER_3D"])
ChartType = dual_enum("ChartType", ["OVERLAY", "STACKED"])
ScatterMarkerSymbol = dual_enum("ScatterMarkerSymbol", ["NONE", "CIRCLE", "SQUARE", "DIAMOND", "TRIANGLE",
                                                        "TRIANGLE_DOWN"])
OptionRight = dual_enum("OptionRight", ["CALL", "PUT"])
OptionStyle = dual_enum("OptionStyle", ["AMERICAN", "EUROPEAN"])
Field = dual_enum("Field", ["OPEN", "HIGH", "LOW", "CLOSE", "VOLUME", "AVERAGE", "MEDIAN", "TYPICAL", "WEIGHTED", "SEVEN_BAR",
                            "VOLUME_WEIGHTED_AVERAGE_PRICE", "BID_CLOSE", "ASK_CLOSE"])
AlgorithmMode = dual_enum("AlgorithmMode", ["LIVE", "OPTIMIZATION", "BACKTESTING", "RESEARCH"])
DeploymentTarget = dual_enum("DeploymentTarget", ["CLOUD_PLATFORM", "LOCAL_PLATFORM", "PRIVATE_CLOUD_PLATFORM"])
LogLevel = dual_enum("LogLevel", ["TRACE", "DEBUG", "ERROR"])
BrokerageMessageType = dual_enum("BrokerageMessageType", ["INFORMATION", "WARNING", "ERROR", "RECONNECT", "DISCONNECT"])


class Market:
    """Market names (LEAN uses lower-case strings)."""
    USA = "usa"
    BRAZIL = "brazil"
    B3 = "b3"
    INDIA = "india"
    OANDA = "oanda"
    FXCM = "fxcm"
    GDAX = "gdax"
    COINBASE = "coinbase"
    BITFINEX = "bitfinex"
    BINANCE = "binance"
    BINANCE_US = "binanceus"
    KRAKEN = "kraken"
    BYBIT = "bybit"
    FTX = "ftx"
    CME = "cme"
    CBOE = "cboe"
    CBOT = "cbot"
    NYMEX = "nymex"
    COMEX = "comex"
    ICE = "ice"
    EUREX = "eurex"
    SGX = "sgx"
    HKFE = "hkfe"
    NSE = "nse"
    INTERACTIVE_BROKERS = "interactivebrokers"
    # PascalCase spellings
    Usa = USA
    Brazil = BRAZIL
    India = INDIA
    Oanda = OANDA
    Coinbase = COINBASE
    Bitfinex = BITFINEX
    Binance = BINANCE
    Kraken = KRAKEN
    Bybit = BYBIT


class Currencies:
    USD = "USD"
    EUR = "EUR"
    GBP = "GBP"
    BRL = "BRL"
    INR = "INR"
    JPY = "JPY"
    CNH = "CNH"
    USDT = "USDT"
    USDC = "USDC"
    BTC = "BTC"
    ETH = "ETH"
    NULL_CURRENCY = "QCC"
    CURRENCY_SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "BRL": "R$", "JPY": "¥", "INR": "₹"}
