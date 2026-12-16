from . import physical_requests as physical
from .material_history import material_history
from django.urls import path

from .stock_confirm import stock_confirm, stock_history, stock_history_detail
from .stock_summary import stock_summary_report

from .views import (
    color_create,
    color_edit,
    color_list,
    correct_stock_count_view,
    inventory_adjust_stock_select,
    inventory_adjustment_create,
    inventory_adjustment_list,
    inventory_batch_add_cost,
    inventory_batch_confirm_received,
    inventory_fabric_add_delivery_cost,
    inventory_fabric_confirm_received,
    inventory_fabric_print_labels,
    inventory_batch_create,
    inventory_batch_delete,
    inventory_batch_detail,
    inventory_batch_edit,
    inventory_batch_history,
    inventory_stock_in_list,
    inventory_supplier_ajax_create,
    inventory_item_create,
    inventory_item_delete,
    inventory_item_edit,
    inventory_item_list,
    inventory_list,
    material_usage,
    size_create,
    size_edit,
    size_list,
    stock_ledger_by_batch_item,
    stock_ledger_list,
    stock_damage,
)

urlpatterns = [
    path("requests/", physical.request_list, name="physical_request_list"),
    path("requests/new/", physical.request_create, name="physical_request_create"),
    path("requests/orders/", physical.orders_lookup, name="physical_request_orders"),
    path("requests/orders/<int:pk>/", physical.order_lines, name="physical_request_order_lines"),
    path("requests/excel/", physical.request_excel, name="physical_request_excel"),
    path("requests/<int:pk>/", physical.request_detail, name="physical_request_detail"),
    path("requests/<int:pk>/edit/", physical.request_edit, name="physical_request_edit"),
    path("requests/<int:pk>/cancel/", physical.request_cancel, name="physical_request_cancel"),
    path("ledger/materials/", material_history, name="inventory_material_history"),
    # Dashboard
    path("", inventory_list, name="inventory_list"),

    # Stock Confirm / Summary / History
    path("stock-confirm/", stock_confirm, name="stock_confirm"),
    path("stock-summary/", stock_summary_report, name="stock_summary_report"),
    path("stock-history/", stock_history, name="stock_history"),
    path(
        "stock-history/<int:year>/<int:month>/<int:day>/",
        stock_history_detail,
        name="stock_history_detail",
    ),

    # Items
    path("items/", inventory_item_list, name="inventory_item_list"),
    path("items/new/", inventory_item_create, name="inventory_item_create"),
    path("items/<int:pk>/edit/", inventory_item_edit, name="inventory_item_edit"),
    path("items/<int:pk>/delete/", inventory_item_delete, name="inventory_item_delete"),

    # Colors
    path("colors/", color_list, name="color_list"),
    path("colors/new/", color_create, name="color_create"),
    path("colors/<int:pk>/edit/", color_edit, name="color_edit"),

    # Sizes
    path("sizes/", size_list, name="size_list"),
    path("sizes/new/", size_create, name="size_create"),
    path("sizes/<int:pk>/edit/", size_edit, name="size_edit"),

    # Stock In / Purchase
    path("batches/new/", inventory_batch_create, name="inventory_batch_create"),
    path("stock-in-list/", inventory_stock_in_list, name="inventory_stock_in_list"),

    # Supplier quick-create used by Stock In form
    path(
        "suppliers/ajax-create/",
        inventory_supplier_ajax_create,
        name="inventory_supplier_ajax_create",
    ),

    path("fabric-purchases/add-delivery-cost/", inventory_fabric_add_delivery_cost, name="inventory_fabric_add_delivery_cost"),

    # Batch actions
    path(
        "batches/<int:pk>/receive/",
        inventory_batch_confirm_received,
        name="inventory_batch_confirm_received",
    ),
    path(
        "fabric-purchases/<int:pk>/receive/",
        inventory_fabric_confirm_received,
        name="inventory_fabric_confirm_received",
    ),
    path(
        "fabric-purchases/<int:pk>/labels/",
        inventory_fabric_print_labels,
        name="inventory_fabric_print_labels",
    ),
    path(
        "batches/<int:pk>/add-cost/",
        inventory_batch_add_cost,
        name="inventory_batch_add_cost",
    ),
    path("batches/<int:pk>/", inventory_batch_detail, name="inventory_batch_detail"),
    path("batches/<int:pk>/edit/", inventory_batch_edit, name="inventory_batch_edit"),
    path("batches/<int:pk>/delete/", inventory_batch_delete, name="inventory_batch_delete"),
    path("batches/<int:pk>/history/", inventory_batch_history, name="inventory_batch_history"),

    # Adjust
    path("adjust-stock/", inventory_adjust_stock_select, name="inventory_adjust_stock_select"),
    path("adjustments/", inventory_adjustment_list, name="inventory_adjustment_list"),
    path("stock-damage/", stock_damage, name="stock_damage"),
    path(
        "adjustments/new/<int:batch_item_id>/",
        inventory_adjustment_create,
        name="inventory_adjustment_create",
    ),

    # Material usage
    path("material-usage/", material_usage, name="material_usage"),

    # Stock Ledger
    path("ledger/", stock_ledger_list, name="stock_ledger_list"),
    path(
        "ledger/batch-item/<int:batch_item_id>/",
        stock_ledger_by_batch_item,
        name="stock_ledger_by_batch_item",
    ),
    path(
        "ledger/batch-item/<int:batch_item_id>/correct/",
        correct_stock_count_view,
        name="correct_stock_count",
    ),
]