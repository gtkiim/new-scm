from django.contrib import admin

from .models import Delivery, DeliveryLine


class LineInline(admin.TabularInline):
    model = DeliveryLine
    extra = 0
    raw_id_fields = ["po_line"]


@admin.register(Delivery)
class DeliveryAdmin(admin.ModelAdmin):
    list_display = ["number", "partner", "arrival_date", "status", "created_at"]
    list_filter = ["status"]
    search_fields = ["number"]
    inlines = [LineInline]
