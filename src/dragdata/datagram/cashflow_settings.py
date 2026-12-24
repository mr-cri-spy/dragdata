"""When each CashFlow check fires and how a case is ranked. The defaults are the original fixed values."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Check(_Strict):
    enabled: bool = True
    risk_points: int = Field(ge=0, le=25)


class Delivered(Check):
    risk_points: int = Field(default=22, ge=0, le=25)
    wait_days: int = Field(default=0, ge=0, le=365)


class Overdue(Check):
    risk_points: int = Field(default=20, ge=0, le=25)
    grace_days: int = Field(default=0, ge=0, le=365)
    minimum_balance: float = Field(default=1, ge=0, le=1e12)


class ShortPayment(Check):
    risk_points: int = Field(default=18, ge=0, le=25)
    minimum_balance: float = Field(default=1, ge=0, le=1e12)


class Duplicate(Check):
    risk_points: int = Field(default=19, ge=0, le=25)


class PoMismatch(Check):
    risk_points: int = Field(default=17, ge=0, le=25)
    tolerance_amount: float = Field(default=500, ge=0, le=1e12)
    tolerance_percent: float = Field(default=1, ge=0, le=100)


class Unmatched(Check):
    risk_points: int = Field(default=14, ge=0, le=25)


class NotInBank(Check):
    risk_points: int = Field(default=16, ge=0, le=25)
    wait_days: int = Field(default=5, ge=0, le=60)


class Ranking(_Strict):
    """A case's value earns 5, 10, 20 or 30 points, split at these three amounts."""
    value_steps: tuple[float, float, float] = (25_000, 100_000, 500_000)
    medium_from: int = Field(default=45, ge=1, le=100)
    high_from: int = Field(default=70, ge=1, le=100)

    @model_validator(mode="after")
    def _ascending(self) -> Ranking:
        a, b, c = self.value_steps
        if not 0 < a < b < c:
            raise ValueError("The three value steps must rise and be above zero")
        if self.medium_from >= self.high_from:
            raise ValueError("High priority must start above medium priority")
        return self


class Checks(_Strict):
    delivered_not_invoiced: Delivered = Field(default_factory=Delivered)
    overdue_invoice: Overdue = Field(default_factory=Overdue)
    short_payment: ShortPayment = Field(default_factory=ShortPayment)
    duplicate_invoice: Duplicate = Field(default_factory=Duplicate)
    po_mismatch: PoMismatch = Field(default_factory=PoMismatch)
    unmatched_payment: Unmatched = Field(default_factory=Unmatched)
    receipt_not_in_bank: NotInBank = Field(default_factory=NotInBank)
    ranking: Ranking = Field(default_factory=Ranking)
