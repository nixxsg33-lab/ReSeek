from .models import Notification, Profile
from .services import (
    unread_chat_message_count,
    unseen_match_count,
    user_chat_summaries,
    visible_notifications,
)


def unread_notification_count(request):
    if not request.user.is_authenticated:
        return {
            'unread_notification_count': 0,
            'unseen_match_count': 0,
            'unread_chat_message_count': 0,
            'unread_chat_count': 0,
            'current_profile': None,
        }
    unread = visible_notifications(
        Notification.objects.filter(
            recipient=request.user,
            read_at__isnull=True,
        )
    )
    return {
        'unread_notification_count': len(unread),
        'unseen_match_count': unseen_match_count(request.user),
        'unread_chat_message_count': unread_chat_message_count(request.user),
        'unread_chat_count': sum(
            1 for chat in user_chat_summaries(request.user) if chat['unread_count']
        ),
        'current_profile': Profile.objects.filter(user=request.user).first(),
    }
