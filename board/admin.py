from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import Bookmark, Comment, Listing, ModerationAction, User


@admin.register(User)
class BoardUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("Бюро находок", {"fields": ("role",)}),)
    list_display = (*UserAdmin.list_display, "role")
    list_filter = (*UserAdmin.list_filter, "role")

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    has_add_permission = has_view_permission
    has_change_permission = has_view_permission
    has_delete_permission = has_view_permission


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Listing)
class ListingAdmin(ReadOnlyAdmin):
    exclude = ("photo",)
    list_display = ("title", "status", "kind", "author", "created_at")
    list_filter = ("status", "kind", "campus")
    search_fields = ("title", "author__username")


@admin.register(Comment)
class CommentAdmin(ReadOnlyAdmin):
    list_display = ("listing", "author", "is_hidden", "created_at")


@admin.register(Bookmark)
class BookmarkAdmin(ReadOnlyAdmin):
    list_display = ("user", "listing", "created_at")


@admin.register(ModerationAction)
class ModerationActionAdmin(ReadOnlyAdmin):
    list_display = ("listing", "actor", "from_status", "to_status", "created_at")
    list_filter = ("to_status",)


admin.site.site_header = "Потеряшки МИРЭА"
admin.site.site_title = "Управление сайтом"
