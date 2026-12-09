from django.db import connection

from common.models import ImmutableError
from ledger import services as ledger
from ledger.models import Account, Line, Movement

from .base import BaseTest


class LedgerTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.user = self.make_user(approved=False, provision=False)
        self.accts = ledger.get_user_accounts(self.user)
        self.ext = ledger.get_external_account()

    def credit(self, ref="r1", amount=1000):
        return ledger.post_movement(reference=ref, type="credit", lines=[(self.ext, -amount), (self.accts["salary"], amount)])

    def test_balance_is_derived_from_lines(self):
        self.credit()
        self.assertEqual(ledger.balance(self.accts["salary"]), 1000)
        self.assertEqual(ledger.balance(self.ext), -1000)

    def test_unbalanced_movement_rejected(self):
        with self.assertRaises(ledger.UnbalancedMovement):
            ledger.post_movement(reference="x", type="credit", lines=[(self.ext, -10), (self.accts["salary"], 11)])
        self.assertFalse(Movement.objects.exists())

    def test_floats_rejected(self):
        with self.assertRaises(ledger.LedgerError):
            ledger.post_movement(reference="x", type="credit", lines=[(self.ext, -10.5), (self.accts["salary"], 10.5)])

    def test_same_reference_is_a_noop(self):
        _, first = self.credit()
        _, second = self.credit()
        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(ledger.balance(self.accts["salary"]), 1000)
        self.assertEqual(Movement.objects.count(), 1)

    def test_cannot_overspend_user_accounts(self):
        self.credit(amount=500)
        with self.assertRaises(ledger.InsufficientFunds):
            ledger.post_movement(reference="spend", type="reserve", lines=[(self.accts["salary"], -600), (self.accts["in_transit"], 600)])
        self.assertEqual(ledger.balance(self.accts["salary"]), 500)

    def test_rows_are_immutable(self):
        m, _ = self.credit()
        with self.assertRaises(ImmutableError):
            m.description = "edited"
            m.save()
        with self.assertRaises(ImmutableError):
            m.delete()
        with self.assertRaises(ImmutableError):
            Movement.objects.all().delete()
        with self.assertRaises(ImmutableError):
            Line.objects.all().update(amount_kobo=1)

    def test_whole_ledger_sums_to_zero(self):
        self.credit()
        ledger.post_movement(reference="m2", type="reserve", lines=[(self.accts["salary"], -300), (self.accts["in_transit"], 300)])
        report = ledger.verify_ledger()
        self.assertEqual(report["grand_total_kobo"], 0)
        self.assertEqual(report["unbalanced_movements"], [])
