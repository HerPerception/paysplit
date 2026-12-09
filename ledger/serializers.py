from rest_framework import serializers

from .models import Account, Movement


def account_label(account) -> str:
    if account.kind == Account.Kind.EXTERNAL:
        return "External"
    if account.kind == Account.Kind.WALLET:
        return f"Wallet: {account.name}"
    return account.name or account.get_kind_display()


class TransactionSerializer(serializers.ModelSerializer):
    amount_kobo = serializers.SerializerMethodField()
    source = serializers.SerializerMethodField()
    destination = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()
    execution_id = serializers.IntegerField(read_only=True)
    rule_id = serializers.IntegerField(read_only=True)
    salary_payment_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = Movement
        fields = [
            "reference", "type", "description", "amount_kobo", "currency", "source", "destination",
            "status", "execution_id", "rule_id", "salary_payment_id", "created_at",
        ]

    def _lines(self, obj):
        lines = list(obj.lines.all())
        debit = next((l for l in lines if l.amount_kobo < 0), None)
        credit = next((l for l in lines if l.amount_kobo > 0), None)
        return debit, credit

    def get_amount_kobo(self, obj) -> int:
        _, credit = self._lines(obj)
        return credit.amount_kobo if credit else 0

    def get_source(self, obj) -> str:
        debit, _ = self._lines(obj)
        return account_label(debit.account) if debit else ""

    def get_destination(self, obj) -> str:
        _, credit = self._lines(obj)
        return account_label(credit.account) if credit else ""

    def get_status(self, obj) -> str:
        # A reserve row is "pending" until its transfer settles; everything else in the ledger already happened.
        if obj.type == Movement.Type.RESERVE and obj.transfer_id:
            return obj.transfer.public_status
        if obj.type == Movement.Type.RELEASE:
            return "failed"
        return "success"
