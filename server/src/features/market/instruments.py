from datetime import datetime, time

NIFTY_50 = "NSE_INDEX|Nifty 50"
INDEX_KEYS = frozenset({NIFTY_50})
UNDERLYING_PATTERN = r"^(?:NSE_EQ\|[A-Z0-9]{12}|NSE_INDEX\|Nifty 50)$"


def option_underlying(row):
    key = row.get("underlying_key")
    if not isinstance(key, str):
        return False
    kind = row.get("underlying_type")
    return ((kind == "EQUITY" and key.startswith("NSE_EQ|"))
            or (kind == "INDEX" and key in INDEX_KEYS))


def index_expiry_cutoff(underlying, expiry, zone):
    return datetime.combine(expiry, time(15, 30), zone) if underlying in INDEX_KEYS else None
