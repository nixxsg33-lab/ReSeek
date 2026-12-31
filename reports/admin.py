from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils.html import format_html
from django.contrib import admin
from .models import (
    ChatModerationReport,
    GeminiEmbeddingCall,
    PotentialMatch,
    Report,
    ReportEmbedding,
    ReportPhoto,
    UserBlock,
)

class PhotoInline(admin.TabularInline):
    model = ReportPhoto
    extra = 0
    fields = ('preview',)
    readonly_fields = ('preview',)

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description='Photo (click to open)')
    def preview(self, photo):
        url = reverse('admin:report_photo_preview', args=[photo.pk])
        return format_html(
            '<a href="{}" target="_blank"><img src="{}" style="max-height:160px; max-width:240px"></a>',
            url, url,
        )

@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    list_display = ('item_name', 'item_type', 'kind', 'status', 'owner', 'event_date', 'created_at')
    list_filter = ('kind', 'status', 'item_type', 'state', 'district')
    search_fields = ('item_name', 'item_type', 'description', 'brand', 'owner__username', 'city', 'area')
    exclude = ('legacy_category', 'serial_number', 'unique_marks')
    inlines = [PhotoInline]

    def get_urls(self):
        view = self.admin_site.admin_view(self.photo_preview)
        return [path('photo/<int:pk>/', view, name='report_photo_preview')] + super().get_urls()

    def photo_preview(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        photo = get_object_or_404(ReportPhoto, pk=pk)
        try:
            response = FileResponse(photo.image.open('rb'))
        except (FileNotFoundError, ValueError):
            raise Http404
        response['Cache-Control'] = 'private, no-store'
        return response

@admin.register(ReportEmbedding)
class ReportEmbeddingAdmin(admin.ModelAdmin):
    list_display = ('id','report','modality','model_name','created_at')
    list_filter = ('modality','model_name')
    readonly_fields = ('vector','content_hash','created_at')

@admin.register(GeminiEmbeddingCall)
class GeminiEmbeddingCallAdmin(admin.ModelAdmin):
    list_display = ('called_at', 'report', 'modality', 'succeeded', 'token_count')
    list_filter = ('modality', 'succeeded')
    readonly_fields = ('called_at', 'report', 'modality', 'succeeded', 'token_count')

@admin.register(PotentialMatch)
class PotentialMatchAdmin(admin.ModelAdmin):
    list_display = ('lost_report','found_report','similarity_score','status','created_at')
    list_filter = ('status','algorithm_version')
    readonly_fields = ('individual_scores','matched_details','conflicting_details','missing_details','warnings')


@admin.register(ChatModerationReport)
class ChatModerationReportAdmin(admin.ModelAdmin):
    list_display = (
        'created_at',
        'kind',
        'status',
        'reporter',
        'reported_user',
        'match',
        'reason',
    )
    list_filter = ('kind', 'status', 'created_at')
    search_fields = ('reporter__username', 'reported_user__username', 'reason')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(UserBlock)
class UserBlockAdmin(admin.ModelAdmin):
    list_display = ('blocker', 'blocked', 'created_at')
    search_fields = ('blocker__username', 'blocked__username')
    readonly_fields = ('created_at',)


from .models import Profile


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    # Untick "self deactivated" to stop an inactive user coming back by signing in.
    list_display = ('user', 'self_deactivated')
    fields = ('user', 'self_deactivated')
    readonly_fields = ('user',)
