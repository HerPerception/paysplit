from ledger import services as ledger
from payments import services as pay
from payments.models import Transfer
from payments.recovery import run_recovery
from splits.models import SplitExecution

from .base import BaseTest

NAIRA = 100


class TransferSafetyTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.user = self.make_user()
        self.c = self.client_for(self.user)
        self.mother = self.make_beneficiary(self.c, "Mother")
        self.make_rule(self.c, "beneficiary", self.mother, "fixed", 100_000 * NAIRA, 1)

    def pay_with_script(self, *script):
        self.provider.send_script = list(script)
        self.pay_in(self.user, 600_000 * NAIRA)
        return Transfer.objects.get()

    def test_success_moves_money_from_transit_to_outside(self):
        t = self.pay_with_script("success")
        self.assertEqual(t.status, "success")
        self.assertEqual(self.transit(self.user), 0)
        self.assertEqual(self.salary(self.user), 500_000 * NAIRA)
        self.assertEqual(SplitExecution.objects.get().status, "successful")

    def test_timeout_keeps_money_in_transit_and_is_not_shown_as_failed(self):
        t = self.pay_with_script("timeout_lost")
        self.assertEqual(t.status, "unknown")
        self.assertEqual(t.public_status, "pending")
        self.assertEqual(self.transit(self.user), 100_000 * NAIRA)
        self.assertEqual(self.salary(self.user), 500_000 * NAIRA)  # reserved: cannot be spent twice
        self.assertEqual(SplitExecution.objects.get().status, "pending")

    def test_timeout_where_provider_actually_paid_is_not_paid_again(self):
        t = self.pay_with_script("timeout_sent")
        self.assertEqual(t.status, "unknown")
        with self.settings(RECONCILE_AFTER_SECONDS=0):
            run_recovery()
            run_recovery()
        t.refresh_from_db()
        self.assertEqual(t.status, "success")
        self.assertEqual(len(self.provider.paid_references), 1)
        self.assertEqual(self.transit(self.user), 0)
        # provider only ever saw ONE real payment, and every send used the same reference
        self.assertEqual(set(self.provider.send_calls), {t.reference})

    def test_request_lost_before_provider_saw_it_is_retried_with_same_reference(self):
        t = self.pay_with_script("timeout_lost", "success")
        with self.settings(RECONCILE_AFTER_SECONDS=0):
            run_recovery()   # reconcile: provider has no record -> retrying, then resend
            run_recovery()
        t.refresh_from_db()
        self.assertEqual(t.status, "success")
        self.assertEqual(t.attempts, 2)
        self.assertEqual(len(self.provider.paid_references), 1)
        self.assertEqual(set(self.provider.send_calls), {t.reference})
        self.assertEqual(self.transit(self.user), 0)

    def test_provider_rejection_returns_money_and_marks_failed(self):
        t = self.pay_with_script("rejected")
        self.assertEqual(t.status, "failed")
        self.assertEqual(self.transit(self.user), 0)
        self.assertEqual(self.salary(self.user), 600_000 * NAIRA)  # all of it is back
        ex = SplitExecution.objects.get()
        self.assertEqual(ex.status, "failed")
        self.assertEqual(ex.remaining_kobo, 600_000 * NAIRA)
        self.assertEqual(ledger.verify_ledger()["grand_total_kobo"], 0)

    def test_finalize_is_idempotent_and_final_states_do_not_regress(self):
        t = self.pay_with_script("success")
        pay.finalize_transfer(t.pk, "success")
        pay.finalize_transfer(t.pk, "success")
        self.assertEqual(self.transit(self.user), 0)
        pay.finalize_transfer(t.pk, "failed")  # conflicting late event: flagged, not applied
        t.refresh_from_db()
        self.assertEqual(t.status, "success")
        self.assertTrue(t.needs_review)
        self.assertEqual(self.salary(self.user), 500_000 * NAIRA)

    def test_reversal_after_success_returns_money_with_new_ledger_rows(self):
        t = self.pay_with_script("success")
        pay.finalize_transfer(t.pk, "reversed")
        pay.finalize_transfer(t.pk, "reversed")
        t.refresh_from_db()
        self.assertEqual(t.status, "reversed")
        self.assertEqual(self.salary(self.user), 600_000 * NAIRA)
        self.assertEqual(ledger.verify_ledger()["grand_total_kobo"], 0)

    def test_pending_transfer_is_finished_by_provider_webhook(self):
        import hashlib, hmac, json

        t = self.pay_with_script("pending")
        self.assertEqual(t.status, "processing")
        body = json.dumps({"event": "transfer.success", "data": {"id": 77, "reference": t.reference, "transfer_code": "TRF_x", "amount": 1}}).encode()
        sig = hmac.new(self.provider.secret.encode(), body, hashlib.sha512).hexdigest()
        for _ in range(2):  # second is a duplicate delivery
            r = self.client.post("/api/webhooks/payments", data=body, content_type="application/json", HTTP_X_PAYSTACK_SIGNATURE=sig)
            self.assertEqual(r.status_code, 200)
        t.refresh_from_db()
        self.assertEqual(t.status, "success")
        self.assertEqual(self.transit(self.user), 0)

    def test_gives_up_after_max_attempts_when_provider_never_saw_it(self):
        t = self.pay_with_script("timeout_lost")
        with self.settings(RECONCILE_AFTER_SECONDS=0, TRANSFER_MAX_ATTEMPTS=1):
            run_recovery()
        t.refresh_from_db()
        self.assertEqual(t.status, "failed")
        self.assertEqual(self.salary(self.user), 600_000 * NAIRA)
