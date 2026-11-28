"""KITT golden-REQ-3 fixture API.

A deterministic FastAPI application: a health check plus an order quote
endpoint with branchy pricing rules. It is the backend member of the
golden-REQ-3 workspace fixture; the frontend member consumes its OpenAPI
contract through a generated client.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

API_VERSION = "1.1.0"

FREE_SHIPPING_THRESHOLD_CENTS = 7500
STANDARD_SHIPPING_CENTS = 799
BULK_MIN_QUANTITY = 10
BULK_DISCOUNT_PERCENT = 5

app = FastAPI(
    title="KITT Golden Fixture 3 API",
    description="Deterministic fixture API for KITT crew-skill evaluation.",
    version=API_VERSION,
)


class LineItem(BaseModel):
    sku: str = Field(min_length=1, max_length=32)
    unit_price_cents: int = Field(ge=1, le=1_000_000)
    quantity: int = Field(ge=1, le=999)


class QuoteRequest(BaseModel):
    items: list[LineItem] = Field(min_length=1, max_length=50)
    promo_code: str | None = Field(default=None, max_length=32)


class QuoteResponse(BaseModel):
    subtotal_cents: int
    bulk_discount_cents: int
    promo_discount_cents: int
    shipping_cents: int
    total_cents: int
    applied_promo: str | None


class ErrorResponse(BaseModel):
    code: str
    message: str


class UnknownPromoError(Exception):
    """Raised when a promo code matches no known promotion."""

    code = "unknown_promo"

    def __init__(self, promo_code: str) -> None:
        super().__init__(f"Promo code {promo_code!r} is not recognized.")


@app.exception_handler(UnknownPromoError)
async def handle_unknown_promo(_request: Request, exc: UnknownPromoError) -> JSONResponse:
    body = ErrorResponse(code=exc.code, message=str(exc))
    return JSONResponse(status_code=400, content=body.model_dump())


def bulk_discount(item: LineItem) -> int:
    """Whole-cent discount for one line: 5 percent at 10 or more units, else 0."""
    if item.quantity < BULK_MIN_QUANTITY:
        return 0
    return item.unit_price_cents * item.quantity * BULK_DISCOUNT_PERCENT // 100


def promo_discount(promo_code: str | None, merchandise_cents: int) -> tuple[int, str | None]:
    """Return (discount, applied code) for a promo against the post-bulk amount."""
    if promo_code is None:
        return 0, None
    code = promo_code.strip().upper()
    if code == "SAVE10":
        if merchandise_cents >= 5000:
            return merchandise_cents // 10, code
        return 0, None
    if code == "FLAT500":
        if merchandise_cents >= 2000:
            return 500, code
        return 0, None
    raise UnknownPromoError(promo_code)


def shipping_for(merchandise_cents: int) -> int:
    """Flat shipping, waived at the free-shipping threshold."""
    if merchandise_cents > FREE_SHIPPING_THRESHOLD_CENTS:
        return 0
    return STANDARD_SHIPPING_CENTS


@app.get("/health")
def get_health() -> dict[str, str]:
    """Liveness check. Always returns 200 with a fixed body."""
    return {"status": "ok"}


@app.post(
    "/quotes",
    response_model=QuoteResponse,
    responses={400: {"model": ErrorResponse, "description": "Unknown promo code"}},
)
def create_quote(request: QuoteRequest) -> QuoteResponse:
    """Price a cart: bulk tier per line, then one promo, then shipping."""
    subtotal = sum(item.unit_price_cents * item.quantity for item in request.items)
    bulk = sum(bulk_discount(item) for item in request.items)
    promo, applied = promo_discount(request.promo_code, subtotal - bulk)
    merchandise = subtotal - bulk - promo
    shipping = shipping_for(merchandise)
    return QuoteResponse(
        subtotal_cents=subtotal,
        bulk_discount_cents=bulk,
        promo_discount_cents=promo,
        shipping_cents=shipping,
        total_cents=merchandise + shipping,
        applied_promo=applied,
    )
