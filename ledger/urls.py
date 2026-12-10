from django.urls import path

from . import views

urlpatterns = [
    path("statements", views.StatementView.as_view(), name="statements"),
    path("transactions", views.TransactionListView.as_view(), name="transactions"),
    path("transactions/<path:reference>/receipt", views.ReceiptView.as_view(), name="receipt"),
    path("transactions/<path:reference>", views.TransactionDetailView.as_view(), name="transaction-detail"),
]
