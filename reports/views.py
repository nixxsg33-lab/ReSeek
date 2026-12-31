from django.contrib.auth import logout
import mimetypes
from datetime import timedelta
from itertools import groupby
from urllib.parse import urlencode

from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth.views import redirect_to_login
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import FileResponse, JsonResponse, Http404, HttpResponseNotAllowed
from django.contrib import messages
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.db import transaction
from django.db.models import Q
from django.views.decorators.http import require_POST, require_GET, require_http_methods
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from .models import (
    ChatAcknowledgement,
    ChatModerationReport,
    Conversation,
    Message,
    MessageHiddenFor,
    MessagePin,
    Notification,
    GeminiEmbeddingCall,
    Profile,
    PotentialMatch,
    Report,
    ReportPhoto,
    ReturnCompletion,
    UserBlock,
)
from .forms import (
    RegistrationForm,
    ReportForm,
    PhotoForm,
    AccountSettingsForm,
    ProfilePhotoForm,
    ProfilePlaceForm,
)
from .services import (
    unseen_match_count,
    get_match_conversation,
    get_pair_conversation,
    match_is_visible,
    user_chat_summaries,
    user_match_summaries,
    notification_is_visible,
    visible_notifications,
    visible_match_count,
    visible_pair_matches,
)


def home(request):
    return render(request, 'home.html')


def report_choice(request):
    return render(request, 'reports/report_choice.html')


def safety(request):
    return render(request, 'reports/safety.html')


def disclaimer(request):
    return render(request, 'reports/disclaimer.html')


def register(request):
    if request.user.is_authenticated:
        return redirect('home')
    form = RegistrationForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save(); login(request, user); messages.success(request, 'Your ReSeek account is ready.'); return redirect('home')
    return render(request, 'reports/form.html', {'form':form, 'title':'Create your account'})

@login_required
def dashboard(request):
    all_reports = request.user.reports.prefetch_related('photos')
    all_matches = user_match_summaries(request.user)
    tab = request.GET.get('tab', 'reports')
    if tab not in ('reports', 'matches', 'lost', 'found'):
        tab = 'reports'
    match_count = len(all_matches)
    reports = all_reports
    if tab == 'lost':
        reports = all_reports.filter(kind=Report.Kind.LOST)
    elif tab == 'found':
        reports = all_reports.filter(kind=Report.Kind.FOUND)
    search = request.GET.get('q', '').strip()
    sort = request.GET.get('sort', 'newest')
    if search:
        reports = reports.filter(
            Q(item_name__icontains=search)
            | Q(item_type__icontains=search)
        )
        all_matches = [
            match for match in all_matches
            if (
                search.casefold() in match['item_name'].casefold()
                or search.casefold() in match['item_type'].casefold()
            )
        ]
    if tab == 'matches':
        if sort == 'score':
            all_matches.sort(
                key=lambda match: (match['similarity_score'], match['created_at']),
                reverse=True,
            )
        else:
            all_matches.sort(
                key=lambda match: (match['created_at'], match['id']),
                reverse=sort != 'oldest',
            )
        matches = all_matches
    else:
        reports = reports.order_by(
            'created_at' if sort == 'oldest' else '-created_at',
            'pk' if sort == 'oldest' else '-pk',
        )
        matches = all_matches
    preserved_query = request.GET.copy()
    preserved_query.pop('tab', None)
    preserved_query.pop('from', None)
    preserved_query.pop('to', None)
    if tab != 'matches' and preserved_query.get('sort') == 'score':
        preserved_query['sort'] = 'newest'
    selected_sort = sort
    if selected_sort not in ('newest', 'oldest', 'score'):
        selected_sort = 'newest'
    if tab != 'matches' and selected_sort == 'score':
        selected_sort = 'newest'
    return render(request, 'reports/dashboard.html', {
        'reports': reports,
        'matches': matches,
        'active_tab': tab,
        'search': search,
        'sort': selected_sort,
        'filter_query': preserved_query.urlencode(),
        'report_count': all_reports.count(),
        'match_count': match_count,
        'lost_count': all_reports.filter(kind='lost').count(),
        'found_count': all_reports.filter(kind='found').count(),
    })


@login_required
def matches(request):
    new_matches = visible_notifications(Notification.objects.filter(
        recipient=request.user,
        kind=Notification.Kind.POTENTIAL_MATCH,
        read_at__isnull=True,
    ))
    if new_matches:
        Notification.objects.filter(
            pk__in=[item['id'] for item in new_matches],
            read_at__isnull=True,
        ).update(read_at=timezone.now())
    matches = user_match_summaries(request.user)
    search = request.GET.get('q', '').strip()
    if search:
        matches = [
            match for match in matches
            if (
                search.casefold() in match['item_name'].casefold()
                or search.casefold() in match['item_type'].casefold()
            )
        ]
    sort = request.GET.get('sort', 'newest')
    if sort == 'score':
        matches.sort(
            key=lambda match: (match['similarity_score'], match['created_at']),
            reverse=True,
        )
    else:
        matches.sort(
            key=lambda match: (match['created_at'], match['id']),
            reverse=sort != 'oldest',
        )
    return render(request, 'reports/matches.html', {
        'matches': matches,
        'search': search,
        'sort': sort if sort in ('newest', 'oldest', 'score') else 'newest',
    })


