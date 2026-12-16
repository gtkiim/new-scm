from django.contrib import admin

from .models import Ncr


@admin.register(Ncr)
class NcrAdmin(admin.ModelAdmin):
    list_display = ("number", "partner", "item_name", "disposition", "status", "created_at")
    list_filter = ("status", "disposition")
    search_fields = ("number", "item_code", "item_name")
