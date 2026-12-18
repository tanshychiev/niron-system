from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from inventory.models import Size
from .models import (ProductionProject as Project, SewingJobLine, SewingReturn,
                     SewingReturnLine, CuttingSizeLine, CuttingBoribUsage, BoribStock,
                     FabricRoll)


def kg(value, label):
    try:
        n = Decimal(str(value))
        if n.is_finite() and 0 <= n < 10000000 and n == n.quantize(Decimal(".001")):
            return n
    except (InvalidOperation, ValueError):
        pass
    raise ValidationError(f"{label} — enter a nonnegative weight in KG, up to three decimal places.")


def require_fabric(pc):
    if not pc.roll_usages.exists():
        raise ValidationError(f"{pc.color.name} — select a fabric roll before cutting or sending.")


def save_counts(project, data):
    if project.cutting_is_complete or project.status == Project.STATUS_CANCELLED:
        raise ValidationError("Cutting is closed.")
    sizes = list(Size.objects.filter(is_active=True))
    for pc in project.project_colors.select_related("color"):
        old_count = pc.cut_total
        sent = dict(SewingJobLine.objects.filter(job__project_color=pc).values(
            "size_id").annotate(n=Sum("sent_qty")).values_list("size_id","n"))
        for size in sizes:
            key = f"cut_{pc.pk}_{size.pk}"
            if key not in data:
                continue
            try:
                qty = int(data[key] or 0)
            except ValueError:
                raise ValidationError(f"{pc.color.name} / {size.name} — invalid quantity.")
            if qty < sent.get(size.pk, 0) or qty > 2147483647:
                raise ValidationError(f"{pc.color.name} / {size.name} — already sent {sent.get(size.pk,0)} pcs. Check quantity.")
            fields = dict(project=project, project_color=pc, size=size)
            if qty:
                CuttingSizeLine.objects.update_or_create(**fields, defaults={"cut_qty":qty})
            else:
                CuttingSizeLine.objects.filter(**fields).delete()
        if pc.cut_total:
            require_fabric(pc)
            if pc.cut_total > old_count and not pc.roll_usages.filter(applied=False).exists():
                raise ValidationError(f"{pc.color.name} — reserve a roll for additional cutting.")
        elif pc.roll_usages.filter(applied=True).exists():
            raise ValidationError(f"{pc.color.name} — fabric was already consumed.")
    if project.cut_total <= 0:
        raise ValidationError("Enter actual cut pieces first.")


@transaction.atomic
def recalculate(project):
    project = Project.objects.select_for_update().get(pk=project.pk)
    if project.status == Project.STATUS_CANCELLED:
        return project
    totals = SewingReturnLine.objects.filter(sewing_return__job__project=project,
        sewing_return__status=SewingReturn.STATUS_STOCKED).aggregate(
            good=Sum("good_qty"), damaged=Sum("damaged_qty"), missing=Sum("missing_qty"))
    done = sum(x or 0 for x in totals.values())
    cut, sent = project.cut_total, project.sent_total
    closed = project.cutting_is_complete and not project.roll_usages.filter(applied=False).exists()
    if closed and cut and cut == sent == done:
        status = Project.STATUS_COMPLETED
    elif done:
        status = Project.STATUS_PARTIAL_RETURN
    elif sent:
        status = Project.STATUS_SENT
    elif closed:
        status = Project.STATUS_CUT_COMPLETE
    elif cut or project.roll_usages.exists():
        status = Project.STATUS_CUTTING
    else:
        status = Project.STATUS_DRAFT
    if status != project.status:
        project.status = status
        project.save(update_fields=["status","updated_at"])
    return project


@transaction.atomic
def finish(project, data):
    from .services import sync_project_finished_goods_cost
    project = Project.objects.select_for_update().get(pk=project.pk)
    save_counts(project, data)
    for pc in project.project_colors.select_related("color").order_by("color_id"):
        pending = list(pc.roll_usages.select_for_update().filter(applied=False).order_by("roll_id"))
        if not pc.cut_total:
            pc.roll_usages.filter(applied=False).delete()
            continue
        used = Decimal(0)
        for line in pending:
            roll = FabricRoll.objects.select_for_update().get(pk=line.roll_id)
            if (roll.receipt.color_id != pc.color_id or
                    (project.fabric_type_id and roll.receipt.fabric_type_id != project.fabric_type_id)):
                raise ValidationError(f"{roll.roll_code} — wrong fabric or colour.")
            raw = data.get(f"remaining_{line.pk}")
            if raw is None and len(pending) == 1:
                raw = data.get(f"returned_total_{pc.pk}")
            left = kg(raw, roll.roll_code)
            if left > line.issued_qty or line.issued_qty > roll.remaining_qty:
                raise ValidationError(f"{roll.roll_code} — check issued and remaining KG.")
            line.roll_qty_before = roll.remaining_qty
            line.returned_qty = left
            line.applied = True
            used += line.consumed_qty
            roll.remaining_qty -= line.consumed_qty
            line.roll_qty_after = roll.remaining_qty
            roll.save(update_fields=["remaining_qty","status"])
            line.save(update_fields=["returned_qty","applied","roll_qty_before","roll_qty_after"])
        if (pending and used <= 0) or not any(u.consumed_qty > 0 for u in pc.roll_usages.filter(applied=True)):
            raise ValidationError(f"{pc.color.name} — record fabric used for cut pieces.")
        amount = kg(data.get(f"borib_kg_{pc.pk}"), pc.color.name + " Borib")
        if not amount:
            raise ValidationError(f"{pc.color.name} — Borib is required.")
        old = CuttingBoribUsage.objects.select_for_update().filter(project_color=pc).first()
        stock, _ = BoribStock.objects.select_for_update().get_or_create(color=pc.color)
        before = stock.quantity_kg
        stock.quantity_kg += (old.quantity_kg if old else Decimal(0)) - amount
        if stock.quantity_kg < 0:
            raise ValidationError(f"{pc.color.name} — insufficient Borib.")
        stock.save(update_fields=["quantity_kg","updated_at"])
        CuttingBoribUsage.objects.update_or_create(project_color=pc, defaults=dict(
            project=project, quantity_kg=amount, stock_qty_before=before, stock_qty_after=stock.quantity_kg))
    if project.roll_usages.filter(applied=False).exists():
        raise ValidationError("Check unassigned fabric rolls.")
    project.cutting_is_complete = True
    project.save(update_fields=["cutting_is_complete","updated_at"])
    sync_project_finished_goods_cost(project)
    return recalculate(project)
