import json

from django.core.management.base import BaseCommand

from payments.recovery import run_recovery


class Command(BaseCommand):
    help = "Run PaySplit recovery jobs (finish stuck splits, send and reconcile transfers, reminders)."

    def handle(self, *args, **options):
        self.stdout.write(json.dumps(run_recovery()))
