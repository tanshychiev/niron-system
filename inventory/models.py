from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Sum
from django.utils import timezone


class Size(models.Model):
    PRODUCT_SHIRT = "SHIRT"
    PRODUCT_TOTE_BAG = "TOTE_BAG"

    PRODUCT_TYPE_CHOICES = [
        (PRODUCT_SHIRT, "Shirt"),
        (PRODUCT_TOTE_BAG, "Tote Bag"),
    ]

    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=50)
    product_type = models.CharField(
        max_length=20,
        choices=PRODUCT_TYPE_CHOICES,
        default=PRODUCT_SHIRT,
    )
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "id"]

    def __str__(self):
        return self.name


class Color(models.Model):
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=50)
    hex_code = models.CharField(max_length=7, default="#000000")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        value = (self.hex_code or "").strip().upper()
        if not value:
            value = "#000000"
        if not value.startswith("#"):
            value = f"#{value}"
        self.hex_code = value[:7]
        super().save(*args, **kwargs)


class InventoryItem(models.Model):
    # ===== TYPE =====
    TYPE_SHIRT = "SHIRT"
    TYPE_TOTE_BAG = "TOTE_BAG"
    TYPE_FILM = "FILM"
    TYPE_INK = "INK"
    TYPE_POWDER = "POWDER"
    TYPE_MAINTENANCE = "MAINTENANCE"
    TYPE_OTHER = "OTHER"

    TYPE_CHOICES = [
        (TYPE_SHIRT, "Shirt"),
        (TYPE_TOTE_BAG, "Tote Bag"),
        (TYPE_FILM, "Film"),
        (TYPE_INK, "Ink"),
        (TYPE_POWDER, "Powder"),
        (TYPE_MAINTENANCE, "Maintenance"),
        (TYPE_OTHER, "Other"),
    ]

    # Products that are stocked and deducted by Color + Size variants.
    VARIANT_TYPES = (TYPE_SHIRT, TYPE_TOTE_BAG)

    # ===== UNIT =====
    UNIT_PCS = "PCS"
    UNIT_METER = "METER"
    UNIT_ROLL = "ROLL"
    UNIT_BOTTLE = "BOTTLE"
    UNIT_PACK = "PACK"
    UNIT_KG = "KG"
    UNIT_ML = "ML"
    UNIT_LITER = "LITER"

    UNIT_CHOICES = [
        (UNIT_PCS, "PCS"),
        (UNIT_METER, "Meter"),
        (UNIT_ROLL, "Roll"),
        (UNIT_BOTTLE, "Bottle"),
        (UNIT_PACK, "Pack"),
        (UNIT_KG, "KG"),
        (UNIT_ML, "ML"),
        (UNIT_LITER, "Liter"),
    ]

    # ===== STYLE (ONLY FOR SHIRT) =====
    STYLE_OVERSIZE = "OVERSIZE"
    STYLE_POLO = "POLO"
    STYLE_BOXY = "BOXY"

    STYLE_CHOICES = [
        (STYLE_OVERSIZE, "Oversize"),
        (STYLE_POLO, "Polo"),
        (STYLE_BOXY, "Boxy"),
    ]

    code = models.CharField(max_length=50, unique=True, blank=True)
    name = models.CharField(max_length=150)

    item_type = models.CharField(
        max_length=20,
        choices=TYPE_CHOICES,
        default=TYPE_SHIRT,
    )

    unit = models.CharField(
        max_length=20,
        choices=UNIT_CHOICES,
        default=UNIT_PCS,
    )

    # Open-ended shirt style: existing OVERSIZE/POLO/BOXY values remain valid.
    # New styles are stored on each item without changing application code.
    sample_style = models.CharField(
        max_length=60,
        default=STYLE_OVERSIZE,
        blank=True,
    )

    image = models.ImageField(
        upload_to="inventory/items/",
        blank=True,
        null=True,
    )

    is_active = models.BooleanField(default=True)
    note = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code", "id"]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def save(self, *args, **kwargs):
        if not self.code:
            name_lower = (self.name or "").strip().lower()

            if "oversize" in name_lower:
                base = "OS"
            elif "boxy" in name_lower:
                base = "BX"
            elif "polo" in name_lower:
                base = "PO"
            elif "tote" in name_lower or "bag" in name_lower:
                base = "TB"
            elif "film" in name_lower:
                base = "FL"
            elif "ink" in name_lower:
                base = "INK"
            elif "powder" in name_lower:
                base = "PWD"
            elif "tube" in name_lower:
                base = "TUBE"
            elif "damper" in name_lower:
                base = "DMP"
            elif "motor" in name_lower:
                base = "MTR"
            else:
                base = "IT"

            code = base
            i = 1
            while InventoryItem.objects.filter(code=code).exclude(pk=self.pk).exists():
                code = f"{base}{i}"
                i += 1

            self.code = code

        # Only Shirt uses apparel style. Tote Bag still uses Color + Size,
        # but it does not use Oversize/Polo/Boxy.
        if self.item_type != self.TYPE_SHIRT:
            self.sample_style = ""

        super().save(*args, **kwargs)

    def get_sample_style_display(self):
        """Preserve the display API used by stock, orders and reports."""
        raw = (self.sample_style or "").strip()
        if not raw:
            return ""
        predefined = dict(self.STYLE_CHOICES)
        return predefined.get(raw, raw.replace("_", " ").title())

    @property
    def total_stock(self):
        result = self.batch_items.filter(
            is_active=True,
            batch__is_deleted=False,
        ).aggregate(total=Sum("qty_remaining"))
        return result["total"] or Decimal("0")


