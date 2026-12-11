from django.contrib import admin

from .models import Outbox


@admin.register(Outbox)
class OutboxAdmin(admin.ModelAdmin):
    list_display = ["created_at", "kind", "ref", "channel", "to", "sent_at", "attempts", "last_error"]
    list_filter = ["kind", "channel"]
    search_fields = ["to", "ref"]
