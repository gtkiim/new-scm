from django.contrib import admin

from .models import BusinessPartner, Item, PurchaseOrder, SyncRun, WorkOrder

admin.site.register([BusinessPartner, Item, WorkOrder])


@admin.register(PurchaseOrder)
class PurchaseOrderAdmin(admin.ModelAdmin):
    list_display = ("doc_num", "partner", "doc_date", "doc_due_date", "status")
    list_filter = ("status",)


@admin.register(SyncRun)
class SyncRunAdmin(admin.ModelAdmin):
    list_display = ("started_at", "source", "success", "full")