class InventoryBatch(models.Model):
    # Purchase / receiving workflow.
    STATUS_COMING_SOON = "COMING_SOON"
    STATUS_PARTIAL = "PARTIAL"
    STATUS_RECEIVED = "RECEIVED"

    # Legacy aliases kept so older code does not break while migrating.
    STATUS_DRAFT = STATUS_COMING_SOON
    STATUS_FINAL = STATUS_RECEIVED

    STATUS_CHOICES = [
        (STATUS_COMING_SOON, "Waiting Arrival"),
        (STATUS_PARTIAL, "Partially Received"),
        (STATUS_RECEIVED, "Fully Received"),
    ]

    batch_no = models.CharField(max_length=50, unique=True)
    # Keep the old text for compatibility and history. The master record is supplier_ref.
    supplier = models.CharField(max_length=120, blank=True)
    supplier_ref = models.ForeignKey(
        "production.ProductionSupplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="inventory_batches",
    )
    # For COMING_SOON this temporarily holds the expected date; when received it
    # becomes the actual received date. expected_date keeps the original plan.
    received_date = models.DateField()
    expected_date = models.DateField(null=True, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_batches_received",
    )

    total_goods_cost = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_cost = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    extra_cost = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    cost_is_added = models.BooleanField(default=False)
    cost_added_at = models.DateTimeField(null=True, blank=True)
    cost_added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_batch_costs_added",
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_RECEIVED)
    note = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_batches_created",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_batches_updated",
    )
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_batches_deleted",
    )

    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-received_date", "-id"]

    def __str__(self):
        return self.batch_no

    def save(self, *args, **kwargs):
        if self.supplier_ref_id:
            self.supplier = self.supplier_ref.name
        super().save(*args, **kwargs)

    @property
    def supplier_name(self):
        return self.supplier_ref.name if self.supplier_ref_id else (self.supplier or "")

    @property
    def total_expense(self):
        return (
            (self.total_goods_cost or Decimal("0"))
            + (self.shipping_cost or Decimal("0"))
            + (self.extra_cost or Decimal("0"))
        )

    @property
    def is_coming_soon(self):
        return self.status == self.STATUS_COMING_SOON

    @property
    def is_received(self):
        return self.status == self.STATUS_RECEIVED

    @property
    def is_partial(self):
        return self.status == self.STATUS_PARTIAL

    @property
    def total_arrived(self):
        result = self.items.filter(is_active=True).aggregate(total=Sum("qty_arrived"))
        return result["total"] or Decimal("0")

    @property
    def total_pending_arrival(self):
        return max(self.total_qty - self.total_arrived, Decimal("0"))

    @property
    def total_cloth(self):
        result = self.items.filter(
            is_active=True,
            item__item_type=InventoryItem.TYPE_SHIRT,
        ).aggregate(total=Sum("qty_received"))
        return result["total"] or Decimal("0")

    @property
    def total_qty(self):
        result = self.items.filter(is_active=True).aggregate(total=Sum("qty_received"))
        return result["total"] or Decimal("0")


