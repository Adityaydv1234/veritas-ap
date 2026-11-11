from decimal import Decimal
from typing import Any, Optional

from pydantic import BaseModel, Field


class Evidence(BaseModel):
    """Where on the source document a value was read from."""
    page: int = 1
    text: str = ""
    bbox: Optional[list[float]] = None  # [x0, y0, x1, y1] in PDF points, only when recoverable


class ExtractedLine(BaseModel):
    sku: Optional[str] = None
    description: str
    quantity: Decimal
    unit_price: Decimal
    line_total: Optional[Decimal] = None


class ExtractedInvoice(BaseModel):
    vendor_name: Optional[str] = None
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None          # ISO yyyy-mm-dd
    po_reference: Optional[str] = None
    currency: Optional[str] = "INR"
    prices_include_tax: bool = False
    subtotal: Optional[Decimal] = None
    tax_amount: Optional[Decimal] = None
    total: Optional[Decimal] = None
    bank_account: Optional[str] = None
    lines: list[ExtractedLine] = Field(default_factory=list)
    evidence: dict[str, Evidence] = Field(default_factory=dict)   # field name -> source
    uncertain_fields: list[str] = Field(default_factory=list)     # fields the extractor could not verify


class Outcome(BaseModel):
    rule_id: str
    severity: str                  # INFO | REVIEW | BLOCK
    title: str
    message: str
    action: str = ""               # what the human / vendor must do next
    evidence: dict[str, Any] = Field(default_factory=dict)


class Check(BaseModel):
    """One executed control, pass or fail. The full list is the decision trace."""
    stage: str
    name: str
    passed: bool
    detail: str
