# curl examples (local, fake providers)

Start the server as in the README, then:

```bash
B=http://127.0.0.1:8000/api
JSON='Content-Type: application/json'
login() { curl -s -X POST $B/auth/login -H "$JSON" -d "{\"email\":\"$1\",\"password\":\"$2\"}" | python3 -c "import sys,json;print(json.load(sys.stdin)['access'])"; }
U=$(login ada@paysplit.test 'Ada-pass-123!');  A=$(login admin@paysplit.test 'Admin-pass-123!')
```

**1. Identity verification, then a salary account** (fake KYC: BVN `11111111111` approves)
```bash
curl -s -X POST $B/kyc/start -H "Authorization: Bearer $U" -H "$JSON" -d '{"id_type":"bvn","id_number":"11111111111"}'
curl -s -X POST $B/salary-account/provision -H "Authorization: Bearer $U"
```

**2. A wallet, two beneficiaries, and rules** (amounts in kobo: 200000 naira = 20000000)
```bash
W=$(curl -s -X POST $B/wallets -H "Authorization: Bearer $U" -H "$JSON" -d '{"name":"Savings","category":"savings"}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
M=$(curl -s -X POST $B/beneficiaries -H "Authorization: Bearer $U" -H "$JSON" -d '{"name":"Mother","category":"family","bank_code":"058","account_number":"0123456789"}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
curl -s -X POST $B/rules -H "Authorization: Bearer $U" -H "$JSON" -d "{\"name\":\"Save\",\"destination_type\":\"wallet\",\"destination_id\":$W,\"method\":\"fixed\",\"amount_kobo\":20000000,\"priority\":1,\"status\":\"active\"}"
curl -s -X POST $B/rules -H "Authorization: Bearer $U" -H "$JSON" -d "{\"name\":\"Mum\",\"destination_type\":\"beneficiary\",\"destination_id\":$M,\"method\":\"fixed\",\"amount_kobo\":10000000,\"priority\":2,\"status\":\"active\"}"
```
A percentage rule uses basis points: `"method":"percent","percent_bps":1000` is 10%.

**3. Preview what 600,000 naira would do** (no money moves)
```bash
curl -s -X POST $B/splits/simulate -H "Authorization: Bearer $U" -H "$JSON" -d '{"salary_kobo":60000000}'
```

**4. Salary arrives** (admin test pay-in, which goes through the real webhook path)
```bash
UID_=$(curl -s $B/me -H "Authorization: Bearer $U" | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
curl -s -X POST $B/admin/pay-ins -H "Authorization: Bearer $A" -H "$JSON" -d "{\"user_id\":$UID_,\"amount_kobo\":60000000}"
```

**5. Look at the results**
```bash
curl -s $B/dashboard -H "Authorization: Bearer $U"
curl -s "$B/transactions?type=settle" -H "Authorization: Bearer $U"
curl -s $B/executions -H "Authorization: Bearer $U"
curl -s $B/admin/reconciliation -H "Authorization: Bearer $A"      # healthy: true
```

**6. Prove the safety rules**
```bash
# a forged webhook is rejected, nothing saved:
curl -i -X POST $B/webhooks/payments -H "$JSON" -H "x-paystack-signature: forged" -d '{"event":"charge.success"}'   # 401
# Run Now cannot split the same salary twice:
curl -i -X POST $B/splits/run-now -H "Authorization: Bearer $U"                                                   # 409
# the recovery job is safe to run any number of times:
curl -s -X POST $B/internal/run-recovery -H "X-Cron-Secret: demo-cron"
```

Real Paystack webhooks are sent by Paystack with the header `x-paystack-signature` (HMAC-SHA512 of the raw body, keyed with your secret).
