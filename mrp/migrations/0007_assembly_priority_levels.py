from django.db import migrations


def to_levels(apps, schema_editor):
    # 번호(1~9999)를 3단계로: 1은 긴급, 2 이상은 우선 (없으면 보통)
    AssemblyPriority = apps.get_model("mrp", "AssemblyPriority")
    AssemblyPriority.objects.filter(priority__gt=2).update(priority=2)


class Migration(migrations.Migration):
    dependencies = [("mrp", "0006_assembly_priority")]
    operations = [migrations.RunPython(to_levels, migrations.RunPython.noop)]
