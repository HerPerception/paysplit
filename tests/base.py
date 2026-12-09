from django.core.cache import cache
from django.test import TransactionTestCase
from rest_framework.test import APIClient, APITestCase

from kyc.services import apply_status
from ledger import services as ledger
from payments.models import CollectionAccount, SalaryPayment
from payments.providers.fake import FakeProvider
from users.models import KycStatus, User


class BaseMixin:
    def setUp(self):
        cache.clear()
        self.provider = FakeProvider.instance()
        self.provider.reset()

    def make_user(self, email="ada@example.com", approved=True, provision=True, **kw):
        user = User.objects.create_user(
            email=email, password="S3cure-pass!", first_name=kw.pop("first_name", "Ada"),
            last_name=kw.pop("last_name", "Obi"), email_verified=True, country="NG", phone="08012345678", **kw,
        )
        if approved:
            apply_status(user, KycStatus.APPROVED)
        if provision:
            data = self.provider.create_collection_account(user)
            CollectionAccount.objects.create(
                user=user, provider="fake", account_number=data["account_number"], account_name=data["account_name"],
                bank_name=data["bank_name"], provider_customer_code=data["customer_code"],
            )
        return user

    def client_for(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def salary(self, user):
        return ledger.balance(ledger.get_user_accounts(user)["salary"])

    def transit(self, user):
        return ledger.balance(ledger.get_user_accounts(user)["in_transit"])

    def make_wallet(self, client, name="Savings", **kw):
        r = client.post("/api/wallets", {"name": name, "category": "savings", **kw}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        return r.data["id"]

    def make_beneficiary(self, client, name="Mother", number="0123456789"):
        r = client.post("/api/beneficiaries", {"name": name, "category": "family", "bank_code": "058",
                                                "account_number": number}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        return r.data["id"]

    def make_rule(self, client, dtype, did, method, value, priority, status="active", name=None):
        body = {"name": name or f"{dtype}-{did}", "destination_type": dtype, "destination_id": did,
                "method": method, "priority": priority, "status": status}
        body["amount_kobo" if method == "fixed" else "percent_bps"] = value
        r = client.post("/api/rules", body, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        return r.data["id"]

    def pay_in(self, user, amount_kobo, event_id=None):
        """Send a correctly signed provider webhook, like the real provider would."""
        acct = user.collection_account
        raw, sig = self.provider.build_test_payin(
            account_number=acct.account_number, customer_code=acct.provider_customer_code,
            amount_kobo=amount_kobo, event_id=event_id or f"evt{SalaryPayment.objects.count() + 1000}",
        )
        return raw, sig, self.client.post(
            "/api/webhooks/payments", data=raw, content_type="application/json", HTTP_X_PAYSTACK_SIGNATURE=sig
        )


class BaseTest(BaseMixin, APITestCase):
    pass


class BaseTxTest(BaseMixin, TransactionTestCase):
    """Real commits, so threads can race each other. Only meaningful on PostgreSQL."""
