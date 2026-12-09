from django.urls import path

from . import views

urlpatterns = [
    path("webhooks/payments", views.payment_webhook, name="payment-webhook"),
    path("salary-account", views.SalaryAccountView.as_view(), name="salary-account"),
    path("salary-account/provision", views.ProvisionSalaryAccountView.as_view(), name="salary-account-provision"),
    path("internal/run-recovery", views.RecoveryView.as_view(), name="run-recovery"),
]
