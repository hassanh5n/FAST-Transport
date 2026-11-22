"""Store each saved route plan's contractor by id, so renaming a contractor
no longer breaks plans that named it. Same matching rules as
route_plans._contractor_id: the plan's contractor name, else the first word
of the route name, else none."""
from django.db import migrations


def _norm(name):
    return " ".join(str(name).lower().split())


def add_contractor_ids(apps, schema_editor):
    Contractor = apps.get_model("transport", "Contractor")
    RoutePlan = apps.get_model("transport", "RoutePlan")
    by_name = {_norm(name): pk for pk, name in Contractor.objects.values_list("id", "name")}
    for plan in RoutePlan.objects.all():
        routes = (plan.data or {}).get("routes")
        if not isinstance(routes, list):
            continue
        changed = False
        for route in routes:
            if not isinstance(route, dict) or "contractor_id" in route:
                continue
            named = route.get("contractor")
            if named and _norm(named) not in by_name:
                continue  # leave it to fail activation with "unknown contractor", as before
            first_word = str(route.get("name") or "").split()[:1]
            key = _norm(named) if named else (_norm(first_word[0]) if first_word else None)
            route["contractor_id"] = by_name.get(key)
            changed = True
        if changed:
            plan.save(update_fields=["data"])


class Migration(migrations.Migration):

    dependencies = [
        ("transport", "0033_contractor_phone"),
    ]

    operations = [
        migrations.RunPython(add_contractor_ids, migrations.RunPython.noop),
    ]
