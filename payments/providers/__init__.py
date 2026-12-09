from django.conf import settings

from .base import PaymentProvider


def get_payment_provider() -> PaymentProvider:
    name = settings.PAYMENT_PROVIDER
    if name == "paystack":
        from .paystack import PaystackProvider

        return PaystackProvider()
    if name == "fake":
        from .fake import FakeProvider

        return FakeProvider.instance()
    raise RuntimeError(f"Unknown PAYMENT_PROVIDER {name!r}")
