from django.db import migrations, models


def restore_state(apps, schema_editor):
    db = schema_editor.connection.alias
    projects = apps.get_model("production", "ProductionProject").objects.using(db)
    usages = apps.get_model("production", "CuttingRollUsage").objects.using(db)
    pending = usages.filter(applied=False).values("project_id")
    applied = usages.filter(applied=True).values("project_id")
    # Preserve booked historical jobs. Never infer completion from plan quantity.
    projects.exclude(status__in=["DRAFT", "CUTTING", "CANCELLED"]).filter(
        pk__in=applied
    ).exclude(pk__in=pending).update(cutting_is_complete=True)
    projects.filter(pk__in=pending, status__in=["COMPLETED", "CUT_COMPLETE"]).update(status="CUTTING")


class Migration(migrations.Migration):
    dependencies = [("production", "0013_sewing_job_history")]
    operations = [
        migrations.AddField(model_name="productionproject", name="cutting_is_complete",
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name="sewingpartner", name="is_default",
                            field=models.BooleanField(default=False)),
        migrations.RemoveConstraint(model_name="cuttingrollusage", name="uniq_project_color_fabric_roll"),
        migrations.AddConstraint(model_name="cuttingrollusage", constraint=models.UniqueConstraint(
            fields=["project_color", "roll"], condition=models.Q(applied=False), name="unique_pending_cut_roll")),
        migrations.RunPython(restore_state, migrations.RunPython.noop),
    ]
