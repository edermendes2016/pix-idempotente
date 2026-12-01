"""Contratos da API (Pydantic -> OpenAPI em /docs). São a "lei" entre cliente e servidor."""
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # campo desconhecido = 422, sem surpresas


class PixTransferIn(Strict):
    from_account_id: int = Field(gt=0, examples=[1])
    to_pix_key: str = Field(min_length=3, max_length=77, examples=["bob@pix.dev"])
    amount_cents: int = Field(gt=0, description="Valor em centavos (R$ 12,34 = 1234)", examples=[1234])
    description: str | None = Field(default=None, max_length=140)


class TransferOut(BaseModel):
    id: int
    end_to_end_id: str
    kind: str
    from_account_id: int
    to_account_id: int
    amount_cents: int
    description: str | None
    reverses_transfer_id: int | None
    refunded_cents: int
    created_at: str


class RefundReason(str, Enum):
    FRAUD = "FRAUD"
    OPERATIONAL_ERROR = "OPERATIONAL_ERROR"
    WRONG_RECIPIENT = "WRONG_RECIPIENT"


class RefundRequestIn(Strict):
    reason: RefundReason
    details: str | None = Field(default=None, max_length=500)


class RefundDecisionIn(Strict):
    analyst: str = Field(min_length=2, max_length=60, examples=["analista.ana"])


class RefundOut(BaseModel):
    id: int
    transfer_id: int
    reason: str
    details: str | None
    status: str
    requested_cents: int
    blocked_cents: int
    refunded_cents: int
    refund_transfer_id: int | None
    analyst: str | None
    created_at: str
    decided_at: str | None


class ErrorOut(BaseModel):
    error: str
    message: str


class OracleDecisionIn(Strict):
    approver: str = Field(min_length=2, max_length=60)
    approve: bool
