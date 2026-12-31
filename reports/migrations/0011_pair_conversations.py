from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
from django.db.models import Count


def merge_conversations_by_user_pair(apps, schema_editor):
    database = schema_editor.connection.alias
    Conversation = apps.get_model('reports', 'Conversation')
    PotentialMatch = apps.get_model('reports', 'PotentialMatch')
    Message = apps.get_model('reports', 'Message')
    ChatAcknowledgement = apps.get_model('reports', 'ChatAcknowledgement')
    Notification = apps.get_model('reports', 'Notification')
    ChatModerationReport = apps.get_model('reports', 'ChatModerationReport')

    pair_conversations = {}
    conversation_ids_by_match = {}
    hidden_states = {}
    rows = Conversation.objects.using(database).select_related(
        'match__lost_report',
        'match__found_report',
    ).order_by('pk')
    for conversation in rows:
        match = conversation.match
        user_one_id, user_two_id = sorted((
            match.lost_report.owner_id,
            match.found_report.owner_id,
        ))
        pair = (user_one_id, user_two_id)
        canonical_id = pair_conversations.get(pair)
        if canonical_id is None:
            canonical_id = conversation.pk
            pair_conversations[pair] = canonical_id
            hidden_states[pair] = {
                user_one_id: [],
                user_two_id: [],
            }
        else:
            Message.objects.using(database).filter(
                conversation_id=conversation.pk,
            ).update(conversation_id=canonical_id)

        if match.lost_report.owner_id == user_one_id:
            hidden_states[pair][user_one_id].append(
                conversation.hidden_for_lost_owner_at,
            )
            hidden_states[pair][user_two_id].append(
                conversation.hidden_for_found_owner_at,
            )
        else:
            hidden_states[pair][user_one_id].append(
                conversation.hidden_for_found_owner_at,
            )
            hidden_states[pair][user_two_id].append(
                conversation.hidden_for_lost_owner_at,
            )
        conversation_ids_by_match[match.pk] = canonical_id

    needed_match_ids = set(
        ChatAcknowledgement.objects.using(database).values_list(
            'match_id',
            flat=True,
        )
    )
    needed_match_ids.update(
        Notification.objects.using(database).filter(
            kind='new_message',
        ).values_list('match_id', flat=True)
    )
    needed_match_ids.update(
        ChatModerationReport.objects.using(database).values_list(
            'match_id',
            flat=True,
        )
    )
    needed_match_ids.update(
        Conversation.objects.using(database).values_list('match_id', flat=True)
    )
    needed_match_ids.discard(None)
    matches = {
        match.pk: match
        for match in PotentialMatch.objects.using(database).filter(
            pk__in=needed_match_ids,
        ).select_related('lost_report', 'found_report')
    }

    for match_id in needed_match_ids:
        match = matches[match_id]
        pair = tuple(sorted((
            match.lost_report.owner_id,
            match.found_report.owner_id,
        )))
        conversation_id = pair_conversations.get(pair)
        if conversation_id is None:
            conversation = Conversation.objects.using(database).create(
                match_id=match_id,
                user_one_id=pair[0],
                user_two_id=pair[1],
            )
            conversation_id = conversation.pk
            pair_conversations[pair] = conversation_id
            hidden_states[pair] = {
                pair[0]: [],
                pair[1]: [],
            }
        conversation_ids_by_match[match_id] = conversation_id

    for pair, conversation_id in pair_conversations.items():
        states = hidden_states[pair]
        hidden_one = states[pair[0]]
        hidden_two = states[pair[1]]
        Conversation.objects.using(database).filter(pk=conversation_id).update(
            user_one_id=pair[0],
            user_two_id=pair[1],
            hidden_for_user_one_at=(
                None if not hidden_one or any(value is None for value in hidden_one)
                else max(hidden_one)
            ),
            hidden_for_user_two_at=(
                None if not hidden_two or any(value is None for value in hidden_two)
                else max(hidden_two)
            ),
        )

    acknowledgements = ChatAcknowledgement.objects.using(database).order_by('pk')
    seen_acknowledgements = set()
    for acknowledgement in acknowledgements:
        conversation_id = conversation_ids_by_match[acknowledgement.match_id]
        key = (acknowledgement.user_id, conversation_id)
        if key in seen_acknowledgements:
            acknowledgement.delete()
            continue
        seen_acknowledgements.add(key)
        ChatAcknowledgement.objects.using(database).filter(
            pk=acknowledgement.pk,
        ).update(conversation_id=conversation_id)

    for notification in Notification.objects.using(database).filter(
        kind='new_message',
    ).iterator():
        if notification.match_id:
            Notification.objects.using(database).filter(
                pk=notification.pk,
            ).update(
                conversation_id=conversation_ids_by_match[notification.match_id],
            )

    for moderation_report in ChatModerationReport.objects.using(database).iterator():
        ChatModerationReport.objects.using(database).filter(
            pk=moderation_report.pk,
        ).update(
            conversation_id=conversation_ids_by_match[moderation_report.match_id],
        )

    duplicate_groups = (
        Notification.objects.using(database)
        .filter(
            kind='new_message',
            read_at__isnull=True,
            conversation_id__isnull=False,
        )
        .values('recipient_id', 'conversation_id')
        .annotate(notification_count=Count('pk'))
        .filter(notification_count__gt=1)
    )
    for group in duplicate_groups.iterator():
        notifications = Notification.objects.using(database).filter(
            recipient_id=group['recipient_id'],
            conversation_id=group['conversation_id'],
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
        ('reports', '0010_merge_unread_message_notifications'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='conversation',
            name='user_one',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='reseek_conversations_as_user_one',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='conversation',
            name='user_two',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='reseek_conversations_as_user_two',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='conversation',
            name='hidden_for_user_one_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='conversation',
            name='hidden_for_user_two_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='chatacknowledgement',
            name='conversation',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='acknowledgements',
                to='reports.conversation',
            ),
        ),
        migrations.AddField(
            model_name='notification',
            name='conversation',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='notifications',
                to='reports.conversation',
            ),
        ),
        migrations.AddField(
            model_name='chatmoderationreport',
            name='conversation',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='moderation_reports',
                to='reports.conversation',
            ),
        ),
        migrations.RunPython(
            merge_conversations_by_user_pair,
            migrations.RunPython.noop,
        ),
    ]
