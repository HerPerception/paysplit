from django.urls import include, path
from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter(trailing_slash=False)
router.register("wallets", views.WalletViewSet, basename="wallet")
router.register("beneficiaries", views.BeneficiaryViewSet, basename="beneficiary")
router.register("rules", views.RuleViewSet, basename="rule")
router.register("executions", views.ExecutionViewSet, basename="execution")

urlpatterns = [
    path("", include(router.urls)),
    path("banks", views.BanksView.as_view(), name="banks"),
    path("splits/simulate", views.SimulateView.as_view(), name="split-simulate"),
    path("splits/run-now/preview", views.RunNowPreviewView.as_view(), name="run-now-preview"),
    path("splits/run-now", views.RunNowView.as_view(), name="run-now"),
    path("dashboard", views.DashboardView.as_view(), name="dashboard"),
]
