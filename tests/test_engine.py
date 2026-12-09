from django.test import SimpleTestCase

from splits import engine
from splits.engine import RuleSpec, compute_split, overall_status

NAIRA = 100  # kobo per naira


def fixed(i, naira, prio, order=0):
    return RuleSpec(id=i, method="fixed", priority=prio, created_order=order, fixed_amount_kobo=naira * NAIRA)


def pct(i, bps, prio, order=0):
    return RuleSpec(id=i, method="percent", priority=prio, created_order=order, percent_bps=bps)


class EngineTests(SimpleTestCase):
    def test_brief_example_all_paid_remainder_kept(self):
        s = 600_000 * NAIRA
        plan = compute_split(s, s, [fixed(1, 200_000, 1), fixed(2, 100_000, 2), fixed(3, 50_000, 3), pct(4, 1000, 4)])
        self.assertTrue(all(i.status == "allocated" for i in plan.items))
        self.assertEqual([i.allocated_kobo for i in plan.items], [200_000 * NAIRA, 100_000 * NAIRA, 50_000 * NAIRA, 60_000 * NAIRA])
        self.assertEqual(plan.remaining_kobo, 190_000 * NAIRA)

    def test_shortage_skips_whole_rule_and_continues(self):
        s = 300_000 * NAIRA
        plan = compute_split(s, s, [fixed(1, 100_000, 1), fixed(2, 250_000, 2), fixed(3, 50_000, 3)])
        self.assertEqual([i.status for i in plan.items], ["allocated", "skipped", "allocated"])
        self.assertEqual(plan.items[1].reason, "insufficient_funds")
        self.assertEqual(plan.items[1].requested_kobo, 250_000 * NAIRA)
        self.assertEqual(plan.items[1].available_kobo, 200_000 * NAIRA)  # recorded for the history screen
        self.assertEqual(plan.remaining_kobo, 150_000 * NAIRA)

    def test_percent_uses_original_salary_not_what_is_left(self):
        s = 600_000 * NAIRA
        plan = compute_split(s, s, [fixed(1, 350_000, 1), pct(2, 1000, 2)])
        self.assertEqual(plan.items[1].requested_kobo, 60_000 * NAIRA)  # not 25,000

    def test_percent_rounds_down_and_never_exceeds_available(self):
        plan = compute_split(100_001, 100_001, [pct(1, 1000, 1)])
        self.assertEqual(plan.items[0].allocated_kobo, 10_000)
        self.assertEqual(plan.remaining_kobo, 100_001 - 10_000)

    def test_three_percent_rules_of_one_third_never_overspend(self):
        plan = compute_split(100, 100, [pct(i, 3333, i) for i in (1, 2, 3)])
        self.assertLessEqual(sum(i.allocated_kobo for i in plan.items), 100)

    def test_priority_then_creation_order(self):
        s = 100 * NAIRA
        plan = compute_split(s, 60 * NAIRA, [fixed(1, 50, 2, order=2), fixed(2, 50, 2, order=1), fixed(3, 50, 1, order=9)])
        order = [i.rule_id for i in plan.items]
        self.assertEqual(order, [3, 2, 1])  # priority 1 first; tie: earlier-created (2) before 1
        self.assertEqual(plan.items[0].status, "allocated")
        self.assertEqual(plan.items[1].status, "skipped")

    def test_available_can_be_less_than_percentage_base(self):
        plan = compute_split(1_000_00, 10_00, [pct(1, 5000, 1)])  # asks for 500.00, only 10.00 available
        self.assertEqual(plan.items[0].status, "skipped")

    def test_rejects_floats_and_negatives(self):
        with self.assertRaises(TypeError):
            compute_split(100.5, 100, [])
        with self.assertRaises(ValueError):
            compute_split(-1, 0, [])

    def test_no_rules_leaves_everything(self):
        plan = compute_split(500, 500, [])
        self.assertEqual((plan.items, plan.remaining_kobo), ([], 500))

    def test_overall_status(self):
        self.assertEqual(overall_status(["success", "success"]), "successful")
        self.assertEqual(overall_status(["success", "skipped"]), "partially_completed")
        self.assertEqual(overall_status(["skipped", "failed"]), "failed")
        self.assertEqual(overall_status(["success", "pending", "skipped"]), "pending")
        self.assertEqual(overall_status([]), "successful")
