from django.urls import path

from .views import HealthView, NotificationListView, NotificationReadView

urlpatterns = [
    path("health/", HealthView.as_view(), name="health"),
    path("notifications/", NotificationListView.as_view(), name="notifications"),
    path("notifications/<int:pk>/read/", NotificationReadView.as_view(), name="notification-read"),
]
