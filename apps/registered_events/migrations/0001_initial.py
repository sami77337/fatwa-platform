from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
        migrations.CreateModel(
            name="EventLedgerEntry",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                          serialize=False, verbose_name="ID")),
                ("owner", models.CharField(max_length=90)),
                ("stream", models.CharField(max_length=90)),
                ("sequence", models.PositiveSmallIntegerField()),
                ("action", models.CharField(max_length=12)),
                ("event_id", models.CharField(max_length=64)),
                ("state", models.CharField(max_length=20)),
                ("previous_digest", models.CharField(blank=True, max_length=64)),
                ("payload", models.TextField()),
                ("payload_sha256", models.CharField(max_length=64)),
                ("digest", models.CharField(max_length=64)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("stream", "sequence"), name="re_ledger_sequence"),
                models.UniqueConstraint(fields=("stream", "event_id", "action"),
                                        name="re_ledger_event_action"),
                models.CheckConstraint(condition=models.Q(sequence__gte=1, sequence__lte=64),
                                       name="re_ledger_bound"),
            ]},
        ),
    ]
