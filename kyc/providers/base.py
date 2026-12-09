"""The verification port. One internal status set; each provider maps into it."""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

from users.models import KycStatus


class KycProviderError(Exception):
    pass


@dataclass
class VerificationResult:
    status: str  # a KycStatus value
    provider_reference: str = ""
    detail: str = ""


@dataclass
class VerificationUpdate:
    provider_reference: str
    status: str
    detail: str = ""


class VerificationProvider(ABC):
    name = ""

    @abstractmethod
    def start_kyc(self, user, id_type: str, id_number: str) -> VerificationResult:
        ...

    def verify_signature(self, raw_body: bytes, signature: Optional[str]) -> bool:
        return False

    def handle_webhook(self, payload: dict) -> list:
        return []