class InventoryBatchItem(models.Model):
    batch = models.ForeignKey(
        InventoryBatch,
        on_delete=models.CASCADE,
        related_name="items",
    )
    item = models.ForeignKey(
        InventoryItem,
        on_delete=models.PROTECT,
        related_name="batch_items",
    )
    color = models.ForeignKey(
        Color,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="batch_items",
    )
    size = models.ForeignKey(
        Size,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="batch_items",
    )

    qty_received = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    # qty_received = quantity ordered / expected for this purchase row.
    # qty_arrived = cumulative physical quantity actually received from supplier.
    # qty_remaining = currently available stock; it can decrease later from usage/orders.
    qty_arrived = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(Decimal("0"))],
    )
    qty_remaining = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0"))],
    )

    base_unit_cost = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    final_unit_cost = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["batch__received_date", "id"]

    def __str__(self):
        parts = [self.item.code]
        if self.color:
            parts.append(self.color.name)
        if self.size:
            parts.append(self.size.name)
        return " / ".join(parts)

    @property
    def qty_used(self):
        # Only stock that physically arrived can be used.
        return max((self.qty_arrived or Decimal("0")) - (self.qty_remaining or Decimal("0")), Decimal("0"))

    @property
    def qty_pending_arrival(self):
        return max((self.qty_received or Decimal("0")) - (self.qty_arrived or Decimal("0")), Decimal("0"))

    @property
    def can_edit_received_qty(self):
        return self.qty_used == 0


class InventoryBatchHistory(models.Model):
    ACTION_CREATE = "CREATE"
    ACTION_UPDATE = "UPDATE"
    ACTION_DELETE = "DELETE"

    ACTION_CHOICES = [
        (ACTION_CREATE, "Create"),
        (ACTION_UPDATE, "Update"),
        (ACTION_DELETE, "Delete"),
    ]

    batch = models.ForeignKey(
        InventoryBatch,
        on_delete=models.CASCADE,
        related_name="history_logs",
    )
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_batch_history_logs",
    )
    changed_at = models.DateTimeField(default=timezone.now)
    note = models.TextField(blank=True, default="")
    snapshot_json = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-changed_at", "-id"]

    def __str__(self):
        return f"{self.batch.batch_no} - {self.action}"


class InventoryAdjustment(models.Model):
    TYPE_ADD = "ADD"
    TYPE_REMOVE = "REMOVE"
    TYPE_DAMAGE = "DAMAGE"
    TYPE_LOST = "LOST"
    TYPE_FOUND = "FOUND"
    TYPE_STOCKTAKE = "STOCKTAKE"

    TYPE_CHOICES = [
        (TYPE_ADD, "Add"),
        (TYPE_REMOVE, "Remove"),
        (TYPE_DAMAGE, "Damage"),
        (TYPE_LOST, "Lost"),
        (TYPE_FOUND, "Found Extra"),
        (TYPE_STOCKTAKE, "Stock Take"),
    ]

    batch_item = models.ForeignKey(
        InventoryBatchItem,
        on_delete=models.PROTECT,
        related_name="adjustments",
    )
    adjustment_type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    qty = models.DecimalField(max_digits=12, decimal_places=2)
    reason = models.TextField(blank=True, default="")

    qty_before = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    qty_after = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    created_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_adjustments_created",
    )

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.batch_item_id} - {self.adjustment_type} - {self.qty}"

    def clean(self):
        if self.qty is not None and self.qty <= 0:
            raise ValidationError("Adjustment qty must be greater than 0.")


