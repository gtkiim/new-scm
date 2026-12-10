from django.contrib import admin

from .models import PriceContract


@admin.register(PriceContract)
class PriceContractAdmin(admin.ModelAdmin):
    list_display = ("partner", "item_code", "price", "valid_from", "valid_to")
    search_fields = ("item_code", "partner__card_name")
