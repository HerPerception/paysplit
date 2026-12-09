from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    path("api/", include("common.urls")),
    path("api/", include("users.urls")),
    path("api/", include("kyc.urls")),
    path("api/", include("payments.urls")),
    path("api/", include("splits.urls")),
    path("api/", include("ledger.urls")),
    path("api/admin/", include("adminapi.urls")),
]