class StockLedger(models.Model):
    TYPE_CORRECT = "CORRECT"
    TYPE_STOCK_IN = "STOCK_IN"
    TYPE_ORDER_OUT = "ORDER_OUT"
    TYPE_ORDER_RESTORE = "ORDER_RESTORE"
    TYPE_ADJUST_IN = "ADJUST_IN"
    TYPE_ADJUST_OUT = "ADJUST_OUT"
    TYPE_BATCH_EDIT = "BATCH_EDIT"
    TYPE_BATCH_DELETE = "BATCH_DELETE"
    TYPE_OTHER = "OTHER"

    TYPE_CHOICES = [
        (TYPE_CORRECT, "Correct Count / Opening Balance"),
        (TYPE_STOCK_IN, "Stock In"),
        (TYPE_ORDER_OUT, "Order / Invoice Out"),
        (TYPE_ORDER_RESTORE, "Order / Invoice Restore"),
        (TYPE_ADJUST_IN, "Adjustment In"),
        (TYPE_ADJUST_OUT, "Adjustment Out"),
        (TYPE_BATCH_EDIT, "Batch Edit"),
        (TYPE_BATCH_DELETE, "Batch Delete"),
        (TYPE_OTHER, "Other"),
    ]

    SOURCE_CORRECT = "CORRECT"
    SOURCE_STOCK_IN = "STOCK_IN"
    SOURCE_ORDER = "ORDER"
    SOURCE_ADJUSTMENT = "ADJUSTMENT"
    SOURCE_BATCH = "BATCH"
    SOURCE_SYSTEM = "SYSTEM"
    SOURCE_OTHER = "OTHER"

    SOURCE_CHOICES = [
        (SOURCE_CORRECT, "Correct Count"),
        (SOURCE_STOCK_IN, "Stock In"),
        (SOURCE_ORDER, "Order / Invoice"),
        (SOURCE_ADJUSTMENT, "Adjustment"),
        (SOURCE_BATCH, "Batch"),
        (SOURCE_SYSTEM, "System"),
        (SOURCE_OTHER, "Other"),
    ]

    batch_item = models.ForeignKey(
        InventoryBatchItem,
        on_delete=models.PROTECT,
        related_name="ledger_logs",
    )

    movement_type = models.CharField(max_length=30, choices=TYPE_CHOICES)

    qty_before = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    qty_in = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    qty_out = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    qty_after = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    # Example: NR-2605-001, STK-20260515, ADJ-0001, CORRECT-0001
    reference_no = models.CharField(max_length=80, blank=True, default="")

    # Example: ORDER + order.id, ADJUSTMENT + adjustment.id, STOCK_IN + batch.id
    source_type = models.CharField(
        max_length=50,
        choices=SOURCE_CHOICES,
        blank=True,
        default="",
    )
    source_id = models.PositiveIntegerField(null=True, blank=True)

    # Snapshot fields for easy display/search even if source object changes later
    order_id = models.PositiveIntegerField(null=True, blank=True)
    order_no = models.CharField(max_length=80, blank=True, default="")
    batch_no = models.CharField(max_length=80, blank=True, default="")

    # Correct checkpoint: after this date, track only forward
    is_correct_checkpoint = models.BooleanField(default=False)
    correct_remark = models.CharField(max_length=255, blank=True, default="")

    remark = models.TextField(blank=True, default="")

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stock_ledger_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["batch_item", "created_at"]),
            models.Index(fields=["movement_type", "created_at"]),
            models.Index(fields=["is_correct_checkpoint", "created_at"]),
            models.Index(fields=["reference_no"]),
            models.Index(fields=["order_no"]),
            models.Index(fields=["batch_no"]),
            models.Index(fields=["source_type", "source_id"]),
        ]

    def __str__(self):
        return f"{self.batch_item} | {self.movement_type} | {self.qty_before} -> {self.qty_after}"

    @property
    def direction_label(self):
        if self.qty_in and self.qty_in > 0:
            return "IN"
        if self.qty_out and self.qty_out > 0:
            return "OUT"
        return "NO CHANGE"

