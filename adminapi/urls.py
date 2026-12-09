from django.urls import path

from kyc.views import AdminKycOverrideView

from . import views

urlpatterns = [
    path("stats", views.StatsView.as_view(), name="admin-stats"),
    path("users", views.UserListView.as_view(), name="admin-users"),
    path("users/<int:user_id>", views.UserDetailView.as_view(), name="admin-user-detail"),
    path("users/<int:user_id>/kyc-status", AdminKycOverrideView.as_view(), name="admin-kyc-override"),
    path("salary-payments", views.SalaryPaymentListView.as_view(), name="admin-salary-payments"),
    path("pay-ins", views.PayInView.as_view(), name="admin-pay-in"),
    path("audit-log", views.AuditLogListView.as_view(), name="admin-audit-log"),
    path("reconciliation", views.ReconciliationView.as_view(), name="admin-reconciliation"),
]
