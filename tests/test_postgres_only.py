"""Tests that need a real PostgreSQL: DB-level immutability and genuine concurrency.
They are skipped automatically on SQLite. Run them with DATABASE_URL pointing at Postgres."""
import threading
from unittest import skipUnless

from django.db import DatabaseError, connection, connections, transaction
from django.test import Client

from ledger import services as ledger
from payments.models import SalaryPayment, Transfer, WebhookEvent
from splits.models import SplitExecution
from splits.services import run_split

from .base import BaseTest, BaseTxTest

NAIRA = 100
IS_PG = connection.vendor == "postgresql"


@skipUnless(IS_PG, "needs PostgreSQL")
class DatabaseImmutabilityTests(BaseTest):
    def test_database_itself_refuses_update_and_delete_on_ledger_and_audit(self):
        user = self.make_user(approved=False, provision=False)
        accts = ledger.get_user_accounts(user)
        ledger.post_movement(reference="r", type="credit", lines=[(ledger.get_external_account(), -5), (accts["salary"], 5)])
        for sql in ("UPDATE ledger_line SET amount_kobo = 999", "DELETE FROM ledger_line",
                    "UPDATE ledger_movement SET description = 'x'", "DELETE FROM ledger_movement"):
            with self.assertRaises(DatabaseError), transaction.atomic():
                with connection.cursor() as cur:
                    cur.execute(sql)
        self.assertEqual(ledger.balance(accts["salary"]), 5)


@skipUnless(IS_PG, "needs PostgreSQL")
class ConcurrencyTests(BaseTxTest):
    def setUp(self):
        super().setUp()
        self.user = self.make_user()
        c = self.client_for(self.user)
        self.wallet = self.make_wallet(c)
        self.mother = self.make_beneficiary(c)
        self.make_rule(c, "wallet", self.wallet, "fixed", 200_000 * NAIRA, 1)
        self.make_rule(c, "beneficiary", self.mother, "fixed", 100_000 * NAIRA, 2)

    def race(self, fn, n=6):
        results, errors = [], []

        def worker():
            try:
                results.append(fn())
            except Exception as exc:  # collect, assert later
                errors.append(repr(exc))
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker) for _ in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return results, errors

    def test_same_webhook_delivered_simultaneously_creates_one_credit_one_split_one_payment(self):
        acct = self.user.collection_account
        raw, sig = self.provider.build_test_payin(
            account_number=acct.account_number, customer_code=acct.provider_customer_code,
            amount_kobo=600_000 * NAIRA, event_id="race1",
        )

        def deliver():
            return Client().post("/api/webhooks/payments", data=raw, content_type="application/json",
                                 HTTP_X_PAYSTACK_SIGNATURE=sig).status_code

        statuses, errors = self.race(deliver)
        self.assertEqual(errors, [])
        self.assertEqual(set(statuses), {200})
        self.assertEqual(WebhookEvent.objects.count(), 1)
        self.assertEqual(SalaryPayment.objects.count(), 1)
        self.assertEqual(SplitExecution.objects.count(), 1)
        self.assertEqual(Transfer.objects.count(), 1)
        self.assertEqual(len(self.provider.paid_references), 1)          # the mother was paid exactly once
        self.assertEqual(self.salary(self.user), 300_000 * NAIRA)
        self.assertEqual(ledger.verify_ledger()["grand_total_kobo"], 0)

    def test_concurrent_split_attempts_on_one_payment_split_it_once(self):
        from unittest import mock

        with mock.patch("payments.views.attempt_split"):  # credit only; do not split yet
            self.pay_in(self.user, 600_000 * NAIRA, event_id="race2")
        payment = SalaryPayment.objects.get()
        self.assertEqual(SplitExecution.objects.count(), 0)

        out, errors = self.race(lambda: run_split(payment.pk)[1], n=6)  # [1] = "was it created by me?"
        self.assertEqual(errors, [])
        self.assertEqual(sorted(out).count(True), 1)
        self.assertEqual(SplitExecution.objects.count(), 1)
        self.assertEqual(Transfer.objects.count(), 1)
        self.assertEqual(self.salary(self.user) + self.transit(self.user), 400_000 * NAIRA)  # 600k - 200k wallet
        self.assertEqual(ledger.verify_ledger()["grand_total_kobo"], 0)
