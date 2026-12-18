from django.core.management.base import BaseCommand
from production.models import ProductionProject, SewingReturn
from production.services import _project_color_cost
from inventory.models import InventoryBatchItem


class Command(BaseCommand):
    help = "Read-only review of fabric, Borib, sewing and cost discrepancies."

    def handle(self, **options):
        flagged = 0
        for p in ProductionProject.objects.exclude(status="CANCELLED").iterator():
            warnings = []
            if not p.cutting_is_complete and p.sewing_jobs.filter(returns__status=SewingReturn.STATUS_STOCKED).exists():
                warnings.append("returned before finish; check outstanding cutting")
            if not p.cutting_is_complete and p.roll_usages.filter(applied=False).exists():
                warnings.append("open reservations; verify before finishing")
            if p.cutting_is_complete and p.roll_usages.filter(applied=False).exists():
                warnings.append("finished with reservations")
            for pc in p.project_colors.select_related("color"):
                name = pc.color.name
                if pc.sent_total > pc.cut_total:
                    warnings.append(f"{name} sent exceeds cut")
                used = sum(u.consumed_qty for u in pc.roll_usages.filter(applied=True))
                if pc.cut_total and not pc.roll_usages.exists():
                    warnings.append(f"{name} cut without rolls")
                if used and not pc.cut_total:
                    warnings.append(f"{name} used {used} KG without cuts")
                if pc.cut_total and (p.cutting_is_complete or used):
                    if not used or not p.borib_usages.filter(project_color=pc,quantity_kg__gt=0).exists():
                        warnings.append(f"{name} check fabric or Borib")
                    good, _, cost = _project_color_cost(p, pc)
                    if good and InventoryBatchItem.objects.filter(is_active=True,
                            batch__production_sewing_return__job__project_color=pc).exclude(final_unit_cost=cost).exists():
                        warnings.append(f"{name} check finished cost")
            if warnings:
                flagged += 1
                self.stdout.write(f"{p.project_no} — " + " | ".join(warnings))
        self.stdout.write(f"{flagged} projects to review. No changes made.")
