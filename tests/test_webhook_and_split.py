from unittest import mock

from ledger import services as ledger
from ledger.models import Movement
from payments.models import SalaryPayment, Transfer, WebhookEvent
from payments.recovery import run_recovery
from splits.models import SplitExecution

from .base import BaseTest

NAIRA = 100


class WebhookTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.user = self.make_user()
        self.c = self.client_for(self.user)
        self.wallet = self.make_wallet(self.c, "Savings")
        self.mother = self.make_beneficiary(self.c, "Mother")
        self.make_rule(self.c, "wallet", self.wallet, "fixed", 200_000 * NAIRA, 1)
        self.make_rule(self.c, "beneficiary", self.mother, "fixed", 100_000 * NAIRA, 2)

    def build(self, amount_kobo, event_id):
        acct = self.user.collection_account
        return self.provider.build_test_payin(
            account_number=acct.account_number, customer_code=acct.provider_customer_code,
            amount_kobo=amount_kobo, event_id=event_id,
        )

    def test_bad_signature_is_rejected_and_saves_nothing(self):
        raw, _ = self.build(600_000 * NAIRA, "seed")
        before = Movement.objects.count()
        r = self.client.post("/api/webhooks/payments", data=raw, content_type="application/json", HTTP_X_PAYSTACK_SIGNATURE="deadbeef")
        self.assertEqual(r.status_code, 401)
        r = self.client.post("/api/webhooks/payments", data=raw, content_type="application/json")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(WebhookEvent.objects.count(), 0)
        self.assertEqual(SalaryPayment.objects.count(), 0)
        self.assertEqual(Movement.objects.count(), before)

    def test_tampered_body_fails_signature(self):
        raw, sig = self.build(100 * NAIRA, "t1")
        tampered = raw.replace(b"10000", b"99999")
        self.assertNotEqual(raw, tampered)
        r = self.client.post("/api/webhooks/payments", data=tampered, content_type="application/json", HTTP_X_PAYSTACK_SIGNATURE=sig)
        self.assertEqual(r.status_code, 401)
        self.assertEqual(WebhookEvent.objects.count(), 0)

    def test_valid_payin_credits_and_splits(self):
        _, _, r = self.pay_in(self.user, 600_000 * NAIRA)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(SalaryPayment.objects.count(), 1)
        ex = SplitExecution.objects.get()
        self.assertEqual(ex.status, "successful")  # fake provider paid the transfer instantly
        self.assertEqual(self.salary(self.user), 300_000 * NAIRA)  # remainder stays
        self.assertEqual(ledger.balance(self.user.wallets.get().account), 200_000 * NAIRA)
        self.assertEqual(self.provider.paid_references, [Transfer.objects.get().reference])
        self.assertEqual(ledger.verify_ledger()["grand_total_kobo"], 0)

    def test_duplicate_delivery_creates_one_credit_and_one_split(self):
        raw, sig, _ = self.pay_in(self.user, 600_000 * NAIRA, event_id="dup1")
        for _ in range(3):
            r = self.client.post("/api/webhooks/payments", data=raw, content_type="application/json", HTTP_X_PAYSTACK_SIGNATURE=sig)
            self.assertEqual(r.status_code, 200)  # 200 so the provider stops retrying
        self.assertEqual(SalaryPayment.objects.count(), 1)
        self.assertEqual(SplitExecution.objects.count(), 1)
        self.assertEqual(Transfer.objects.count(), 1)
        self.assertEqual(len(self.provider.paid_references), 1)
        self.assertEqual(self.salary(self.user), 300_000 * NAIRA)

    def test_crash_after_credit_is_finished_by_recovery(self):
        with mock.patch("splits.services.run_split", side_effect=RuntimeError("server died")):
            _, _, r = self.pay_in(self.user, 600_000 * NAIRA)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(SalaryPayment.objects.count(), 1)
        self.assertEqual(SplitExecution.objects.count(), 0)   # credited but not split
        self.assertEqual(self.salary(self.user), 600_000 * NAIRA)
        with self.settings(SPLIT_GRACE_SECONDS=0):
            stats = run_recovery()
        self.assertEqual(stats["splits_finished"], 1)
        self.assertEqual(SplitExecution.objects.get().status, "successful")
        with self.settings(SPLIT_GRACE_SECONDS=0):
            self.assertEqual(run_recovery()["splits_finished"], 0)  # second run does nothing
        self.assertEqual(len(self.provider.paid_references), 1)

    def test_unverified_user_salary_waits_then_splits_on_approval(self):
        from kyc.services import apply_status
        from users.models import KycStatus

        other = self.make_user("pending@example.com", approved=False)
        self.pay_in(other, 50_000 * NAIRA, event_id="p1")
        self.assertEqual(SplitExecution.objects.filter(user=other).count(), 0)  # credited, but money does not move
        self.assertEqual(self.salary(other), 50_000 * NAIRA)
        with self.captureOnCommitCallbacks(execute=True):
            apply_status(other, KycStatus.APPROVED)
        self.assertEqual(SplitExecution.objects.filter(user=other).count(), 1)

    def test_unknown_account_is_recorded_and_acknowledged(self):
        raw, sig = self.provider.build_test_payin(account_number="9999999999", customer_code="nobody", amount_kobo=1000, event_id="x1")
        r = self.client.post("/api/webhooks/payments", data=raw, content_type="application/json", HTTP_X_PAYSTACK_SIGNATURE=sig)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(SalaryPayment.objects.count(), 0)
        self.assertEqual(WebhookEvent.objects.get().note, "unmatched_account")

    def test_run_now_never_splits_the_same_salary_twice(self):
        # salary arrives while rules exist; auto split already consumed it
        self.pay_in(self.user, 600_000 * NAIRA)
        r = self.c.post("/api/splits/run-now")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(SplitExecution.objects.count(), 1)

    def test_shortage_executes_partially_and_records_skip(self):
        self.pay_in(self.user, 250_000 * NAIRA)  # savings 200k ok, mother 100k does not fit in 50k left
        ex = SplitExecution.objects.get()
        self.assertEqual(ex.status, "partially_completed")
        skipped = ex.items.get(status="skipped")
        self.assertEqual((skipped.requested_kobo, skipped.available_kobo), (100_000 * NAIRA, 50_000 * NAIRA))
        self.assertEqual(skipped.reason, "insufficient_funds")
        self.assertEqual(self.salary(self.user), 50_000 * NAIRA)
