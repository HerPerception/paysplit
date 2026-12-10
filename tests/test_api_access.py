from django.core import mail
from rest_framework.test import APIClient

from ledger import services as ledger
from splits.models import SplitExecution
from users.models import KycStatus

from .base import BaseTest

NAIRA = 100


class AccessAndRulesTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.a = self.make_user("a@example.com")
        self.b = self.make_user("b@example.com", first_name="Bola")
        self.ca, self.cb = self.client_for(self.a), self.client_for(self.b)

    def test_user_cannot_see_or_change_another_users_resources(self):
        wallet = self.make_wallet(self.ca)
        ben = self.make_beneficiary(self.ca)
        rule = self.make_rule(self.ca, "wallet", wallet, "fixed", 1000, 1)
        for url in (f"/api/wallets/{wallet}", f"/api/beneficiaries/{ben}", f"/api/rules/{rule}"):
            self.assertEqual(self.cb.get(url).status_code, 404, url)
            self.assertEqual(self.cb.delete(url).status_code, 404, url)
        self.assertEqual(self.cb.get("/api/wallets").data["count"], 0)
        # nor can B point a rule at A's wallet
        r = self.cb.post("/api/rules", {"name": "x", "destination_type": "wallet", "destination_id": wallet,
                                        "method": "fixed", "amount_kobo": 5, "priority": 1}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_unauthenticated_requests_are_rejected(self):
        self.assertEqual(APIClient().get("/api/wallets").status_code, 401)
        self.assertEqual(APIClient().get("/api/dashboard").status_code, 401)

    def test_customers_cannot_use_admin_endpoints(self):
        self.assertEqual(self.ca.get("/api/admin/stats").status_code, 403)
        self.assertEqual(self.ca.post("/api/admin/pay-ins", {"user_id": self.a.pk, "amount_kobo": 1000}, format="json").status_code, 403)

    def test_unapproved_kyc_can_draft_but_not_activate_or_run(self):
        u = self.make_user("new@example.com", approved=False)
        c = self.client_for(u)
        w = self.make_wallet(c)
        self.make_rule(c, "wallet", w, "fixed", 1000, 1, status="draft")  # configuration is allowed
        w2 = self.make_wallet(c, "Other")
        r = c.post("/api/rules", {"name": "x", "destination_type": "wallet", "destination_id": w2, "method": "fixed",
                                  "amount_kobo": 1000, "priority": 2, "status": "active"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(c.post("/api/splits/run-now").status_code, 403)
        self.assertEqual(c.post("/api/salary-account/provision").status_code, 403)

    def test_only_one_rule_per_destination(self):
        w = self.make_wallet(self.ca)
        self.make_rule(self.ca, "wallet", w, "fixed", 1000, 1)
        r = self.ca.post("/api/rules", {"name": "again", "destination_type": "wallet", "destination_id": w,
                                        "method": "percent", "percent_bps": 500, "priority": 2}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("already has a rule", str(r.data))

    def test_percent_rules_cannot_exceed_100_percent(self):
        w1, w2 = self.make_wallet(self.ca, "w1"), self.make_wallet(self.ca, "w2")
        self.make_rule(self.ca, "wallet", w1, "percent", 7000, 1)
        r = self.ca.post("/api/rules", {"name": "n", "destination_type": "wallet", "destination_id": w2,
                                        "method": "percent", "percent_bps": 4000, "priority": 2, "status": "active"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_rule_validation(self):
        w = self.make_wallet(self.ca)
        base = {"name": "r", "destination_type": "wallet", "destination_id": w}
        for bad in ({"method": "fixed", "amount_kobo": 0, "priority": 1}, {"method": "percent", "percent_bps": 10001, "priority": 1},
                    {"method": "fixed", "amount_kobo": 5, "priority": 11}, {"method": "fixed", "priority": 1}):
            self.assertEqual(self.ca.post("/api/rules", {**base, **bad}, format="json").status_code, 400, bad)

    def test_deleted_rule_keeps_history_and_frees_the_destination(self):
        w = self.make_wallet(self.ca)
        rule = self.make_rule(self.ca, "wallet", w, "fixed", 1000 * NAIRA, 1)
        self.pay_in(self.a, 5000 * NAIRA)
        self.assertEqual(SplitExecution.objects.count(), 1)
        self.assertEqual(self.ca.delete(f"/api/rules/{rule}").status_code, 204)
        item = SplitExecution.objects.get().items.get()
        self.assertEqual(item.rule_name, f"wallet-{w}")  # history snapshot survives
        self.make_rule(self.ca, "wallet", w, "fixed", 500 * NAIRA, 1)  # destination can get a new rule

    def test_wallet_with_money_cannot_be_deleted(self):
        w = self.make_wallet(self.ca)
        self.make_rule(self.ca, "wallet", w, "fixed", 1000 * NAIRA, 1)
        self.pay_in(self.a, 5000 * NAIRA)
        self.ca.delete(f"/api/rules/{self.ca.get('/api/rules').data['results'][0]['id']}")
        self.assertEqual(self.ca.delete(f"/api/wallets/{w}").status_code, 409)

    def test_beneficiary_bad_account_is_rejected_and_number_is_masked(self):
        r = self.ca.post("/api/beneficiaries", {"name": "x", "category": "family", "bank_code": "058",
                                                "account_number": "0000123456"}, format="json")
        self.assertEqual(r.status_code, 400)
        ben = self.make_beneficiary(self.ca, number="0123456789")
        data = self.ca.get(f"/api/beneficiaries/{ben}").data
        self.assertEqual(data["account_number_masked"], "******6789")
        self.assertNotIn("account_number", data)

    def test_simulate_does_not_move_money(self):
        w = self.make_wallet(self.ca)
        self.make_rule(self.ca, "wallet", w, "percent", 1000, 1)
        r = self.ca.post("/api/splits/simulate", {"salary_kobo": 100_001}, format="json")
        self.assertEqual(r.data["items"][0]["allocated_kobo"], 10_000)
        self.assertEqual(ledger.verify_ledger()["grand_total_kobo"], 0)
        self.assertEqual(self.salary(self.a), 0)

    def test_transactions_history_receipt_and_filters(self):
        w = self.make_wallet(self.ca)
        self.make_rule(self.ca, "wallet", w, "fixed", 1000 * NAIRA, 1)
        self.pay_in(self.a, 5000 * NAIRA)
        r = self.ca.get("/api/transactions")
        self.assertEqual(r.status_code, 200)
        types = sorted(t["type"] for t in r.data["results"])
        self.assertEqual(types, ["allocate", "credit"])
        credit = next(t for t in r.data["results"] if t["type"] == "credit")
        self.assertEqual(credit["amount_kobo"], 5000 * NAIRA)
        self.assertEqual(self.ca.get("/api/transactions?type=allocate").data["count"], 1)
        self.assertEqual(self.ca.get(f"/api/transactions?wallet_id={w}").data["count"], 1)
        self.assertEqual(self.ca.get(f"/api/transactions/{credit['reference']}/receipt").status_code, 200)
        self.assertEqual(self.cb.get(f"/api/transactions/{credit['reference']}").status_code, 404)
        self.assertEqual(self.cb.get("/api/transactions").data["count"], 0)

    def test_dashboard_separates_received_allocated_and_remaining(self):
        w = self.make_wallet(self.ca)
        self.make_rule(self.ca, "wallet", w, "fixed", 1000 * NAIRA, 1)
        self.pay_in(self.a, 5000 * NAIRA)
        d = self.ca.get("/api/dashboard").data
        self.assertEqual(d["salary_received_total_kobo"], 5000 * NAIRA)
        self.assertEqual(d["total_allocated_kobo"], 1000 * NAIRA)
        self.assertEqual(d["total_wallet_balance_kobo"], 1000 * NAIRA)
        self.assertEqual(d["salary_remaining_kobo"], 4000 * NAIRA)


class AuthTests(BaseTest):
    def test_register_verify_login_flow_and_enumeration_safety(self):
        c = APIClient()
        body = {"first_name": "Ada", "last_name": "Obi", "email": "New@Example.com", "password": "Str0ng-pass-99", "confirm_password": "Str0ng-pass-99"}
        r1 = c.post("/api/auth/register", body, format="json")
        r2 = c.post("/api/auth/register", body, format="json")  # duplicate: same response, no leak
        self.assertEqual((r1.status_code, r2.status_code), (201, 201))
        self.assertEqual(r1.data, r2.data)
        self.assertEqual(len(mail.outbox), 1)
        token = mail.outbox[0].body.split("token=")[1].split()[0]
        login = c.post("/api/auth/login", {"email": "new@example.com", "password": "Str0ng-pass-99"}, format="json")
        self.assertEqual(login.status_code, 200)
        authed = APIClient()
        authed.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
        self.assertEqual(authed.get("/api/wallets").status_code, 403)  # email not verified yet
        self.assertEqual(authed.get("/api/me").status_code, 200)
        self.assertEqual(c.post("/api/auth/verify-email", {"token": "garbage"}, format="json").status_code, 400)
        self.assertEqual(c.post("/api/auth/verify-email", {"token": token}, format="json").status_code, 200)
        self.assertEqual(authed.get("/api/wallets").status_code, 200)

    def test_weak_or_mismatched_passwords_rejected(self):
        c = APIClient()
        base = {"first_name": "A", "last_name": "B", "email": "x@example.com"}
        self.assertEqual(c.post("/api/auth/register", {**base, "password": "12345678", "confirm_password": "12345678"}, format="json").status_code, 400)
        self.assertEqual(c.post("/api/auth/register", {**base, "password": "Str0ng-pass-99", "confirm_password": "other"}, format="json").status_code, 400)

    def test_profile_phone_validation(self):
        u = self.make_user()
        c = self.client_for(u)
        self.assertEqual(c.patch("/api/me", {"phone": "123"}, format="json").status_code, 400)
        self.assertEqual(c.patch("/api/me", {"phone": "+2348012345678", "expected_salary_day": 31}, format="json").status_code, 200)
        self.assertEqual(c.patch("/api/me", {"expected_salary_day": 32}, format="json").status_code, 400)

    def test_kyc_flow_with_fake_provider(self):
        u = self.make_user(approved=False, provision=False)
        c = self.client_for(u)
        self.assertEqual(c.post("/api/kyc/start", {"id_type": "bvn", "id_number": "123"}, format="json").status_code, 400)
        r = c.post("/api/kyc/start", {"id_type": "bvn", "id_number": "22222222222"}, format="json")
        self.assertEqual(r.data["kyc_status"], KycStatus.PENDING_REVIEW)
        r = c.post("/api/kyc/start", {"id_type": "nin", "id_number": "11111111111"}, format="json")
        self.assertEqual(r.data["kyc_status"], KycStatus.APPROVED)
        self.assertEqual(c.get("/api/kyc/status").data["attempts"][0]["id_last4"], "1111")  # never the full number

    def test_admin_payin_runs_through_webhook_and_respects_eligibility(self):
        admin = self.make_user("root@example.com", approved=False, provision=False)
        admin.is_staff = True
        admin.save()
        ca = self.client_for(admin)
        target = self.make_user("t@example.com")
        wallet = self.make_wallet(self.client_for(target))
        self.make_rule(self.client_for(target), "wallet", wallet, "fixed", 1000 * NAIRA, 1)
        r = ca.post("/api/admin/pay-ins", {"user_id": target.pk, "amount_kobo": 5000 * NAIRA}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data["payment"]["source"], "admin_test")
        self.assertEqual(r.data["execution"]["status"], "successful")
        blocked = self.make_user("nokyc@example.com", approved=False)
        self.assertEqual(ca.post("/api/admin/pay-ins", {"user_id": blocked.pk, "amount_kobo": 5000}, format="json").status_code, 400)
        stats = ca.get("/api/admin/stats").data
        self.assertEqual(stats["total_test_payins_kobo"], 5000 * NAIRA)
        self.assertEqual(stats["total_salary_confirmed_kobo"], 0)  # test money is not live salary
        self.assertTrue(ca.get("/api/admin/reconciliation").data["healthy"])

    def test_recovery_endpoint_requires_secret(self):
        c = APIClient()
        self.assertEqual(c.post("/api/internal/run-recovery").status_code, 401)
        with self.settings(CRON_SECRET="s3cret"):
            self.assertEqual(c.post("/api/internal/run-recovery", HTTP_X_CRON_SECRET="wrong").status_code, 401)
            self.assertEqual(c.post("/api/internal/run-recovery", HTTP_X_CRON_SECRET="s3cret").status_code, 200)

    def test_health(self):
        self.assertEqual(APIClient().get("/api/health/").status_code, 200)


class SimulatedSalaryAccountTests(BaseTest):
    """Paystack may refuse virtual accounts on a test business; the sandbox fallback must be safe and honest."""

    def refuse(self):
        from unittest import mock

        from payments.providers.base import ProviderRejected

        return mock.patch.object(
            type(self.provider), "create_collection_account",
            side_effect=ProviderRejected("Dedicated NUBAN is not available for your business"),
        )

    def test_without_the_setting_the_refusal_is_reported(self):
        u = self.make_user("v@example.com", provision=False)
        with self.refuse():
            r = self.client_for(u).post("/api/salary-account/provision")
        self.assertEqual(r.status_code, 400)
        self.assertIn("not available", str(r.data))
        self.assertFalse(hasattr(u, "collection_account") and u.collection_account.pk)

    def test_with_the_setting_a_labelled_simulated_account_is_created_and_pay_in_works(self):
        from payments.models import CollectionAccount
        from splits.models import SplitExecution

        admin = self.make_user("root2@example.com", approved=False, provision=False)
        admin.is_staff = True
        admin.save()
        u = self.make_user("s@example.com", provision=False)
        c = self.client_for(u)
        with self.settings(SIMULATE_SALARY_ACCOUNT_IF_UNAVAILABLE=True), self.refuse():
            r = c.post("/api/salary-account/provision")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.data["simulated"])
        self.assertEqual(CollectionAccount.objects.get(user=u).provider, "simulated")
        w = self.make_wallet(c)
        self.make_rule(c, "wallet", w, "fixed", 1000 * NAIRA, 1)
        r = self.client_for(admin).post("/api/admin/pay-ins", {"user_id": u.pk, "amount_kobo": 5000 * NAIRA}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(SplitExecution.objects.get(user=u).status, "successful")
        self.assertEqual(self.client_for(admin).get("/api/admin/stats").data["total_salary_confirmed_kobo"], 0)

    def test_simulation_is_never_allowed_with_a_live_key(self):
        from types import SimpleNamespace

        from payments.views import simulation_allowed

        with self.settings(SIMULATE_SALARY_ACCOUNT_IF_UNAVAILABLE=True, PAYSTACK_SECRET_KEY="sk_live_abc"):
            self.assertFalse(simulation_allowed(SimpleNamespace(name="paystack")))
        with self.settings(SIMULATE_SALARY_ACCOUNT_IF_UNAVAILABLE=True, PAYSTACK_SECRET_KEY="sk_test_abc"):
            self.assertTrue(simulation_allowed(SimpleNamespace(name="paystack")))
        with self.settings(SIMULATE_SALARY_ACCOUNT_IF_UNAVAILABLE=False, PAYSTACK_SECRET_KEY="sk_test_abc"):
            self.assertFalse(simulation_allowed(SimpleNamespace(name="paystack")))


class StatementAndFailureReasonTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.a = self.make_user("sa@example.com")
        self.b = self.make_user("sb@example.com", first_name="Bola")
        self.ca, self.cb = self.client_for(self.a), self.client_for(self.b)

    def test_statement_json_totals_reconcile_and_csv_matches(self):
        import csv as csvmod
        import io

        w = self.make_wallet(self.ca, "=HYPERLINK(\"http://evil\")")  # hostile wallet name
        self.make_rule(self.ca, "wallet", w, "fixed", 1000 * NAIRA, 1)
        self.pay_in(self.a, 5000 * NAIRA)
        j = self.ca.get("/api/statements").data
        self.assertEqual(j["totals"]["salary_received_kobo"], 5000 * NAIRA)
        self.assertEqual(j["totals"]["allocated_to_wallets_kobo"], 1000 * NAIRA)
        self.assertEqual(j["count"], 2)
        r = self.ca.get("/api/statements?format=csv")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/csv", r["Content-Type"])
        self.assertIn("attachment", r["Content-Disposition"])
        rows = list(csvmod.reader(io.StringIO(r.content.decode())))
        self.assertEqual(rows[0][0], "date")
        self.assertEqual(len(rows) - 1, j["count"])
        credit = next(x for x in rows[1:] if x[2] == "credit")
        self.assertEqual((credit[6], credit[7]), ("5000.00", str(5000 * NAIRA)))
        # no cell may start with a formula character
        for row in rows[1:]:
            for cell in row[1:6]:
                self.assertNotIn(cell[:1], ("=", "+", "@"), cell)

    def test_statement_is_private_and_validates_dates(self):
        w = self.make_wallet(self.ca)
        self.make_rule(self.ca, "wallet", w, "fixed", 1000 * NAIRA, 1)
        self.pay_in(self.a, 5000 * NAIRA)
        self.assertEqual(self.cb.get("/api/statements").data["count"], 0)
        self.assertEqual(self.ca.get("/api/statements?from=2999-01-01&to=2999-01-31").data["count"], 0)
        self.assertEqual(self.ca.get("/api/statements?from=nonsense").status_code, 400)
        self.assertEqual(self.ca.get("/api/statements?from=2026-12-31&to=2026-01-01").status_code, 400)
        self.assertEqual(self.ca.get("/api/statements?from=2020-01-01&to=2026-12-31").status_code, 400)

    def test_failed_transfer_shows_friendly_reason_not_the_provider_text(self):
        ben = self.make_beneficiary(self.ca)
        self.make_rule(self.ca, "beneficiary", ben, "fixed", 1000 * NAIRA, 1)
        self.provider.send_script = ["rejected"]  # fake provider says: "Insufficient balance"
        self.pay_in(self.a, 5000 * NAIRA)
        item = self.ca.get("/api/executions").data["results"][0]["items"][0]
        self.assertEqual(item["transfer_status"], "failed")
        self.assertIn("returned to your salary account", item["transfer_message"])
        self.assertNotIn("Insufficient balance", item["transfer_message"])
