from django.db import migrations
from django.db.models import Count


def merge_unread_message_notifications(apps, schema_editor):
    Notification = apps.get_model('reports', 'Notification')
    database = schema_editor.connection.alias
    duplicate_groups = (
        Notification.objects.using(database)
        .filter(kind='new_message', read_at__isnull=True)
        .values('recipient_id', 'match_id')
        .annotate(notification_count=Count('pk'))
        .filter(notification_count__gt=1)
    )

    for group in duplicate_groups.iterator():
        notifications = Notification.objects.using(database).filter(
            recipient_id=group['recipient_id'],
            match_id=group['match_id'],
            kind='new_message',
            read_at__isnull=True,
        )
        keep_id = notifications.order_by('-created_at', '-pk').values_list(
            'pk',
            flat=True,
        ).first()
        notifications.exclude(pk=keep_id).delete()


class Migration(migrations.Migration):
    dependencies = [
        ('reports', '0009_conversation_hidden_for_found_owner_at_and_more'),
    ]

    operations = [
        migrations.RunPython(
            merge_unread_message_notifications,
            migrations.RunPython.noop,
        ),
    ]
