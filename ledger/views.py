import csv
import datetime

from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics, serializers
from rest_framework.renderers import BaseRenderer, JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Movement
from .serializers import TransactionSerializer


class TransactionListView(generics.ListAPIView):
    """Every money movement touching the user's own accounts, newest first, paginated and filterable."""

    serializer_class = TransactionSerializer

    @extend_schema(parameters=[
        OpenApiParameter("type", str, description="credit | allocate | reserve | settle | release | reversal"),
        OpenApiParameter("wallet_id", int), OpenApiParameter("beneficiary_id", int),
        OpenApiParameter("from", str, description="YYYY-MM-DD"), OpenApiParameter("to", str, description="YYYY-MM-DD"),
        OpenApiParameter("q", str, description="search reference or description"),
    ])
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        user, p = self.request.user, self.request.query_params
        qs = (
            Movement.objects.filter(lines__account__owner=user).distinct()
            .select_related("transfer").prefetch_related("lines__account")
        )
        if p.get("type"):
            qs = qs.filter(type=p["type"])
        if p.get("wallet_id"):
            qs = qs.filter(lines__account__wallet__id=p["wallet_id"], lines__account__owner=user)
        if p.get("beneficiary_id"):
            qs = qs.filter(transfer__beneficiary_id=p["beneficiary_id"], transfer__user=user)
        try:
            if p.get("from"):
                qs = qs.filter(created_at__date__gte=datetime.date.fromisoformat(p["from"]))
            if p.get("to"):
                qs = qs.filter(created_at__date__lte=datetime.date.fromisoformat(p["to"]))
        except ValueError:
            raise serializers.ValidationError({"detail": "Dates must look like 2026-12-31."})
        if p.get("q"):
            qs = qs.filter(Q(reference__icontains=p["q"]) | Q(description__icontains=p["q"]))
        return qs.order_by("-created_at", "-id")


class TransactionDetailView(generics.RetrieveAPIView):
    serializer_class = TransactionSerializer
    lookup_field = "reference"
    lookup_value_regex = ".+"

    def get_queryset(self):
        return (
            Movement.objects.filter(lines__account__owner=self.request.user).distinct()
            .select_related("transfer").prefetch_related("lines__account")
        )


class ReceiptView(APIView):
    """JSON receipt for a completed transaction. (PDF/CSV statements were cut from this version.)"""

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request, reference):
        movement = generics.get_object_or_404(
            Movement.objects.filter(lines__account__owner=request.user).distinct().prefetch_related("lines__account"),
            reference=reference,
        )
        if movement.type not in (Movement.Type.CREDIT, Movement.Type.ALLOCATE, Movement.Type.SETTLE):
            return Response({"detail": "A receipt is only available for completed transactions."}, status=404)
        tx = TransactionSerializer(movement).data
        return Response({
            "receipt_for": tx["reference"], "type": tx["type"], "amount_kobo": tx["amount_kobo"],
            "currency": tx["currency"], "from": tx["source"], "to": tx["destination"],
            "status": tx["status"], "date": tx["created_at"], "description": tx["description"],
        })


class CsvPassthroughRenderer(BaseRenderer):
    """Lets `?format=csv` and `Accept: text/csv` through content negotiation. The view builds the CSV itself."""

    media_type = "text/csv"
    format = "csv"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        return data


def _naira(kobo: int) -> str:
    sign = "-" if kobo < 0 else ""
    kobo = abs(kobo)
    return f"{sign}{kobo // 100}.{kobo % 100:02d}"


def _safe_cell(value) -> str:
    """Stop spreadsheet formula injection: a wallet named '=HYPERLINK(...)' must not run when opened in Excel."""
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


class StatementView(APIView):
    """Account statement for a period. JSON by default (rows plus totals); add ?format=csv to download a CSV.

    Totals are sums of the same rows, so they always reconcile with the transaction list."""

    renderer_classes = [JSONRenderer, CsvPassthroughRenderer]

    @extend_schema(
        parameters=[
            OpenApiParameter("from", str, description="YYYY-MM-DD, default: first day of this month"),
            OpenApiParameter("to", str, description="YYYY-MM-DD, default: today"),
            OpenApiParameter("format", str, enum=["json", "csv"], description="csv downloads a file"),
        ],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        p = request.query_params
        today = timezone.localdate()
        try:
            start = datetime.date.fromisoformat(p["from"]) if p.get("from") else today.replace(day=1)
            end = datetime.date.fromisoformat(p["to"]) if p.get("to") else today
        except ValueError:
            raise serializers.ValidationError({"detail": "Dates must look like 2026-12-31."})
        if start > end:
            raise serializers.ValidationError({"detail": "'from' must not be after 'to'."})
        if (end - start).days > 366:
            raise serializers.ValidationError({"detail": "A statement can cover at most one year."})

        movements = (
            Movement.objects.filter(
                lines__account__owner=request.user, created_at__date__gte=start, created_at__date__lte=end
            )
            .distinct().select_related("transfer").prefetch_related("lines__account").order_by("created_at", "id")
        )
        rows = TransactionSerializer(movements, many=True).data

        def total(kind):
            return sum(r["amount_kobo"] for r in rows if r["type"] == kind)

        totals = {
            "salary_received_kobo": total("credit"),
            "allocated_to_wallets_kobo": total("allocate"),
            "reserved_for_transfers_kobo": total("reserve"),
            "transfers_completed_kobo": total("settle"),
            "returned_to_salary_account_kobo": total("release") + total("reversal"),
        }

        if getattr(request.accepted_renderer, "format", "") == "csv":
            response = HttpResponse(content_type="text/csv; charset=utf-8")
            response["Content-Disposition"] = f'attachment; filename="paysplit-statement-{start}-{end}.csv"'
            writer = csv.writer(response)
            writer.writerow(["date", "reference", "type", "description", "from", "to",
                             "amount_naira", "amount_kobo", "currency", "status"])
            for r in rows:
                writer.writerow([
                    r["created_at"], _safe_cell(r["reference"]), r["type"], _safe_cell(r["description"]),
                    _safe_cell(r["source"]), _safe_cell(r["destination"]),
                    _naira(r["amount_kobo"]), r["amount_kobo"], r["currency"], r["status"],
                ])
            return response
        return Response({"from": start, "to": end, "count": len(rows), "totals": totals, "rows": rows})
