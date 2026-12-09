from django.conf import settings

from .base import VerificationProvider


def get_verification_provider() -> VerificationProvider:
    name = settings.KYC_PROVIDER
    if name == "fake":
        from .fake import FakeVerificationProvider

        return FakeVerificationProvider()
    if name == "dojah":
        from .dojah import DojahProvider

        return DojahProvider()
    raise RuntimeError(f"Unknown KYC_PROVIDER {name!r}")
