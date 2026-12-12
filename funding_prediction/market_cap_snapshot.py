"""Market-cap ranks transcribed from the user's pasted market list.

Candidates are checked in rank order and collection stops at 50 Binance-eligible
assets. Refresh this snapshot when a newer ranking list is supplied.
"""

RANKED_ASSETS = [
    (1, "BTC"), (2, "ETH"), (3, "USDT"), (4, "USDC"), (5, "BNB"),
    (6, "XRP"), (7, "SOL"), (8, "FIGR_HELOC"), (9, "TRX"), (10, "HYPE"),
    (11, "ZEC"), (12, "LEO"), (13, "DOGE"), (14, "USDS"), (15, "XMR"),
    (16, "WBT"), (17, "LINK"), (18, "ADA"), (19, "USDE"), (20, "XLM"),
    (21, "DAI"), (22, "BCH"), (23, "NEAR"), (24, "LTC"), (25, "BTW"),
    (26, "XAUT"), (27, "RLUSD"), (28, "CC"), (29, "AVAX"), (30, "USYC"),
    (31, "USDG"), (32, "PYUSD"), (33, "SUI"), (34, "USDY"), (35, "UNI"),
    (36, "GRAM"), (37, "EURSAFO"), (38, "BUIDL"), (39, "USD1"), (40, "HBAR"),
    (41, "SHIB"), (42, "CRO"), (43, "OKB"), (44, "TAO"), (45, "QNT"),
    (46, "U"), (47, "PAXG"), (48, "USDF"), (49, "PEPE"), (50, "OUSD"),
    (51, "USDD"), (52, "AAVE"), (53, "BFUSD"), (54, "RAIN"), (55, "ENA"),
    (56, "PIEVERSE"), (57, "M"), (58, "JST"), (59, "HTX"), (60, "USDGO"),
    (61, "VVV"), (62, "ONDO"), (63, "ASTER"), (64, "DOT"), (65, "SKY"),
    (66, "ALGO"), (67, "MORPHO"), (68, "BGB"), (69, "ICP"), (70, "MNT"),
    (71, "PUMP"), (72, "WLD"), (73, "GHO"), (74, "USTB"), (75, "ETC"),
    (76, "GT"), (77, "SOFID"), (78, "ARB"), (79, "KAS"), (80, "NIGHT"),
    (81, "POL"), (82, "JUP"), (83, "KCS"), (84, "JAAA"), (85, "PEARL"),
    (86, "RENDER"), (87, "PI"),
]

STABLECOINS = {
    "USDT", "USDC", "USDS", "USDE", "DAI", "RLUSD", "USYC", "USDG",
    "PYUSD", "USDY", "USD1", "U", "USDF", "OUSD", "USDD", "BFUSD",
    "USDGO", "GHO", "SOFID",
}


def market_cap_top(limit: int | None = 50) -> list[dict[str, str | int]]:
    """Return ranked non-stable assets, retaining original ranking positions."""
    ranked = [
        {"symbol": symbol, "market_cap_rank": rank, "source": "user-pasted-market-cap-list"}
        for rank, symbol in RANKED_ASSETS
        if symbol not in STABLECOINS
    ]
    return ranked if limit is None else ranked[:limit]