@login_required
def match_detail(request, match_id):
    match = _match_for_user(request, match_id)
    if match.lost_report.owner_id == request.user.pk:
        your_report, their_report = match.lost_report, match.found_report
    else:
        your_report, their_report = match.found_report, match.lost_report
    completed_users = set(
        ReturnCompletion.objects.filter(match=match).values_list('user_id', flat=True)
    )
    conversation = get_match_conversation(match, create=False)
    chat_acknowledged = bool(
        conversation
        and ChatAcknowledgement.objects.filter(
            user=request.user,
            conversation=conversation,
        ).exists()
    )
    return render(request, 'reports/match_detail.html', {
        'match': match,
        'your_report': your_report,
        'their_report': their_report,
        'chat_acknowledged': chat_acknowledged,
        'completion_saved': request.user.pk in completed_users,
        'both_completed': (
            match.lost_report.owner_id in completed_users
            and match.found_report.owner_id in completed_users
        ),
    })


@login_required
def chats(request):
    return render(request, 'reports/chats.html', {
        'chats': user_chat_summaries(request.user),
    })


@login_required
def my_messages(request):
    return redirect('chats')


@login_required
@require_http_methods(['GET', 'POST'])
def account_settings(request):
    profile_form = AccountSettingsForm(instance=request.user)
    password_form = PasswordChangeForm(request.user)

    if request.method == 'POST':
        if request.POST.get('action') == 'password':
            password_form = PasswordChangeForm(request.user, request.POST)
            if password_form.is_valid():
                user = password_form.save()
                update_session_auth_hash(request, user)
                messages.success(request, 'Your password has been changed.')
                return redirect('account_settings')
        else:
            profile_form = AccountSettingsForm(
                request.POST,
                instance=request.user,
            )
            if profile_form.is_valid():
                profile_form.save()
                messages.success(request, 'Your account details have been updated.')
                return redirect('account_settings')

    return render(request, 'reports/account.html', {
        'profile_form': profile_form,
        'password_form': password_form,
    })


