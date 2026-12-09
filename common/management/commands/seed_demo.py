from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from users.models import User


class Command(BaseCommand):
    help = "Create a demo admin and a demo customer (local/staging only)."

    def handle(self, *args, **options):
        if not settings.DEBUG and not settings.ENABLE_ADMIN_KYC_OVERRIDE:
            raise CommandError("Refusing to seed demo accounts when DEBUG and ENABLE_ADMIN_KYC_OVERRIDE are both off.")
        admin, _ = User.objects.get_or_create(
            email="admin@paysplit.test",
            defaults=dict(first_name="Admin", last_name="User", is_staff=True, is_superuser=True, email_verified=True),
        )
        admin.set_password("Admin-pass-123!")
        admin.save()
        user, _ = User.objects.get_or_create(
            email="ada@paysplit.test",
            defaults=dict(first_name="Ada", last_name="Obi", email_verified=True, country="NG", phone="08012345678"),
        )
        user.set_password("Ada-pass-123!")
        user.save()
        self.stdout.write("admin: admin@paysplit.test / Admin-pass-123!")
        self.stdout.write("user:  ada@paysplit.test / Ada-pass-123!  (KYC not started)")
