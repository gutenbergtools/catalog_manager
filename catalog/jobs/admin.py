from django.contrib import admin

from .models import Job


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = ("id", "kind", "state", "payload", "attempt", "requested_by", "created_at", "finished_at")
    list_filter = ("kind", "state")
    ordering = ("-id",)
    readonly_fields = (
        "kind",
        "idempotency_key",
        "payload",
        "state",
        "attempt",
        "max_attempts",
        "worker",
        "requested_by",
        "last_error",
        "result",
        "created_at",
        "updated_at",
        "started_at",
        "finished_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