@login_required
@require_http_methods(['GET', 'POST'])
def user_profile(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    old_photo = profile.photo
    photo_form = ProfilePhotoForm(instance=profile)
    place_form = ProfilePlaceForm(instance=profile)

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'save_photo':
            photo_form = ProfilePhotoForm(
                request.POST,
                request.FILES,
                instance=profile,
            )
            if photo_form.is_valid():
                if not photo_form.cleaned_data.get('photo'):
                    photo_form.add_error('photo', 'Choose a photo to upload.')
                else:
                    profile = photo_form.save()
                    if old_photo and old_photo.name != profile.photo.name:
                        old_photo.delete(save=False)
                    messages.success(request, 'Your profile photo was saved.')
                    return redirect('user_profile')
        elif action == 'remove_photo':
            if not profile.photo:
                messages.error(request, 'There is no profile photo to remove.')
            else:
                old_photo = profile.photo
                profile.photo = ''
                profile.save(update_fields=['photo'])
                old_photo.delete(save=False)
                messages.success(request, 'Your profile photo was removed.')
            return redirect('user_profile')
        elif action == 'save_place':
            place_form = ProfilePlaceForm(request.POST, instance=profile)
            if place_form.is_valid():
                place_form.save()
                messages.success(request, 'Your place was saved.')
                return redirect('user_profile')
        else:
            messages.error(request, 'Choose a profile action.')

    return render(request, 'reports/profile.html', {
        'current_profile': profile,
        'photo_form': photo_form,
        'place_form': place_form,
    })


@login_required
def profile_photo(request):
    profile = get_object_or_404(Profile, user=request.user)
    return _serve_profile_photo(profile)


def _serve_profile_photo(profile):
    if not profile.photo:
        raise Http404
    try:
        image = profile.photo.open('rb')
    except (FileNotFoundError, ValueError):
        raise Http404
    content_type = mimetypes.guess_type(profile.photo.name)[0]
    response = FileResponse(
        image,
        content_type=content_type or 'application/octet-stream',
    )
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@login_required
def match_profile_photo(request, match_id):
    match = _match_for_user(request, match_id)
    other_user = (
        match.found_report.owner
        if match.lost_report.owner_id == request.user.pk
        else match.lost_report.owner
    )
    profile = get_object_or_404(Profile, user=other_user)
    return _serve_profile_photo(profile)


@login_required
def notifications(request):
    items = visible_notifications(Notification.objects.filter(recipient=request.user))
    return render(request, 'reports/notifications.html', {'notifications': items})


@login_required
def open_notification(request, pk):
    notification = get_object_or_404(
        Notification.objects.select_related(
            'match__lost_report',
            'match__found_report',
        ),
        pk=pk,
        recipient=request.user,
    )
    if not notification_is_visible(notification):
        raise Http404
    if (
        notification.kind != Notification.Kind.NEW_MESSAGE
        and notification.read_at is None
    ):
        notification.read_at = timezone.now()
        notification.save(update_fields=['read_at'])
    if (
        notification.kind == Notification.Kind.REPORT_UPDATED
        and notification.match_id
        and not match_is_visible(notification.match)
    ):
        messages.info(
            request,
            'The other user updated their report. The previous chat is no longer available because this match no longer qualifies.',
        )
        return redirect('notifications')
    if notification.conversation_id:
        conversation = notification.conversation
        matches = visible_pair_matches(
            conversation.user_one_id,
            conversation.user_two_id,
        )
        if not matches:
            raise Http404
        match_id = matches[0].pk
    elif notification.match_id:
        match_id = notification.match_id
    else:
        raise Http404
    return redirect('conversation', match_id=match_id)


def _match_for_user(request, match_id):
    match = get_object_or_404(
        PotentialMatch.objects.select_related(
            'lost_report__owner',
            'found_report__owner',
        ),
        pk=match_id,
        status='potential_match',
    )
    if (
        request.user.pk not in (
            match.lost_report.owner_id,
            match.found_report.owner_id,
        )
        or not match_is_visible(match)
    ):
        raise Http404
    return match


def _other_match_user(match, user):
    return (
        match.found_report.owner
        if match.lost_report.owner_id == user.pk
        else match.lost_report.owner
    )


def _chat_context(request, match_id):
    source_match = get_object_or_404(
        PotentialMatch.objects.select_related(
            'lost_report__owner',
            'found_report__owner',
        ),
        pk=match_id,
    )
    if request.user.pk not in (
        source_match.lost_report.owner_id,
        source_match.found_report.owner_id,
    ):
        raise Http404
    other_user = _other_match_user(source_match, request.user)
    pair_matches = visible_pair_matches(request.user.pk, other_user.pk)
    if not pair_matches:
        raise Http404
    match = pair_matches[0]
    conversation = get_pair_conversation(request.user.pk, other_user.pk)
    return conversation, match, other_user, pair_matches


def _is_blocked_between(user, other_user):
    return UserBlock.objects.filter(
        Q(blocker=user, blocked=other_user)
        | Q(blocker=other_user, blocked=user)
    ).exists()


def _chat_match_summary(match, user):
    other_report = (
        match.found_report
        if match.lost_report.owner_id == user.pk
        else match.lost_report
    )
    return {
        'id': match.pk,
        'item_name': other_report.item_name,
        'district': other_report.district,
        'similarity_score': match.similarity_score,
    }


@login_required
@require_http_methods(['GET', 'POST'])
def conversation(request, match_id):
    chat, match, other_user, pair_matches = _chat_context(request, match_id)
    acknowledged = ChatAcknowledgement.objects.filter(
        user=request.user,
        conversation=chat,
    ).exists()
    safe_match = _chat_match_summary(match, request.user)

    if request.method == 'POST':
        if request.POST.get('understand') != 'on':
            return render(request, 'reports/conversation.html', {
                'match': safe_match,
                'requires_acknowledgement': True,
                'acknowledgement_error': 'Please confirm before opening this chat.',
            }, status=400)
        ChatAcknowledgement.objects.get_or_create(
            user=request.user,
            conversation=chat,
        )
        return redirect('conversation', match_id=match.pk)

    if not acknowledged:
        return render(request, 'reports/conversation.html', {
            'match': safe_match,
            'requires_acknowledgement': True,
        })

    messages = list(
        chat.messages.exclude(hidden_for__user=request.user)
        .select_related('sender', 'reply_to', 'reply_to__sender')
        .order_by('created_at', 'pk')
    )
    last_message_id = chat.messages.order_by('-pk').values_list('pk', flat=True).first() or 0
    hidden_message_ids = set(
        MessageHiddenFor.objects.filter(
            user=request.user,
            message__conversation=chat,
        ).values_list('message_id', flat=True)
    )
    pinned_messages = list(
        chat.pinned_messages.select_related(
            'message',
            'message__sender',
            'message__reply_to',
            'message__reply_to__sender',
        ).order_by('pinned_at', 'pk')
    )
    pinned_message_ids = {pin.message_id for pin in pinned_messages}
    visible_pins = [
        pin for pin in pinned_messages
        if pin.message_id not in hidden_message_ids
    ]
    for message in messages:
        message.is_pinned = message.pk in pinned_message_ids
        message.can_edit = (
            message.sender_id == request.user.pk
            and message.unsent_at is None
            and timezone.now() <= message.created_at + timedelta(minutes=15)
        )
        if message.reply_to_id:
            reply = message.reply_to
            message.reply_sender = reply.sender.username
            if reply.unsent_at:
                message.reply_preview = 'Message unsent'
            elif reply.pk in hidden_message_ids:
                message.reply_preview = 'Original message unavailable'
            else:
                message.reply_preview = reply.body[:180]
    today = timezone.localdate()
    yesterday = today - timedelta(days=1)
    message_groups = []
    for (local_day, sender_id), grouped_messages in groupby(
        messages,
        key=lambda message: (
            timezone.localtime(message.created_at).date(),
            message.sender_id,
        ),
    ):
        grouped_messages = list(grouped_messages)
        for message in grouped_messages:
            message.local_created_at = timezone.localtime(message.created_at)
        if local_day == today:
            day_label = 'Today'
        elif local_day == yesterday:
            day_label = 'Yesterday'
        else:
            day_label = f'{local_day.day} {local_day.strftime("%b %Y")}'
        message_groups.append({
            'day': local_day.isoformat(),
            'day_label': day_label,
            'sender_id': sender_id,
            'messages': grouped_messages,
        })
    matched_item_names = []
    for pair_match in pair_matches:
        for item_name in (
            pair_match.lost_report.item_name,
            pair_match.found_report.item_name,
        ):
            if item_name not in matched_item_names:
                matched_item_names.append(item_name)
    return render(request, 'reports/conversation.html', {
        'match': safe_match,
        'conversation': chat,
        'message_groups': message_groups,
        'last_message_id': last_message_id,
        'change_cursor': timezone.now().isoformat(),
        'pinned_messages': _serialize_chat_messages(
            [pin.message for pin in visible_pins],
            request.user,
        ),
        'chat_message_action_prefix': reverse(
            'chat_message_action',
            args=[match.pk, 0],
        ).rsplit('0/actions/', 1)[0],
        'matched_item_names': matched_item_names,
        'other_user': other_user,
        'other_profile': Profile.objects.filter(user=other_user).first(),
        'is_blocked': _is_blocked_between(request.user, other_user),
        'has_blocked_other': UserBlock.objects.filter(
            blocker=request.user,
            blocked=other_user,
        ).exists(),
    })


def _wants_json(request):
    return 'application/json' in request.headers.get('Accept', '').lower()


def _message_send_error(request, match, error, status):
    if _wants_json(request):
        return JsonResponse({'error': error}, status=status)
    messages.error(request, error)
    return redirect('conversation', match_id=match.pk)


def _serialize_chat_message(message, user, hidden_message_ids):
    is_unsent = message.unsent_at is not None
    reply_to = None
    if message.reply_to_id:
        replied_message = message.reply_to
        if replied_message.unsent_at:
            reply_body = 'Message unsent'
        elif replied_message.pk in hidden_message_ids:
            reply_body = 'Original message unavailable'
        else:
            reply_body = replied_message.body[:180]
        reply_to = {
            'id': replied_message.pk,
            'sender': replied_message.sender.username,
            'body': reply_body,
        }
    return {
        'id': message.pk,
        'body': 'Message unsent' if is_unsent else message.body,
        'sender_id': message.sender_id,
        'created_at': message.created_at.isoformat(),
        'read_at': message.read_at.isoformat() if message.read_at else None,
        'edited': message.edited_at is not None,
        'unsent': is_unsent,
        'can_edit': (
            message.sender_id == user.pk
            and not is_unsent
            and timezone.now() <= message.created_at + timedelta(minutes=15)
        ),
        'reply_to': reply_to,
    }


def _serialize_chat_messages(messages, user):
    messages = list(messages)
    message_ids = [
        message_id
        for message in messages
        for message_id in (message.pk, message.reply_to_id)
        if message_id is not None
    ]
    requested_ids = list(dict.fromkeys(
        message.pk for message in messages
    ))
    loaded_messages = {
        message.pk: message
        for message in Message.objects.filter(pk__in=requested_ids).select_related(
            'sender',
            'reply_to',
            'reply_to__sender',
        )
    }
    hidden_message_ids = set(
        MessageHiddenFor.objects.filter(
            user=user,
            message_id__in=message_ids,
        ).values_list('message_id', flat=True)
    )
    pinned_message_ids = set(
        MessagePin.objects.filter(
            message_id__in=requested_ids,
        ).values_list('message_id', flat=True)
    )
    serialized = []
    for message in messages:
        item = _serialize_chat_message(
            loaded_messages[message.pk],
            user,
            hidden_message_ids,
        )
        item['pinned'] = message.pk in pinned_message_ids
        serialized.append(item)
    return serialized


@login_required
@require_GET
def chat_messages(request, match_id):
    chat, match, other_user, _ = _chat_context(request, match_id)
    if not ChatAcknowledgement.objects.filter(
        user=request.user,
        conversation=chat,
    ).exists():
        return JsonResponse(
            {'error': 'Please read the chat safety note before opening messages.'},
            status=403,
        )

    if _is_blocked_between(request.user, other_user):
        return JsonResponse(
            {'error': 'Messages are unavailable because one of you has blocked the other.'},
            status=403,
        )

    try:
        after_id = int(request.GET.get('after_id', '0'))
    except ValueError:
        return JsonResponse({'error': 'Invalid message cursor.'}, status=400)
    if after_id < 0 or after_id > 2**63 - 1:
        return JsonResponse({'error': 'Invalid message cursor.'}, status=400)

    change_cursor = timezone.now()
    changed_after = parse_datetime(request.GET.get('changed_after', ''))
    if changed_after is None:
        changed_after = change_cursor
    elif timezone.is_naive(changed_after):
        return JsonResponse({'error': 'Invalid message change cursor.'}, status=400)

    if request.GET.get('visible') == '1':
        read_at = timezone.now()
        Message.objects.filter(
            conversation=chat,
            read_at__isnull=True,
        ).exclude(sender_id=request.user.pk).update(read_at=read_at)
        Notification.objects.filter(
            recipient=request.user,
            conversation=chat,
            kind=Notification.Kind.NEW_MESSAGE,
            read_at__isnull=True,
        ).update(read_at=read_at)
    new_messages = list(
        chat.messages.filter(pk__gt=after_id)
        .exclude(hidden_for__user=request.user)
        .select_related('sender', 'reply_to', 'reply_to__sender')
        .order_by('pk')
    )
    changed_messages = list(
        chat.messages.filter(
            updated_at__gt=changed_after,
            updated_at__lte=change_cursor,
        )
        .exclude(hidden_for__user=request.user)
        .select_related('sender', 'reply_to', 'reply_to__sender')
        .order_by('pk')
    )
    pinned_messages = list(
        chat.pinned_messages.exclude(
            message__hidden_for__user=request.user,
        )
        .select_related(
            'message',
            'message__sender',
            'message__reply_to',
            'message__reply_to__sender',
        )
        .order_by('pinned_at', 'pk')
    )

    return JsonResponse({
        'messages': _serialize_chat_messages(new_messages, request.user),
        'changed_messages': _serialize_chat_messages(changed_messages, request.user),
        'pinned_messages': _serialize_chat_messages(
            [pin.message for pin in pinned_messages],
            request.user,
        ),
        'change_cursor': change_cursor.isoformat(),
        'last_message_id': (
            chat.messages.order_by('-pk').values_list('pk', flat=True).first()
            or after_id
        ),
        'read_message_ids': list(
            chat.messages.filter(
                sender=request.user,
                read_at__isnull=False,
            ).values_list('pk', flat=True)
        ),
    })


@login_required
@require_POST
@transaction.atomic
def send_message(request, match_id):
    chat, match, recipient, _ = _chat_context(request, match_id)
    if not ChatAcknowledgement.objects.filter(
        user=request.user,
        conversation=chat,
    ).exists():
        return _message_send_error(
            request,
            match,
            'Please read the chat safety note before sending a message.',
            403,
        )

    body = request.POST.get('body', '').strip()
    if not body:
        return _message_send_error(
            request,
            match,
            'Please enter a message before sending.',
            400,
        )
    if len(body) > 4000:
        return _message_send_error(
            request,
            match,
            'Messages must be 4,000 characters or fewer.',
            400,
        )

    reply_to = None
    reply_to_id = request.POST.get('reply_to_id', '').strip()
    if reply_to_id:
        try:
            reply_to_id = int(reply_to_id)
        except ValueError:
            return _message_send_error(
                request,
                match,
                'Choose a valid message to reply to.',
                400,
            )
        reply_to = chat.messages.exclude(
            hidden_for__user=request.user,
        ).filter(pk=reply_to_id).first()
        if not reply_to:
            return _message_send_error(
                request,
                match,
                'That message is not available to reply to.',
                400,
            )

    chat = Conversation.objects.select_for_update().get(pk=chat.pk)
    if _is_blocked_between(request.user, recipient):
        return _message_send_error(
            request,
            match,
            'Messages are unavailable because one of you has blocked the other.',
            403,
        )

    message = Message.objects.create(
        conversation=chat,
        sender=request.user,
        body=body,
        reply_to=reply_to,
    )
    if recipient.pk == chat.user_one_id:
        chat.hidden_for_user_one_at = None
        hidden_field = 'hidden_for_user_one_at'
    else:
        chat.hidden_for_user_two_at = None
        hidden_field = 'hidden_for_user_two_at'
    chat.save(update_fields=[hidden_field])
    unread_notifications = Notification.objects.filter(
        recipient=recipient,
        conversation=chat,
        kind=Notification.Kind.NEW_MESSAGE,
        read_at__isnull=True,
    ).order_by('-created_at', '-pk')
    notification = unread_notifications.select_for_update().first()
    now = timezone.now()
    if not notification:
        notification = Notification.objects.select_for_update().filter(
            recipient=recipient,
            conversation=chat,
            kind=Notification.Kind.NEW_MESSAGE,
        ).order_by('-created_at', '-pk').first()
    if notification:
        unread_notifications.exclude(pk=notification.pk).delete()
        notification.title = f'New message from {request.user.username[:143]}'
        notification.body = (
            f'{request.user.username} sent you a message about '
            f'{match.lost_report.item_name}.'
        )
        notification.match = None
        notification.created_at = now
        notification.read_at = None
        notification.save(
            update_fields=['title', 'body', 'match', 'created_at', 'read_at'],
        )
    else:
        Notification.objects.create(
            recipient=recipient,
            kind=Notification.Kind.NEW_MESSAGE,
            title=f'New message from {request.user.username[:143]}',
            body=f'{request.user.username} sent you a message about {match.lost_report.item_name}.',
            conversation=chat,
        )
    if _wants_json(request):
        return JsonResponse({
            'message': _serialize_chat_messages([message], request.user)[0],
        }, status=201)
    return redirect('conversation', match_id=match.pk)


@login_required
@require_POST
@transaction.atomic
def chat_message_action(request, match_id, message_id):
    chat, match, other_user, _ = _chat_context(request, match_id)
    if not ChatAcknowledgement.objects.filter(
        user=request.user,
        conversation=chat,
    ).exists():
        return JsonResponse(
            {'error': 'Please read the chat safety note before managing messages.'},
            status=403,
        )
    if _is_blocked_between(request.user, other_user):
        return JsonResponse(
            {'error': 'Messages are unavailable because one of you has blocked the other.'},
            status=403,
        )

    action = request.POST.get('action', '')
    if action not in ('pin', 'unpin', 'delete_for_me', 'unsend', 'edit'):
        return JsonResponse({'error': 'Invalid message action.'}, status=400)
    message = get_object_or_404(
        chat.messages.select_for_update(),
        pk=message_id,
    )
    if action in ('edit', 'unsend') and message.sender_id != request.user.pk:
        return JsonResponse(
            {'error': 'You can only change your own messages.'},
            status=403,
        )

    if action == 'edit':
        body = request.POST.get('body', '').strip()
        if not body:
            return JsonResponse({'error': 'Message text cannot be empty.'}, status=400)
        if len(body) > 4000:
            return JsonResponse(
                {'error': 'Messages must be 4,000 characters or fewer.'},
                status=400,
            )
        if message.unsent_at:
            return JsonResponse({'error': 'This message has been unsent.'}, status=400)
        now = timezone.now()
        if now > message.created_at + timedelta(minutes=15):
            return JsonResponse(
                {'error': 'Messages can only be edited for 15 minutes after sending.'},
                status=400,
            )
        message.body = body
        message.edited_at = now
        message.save(update_fields=['body', 'edited_at', 'updated_at'])
    elif action == 'unsend':
        if message.unsent_at is None:
            message.unsent_at = timezone.now()
            message.save(update_fields=['unsent_at', 'updated_at'])
    elif action == 'delete_for_me':
        MessageHiddenFor.objects.get_or_create(
            user=request.user,
            message=message,
        )
    elif action in ('pin', 'unpin'):
        Conversation.objects.select_for_update().get(pk=chat.pk)
        if action == 'pin':
            if not MessagePin.objects.filter(message=message).exists():
                if chat.pinned_messages.count() >= 3:
                    return JsonResponse(
                        {'error': 'Only three messages can be pinned at once.'},
                        status=409,
                    )
                MessagePin.objects.create(
                    conversation=chat,
                    message=message,
                )
        else:
            MessagePin.objects.filter(
                conversation=chat,
                message=message,
            ).delete()
        message.save(update_fields=['updated_at'])

    if action == 'delete_for_me':
        message_data = None
    else:
        message_data = _serialize_chat_messages([message], request.user)[0]
    pinned_messages = list(
        chat.pinned_messages.exclude(
            message__hidden_for__user=request.user,
        )
        .select_related('message')
        .order_by('pinned_at', 'pk')
    )
    return JsonResponse({
        'message': message_data,
        'deleted': action == 'delete_for_me',
        'pinned_messages': _serialize_chat_messages(
            [pin.message for pin in pinned_messages],
            request.user,
        ),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def chat_moderation(request, match_id, action):
    chat, match, other_user, _ = _chat_context(request, match_id)
    if action not in ('spam', 'report', 'block', 'unblock', 'delete'):
        raise Http404

    if action == 'unblock':
        if request.method != 'POST':
            return HttpResponseNotAllowed(['POST'])
        UserBlock.objects.filter(
            blocker=request.user,
            blocked=other_user,
        ).delete()
        messages.success(request, f'{other_user.username} is unblocked.')
        return redirect('conversation', match_id=match.pk)

    if action in ('spam', 'report'):
        if request.method == 'POST':
            reason = request.POST.get('reason', '').strip()
            if action == 'report' and not reason:
                messages.error(request, 'Please provide a reason for reporting this user.')
            elif len(reason) > 1000:
                messages.error(request, 'The reason must be 1,000 characters or fewer.')
            else:
                ChatModerationReport.objects.create(
                    match=match,
                    conversation=chat,
                    reporter=request.user,
                    reported_user=other_user,
                    kind=(
                        ChatModerationReport.Kind.SPAM
                        if action == 'spam'
                        else ChatModerationReport.Kind.USER_REPORT
                    ),
                    reason=reason,
                )
                messages.success(request, 'Your report was sent to the ReSeek team.')
                return redirect('conversation', match_id=match.pk)
        return render(request, 'reports/chat_moderation_form.html', {
            'match': match,
            'other_user': other_user,
            'action': action,
            'title': 'Flag as spam' if action == 'spam' else 'Report user',
        })

    if request.method == 'POST':
        if request.POST.get('confirm') != 'yes':
            messages.error(request, 'Please confirm this action.')
            return redirect('conversation', match_id=match.pk)
        if action == 'block':
            UserBlock.objects.get_or_create(
                blocker=request.user,
                blocked=other_user,
            )
            messages.success(request, f'{other_user.username} is blocked. Messages are disabled both ways.')
        else:
            if request.user.pk == chat.user_one_id:
                chat.hidden_for_user_one_at = timezone.now()
                hidden_field = 'hidden_for_user_one_at'
            else:
                chat.hidden_for_user_two_at = timezone.now()
                hidden_field = 'hidden_for_user_two_at'
            chat.save(update_fields=[hidden_field])
            messages.success(request, 'The chat is hidden for you. It will reappear when a new message arrives.')
        return redirect('chats')

    return render(request, 'reports/chat_action_confirm.html', {
        'match': match,
        'other_user': other_user,
        'action': action,
        'title': 'Block user' if action == 'block' else 'Delete chat',
        'confirmation_text': (
            f'Block {other_user.username}? Messages between you will stop in both directions.'
            if action == 'block'
            else 'This hides the chat only for you. It does not delete messages or affect the other user.'
        ),
    })


@login_required
@require_POST
@transaction.atomic
def complete_return(request, match_id):
    match = _match_for_user(request, match_id)
    conversation = get_match_conversation(match, create=False)
    if not (
        conversation
        and ChatAcknowledgement.objects.filter(
            user=request.user,
            conversation=conversation,
        ).exists()
    ):
        messages.error(request, 'Please read the chat safety note first.')
        return redirect('match_detail', match_id=match.pk)

    ReturnCompletion.objects.get_or_create(match=match, user=request.user)
    completed_users = set(
        ReturnCompletion.objects.filter(match=match).values_list('user_id', flat=True)
    )
    owners = {match.lost_report.owner_id, match.found_report.owner_id}
    if owners.issubset(completed_users):
        Report.objects.filter(
            pk__in=[match.lost_report_id, match.found_report_id],
        ).exclude(status=Report.Status.CLOSED).update(
            status=Report.Status.CLOSED,
            updated_at=timezone.now(),
        )
        messages.success(request, 'Item returned. Both reports have been closed.')
    else:
        messages.success(request, 'Return completed. Waiting for the other user.')
    return redirect('match_detail', match_id=match.pk)


def create_report(request):
    selected_kind = request.GET.get('kind')
    if selected_kind not in Report.Kind.values:
        return redirect('report_choice')
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())

    post_data = request.POST.copy() if request.method == 'POST' else None
    if post_data is not None:
        post_data['kind'] = selected_kind
    form = ReportForm(post_data, initial={'kind': selected_kind})
    photos = request.FILES.getlist('images') if request.method == 'POST' else []
    photo_forms = [PhotoForm({'image': photo}, {'image': photo}) for photo in photos]
    if request.method == 'POST' and form.is_valid() and all(p.is_valid() for p in photo_forms):
        with transaction.atomic():
            report = form.save(commit=False); report.owner = request.user; report.save()
            for p in photo_forms:
                if p.cleaned_data.get('image'):
                    ReportPhoto.objects.create(report=report, image=p.cleaned_data['image'])
        # AI failures must never discard a user's report. The pipeline logs failures.
        from ai_matching.matching.pipeline import process_report_for_matches
        process_report_for_matches(report)
        messages.success(request, 'Your report was saved. ReSeek is checking for possible matches. If AI matching is unavailable, your report remains saved.'); return redirect('dashboard')
    return render(request, 'reports/form.html', {'form':form, 'title':'Report a lost or found item', 'photo_forms':photo_forms, 'upload':True})


@login_required
@require_http_methods(['GET', 'POST'])
def edit_report(request, pk):
    report = get_object_or_404(
        Report.objects.prefetch_related('photos'),
        pk=pk,
        owner=request.user,
        status=Report.Status.OPEN,
    )
    original_details = {
        field: getattr(report, field)
        for field in ReportForm.Meta.fields
    }
    post_data = request.POST.copy() if request.method == 'POST' else None
    if post_data is not None:
        post_data['kind'] = report.kind
    form = ReportForm(post_data, instance=report)
    uploaded_photos = request.FILES.getlist('images') if request.method == 'POST' else []
    photo_forms = [
        PhotoForm({'image': photo}, {'image': photo})
        for photo in uploaded_photos
    ]
    if (
        request.method == 'POST'
        and form.is_valid()
        and all(photo_form.is_valid() for photo_form in photo_forms)
    ):
        remove_ids = request.POST.getlist('remove_photos')
        photos_to_remove = list(report.photos.filter(pk__in=remove_ids))
        details_changed = any(
            form.cleaned_data[field] != original_details[field]
            for field in ReportForm.Meta.fields
        )
        photos_changed = bool(uploaded_photos or photos_to_remove)

        with transaction.atomic():
            report = form.save()
            for photo in photos_to_remove:
                photo.image.delete(save=False)
                photo.delete()
            for photo_form in photo_forms:
                image = photo_form.cleaned_data.get('image')
                if image:
                    ReportPhoto.objects.create(report=report, image=image)

            if details_changed or photos_changed:
                matches = list(
                    PotentialMatch.objects.filter(
                        Q(lost_report=report) | Q(found_report=report),
                    ).select_related(
                        'lost_report__owner',
                        'found_report__owner',
                    )
                )
                for match in matches:
                    conversation = get_match_conversation(match, create=False)
                    if conversation:
                        ChatAcknowledgement.objects.filter(
                            conversation=conversation,
                        ).delete()
                    ReturnCompletion.objects.filter(match=match).delete()
                    other_report = (
                        match.found_report
                        if match.lost_report_id == report.pk
                        else match.lost_report
                    )
                    Notification.objects.create(
                        recipient=other_report.owner,
                        match=match,
                        kind=Notification.Kind.REPORT_UPDATED,
                        title="A possible match's details changed",
                        body=(
                            'The other user updated their item report. '
                            'Please review the details before continuing.'
                        ),
                    )
                if details_changed:
                    report.embeddings.all().delete()

        from ai_matching.matching.pipeline import process_report_for_matches
        process_report_for_matches(report)
        messages.success(
            request,
            'Your report was updated. ReSeek is checking for possible matches again.',
        )
        return redirect('report_detail', pk=report.pk)

    return render(request, 'reports/form.html', {
        'form': form,
        'title': 'Edit your report',
        'photo_forms': photo_forms,
        'existing_photos': report.photos.all(),
        'upload': True,
        'is_edit': True,
    })


@login_required
def detail(request, pk):
    report = get_object_or_404(Report.objects.prefetch_related('photos'), pk=pk, owner=request.user)
    return render(request, 'reports/detail.html', {'report':report})

@login_required
@require_POST
def close_report(request, pk):
    report = get_object_or_404(Report, pk=pk, owner=request.user)
    matches = PotentialMatch.objects.filter(
        Q(lost_report=report) | Q(found_report=report),
        status='potential_match',
    ).select_related('lost_report', 'found_report')
    if any(match_is_visible(match) for match in matches):
        messages.error(
            request,
            'This report is linked to a potential match. Both users must confirm the return in chat.',
        )
        return redirect('dashboard')
    if report.status == Report.Status.OPEN:
        report.status = Report.Status.CLOSED; report.save(update_fields=['status','updated_at'])
    return redirect('dashboard')

@login_required
@require_POST
def delete_report(request, pk):
    report = get_object_or_404(Report, pk=pk, owner=request.user)
    matches = PotentialMatch.objects.filter(
        Q(lost_report=report) | Q(found_report=report),
        status='potential_match',
    ).select_related('lost_report', 'found_report')
    if report.status == Report.Status.OPEN and any(match_is_visible(m) for m in matches):
        messages.error(
            request,
            'This report is linked to a potential match, so it cannot be deleted yet.',
        )
        return redirect('report_detail', pk=report.pk)
    files = [(p.image.storage, p.image.name) for p in report.photos.all()]
    report.delete()
    for storage, name in files:
        storage.delete(name)
    messages.success(request, 'Report deleted.')
    return redirect('dashboard')


@login_required
def photo_view(request, pk):
    from django.http import FileResponse
    photo = get_object_or_404(
        ReportPhoto.objects.select_related('report'),
        pk=pk,
    )
    if photo.report.owner_id != request.user.id:
        raise Http404
    try: response = FileResponse(photo.image.open('rb'))
    except (FileNotFoundError, ValueError): raise Http404
    response['Cache-Control'] = 'private, no-store'
    return response

@login_required
@user_passes_test(lambda u: u.is_staff)
def admin_dashboard(request):
    from django.contrib.auth import get_user_model
    User = get_user_model()
    summary = {'users': User.objects.count(), 'reports': Report.objects.count(), 'lost': Report.objects.filter(kind='lost').count(), 'found': Report.objects.filter(kind='found').count(), 'potential_matches': visible_match_count()}
    pending_moderation_statuses = (
        ChatModerationReport.Status.OPEN,
        ChatModerationReport.Status.REVIEWING,
    )
    summary['pending_user_reports'] = ChatModerationReport.objects.filter(
        kind=ChatModerationReport.Kind.USER_REPORT,
        status__in=pending_moderation_statuses,
    ).count()
    summary['pending_spam_flags'] = ChatModerationReport.objects.filter(
        kind=ChatModerationReport.Kind.SPAM,
        status__in=pending_moderation_statuses,
    ).count()
    summary['gemini_calls_today'] = GeminiEmbeddingCall.objects.filter(
        called_at__date=timezone.localdate(),
    ).count()
    summary['gemini_calls_total'] = GeminiEmbeddingCall.objects.count()
    return render(request, 'reports/admin_dashboard.html', {
        'summary': summary,
        'pending_user_reports_admin_url': '{}?{}'.format(
            reverse('admin:reports_chatmoderationreport_changelist'),
            urlencode({
                'kind__exact': ChatModerationReport.Kind.USER_REPORT,
                'status__in': ','.join(pending_moderation_statuses),
            }),
        ),
        'pending_spam_flags_admin_url': '{}?{}'.format(
            reverse('admin:reports_chatmoderationreport_changelist'),
            urlencode({
                'kind__exact': ChatModerationReport.Kind.SPAM,
                'status__in': ','.join(pending_moderation_statuses),
            }),
        ),
    })


@login_required
@require_GET
def api_my_reports(request):
    qs = request.user.reports.prefetch_related('photos')
    return JsonResponse({'reports':[serialize_report(r, include_photos=False) for r in qs]})

def serialize_report(report, include_photos=True):
    data = {
        'id': report.pk,
        'kind': report.kind,
        'item_name': report.item_name,
        'item_type': report.item_type,
        'description': report.description,
        'colour': report.colour,
        'brand': report.brand,
        'event_date': report.event_date.isoformat() if report.event_date else None,
        'event_time': report.event_time.isoformat() if report.event_time else None,
        'date_is_approximate': report.date_is_approximate,
        'location': report.location_data,
        'additional_location_details': report.additional_location_details,
        'status': report.status,
        'created_at': report.created_at.isoformat(),
    }
    if include_photos: data['photos'] = [p.pk for p in report.photos.all()]
    return data

@login_required
@require_GET
def api_my_matches(request):
    matches = user_match_summaries(request.user)
    return JsonResponse({'matches': [
        {
            'id': match['id'],
            'item_name': match['item_name'],
            'district': match['district'],
            'similarity_score': match['similarity_score'],
            'conversation_url': reverse('conversation', args=[match['id']]),
        }
        for match in matches
    ]})

@login_required
@user_passes_test(lambda u: u.is_staff)
@require_GET
def api_admin_summary(request):
    return JsonResponse({'users':__import__('django.contrib.auth',fromlist=['get_user_model']).get_user_model().objects.count(),
        'reports':Report.objects.count(),'lost':Report.objects.filter(kind='lost').count(),
        'found':Report.objects.filter(kind='found').count(),'potential_matches':visible_match_count()})


@login_required
@require_POST
def deactivate_account(request):
    user = request.user
    if user.is_superuser:
        messages.error(request, 'An administrator account cannot be deactivated here.')
    elif not user.check_password(request.POST.get('password', '')):
        messages.error(request, 'Wrong password. Your account was not deactivated.')
    else:
        open_reports = user.reports.filter(status=Report.Status.OPEN)
        profile, _ = Profile.objects.get_or_create(user=user)
        profile.self_deactivated = True
        profile.closed_on_deactivation = list(open_reports.values_list('pk', flat=True))
        profile.save(update_fields=['self_deactivated', 'closed_on_deactivation'])
        open_reports.update(status=Report.Status.CLOSED)
        user.is_active = False
        user.save(update_fields=['is_active'])
        logout(request)
        messages.success(request, 'Your account has been deactivated.')
        return redirect('login')
    return redirect('account_settings')


@login_required
def live_counts(request):
    rows = user_chat_summaries(request.user)
    unread = visible_notifications(Notification.objects.filter(
        recipient=request.user,
        read_at__isnull=True,
    ))
    response = JsonResponse({
        'chats': sum(1 for row in rows if row['unread_count']),
        'rows': {row['other_user_id']: row['unread_count'] for row in rows},
        'matches': unseen_match_count(request.user),
        'notifications': len(unread),
    })
    response['Cache-Control'] = 'private, no-store'
    return response
