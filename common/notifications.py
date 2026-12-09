import logging

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction

from .models import Notification

logger = logging.getLogger(__name__)


def send_email(to, subject, body):
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [to], fail_silently=False)
    except Exception:  # never let email problems break money logic
        logger.exception("email_send_failed")


def notify(user, kind, title, body, *, key="", email=False):
    """Create an in-app notification (once per key) and optionally email it after commit."""
    if key:
        obj, created = Notification.objects.get_or_create(
            user=user, key=key, defaults={"kind": kind, "title": title, "body": body}
        )
        if not created:
            return None
    else:
        obj = Notification.objects.create(user=user, kind=kind, title=title, body=body)
    if email:
        address = user.email
        transaction.on_commit(lambda: send_email(address, title, body))
    return obj
