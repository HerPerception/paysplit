import datetime

from django.db.models import Q
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics, serializers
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
