from django.urls import path

from . import views

urlpatterns = [
    path("kyc/start", views.StartKycView.as_view(), name="kyc-start"),
    path("kyc/status", views.KycStatusView.as_view(), name="kyc-status"),
    path("webhooks/kyc", views.kyc_webhook, name="kyc-webhook"),
]
