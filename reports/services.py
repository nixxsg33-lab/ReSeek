from .models import Report
from django.db.models import Count, Max, Q
from django.db import transaction

from .item_names import reports_compatible
from .models import Conversation, Message, Notification, PotentialMatch, Profile


@transaction.atomic
def reject_incompatible_report_matches():
    rejected = []
    matches = PotentialMatch.objects.exclude(status='rejected').select_for_update().select_related(
        'lost_report',
        'found_report',
    )
    for match in matches.iterator():
        if not reports_compatible(match.lost_report, match.found_report):
            rejected.append((
                match.pk,
                match.lost_report.item_name,
                match.found_report.item_name,
            ))

    if rejected:
        PotentialMatch.objects.filter(
            pk__in=[match_id for match_id, _, _ in rejected],
        ).update(status='rejected')
    return rejected


def match_is_visible(match):
    return (
        match.status == 'potential_match'
        and match.lost_report.owner_id != match.found_report.owner_id
        and reports_compatible(match.lost_report, match.found_report)
    )


def visible_matches(queryset):
    matches = queryset.filter(status='potential_match').select_related(
        'lost_report',
        'found_report',
    )
    return (match for match in matches if match_is_visible(match))


def user_visible_matches(user):
    matches = PotentialMatch.objects.filter(
        Q(lost_report__owner=user) | Q(found_report__owner=user),
    ).distinct()
    return list(visible_matches(matches))


def visible_pair_matches(user_one_id, user_two_id):
    matches = PotentialMatch.objects.filter(
        Q(
            lost_report__owner_id=user_one_id,
            found_report__owner_id=user_two_id,
        )
        | Q(
            lost_report__owner_id=user_two_id,
            found_report__owner_id=user_one_id,
        ),
    )
    return list(visible_matches(matches))


def visible_match_count():
    return sum(1 for _ in visible_matches(PotentialMatch.objects.all()))


def notification_is_visible(notification):
    if (
        notification.kind == Notification.Kind.NEW_MESSAGE
        and notification.conversation_id
    ):
        conversation = notification.conversation
        if notification.recipient_id not in (
            conversation.user_one_id,
            conversation.user_two_id,
        ):
            return False
        other_user_id = (
            conversation.user_two_id
            if notification.recipient_id == conversation.user_one_id
            else conversation.user_one_id
        )
        return bool(visible_pair_matches(
            notification.recipient_id,
            other_user_id,
        ))
    if not notification.match_id:
        return False
    is_participant = notification.recipient_id in (
        notification.match.lost_report.owner_id,
        notification.match.found_report.owner_id,
    )
    return is_participant and notification.match.status != 'rejected' and (
        match_is_visible(notification.match)
        or notification.kind == Notification.Kind.REPORT_UPDATED
    )


def user_match_summaries(user):
    summaries = []
    for match in user_visible_matches(user):
        # A returned or closed item is finished, so it leaves the match list.
        if Report.Status.CLOSED in (match.lost_report.status, match.found_report.status):
            continue
        other_report = (
            match.found_report
            if match.lost_report.owner_id == user.pk
            else match.lost_report
        )
        summaries.append({
            'id': match.pk,
            'item_name': other_report.item_name,
            'item_type': other_report.item_type,
            'district': other_report.district,
            'similarity_score': match.similarity_score,
            'created_at': match.created_at,
            'other_user_id': other_report.owner_id,
        })
    return summaries


def unseen_match_count(user):
    return len(visible_notifications(
        Notification.objects.filter(
            recipient=user,
            kind=Notification.Kind.POTENTIAL_MATCH,
            read_at__isnull=True,
        )
    ))


def unread_chat_message_count(user):
    return sum(chat['unread_count'] for chat in user_chat_summaries(user))