class PhysicalStockRequest(models.Model):
    """Independent physical movement record; never updates stock or orders."""
    class Kind(models.TextChoices):
        NORMAL = "NORMAL", "Normal order request"
        EXTRA = "EXTRA", "Additional request"
        SAMPLE = "SAMPLE", "Sample"
        MARKETING = "MARKETING", "Marketing"
        OTHER = "OTHER", "Other internal usage"
        CUSTOMER_RETURN = "CUSTOMER_RETURN", "Customer return"
        UNUSED_RETURN = "UNUSED_RETURN", "Unused stock return"

    movement_date = models.DateField(default=timezone.localdate, db_index=True)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    order = models.ForeignKey("orders.Order", null=True, blank=True, on_delete=models.SET_NULL, related_name="physical_stock_requests")
    order_no = models.CharField(max_length=50, blank=True)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="physical_stock_requests")
    staff_name = models.CharField(max_length=150)
    cancelled = models.BooleanField(default=False)
    audit = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-movement_date", "-id"]

    @property
    def batch_no(self):
        return f"REQ-{self.pk:06d}" if self.pk else "New request"

    @property
    def is_return(self):
        return self.kind in (self.Kind.CUSTOMER_RETURN, self.Kind.UNUSED_RETURN)

    def __str__(self):
        return self.batch_no


class PhysicalStockRequestLine(models.Model):
    class Reason(models.TextChoices):
        WRONG_COLOR = "WRONG_COLOR", "Wrong color requested"
        WRONG_SIZE = "WRONG_SIZE", "Wrong size requested"
        CHANGE_COLOR = "CHANGE_COLOR", "Customer changed color"
        CHANGE_SIZE = "CHANGE_SIZE", "Customer changed size"
        PRINT = "PRINT", "Wrong printing"
        HEAT = "HEAT", "Heat press damage"
        NATURAL = "NATURAL", "Natural fabric damage / defect"
        SEWING = "SEWING", "Sewing defect"
        MISSING = "MISSING", "Missing quantity"
        OTHER = "OTHER", "Other"

    class Condition(models.TextChoices):
        USABLE = "USABLE", "Usable"
        DAMAGED = "DAMAGED", "Damaged"

    batch = models.ForeignKey(PhysicalStockRequest, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(InventoryItem, null=True, on_delete=models.SET_NULL)
    color = models.ForeignKey(Color, null=True, on_delete=models.SET_NULL)
    size = models.ForeignKey(Size, null=True, on_delete=models.SET_NULL)
    item_name = models.CharField(max_length=200)
    item_type = models.CharField(max_length=20)
    style = models.CharField(max_length=60, blank=True)
    color_name = models.CharField(max_length=50)
    size_name = models.CharField(max_length=50)
    order_qty = models.PositiveBigIntegerField(null=True, blank=True)
    quantity = models.PositiveBigIntegerField(validators=[MinValueValidator(1)])
    reason = models.CharField(max_length=20, choices=Reason.choices, blank=True)
    explanation = models.TextField(blank=True)
    condition = models.CharField(max_length=10, choices=Condition.choices, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gt=0), name="physical_request_qty_positive")]
