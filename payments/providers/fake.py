"""In-memory provider used for tests and offline demos. It behaves like a strict real provider:
it rejects a repeated transfer reference, which is how we prove "never pay twice"."""
from .base import (
    T_NOT_FOUND, T_PENDING, T_SUCCESS, ProviderRejected, ProviderUncertain, TransferResult,
)
from .paystack import PaystackProvider


class FakeProvider(PaystackProvider):
    name = "fake"
    _instance = None

    def __init__(self):
        from django.conf import settings

        super().__init__(secret=settings.PAYSTACK_SECRET_KEY or "fake-secret")
        self.reset()

    @classmethod
    def instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def reset(self):
        self.transfers = {}      # reference -> status the provider holds ('success' | 'pending' | 'failed')
        self.send_script = []    # queue of behaviours for the next send_transfer calls
        self.status_script = []  # queue of overrides for get_transfer_status
        self.send_calls = []     # every reference we were asked to send (including repeats)

    # ---- scripted behaviours: 'success' | 'pending' | 'failed' | 'timeout_sent' | 'timeout_lost' | 'rejected'
    def create_collection_account(self, user):
        return {
            "account_number": f"90{user.pk:08d}", "account_name": f"PAYSPLIT/{user.full_name}".upper(),
            "bank_name": "Test Bank", "customer_code": f"CUS_{user.pk}",
        }

    def list_banks(self):
        return [{"code": "058", "name": "Test Bank"}, {"code": "044", "name": "Sample Bank"}]

    def resolve_account(self, account_number, bank_code):
        if account_number.startswith("0000"):
            raise ProviderRejected("Could not resolve account name")
        return f"Test Account {account_number[-4:]}"

    def create_recipient(self, *, name, account_number, bank_code):
        return f"RCP_{account_number}"

    def send_transfer(self, *, reference, amount_kobo, recipient_code, reason):
        self.send_calls.append(reference)
        if reference in self.transfers:
            raise ProviderRejected("Duplicate transfer reference")
        behaviour = self.send_script.pop(0) if self.send_script else "success"
        if behaviour == "rejected":
            raise ProviderRejected("Insufficient balance")
        if behaviour == "timeout_lost":
            raise ProviderUncertain("timeout (request never reached the provider)")
        if behaviour == "timeout_sent":
            self.transfers[reference] = "success"
            raise ProviderUncertain("timeout (provider processed it but we never heard back)")
        status = {"success": "success", "pending": "pending", "failed": "failed"}[behaviour]
        self.transfers[reference] = status
        return TransferResult(status, f"TRF_{reference[-6:]}")

    def get_transfer_status(self, reference):
        if self.status_script:
            return self.status_script.pop(0)
        return self.transfers.get(reference, T_NOT_FOUND)

    @property
    def paid_references(self):
        return [r for r, s in self.transfers.items() if s == "success"]
