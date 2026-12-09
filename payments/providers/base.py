"""The payments port. The engine, ledger and scheduler only ever talk to this interface."""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional


class ProviderError(Exception):
    pass


class ProviderRejected(ProviderError):
    """The provider said no, definitively. Nothing was done on their side."""


class ProviderUncertain(ProviderError):
    """Timeout, network error or 5xx. We do NOT know whether it happened."""


@dataclass
class NormalizedEvent:
    kind: str  # 'payin' | 'transfer' | 'ignored'
    event_id: str = ""
    event_type: str = ""
    reference: str = ""
    provider_reference: str = ""
    amount_kobo: int = 0
    currency: str = "NGN"
    status: str = ""  # payin: 'success'; transfer: 'success' | 'failed' | 'reversed'
    account_number: str = ""
    customer_code: str = ""


@dataclass
class TransferResult:
    status: str  # 'success' | 'pending' | 'failed'
    provider_reference: str = ""


# get_transfer_status returns one of these strings
T_SUCCESS, T_FAILED, T_PENDING, T_REVERSED, T_NOT_FOUND = "success", "failed", "pending", "reversed", "not_found"


class PaymentProvider(ABC):
    name = ""

    @abstractmethod
    def create_collection_account(self, user) -> dict:
        """-> {account_number, account_name, bank_name, customer_code}"""

    @abstractmethod
    def list_banks(self) -> list:
        """-> [{code, name}]"""

    @abstractmethod
    def resolve_account(self, account_number: str, bank_code: str) -> str:
        """-> account holder name. Raises ProviderRejected if invalid."""

    @abstractmethod
    def create_recipient(self, *, name: str, account_number: str, bank_code: str) -> str:
        """-> provider recipient code"""

    @abstractmethod
    def send_transfer(self, *, reference: str, amount_kobo: int, recipient_code: str, reason: str) -> TransferResult:
        """Idempotent on `reference`. Raises ProviderRejected or ProviderUncertain."""

    @abstractmethod
    def get_transfer_status(self, reference: str) -> str:
        """-> one of T_* constants. Raises ProviderUncertain if the lookup itself fails."""

    @abstractmethod
    def verify_signature(self, raw_body: bytes, signature: Optional[str]) -> bool:
        ...

    @abstractmethod
    def parse_webhook(self, payload: dict) -> NormalizedEvent:
        ...

    @abstractmethod
    def build_test_payin(self, *, account_number: str, customer_code: str, amount_kobo: int, event_id: str):
        """-> (raw_body_bytes, signature). Used by the admin pay-in tool to drive the real webhook path."""