def user_chat_summaries(user):
    matches = user_visible_matches(user)
    matches_by_other_user = {}
    for match in matches:
        other_report = (
            match.found_report
            if match.lost_report.owner_id == user.pk
            else match.lost_report
        )
        matches_by_other_user.setdefault(other_report.owner_id, []).append(match)
    if not matches_by_other_user:
        return []

    conversations = Conversation.objects.filter(
        Q(
            user_one_id=user.pk,
            user_two_id__in=matches_by_other_user,
        )
        | Q(
            user_two_id=user.pk,
            user_one_id__in=matches_by_other_user,
        ),
    ).filter(
        Q(
            user_one_id=user.pk,
            hidden_for_user_one_at__isnull=True,
        )
        | Q(
            user_two_id=user.pk,
            hidden_for_user_two_at__isnull=True,
        )
    ).annotate(
        message_count=Count('messages'),
        last_message_at=Max('messages__created_at'),
        unread_count=Count(
            'messages',
            filter=Q(messages__read_at__isnull=True)
            & ~Q(messages__sender_id=user.pk),
        ),
    ).filter(
        message_count__gt=0,
    ).select_related(
        'user_one',
        'user_two',
    ).order_by(
        '-last_message_at',
        '-pk',
    )

    rows = []
    for conversation in conversations:
        other_user_id = (
            conversation.user_two_id
            if conversation.user_one_id == user.pk
            else conversation.user_one_id
        )
        pair_matches = matches_by_other_user[other_user_id]
        names = []
        for match in pair_matches:
            for name in (
                match.lost_report.item_name,
                match.found_report.item_name,
            ):
                if name not in names:
                    names.append(name)
        latest_match = max(pair_matches, key=lambda match: match.created_at)
        other_user = (
            conversation.user_two
            if conversation.user_one_id == user.pk
            else conversation.user_one
        )
        rows.append({
            'match_id': latest_match.pk,
            'username': other_user.username,
            'other_user_id': other_user_id,
            'item_names': names,
            'unread_count': conversation.unread_count,
            'last_message_at': conversation.last_message_at,
        })

    profile_photos = dict(Profile.objects.filter(
        user_id__in=[row['other_user_id'] for row in rows],
    ).values_list('user_id', 'photo'))
    for row in rows:
        row['other_photo'] = profile_photos.get(row['other_user_id'], '')
    return rows


def _notification_title(notification):
    if notification.kind == Notification.Kind.POTENTIAL_MATCH:
        if not notification.match_id:
            return notification.title
        return f'New match found: {notification.match.lost_report.item_name}'
    if notification.kind == Notification.Kind.NEW_MESSAGE:
        if notification.title.startswith('New message from '):
            return notification.title
        sender, separator, _ = notification.body.partition(
            ' sent you a message about '
        )
        return f'New message from {sender}' if separator else 'New message'
    if notification.kind == Notification.Kind.REPORT_UPDATED:
        return 'Report updated'
    return notification.title


def visible_notifications(queryset):
    notifications = queryset.select_related(
        'match__lost_report',
        'match__found_report',
        'conversation',
    )
    return [
        {
            'id': notification.pk,
            'title': _notification_title(notification),
            'body': notification.body,
            'created_at': notification.created_at,
            'read_at': notification.read_at,
            'match_id': notification.match_id,
            'conversation_id': notification.conversation_id,
            'kind': notification.kind,
        }
        for notification in notifications
        if notification_is_visible(notification)
    ]


def create_match_notifications(match):
    if not match_is_visible(match):
        return
    reports = (match.lost_report, match.found_report)
    for report in reports:
        Notification.objects.get_or_create(
            recipient_id=report.owner_id,
            match=match,
            kind=Notification.Kind.POTENTIAL_MATCH,
            defaults={
                'title': f'New match found: {report.item_name}',
                'body': (
                    f'ReSeek found a possible match for your '
                    f'{report.get_kind_display().lower()} {report.item_name}. '
                    'Open the private chat to verify it.'
                ),
            },
        )


def get_pair_conversation(user_one_id, user_two_id, create=True):
    first_id, second_id = sorted((user_one_id, user_two_id))
    conversations = Conversation.objects.filter(
        user_one_id=first_id,
        user_two_id=second_id,
    )
    if not create:
        return conversations.first()
    conversation, _ = Conversation.objects.get_or_create(
        user_one_id=first_id,
        user_two_id=second_id,
    )
    return conversation


def get_match_conversation(match, create=True):
    return get_pair_conversation(
        match.lost_report.owner_id,
        match.found_report.owner_id,
        create=create,
    )
