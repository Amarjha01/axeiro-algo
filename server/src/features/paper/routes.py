from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from src.features.market.routes import market_service
from src.features.paper.ledger import Ledger, Rejected

router = APIRouter(prefix="/api/paper", tags=["Paper trading"])


class PaperOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instrument_key: Annotated[str, Field(pattern=r"^NSE_FO\|[0-9]{1,12}$")]
    side: Literal["BUY", "SELL"]
    lots: Annotated[int, Field(strict=True, ge=1, le=100)]
    client_order_id: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{8,80}$")]


def get_ledger():
    return Ledger()


def get_quote_service():
    return market_service


def parse_number(value):
    try:
        n = Decimal(str(value))
        return n if n.is_finite() else Decimal(0)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(0)


def age_check(quoted_at):
    try:
        quoted = datetime.fromisoformat(quoted_at)
        if quoted.tzinfo is None:
            raise ValueError
        age = datetime.now(UTC) - quoted
        if -timedelta(seconds=2) <= age <= timedelta(seconds=15):
            return
    except (TypeError, ValueError, OverflowError):
        pass
    raise Rejected("The quote snapshot is stale or unverified. Refresh and try again.")


def pricing(order, snapshot):
    if snapshot.get("status") != "ok":
        raise Rejected(snapshot.get("message") or "Live option quotes are unavailable.", 503)
    if snapshot.get("session_status") != "open":
        raise Rejected("Paper fills require an open NSE derivatives session.")
    quote = next((row for row in snapshot.get("quotes", []) if row.get("instrument_key") == order.instrument_key), None)
    if quote and quote.get("status") == "expiry_closed":
        raise Rejected("This index contract has reached its expiry cutoff. No paper fill was made.")
    if not quote or quote.get("status") != "live":
        raise Rejected("No fresh market quote for this exact contract. No paper fill was made.")
    try:
        expiry = date.fromisoformat(quote.get("expiry"))
        session_date = date.fromisoformat(snapshot.get("session_date"))
    except (TypeError, ValueError):
        raise Rejected("Could not verify contract expiry.") from None
    strike = parse_number(quote.get("strike"))
    if expiry < session_date or quote.get("side") not in ("CE", "PE") or not quote.get("symbol") or not 0 < strike <= 10_000_000:
        raise Rejected("This is not a verified, unexpired NSE option contract.")
    lot_size = parse_number(quote.get("lot_size"))
    if not (1 <= lot_size <= 100_000) or lot_size != int(lot_size):
        raise Rejected("Verified contract lot size is unavailable.")
    bid, ask = parse_number(quote.get("bid")), parse_number(quote.get("ask"))
    if not Decimal("0.01") <= bid <= ask <= Decimal("1000000"):
        raise Rejected("A valid two-sided bid and ask are required. No paper fill was made.")
    quantity = order.lots * int(lot_size)
    buy = order.side == "BUY"
    available = parse_number(quote.get("ask_quantity" if buy else "bid_quantity"))
    if available < quantity or available != available.to_integral_value():
        raise Rejected("There is not enough quoted size at the best price for this many lots.")

    def validate():
        age_check(quote.get("quote_as_of"))
        now = datetime.now(UTC)
        if (cutoff := quote.get("expiry_cutoff_at")) and now >= datetime.fromisoformat(cutoff):
            raise Rejected("This index contract reached its expiry cutoff before the paper fill.")
        if (closes := snapshot.get("session_closes_at")) and now >= datetime.fromisoformat(closes):
            raise Rejected("The NSE session closed before the paper fill.")

    validate()
    price = int(((ask if buy else bid) * 100).quantize(Decimal(1), ROUND_HALF_UP))
    return {**quote, "lot_size": int(lot_size), "strike": float(strike)}, price, validate


@router.get("/portfolio")
def portfolio(ledger: Annotated[Ledger, Depends(get_ledger)]):
    return ledger.portfolio()


@router.post("/orders")
async def place_order(order: PaperOrder, ledger: Annotated[Ledger, Depends(get_ledger)],
                      quotes: Annotated[object, Depends(get_quote_service)]):
    try:
        replay = await run_in_threadpool(ledger.replay, order)
        if replay:
            return replay
        snapshot = await quotes.option_quotes([order.instrument_key])
        quote, price, validate = pricing(order, snapshot)
        return await run_in_threadpool(ledger.execute, order, quote, price, validate)
    except Rejected as exc:
        raise HTTPException(exc.status, str(exc)) from None
