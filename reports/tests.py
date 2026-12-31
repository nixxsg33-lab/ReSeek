from io import BytesIO, StringIO
from datetime import timedelta
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from unittest.mock import patch
from .forms import ReportForm
from .item_names import item_names_match
from .models import (
    ChatAcknowledgement,
    ChatModerationReport,
    Conversation,
    GeminiEmbeddingCall,
    MatchVerification,
    Message,
    MessageHiddenFor,
    MessagePin,
    Notification,
    Profile,
    PotentialMatch,
    Report,
    ReportEmbedding,
    ReportPhoto,
    ReturnCompletion,
    UserBlock,
)
from .services import create_match_notifications, get_match_conversation


def conversation_for(match):
    return get_match_conversation(match)


def acknowledge_chat(user, match):
    return ChatAcknowledgement.objects.get_or_create(
        user=user,
        conversation=conversation_for(match),
    )[0]


class GeminiEmbeddingCallTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username='embedding-user')
        self.report = Report.objects.create(
            owner=self.user,
            kind='lost',
            item_name='Bag',
            category='Accessories',
            description='Blue bag',
        )

    def _model(self, response=None, side_effect=None):
        from ai_matching.ai_models.gemini_model import GeminiEmbeddingModel

        model = GeminiEmbeddingModel.__new__(GeminiEmbeddingModel)
        model.model_name = 'test-embedding-model'
        model.client = Mock()
        model.client.models.embed_content.return_value = response
        model.client.models.embed_content.side_effect = side_effect
        return model

    def test_text_and_image_calls_are_logged_without_estimating_tokens(self):
        response = SimpleNamespace(
            embeddings=[SimpleNamespace(values=[0.1, 0.2])],
            metadata=SimpleNamespace(billable_character_count=18),
        )
        model = self._model(response=response)

        self.assertEqual(model.embed_text('bag description', self.report.pk), [0.1, 0.2])
        with tempfile.TemporaryDirectory() as temp_dir:
            image_path = Path(temp_dir) / 'sample.png'
            image_path.write_bytes(b'fake image bytes')
            self.assertEqual(
                model.embed_image(str(image_path), self.report.pk),
                [0.1, 0.2],
            )

        calls = list(GeminiEmbeddingCall.objects.order_by('modality'))
        self.assertEqual(
            [(call.modality, call.succeeded) for call in calls],
            [
                (GeminiEmbeddingCall.Modality.IMAGE, True),
                (GeminiEmbeddingCall.Modality.TEXT, True),
            ],
        )
        self.assertTrue(all(call.report_id == self.report.pk for call in calls))
        self.assertTrue(all(call.token_count is None for call in calls))
        self.assertNotIn(
            'api_key',
            {field.name for field in GeminiEmbeddingCall._meta.fields},
        )

    def test_failed_api_call_is_logged_and_error_is_not_persisted(self):
        secret_like_error = 'GEMINI_API_KEY_MUST_NOT_BE_STORED'
        model = self._model(side_effect=RuntimeError(secret_like_error))

        with self.assertRaisesMessage(RuntimeError, secret_like_error):
            model.embed_text('bag description', self.report.pk)

        call = GeminiEmbeddingCall.objects.get()
        self.assertEqual(call.report_id, self.report.pk)
        self.assertEqual(call.modality, GeminiEmbeddingCall.Modality.TEXT)
        self.assertFalse(call.succeeded)
        self.assertNotIn(secret_like_error, str(call))

    def test_admin_dashboard_shows_today_and_total_call_counts_to_staff(self):
        old_call = timezone.now() - timedelta(days=1)
        GeminiEmbeddingCall.objects.create(
            report=self.report,
            modality=GeminiEmbeddingCall.Modality.TEXT,
            succeeded=True,
            called_at=old_call,
        )
        GeminiEmbeddingCall.objects.create(
            report=self.report,
            modality=GeminiEmbeddingCall.Modality.IMAGE,
            succeeded=False,
        )
        GeminiEmbeddingCall.objects.create(
            report=self.report,
            modality=GeminiEmbeddingCall.Modality.TEXT,
            succeeded=True,
        )

        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('admin_dashboard')).status_code, 302)

        admin = get_user_model().objects.create_user(
            username='embedding-admin',
            is_staff=True,
        )
        self.client.force_login(admin)
        response = self.client.get(reverse('admin_dashboard'))

        self.assertEqual(response.context['summary']['gemini_calls_today'], 2)
        self.assertEqual(response.context['summary']['gemini_calls_total'], 3)
        self.assertContains(response, 'Gemini embedding call counts')
        self.assertContains(response, 'Calls today')
        self.assertContains(response, 'Total calls')

class ReportTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username='alice', password='StrongPass123!')
        self.other = User.objects.create_user(username='bob', password='StrongPass123!')
        self.report = Report.objects.create(owner=self.user, kind='lost', item_name='Bag',
            category='Accessories', description='Blue bag', event_date='2026-12-01',
            state='Kerala', district='Malappuram', city='Tirur')

    def test_login_required(self):
        self.assertEqual(self.client.get(reverse('dashboard')).status_code, 302)

    def test_report_admin_shows_item_type_but_not_private_fields(self):
        admin = get_user_model().objects.create_user(
            username='report-admin',
            password='StrongPass123!',
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_login(admin)
        response = self.client.get(
            reverse('admin:reports_report_change', args=[self.report.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="item_type"')
        self.assertNotContains(response, 'name="serial_number"')
        self.assertNotContains(response, 'name="unique_marks"')

    def test_admin_dashboard_counts_only_visible_matches(self):
        matching_found = Report.objects.create(
            owner=self.other,
            kind='found',
            item_name='Bag',
            category='Accessories',
            description='Found bag',
        )
        same_owner_found = Report.objects.create(
            owner=self.user,
            kind='found',
            item_name='Bag',
            category='Accessories',
            description='Same-owner bag',
        )
        mismatched_found = Report.objects.create(
            owner=self.other,
            kind='found',
            item_name='Phone',
            category='Electronics',
            description='Found phone',
        )
        PotentialMatch.objects.create(
            lost_report=self.report,
            found_report=matching_found,
            similarity_score=.9,
        )
        PotentialMatch.objects.create(
            lost_report=self.report,
            found_report=same_owner_found,
            similarity_score=.9,
        )
        PotentialMatch.objects.create(
            lost_report=self.report,
            found_report=mismatched_found,
            similarity_score=.9,
        )
        PotentialMatch.objects.create(
            lost_report=self.report,
            found_report=Report.objects.create(
                owner=self.other,
                kind='found',
                item_name='Bag',
                category='Accessories',
                description='Rejected bag',
            ),
            similarity_score=.9,
            status='rejected',
        )
        self.client.force_login(
            get_user_model().objects.create_user(
                username='admin',
                password='StrongPass123!',
                is_staff=True,
            )
        )

        response = self.client.get(reverse('admin_dashboard'))

        self.assertEqual(response.context['summary']['potential_matches'], 1)
        self.assertContains(response, 'Admin overview')
        self.assertNotContains(response, 'Manage site')
        self.assertNotContains(response, 'Manage ReSeek data')
        self.assertNotContains(response, 'Go to administration')
        self.assertContains(response, 'Open Django admin', count=1)

    def test_admin_dashboard_pending_reports_card_links_to_filtered_admin_lists(self):
        found_report = Report.objects.create(
            owner=self.other,
            kind=Report.Kind.FOUND,
            item_name='Found item',
            category='Other',
            description='Found item',
        )
        match = PotentialMatch.objects.create(
            lost_report=self.report,
            found_report=found_report,
            similarity_score=.9,
        )
        open_spam = ChatModerationReport.objects.create(
            match=match,
            reporter=self.user,
            reported_user=self.other,
            kind=ChatModerationReport.Kind.SPAM,
            reason='PENDING_SPAM_OPEN',
            status=ChatModerationReport.Status.OPEN,
        )
        reviewing_spam = ChatModerationReport.objects.create(
            match=match,
            reporter=self.other,
            reported_user=self.user,
            kind=ChatModerationReport.Kind.SPAM,
            reason='PENDING_SPAM_REVIEW',
            status=ChatModerationReport.Status.REVIEWING,
        )
        resolved_spam = ChatModerationReport.objects.create(
            match=match,
            reporter=self.user,
            reported_user=self.other,
            kind=ChatModerationReport.Kind.SPAM,
            reason='RESOLVED_SPAM',
            status=ChatModerationReport.Status.RESOLVED,
        )
        dismissed_spam = ChatModerationReport.objects.create(
            match=match,
            reporter=self.other,
            reported_user=self.user,
            kind=ChatModerationReport.Kind.SPAM,
            reason='DISMISSED_SPAM',
            status=ChatModerationReport.Status.DISMISSED,
        )
        user_report = ChatModerationReport.objects.create(
            match=match,
            reporter=self.user,
            reported_user=self.other,
            kind=ChatModerationReport.Kind.USER_REPORT,
            reason='USER_REPORT_NOT_SPAM',
            status=ChatModerationReport.Status.OPEN,
        )
        reviewing_user_report = ChatModerationReport.objects.create(
            match=match,
            reporter=self.other,
            reported_user=self.user,
            kind=ChatModerationReport.Kind.USER_REPORT,
            reason='USER_REPORT_REVIEWING',
            status=ChatModerationReport.Status.REVIEWING,
        )
        resolved_user_report = ChatModerationReport.objects.create(
            match=match,
            reporter=self.other,
            reported_user=self.user,
            kind=ChatModerationReport.Kind.USER_REPORT,
            reason='USER_REPORT_RESOLVED',
            status=ChatModerationReport.Status.RESOLVED,
        )
        dismissed_user_report = ChatModerationReport.objects.create(
            match=match,
            reporter=self.other,
            reported_user=self.user,
            kind=ChatModerationReport.Kind.USER_REPORT,
            reason='USER_REPORT_DISMISSED',
            status=ChatModerationReport.Status.DISMISSED,
        )
        admin = get_user_model().objects.create_superuser(
            username='pending-admin',
            email='pending-admin@example.com',
            password='StrongPass123!',
        )
        self.client.force_login(admin)

        dashboard = self.client.get(reverse('admin_dashboard'))

        self.assertEqual(dashboard.context['summary']['pending_user_reports'], 2)
        self.assertEqual(dashboard.context['summary']['pending_spam_flags'], 2)
        self.assertContains(dashboard, 'Pending user reports')
        self.assertContains(dashboard, 'Spam flags (2)')

        report_list = self.client.get(
            dashboard.context['pending_user_reports_admin_url'],
        )
        self.assertEqual(report_list.status_code, 200)
        self.assertEqual(
            {report.pk for report in report_list.context['cl'].result_list},
            {user_report.pk, reviewing_user_report.pk},
        )

        spam_list = self.client.get(dashboard.context['pending_spam_flags_admin_url'])
        self.assertEqual(spam_list.status_code, 200)
        self.assertEqual(
            {flag.pk for flag in spam_list.context['cl'].result_list},
            {open_spam.pk, reviewing_spam.pk},
        )
        self.assertNotIn(resolved_spam.pk, {
            flag.pk for flag in spam_list.context['cl'].result_list
        })
        self.assertNotIn(dismissed_spam.pk, {
            flag.pk for flag in spam_list.context['cl'].result_list
        })
        self.assertNotIn(user_report.pk, {
            flag.pk for flag in spam_list.context['cl'].result_list
        })
        self.assertNotIn(resolved_user_report.pk, {
            report.pk for report in report_list.context['cl'].result_list
        })
        self.assertNotIn(dismissed_user_report.pk, {
            report.pk for report in report_list.context['cl'].result_list
        })

    def test_admin_dashboard_pending_user_reports_excludes_lost_and_found_items(self):
        found_report = Report.objects.create(
            owner=self.other,
            kind=Report.Kind.FOUND,
            item_name='Found item',
            category='Other',
            description='Found item',
        )
        admin = get_user_model().objects.create_superuser(
            username='no-complaints-admin',
            email='no-complaints-admin@example.com',
            password='StrongPass123!',
        )
        self.client.force_login(admin)

        dashboard = self.client.get(reverse('admin_dashboard'))

        self.assertEqual(Report.objects.count(), 2)
        self.assertFalse(ChatModerationReport.objects.exists())
        self.assertEqual(dashboard.context['summary']['pending_user_reports'], 0)
        report_list = self.client.get(
            dashboard.context['pending_user_reports_admin_url'],
        )
        self.assertEqual(report_list.status_code, 200)
        self.assertEqual(list(report_list.context['cl'].result_list), [])
        self.assertTrue(Report.objects.filter(pk__in=[self.report.pk, found_report.pk]).exists())

    def test_login_redirects_to_home(self):
        response = self.client.post(reverse('login'), {
            'username': 'alice',
            'password': 'StrongPass123!',
        })
        self.assertRedirects(response, reverse('home'))

    def test_registration_redirects_to_home(self):
        response = self.client.post(reverse('register'), {
            'username': 'newuser',
            'email': 'newuser@example.com',
            'password1': 'N3wSecurePass!234',
            'password2': 'N3wSecurePass!234',
            'accepted_safety': 'on',
        })
        self.assertRedirects(response, reverse('home'))

    def test_report_choice_returns_to_selected_form_after_login(self):
        response = self.client.get(reverse('create_report'), {'kind': 'lost'})
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response.url)
        self.assertIn('kind%3Dlost', response.url)

        response = self.client.post(reverse('login'), {
            'username': 'alice',
            'password': 'StrongPass123!',
            'next': '/reports/new/?kind=lost',
        })
        self.assertRedirects(response, '/reports/new/?kind=lost', fetch_redirect_response=False)
        response = self.client.get('/reports/new/', {'kind': 'lost'})
        self.assertEqual(response.context['form']['kind'].value(), 'lost')

    def test_home_and_report_choice_pages_render(self):
        home_response = self.client.get(reverse('home'))
        self.assertEqual(home_response.status_code, 200)
        self.assertContains(home_response, 'Report an Item')
        self.assertContains(home_response, "Lost it? <span class=\"gradient-highlight\">Don't lose hope.</span>")
        self.assertContains(home_response, 'ReSeek compares lost and found reports to suggest possible matches.')
        self.assertContains(home_response, 'Found something?')
        self.assertContains(home_response, 'AI-assisted matching')
        self.assertContains(home_response, 'Private chat')
        self.assertContains(home_response, 'Safety checks')
        self.assertNotContains(home_response, 'HOW IT WORKS')
        self.assertNotContains(home_response, 'Dashboard')

        choice_response = self.client.get(reverse('report_choice'))
        self.assertEqual(choice_response.status_code, 200)
        self.assertContains(choice_response, "Let's get it back where it")
        self.assertContains(choice_response, 'Choose what happened. It only takes a few minutes.')
        self.assertContains(choice_response, 'I Lost an Item')
        self.assertContains(choice_response, 'I Found an Item')
        self.assertContains(choice_response, 'Report')
        self.assertContains(choice_response, 'Match')
        self.assertContains(choice_response, 'Verify and return')

    def test_dashboard_link_is_only_shown_when_logged_in(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('home'))
        self.assertContains(response, 'href="/dashboard/"')
        self.assertContains(response, 'href="/matches/"')
        self.assertContains(response, 'href="/chats/"')
        self.assertLess(response.content.index(b'>Home</a>'), response.content.index(b'>Matches'))
        self.assertLess(response.content.index(b'>Matches'), response.content.index(b'>Chats'))
        self.assertLess(response.content.index(b'>Chats'), response.content.index(b'>Dashboard'))
        self.assertNotContains(response, 'href="/messages/"')
        self.assertNotContains(response, 'Report an item</a>')
        self.assertContains(response, 'href="/profile/">User</a>')
        self.assertContains(response, 'aria-current="page"')
        self.assertNotContains(response, 'class="nav-username"')

    def test_report_private(self):
        self.report.serial_number = 'OWNER_SERIAL_SECRET'
        self.report.unique_marks = 'OWNER_MARKS_SECRET'
        self.report.save(update_fields=['serial_number', 'unique_marks'])

        self.client.force_login(self.user)
        detail_response = self.client.get(
            reverse('report_detail', args=[self.report.pk]),
        )
        self.assertContains(detail_response, 'OWNER_SERIAL_SECRET')
        self.assertContains(detail_response, 'OWNER_MARKS_SECRET')
        api_payload = self.client.get(reverse('api_my_reports')).json()['reports'][0]
        self.assertEqual(api_payload['item_type'], self.report.item_type)
        self.assertNotIn('serial_number', api_payload)
        self.assertNotIn('unique_marks', api_payload)
        self.assertNotIn('OWNER_SERIAL_SECRET', str(api_payload))
        self.assertNotIn('OWNER_MARKS_SECRET', str(api_payload))

        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse('report_detail', args=[self.report.pk])).status_code, 404)

    def test_safety_and_disclaimer_pages_are_linked_in_the_footer(self):
        safety_response = self.client.get(reverse('safety'))
        disclaimer_response = self.client.get(reverse('disclaimer'))
        self.assertEqual(safety_response.status_code, 200)
        self.assertContains(safety_response, 'Meet in a safe, busy public place.')
        self.assertContains(safety_response, 'OTPs, passwords')
        self.assertEqual(disclaimer_response.status_code, 200)
        self.assertContains(
            disclaimer_response,
            'ReSeek only suggests possible matches. It does not verify identity or ownership. '
            'Users are responsible for checking before handing over items or money. '
            'ReSeek is a student project and is not responsible for scams, loss or disputes between users.',
        )
        home_response = self.client.get(reverse('home'))
        self.assertContains(home_response, 'href="/safety/">Safety tips</a>')
        self.assertContains(home_response, 'href="/disclaimer/">Disclaimer</a>')
        self.assertContains(home_response, '© 2026 ReSeek Team. All rights reserved.')

    def test_registration_requires_safety_acknowledgement(self):
        response = self.client.post(reverse('register'), {
            'username': 'newuser',
            'email': 'newuser@example.com',
            'password1': 'N3wSecurePass!234',
            'password2': 'N3wSecurePass!234',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(get_user_model().objects.filter(username='newuser').exists())
        self.assertContains(response, 'I have read the')
        self.assertContains(response, 'href="/disclaimer/">Disclaimer</a>')
        self.assertContains(response, 'href="/safety/">Safety tips</a>')

    def test_create_report(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse('create_report') + '?kind=found', {'kind':'found', 'item_name':'Phone',
            'item_type':'Phones', 'description':'Black phone',
            'event_date':timezone.localdate().isoformat(),
            'country':'India', 'state':'Kerala', 'district':'Malappuram', 'city':'Tirur'})
        self.assertRedirects(response, reverse('dashboard'))
        self.assertTrue(Report.objects.filter(owner=self.user, item_name='Phone').exists())

    def test_report_form_requires_core_fields_and_rejects_future_event_dates(self):
        valid_data = {
            'kind': Report.Kind.LOST,
            'item_type': 'Phones',
            'item_name': 'Phone',
            'description': 'Black phone',
            'event_date': timezone.localdate().isoformat(),
            'state': 'Kerala',
            'district': 'Malappuram',
        }
        self.assertTrue(ReportForm(data=valid_data).is_valid())
        non_serial_type_data = {
            **valid_data,
            'item_type': 'Other',
            'serial_number': 'SHOULD_BE_CLEARED',
        }
        non_serial_form = ReportForm(data=non_serial_type_data)
        self.assertTrue(non_serial_form.is_valid())
        self.assertEqual(non_serial_form.cleaned_data['serial_number'], '')

        future_data = {
            **valid_data,
            'event_date': (timezone.localdate() + timedelta(days=1)).isoformat(),
        }
        future_form = ReportForm(data=future_data)
        self.assertFalse(future_form.is_valid())
        self.assertIn('event_date', future_form.errors)

        for field in ('item_type', 'item_name', 'description', 'event_date', 'state', 'district'):
            with self.subTest(field=field):
                missing_data = {**valid_data}
                missing_data.pop(field)
                form = ReportForm(data=missing_data)
                self.assertFalse(form.is_valid())
                self.assertIn(field, form.errors)

    def test_create_report_requires_a_valid_kind_query_parameter(self):
        response = self.client.get(reverse('create_report'))
        self.assertRedirects(response, reverse('report_choice'))

        self.client.force_login(self.user)
        for query in ({}, {'kind': 'invalid'}):
            with self.subTest(query=query):
                response = self.client.get(reverse('create_report'), query)
                self.assertRedirects(response, reverse('report_choice'))

    def test_report_form_sections_keep_selected_kind_and_multiple_upload(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('create_report'), {'kind': 'found'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['form']['kind'].value(), 'found')
        self.assertContains(response, '<input type="hidden" name="kind" value="found"')
        self.assertNotContains(response, 'What would you like to report?')
        self.assertNotContains(response, 'report-type-card')
        self.assertContains(response, 'Report a Found Item')
        self.assertContains(response, 'href="/report/">')
        self.assertContains(response, 'About the item')
        self.assertContains(response, 'Where and when')
        self.assertContains(response, 'Add photos')
        self.assertContains(response, 'placeholder="Black leather wallet"')
        self.assertContains(response, '<datalist id="report-item-type-suggestions">')
        self.assertContains(response, '<option value="Computer accessories"></option>')
        self.assertContains(response, '<option value="Mouse"></option>')
        self.assertContains(response, '<option value="Keyboard"></option>')
        self.assertContains(response, '<option value="Monitor"></option>')
        self.assertContains(response, 'name="item_type"')
        self.assertContains(response, 'name="serial_number"')
        self.assertContains(response, 'name="unique_marks"')
        self.assertContains(response, 'name="images"')
        self.assertContains(response, 'type="file"')
        self.assertContains(response, 'multiple')
        self.assertContains(response, 'csrfmiddlewaretoken')
        lost_response = self.client.get(reverse('create_report'), {'kind': 'lost'})
        self.assertContains(lost_response, 'Report a Lost Item')

    def test_close_requires_owner(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(reverse('close_report', args=[self.report.pk])).status_code, 404)
        self.client.force_login(self.user)
        open_detail = self.client.get(reverse('report_detail', args=[self.report.pk]))
        self.assertContains(open_detail, 'class="btn btn-danger"')
        self.assertContains(open_detail, 'Close this report')
        self.client.post(reverse('close_report', args=[self.report.pk]))
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, 'closed')
        detail_response = self.client.get(reverse('report_detail', args=[self.report.pk]))
        self.assertNotContains(detail_response, 'Close this report')

    def test_edit_report_is_owner_only_and_closed_reports_are_not_editable(self):
        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(reverse('edit_report', args=[self.report.pk])).status_code,
            404,
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse('edit_report', args=[self.report.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="Bag"')
        self.assertContains(response, '<input type="hidden" name="kind" value="lost"')
        self.assertContains(response, 'Save changes')

        self.report.status = Report.Status.CLOSED
        self.report.save(update_fields=['status'])
        self.assertEqual(
            self.client.get(reverse('edit_report', args=[self.report.pk])).status_code,
            404,
        )

    @patch('ai_matching.matching.pipeline.process_report_for_matches')
    def test_edit_resets_chat_state_notifies_counterpart_and_keeps_photos(self, process_matches):
        found = Report.objects.create(
            owner=self.other,
            kind='found',
            item_name='Bag',
            category='Accessories',
            description='Blue bag',
        )
        match = PotentialMatch.objects.create(
            lost_report=self.report,
            found_report=found,
            similarity_score=.88,
        )
        photo = ReportPhoto.objects.create(
            report=self.report,
            image='reports/kept-photo.jpg',
        )
        ReportEmbedding.objects.create(
            report=self.report,
            modality=ReportEmbedding.Modality.TEXT,
            model_name='old-model',
            vector=[1.0],
        )
        chat = conversation_for(match)
        message = Message.objects.create(
            conversation=chat,
            sender=self.user,
            body='Existing chat history',
        )
        legacy_verification = MatchVerification.objects.create(
            match=match,
            unique_mark='Old detail',
            proof_of_ownership='Old proof',
        )
        acknowledge_chat(self.user, match)
        acknowledge_chat(self.other, match)
        ReturnCompletion.objects.create(match=match, user=self.user)

        self.client.force_login(self.user)
        response = self.client.post(
            reverse('edit_report', args=[self.report.pk]),
            {
                'kind': Report.Kind.FOUND,
                'item_name': 'Laptop',
                'item_type': 'Laptops',
                'description': 'Black laptop',
                'event_date': timezone.localdate().isoformat(),
                'serial_number': 'EDITED_SERIAL',
                'unique_marks': 'EDITED_MARKS',
                'country': 'India',
                'state': 'Kerala',
                'district': 'Malappuram',
            },
        )

        self.assertRedirects(response, reverse('report_detail', args=[self.report.pk]))
        self.report.refresh_from_db()
        self.assertEqual(self.report.kind, Report.Kind.LOST)
        self.assertEqual(self.report.item_type, Report.ItemType.LAPTOPS)
        self.assertEqual(self.report.serial_number, 'EDITED_SERIAL')
        self.assertEqual(self.report.unique_marks, 'EDITED_MARKS')
        self.assertEqual(ReportPhoto.objects.filter(pk=photo.pk).count(), 1)
        self.assertFalse(ReportEmbedding.objects.filter(report=self.report).exists())
        self.assertTrue(MatchVerification.objects.filter(match=match).exists())
        legacy_verification.refresh_from_db()
        self.assertEqual(legacy_verification.unique_mark, 'Old detail')
        self.assertEqual(legacy_verification.proof_of_ownership, 'Old proof')
        self.assertFalse(
            ChatAcknowledgement.objects.filter(conversation=chat).exists()
        )
        self.assertFalse(ReturnCompletion.objects.filter(match=match).exists())
        self.assertTrue(Message.objects.filter(pk=message.pk).exists())
        self.assertTrue(PotentialMatch.objects.filter(pk=match.pk).exists())
        self.assertTrue(Notification.objects.filter(
            recipient=self.other,
            match=match,
            kind=Notification.Kind.REPORT_UPDATED,
        ).exists())
        process_matches.assert_called_once()
        self.client.force_login(self.other)
        notification_response = self.client.get(reverse('notifications'))
        self.assertContains(notification_response, 'Report updated')
        update = Notification.objects.get(
            recipient=self.other,
            match=match,
            kind=Notification.Kind.REPORT_UPDATED,
        )
        self.assertRedirects(
            self.client.get(reverse('open_notification', args=[update.pk])),
            reverse('notifications'),
        )

    @patch('ai_matching.matching.pipeline.process_report_for_matches')
    def test_edit_can_remove_a_photo(self, process_matches):
        photo = ReportPhoto.objects.create(
            report=self.report,
            image='reports/remove-photo.jpg',
        )
        self.client.force_login(self.user)
        response = self.client.post(
            reverse('edit_report', args=[self.report.pk]),
            {
                'kind': Report.Kind.LOST,
                'item_name': 'Bag',
                'item_type': 'Other',
                'description': 'Blue bag',
                'event_date': timezone.localdate().isoformat(),
                'country': 'India',
                'state': 'Kerala',
                'district': 'Malappuram',
                'remove_photos': str(photo.pk),
            },
        )
        self.assertRedirects(response, reverse('report_detail', args=[self.report.pk]))
        self.assertFalse(ReportPhoto.objects.filter(pk=photo.pk).exists())
        process_matches.assert_called_once()

    def test_editing_item_name_rejects_mismatch_and_hides_user_paths(self):
        found = Report.objects.create(
            owner=self.other,
            kind='found',
            item_name='Bag',
            category='Accessories',
            description='Blue bag',
        )
        match = PotentialMatch.objects.create(
            lost_report=self.report,
            found_report=found,
            similarity_score=.88,
        )
        chat = conversation_for(match)
        message = Message.objects.create(
            conversation=chat,
            sender=self.other,
            body='Existing conversation',
        )
        notification = Notification.objects.create(
            recipient=self.other,
            match=match,
            kind=Notification.Kind.POTENTIAL_MATCH,
            title='A possible match was found',
            body='Open the chat.',
        )

        self.client.force_login(self.user)
        response = self.client.post(
            reverse('edit_report', args=[self.report.pk]),
            {
                'kind': Report.Kind.LOST,
                'item_name': 'Laptop',
                'item_type': 'Other',
                'description': 'Black laptop',
                'event_date': timezone.localdate().isoformat(),
                'country': 'India',
                'state': 'Kerala',
                'district': 'Malappuram',
            },
        )
        self.assertRedirects(response, reverse('report_detail', args=[self.report.pk]))
        match.refresh_from_db()
        self.assertEqual(match.status, 'rejected')
        self.assertTrue(PotentialMatch.objects.filter(pk=match.pk).exists())
        self.assertTrue(Message.objects.filter(pk=message.pk).exists())

        for owner in (self.user, self.other):
            self.client.force_login(owner)
            self.assertEqual(
                self.client.get(reverse('conversation', args=[match.pk])).status_code,
                404,
            )
        self.client.force_login(self.other)
        self.assertNotContains(self.client.get(reverse('chats')), 'Bag')
        self.assertNotContains(self.client.get(reverse('notifications')), 'A possible match')
        self.assertEqual(
            self.client.get(reverse('open_notification', args=[notification.pk])).status_code,
            404,
        )
        update_notification = Notification.objects.get(
            recipient=self.other,
            match=match,
            kind=Notification.Kind.REPORT_UPDATED,
        )
        self.assertEqual(
            self.client.get(reverse('open_notification', args=[update_notification.pk])).status_code,
            404,
        )

    def test_dashboard_tabs_show_only_the_selected_section(self):
        Report.objects.create(
            owner=self.user,
            kind='found',
            item_name='Keys',
            category='Accessories',
            description='Silver keys',
        )
        self.client.force_login(self.user)

        default = self.client.get(reverse('dashboard'))
        self.assertEqual(default.context['active_tab'], 'reports')
        self.assertContains(default, 'href="?tab=reports"')
        self.assertContains(default, 'href="/matches/"')
        self.assertContains(default, 'href="?tab=lost"')
        self.assertContains(default, 'href="?tab=found"')
        self.assertContains(default, 'Bag')
        self.assertContains(default, 'Keys')

        lost = self.client.get(reverse('dashboard'), {'tab': 'lost'})
        self.assertContains(lost, 'Bag')
        self.assertNotContains(lost, 'Keys')

        matches = self.client.get(reverse('dashboard'), {'tab': 'matches'})
        self.assertEqual(matches.context['active_tab'], 'matches')
        self.assertContains(matches, 'No matches yet')

    def test_dashboard_and_matches_filters_search_and_sort_results(self):
        self.client.force_login(self.user)
        now = timezone.now()
        old_date = now - timedelta(days=5)
        recent_date = now - timedelta(days=1)
        Report.objects.filter(pk=self.report.pk).update(created_at=old_date)
        recent_report = Report.objects.create(
            owner=self.user,
            kind=Report.Kind.LOST,
            item_name='Keys',
            category='Accessories',
            description='Silver keys',
            event_date='2026-12-20',
        )
        Report.objects.filter(pk=recent_report.pk).update(created_at=recent_date)
        found = Report.objects.create(
            owner=self.other,
            kind=Report.Kind.FOUND,
            item_name='Bag',
            category='Accessories',
            description='Found bag',
        )
        older_match = PotentialMatch.objects.create(
            lost_report=self.report,
            found_report=found,
            similarity_score=.8,
        )
        newer_found = Report.objects.create(
            owner=self.other,
            kind=Report.Kind.FOUND,
            item_name='Bag',
            category='Accessories',
            description='Another found bag',
        )
        higher_match = PotentialMatch.objects.create(
            lost_report=self.report,
            found_report=newer_found,
            similarity_score=.95,
        )
        PotentialMatch.objects.filter(pk=older_match.pk).update(
            created_at=old_date,
        )
        PotentialMatch.objects.filter(pk=higher_match.pk).update(
            created_at=recent_date,
        )

        oldest_reports = self.client.get(
            reverse('dashboard'),
            {'tab': 'lost', 'sort': 'oldest'},
        )
        self.assertLess(
            oldest_reports.content.index(b'>Bag<'),
            oldest_reports.content.index(b'>Keys<'),
        )
        self.assertContains(oldest_reports, 'Reported on')
        self.assertContains(oldest_reports, 'Event date')
        self.assertContains(oldest_reports, '1 Dec 2026')
        self.assertContains(oldest_reports, '20 Dec 2026')

        filtered_reports = self.client.get(
            reverse('dashboard'),
            {'tab': 'lost', 'q': 'Keys'},
        )
        self.assertContains(filtered_reports, 'Keys')
        self.assertNotContains(filtered_reports, '>Bag<')
        self.assertNotContains(filtered_reports, 'name="from"')
        self.assertNotContains(filtered_reports, 'name="to"')
        self.assertContains(filtered_reports, 'href="?tab=lost">Clear</a>')
        self.assertContains(
            filtered_reports,
            'href="?q=Keys&amp;tab=matches"',
        )

        scored_matches = self.client.get(
            reverse('matches'),
            {'q': 'Bag', 'sort': 'score', 'from': '2026-12-30', 'to': '2000-01-01'},
        )
        self.assertLess(
            scored_matches.content.index(b'>95<small>%</small>'),
            scored_matches.content.index(b'>80<small>%</small>'),
        )
        self.assertContains(scored_matches, 'Matched on')
        self.assertNotContains(scored_matches, 'name="from"')
        self.assertNotContains(scored_matches, 'name="to"')
        self.assertContains(scored_matches, f'href="{reverse("matches")}">Clear</a>')

        dashboard_matches = self.client.get(
            reverse('dashboard'),
            {
                'tab': 'matches',
                'q': 'Bag',
                'sort': 'score',
            },
        )
        self.assertContains(dashboard_matches, 'name="tab" value="matches"')
        self.assertContains(dashboard_matches, 'Matched on')
        self.assertContains(dashboard_matches, 'Highest score')
        self.assertNotContains(dashboard_matches, '>80<small>%</small>')

    def test_invalid_dashboard_tab_defaults_to_reports(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('dashboard'), {'tab': 'unknown'})
        self.assertEqual(response.context['active_tab'], 'reports')

    def test_report_and_match_search_include_item_type(self):
        lost = Report.objects.create(
            owner=self.user,
            kind=Report.Kind.LOST,
            item_name='Ergonomic pointer',
            item_type=Report.ItemType.MOUSE,
            description='Black mouse',
        )
        found = Report.objects.create(
            owner=self.other,
            kind=Report.Kind.FOUND,
            item_name='Wireless device',
            item_type=Report.ItemType.MOUSE,
            description='Mouse found',
        )
        PotentialMatch.objects.create(
            lost_report=lost,
            found_report=found,
            similarity_score=.8,
        )
        self.client.force_login(self.user)

        reports = self.client.get(
            reverse('dashboard'),
            {'tab': 'lost', 'q': 'Mouse'},
        )
        self.assertContains(reports, 'Ergonomic pointer')
        self.assertNotContains(reports, '>Bag<')

        matches = self.client.get(reverse('matches'), {'q': 'Mouse'})
        self.assertContains(matches, 'Wireless device')

    def test_dashboard_uses_density_class_for_the_selected_tab_count(self):
        lost_reports = [self.report]
        for index in range(1, 4):
            lost_reports.append(Report.objects.create(
                owner=self.user,
                kind=Report.Kind.LOST,
                item_name=f'Lost item {index}',
                category='Other',
                description='A lost item',
            ))
        for index in range(3):
            Report.objects.create(
                owner=self.user,
                kind=Report.Kind.FOUND,
                item_name=f'Found item {index}',
                category='Other',
                description='A found item',
            )
        for lost_report in lost_reports:
            found_report = Report.objects.create(
                owner=self.other,
                kind=Report.Kind.FOUND,
                item_name=lost_report.item_name,
                category=lost_report.category,
                description='A matching found item',
            )
            PotentialMatch.objects.create(
                lost_report=lost_report,
                found_report=found_report,
                similarity_score=.8,
            )

        self.client.force_login(self.user)
        default_tab = self.client.get(reverse('dashboard'))
        self.assertContains(default_tab, 'compact-rows')
        self.assertContains(default_tab, 'Your reports <span>7</span>')

        lost_tab = self.client.get(reverse('dashboard'), {'tab': 'lost'})
        self.assertContains(lost_tab, 'compact-rows')
        self.assertContains(lost_tab, 'Lost <span>4</span>')

        found_tab = self.client.get(reverse('dashboard'), {'tab': 'found'})
        self.assertContains(found_tab, 'comfortable-rows')
        self.assertContains(found_tab, 'Found <span>3</span>')

        matches_tab = self.client.get(reverse('dashboard'), {'tab': 'matches'})
        self.assertContains(matches_tab, 'compact-rows')
        self.assertContains(matches_tab, 'Matches <span>4</span>')

    def test_match_endpoint_is_owner_scoped(self):
        found = Report.objects.create(owner=self.other, kind='found', item_name='Bag', category='Accessories', description='Blue bag')
        match = PotentialMatch.objects.create(lost_report=self.report, found_report=found, similarity_score=.88)
        self.client.force_login(self.other)
        response = self.client.get(reverse('api_my_matches'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()['matches']), 1)
        self.client.force_login(get_user_model().objects.create_user(username='carol', password='StrongPass123!'))
        self.assertEqual(self.client.get(reverse('api_my_matches')).json()['matches'], [])

    def test_match_summaries_do_not_expose_other_report_details(self):
        found = Report.objects.create(
            owner=self.other,
            kind='found',
            item_name='Bag',
            category='SECRET_CATEGORY',
            description='SECRET_DESCRIPTION',
            colour='SECRET_COLOUR',
            brand='SECRET_BRAND',
            event_date=self.report.event_date,
            district='Safe District',
            city='SECRET_CITY',
            area='SECRET_AREA',
        )
        match = PotentialMatch.objects.create(
            lost_report=self.report,
            found_report=found,
            similarity_score=.88,
            matched_details=['SECRET_MATCHED_DETAIL'],
            warnings=['SECRET_WARNING'],
        )
        self.client.force_login(self.user)
        matches_page = self.client.get(reverse('matches'))
        self.assertContains(matches_page, 'Bag')
        self.assertContains(matches_page, 'Safe District')
        for secret in (
            'SECRET_CATEGORY', 'SECRET_DESCRIPTION', 'SECRET_COLOUR',
            'SECRET_BRAND', 'SECRET_CITY', 'SECRET_AREA',
            'SECRET_MATCHED_DETAIL', 'SECRET_WARNING',
        ):
            self.assertNotContains(matches_page, secret)

        payload = self.client.get(reverse('api_my_matches')).json()['matches'][0]
        self.assertEqual(
            set(payload),
            {'id', 'item_name', 'district', 'similarity_score', 'conversation_url'},
        )
        self.assertEqual(payload['id'], match.pk)
        self.assertEqual(payload['district'], 'Safe District')
        self.assertNotIn('SECRET_DESCRIPTION', str(payload))

    def test_other_match_owner_cannot_open_report_or_photo_urls(self):
        found = Report.objects.create(
            owner=self.other,
            kind='found',
            item_name='Bag',
            category='Accessories',
            description='Private found report',
        )
        photo = ReportPhoto.objects.create(report=found, image='reports/private.jpg')
        self.client.force_login(self.user)
        self.assertEqual(
            self.client.get(reverse('report_detail', args=[found.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse('report_photo', args=[photo.pk])).status_code,
            404,
        )


class ChatTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.alice = User.objects.create_user(username='alice', password='StrongPass123!')
        self.bob = User.objects.create_user(username='bob', password='StrongPass123!')
        self.outsider = User.objects.create_user(username='carol', password='StrongPass123!')
        lost = Report.objects.create(
            owner=self.alice,
            kind='lost',
            item_name='Backpack',
            category='Bags',
            description='Green backpack',
        )
        found = Report.objects.create(
            owner=self.bob,
            kind='found',
            item_name='Backpack',
            category='Bags',
            description='Green backpack found',
        )
        self.match = PotentialMatch.objects.create(
            lost_report=lost,
            found_report=found,
            similarity_score=.9,
        )

    def test_chat_requires_login(self):
        response = self.client.get(reverse('conversation', args=[self.match.pk]))
        self.assertEqual(response.status_code, 302)

    def test_both_report_owners_can_open_chat(self):
        for owner in (self.alice, self.bob):
            self.client.force_login(owner)
            caution = self.client.get(reverse('conversation', args=[self.match.pk]))
            self.assertContains(caution, 'I understand')
            self.assertNotContains(caution, 'chat-compose')
            self.client.post(
                reverse('conversation', args=[self.match.pk]),
                {'understand': 'on'},
            )
            chat = self.client.get(reverse('conversation', args=[self.match.pk]))
            self.assertContains(chat, 'Verify before returning.')
            self.assertEqual(
                chat.status_code,
                200,
            )
        self.assertEqual(
            ChatAcknowledgement.objects.filter(
                conversation=conversation_for(self.match),
            ).count(),
            2,
        )
        self.assertEqual(
            Conversation.objects.filter(
                user_one=self.alice,
                user_two=self.bob,
            ).count(),
            1,
        )

    def test_chat_uses_grouped_bubbles_without_legacy_verification_status(self):
        acknowledge_chat(self.alice, self.match)
        MatchVerification.objects.create(
            match=self.match,
            unique_mark='Private verification answer',
            proof_of_ownership='Private purchase proof',
        )
        Profile.objects.create(user=self.bob, photo='profiles/bob.jpg')
        conversation = conversation_for(self.match)
        Message.objects.create(
            conversation=conversation,
            sender=self.bob,
            body='First incoming message',
        )
        Message.objects.create(
            conversation=conversation,
            sender=self.bob,
            body='Second incoming message',
        )
        Message.objects.create(
            conversation=conversation,
            sender=self.alice,
            body='Newest outgoing message',
        )

        self.client.force_login(self.alice)
        response = self.client.get(reverse('conversation', args=[self.match.pk]))

        self.assertContains(response, '<body class="chat-page">')
        self.assertContains(
            response,
            reverse('match_profile_photo', args=[self.match.pk]),
        )
        self.assertNotContains(response, 'href="/matches/{}/"'.format(self.match.pk))
        self.assertNotContains(response, 'Pending')
        self.assertNotContains(response, 'Verified')
        self.assertNotContains(response, 'Not verified')
        self.assertNotContains(response, 'chat-verification-status')
        self.assertContains(response, 'aria-label="Chat options"')
        self.assertContains(response, 'data-message-action="reply"')
        self.assertContains(response, 'aria-label="Message options"')
        self.assertContains(response, 'data-message-action="edit"')
        self.assertContains(response, 'id="chat-reply-preview" hidden')
        self.assertContains(response, 'id="chat-reply-cancel"')
        self.assertContains(response, 'Verify before returning.')
        self.assertContains(response, 'enterkeyhint="send"')
        self.assertContains(response, 'aria-label="Insert a new line"')
        self.assertContains(response, 'static/chat.js')
        self.assertEqual(response.content.count(b'class="chat-message-group'), 2)
        self.assertEqual(response.content.count(b'class="chat-message-time"'), 3)
        self.assertEqual(response.content.count(b'class="chat-message-ticks'), 1)
        self.assertContains(response, 'Backpack')
        self.assertLess(
            response.content.index(b'First incoming message'),
            response.content.index(b'Newest outgoing message'),
        )
        self.assertEqual(response.content.count(b'<strong>bob</strong>'), 1)
        self.assertNotContains(response, 'Private verification answer')
        self.assertNotContains(response, 'Private purchase proof')
        self.assertNotContains(response, 'Share answers privately')
        self.assertNotContains(response, 'Ownership verification')
        self.assertNotContains(response, 'name="decision"')
        self.assertNotContains(response, 'Return completed')

    def test_chat_shows_kolkata_day_dividers_and_a_time_for_every_message(self):
        acknowledge_chat(self.alice, self.match)
        conversation = conversation_for(self.match)
        yesterday_message = Message.objects.create(
            conversation=conversation,
            sender=self.bob,
            body='Yesterday message',
        )
        today_message = Message.objects.create(
            conversation=conversation,
            sender=self.alice,
            body='Today message',
        )
        now = timezone.now()
        Message.objects.filter(pk=yesterday_message.pk).update(
            created_at=now - timedelta(days=1),
        )
        Message.objects.filter(pk=today_message.pk).update(created_at=now)

        self.client.force_login(self.alice)
        response = self.client.get(reverse('conversation', args=[self.match.pk]))

        self.assertEqual(response.content.count(b'class="chat-date-divider"'), 2)
        self.assertContains(response, 'Yesterday')
        self.assertContains(response, 'Today')
        self.assertEqual(response.content.count(b'class="chat-message-time"'), 2)
        self.assertContains(response, 'aria-label="Sent">✓</span>')
        self.assertNotContains(response, 'aria-label="Read">✓✓')

        Message.objects.filter(pk=today_message.pk).update(read_at=now)
        read_response = self.client.get(
            reverse('conversation', args=[self.match.pk]),
        )
        self.assertContains(read_response, 'aria-label="Read">✓✓</span>')

    def test_chat_acknowledgement_is_required_and_saved_per_user_pair(self):
        self.client.force_login(self.alice)
        invalid = self.client.post(reverse('conversation', args=[self.match.pk]), {})
        self.assertEqual(invalid.status_code, 400)
        self.assertFalse(
            ChatAcknowledgement.objects.filter(
                conversation=conversation_for(self.match),
            ).exists()
        )
        self.assertContains(
            self.client.get(reverse('conversation', args=[self.match.pk])),
            'name="understand" required',
        )
        self.client.post(
            reverse('conversation', args=[self.match.pk]),
            {'understand': 'on'},
        )
        self.assertTrue(
            ChatAcknowledgement.objects.filter(
                user=self.alice,
                conversation=conversation_for(self.match),
            ).exists()
        )
        self.client.force_login(self.bob)
        self.assertContains(
            self.client.get(reverse('conversation', args=[self.match.pk])),
            'Before you open this chat',
        )

    def test_chats_only_list_conversations_after_the_first_message(self):
        self.client.force_login(self.alice)
        conversation = conversation_for(self.match)
        response = self.client.get(reverse('chats'))
        self.assertContains(response, 'No chats yet')
        self.assertNotContains(response, 'bob')

        message = Message.objects.create(
            conversation=conversation,
            sender=self.bob,
            body='Can you describe the backpack?',
        )
        response = self.client.get(reverse('chats'))
        self.assertContains(response, 'bob')
        self.assertContains(response, 'aria-hidden="true">1</span>')
        self.assertNotContains(response, 'Can you describe the backpack?')
        self.assertContains(response, 'Backpack')
        matches_page = self.client.get(reverse('dashboard'), {'tab': 'matches'})
        self.assertContains(matches_page, 'Backpack')
        self.assertNotContains(matches_page, 'Open chat')

        self.client.force_login(self.outsider)
        response = self.client.get(reverse('chats'))
        self.assertNotContains(response, 'bob')
        self.assertNotContains(response, 'Backpack')
        self.assertTrue(Message.objects.filter(pk=message.pk).exists())

    def test_matches_page_shows_valid_cards_and_marks_new_matches_seen(self):
        mismatched_found_report = Report.objects.create(
            owner=self.bob,
            kind=Report.Kind.FOUND,
            item_name='Wallet',
            category='Accessories',
            description='Brown wallet',
        )
        PotentialMatch.objects.create(
            lost_report=self.match.lost_report,
            found_report=mismatched_found_report,
            similarity_score=.99,
        )
        notification = Notification.objects.create(
            recipient=self.alice,
            match=self.match,
            kind=Notification.Kind.POTENTIAL_MATCH,
            title='A possible match was found',
            body='Open the chat to verify it.',
        )
        self.client.force_login(self.alice)
        dashboard = self.client.get(reverse('dashboard'))
        self.assertContains(dashboard, 'aria-label="1 new matches">1</span>')
        self.assertContains(dashboard, 'href="/matches/"')

        response = self.client.get(reverse('matches'))
        self.assertContains(response, 'Backpack')
        self.assertNotContains(response, 'Wallet')
        self.assertContains(response, 'District not provided')
        self.assertContains(response, '>90<small>%</small>')
        self.assertContains(
            response,
            f'href="/matches/{self.match.pk}/"',
        )
        self.assertNotContains(response, 'Open chat')
        self.assertNotContains(response, 'Chat to verify this item')
        notification.refresh_from_db()
        self.assertIsNotNone(notification.read_at)

        self.client.force_login(self.outsider)
        self.assertNotContains(self.client.get(reverse('matches')), 'Backpack')

    def test_match_page_limits_report_details_and_preserves_legacy_verification(self):
        self.match.lost_report.area = 'Your station'
        self.match.lost_report.description = 'YOUR_PRIVATE_DESCRIPTION'
        self.match.lost_report.city = 'Your town'
        self.match.lost_report.district = 'Your district'
        self.match.lost_report.event_date = timezone.now().date()
        self.match.lost_report.colour = 'YOUR_PRIVATE_COLOUR'
        self.match.lost_report.brand = 'YOUR_PRIVATE_BRAND'
        self.match.lost_report.save()
        self.match.found_report.area = ''
        self.match.found_report.description = 'SECRET_FOUND_DESCRIPTION'
        self.match.found_report.city = 'Their town'
        self.match.found_report.district = 'Their district'
        self.match.found_report.event_date = timezone.now().date()
        self.match.found_report.colour = 'SECRET_FOUND_COLOUR'
        self.match.found_report.brand = 'SECRET_FOUND_BRAND'
        self.match.found_report.save()
        ReportPhoto.objects.create(
            report=self.match.found_report,
            image='reports/secret-match-photo.png',
        )
        legacy_verification = MatchVerification.objects.create(
            match=self.match,
            unique_mark='LEGACY_PRIVATE_ANSWER',
            proof_of_ownership='LEGACY_PRIVATE_PROOF',
            status=MatchVerification.Status.VERIFIED,
            decided_by=self.bob,
        )
        self.client.force_login(self.alice)
        date_label = '{} {}'.format(
            self.match.lost_report.event_date.day,
            self.match.lost_report.event_date.strftime('%b %Y'),
        )

        for owner in (self.alice, self.bob):
            self.client.force_login(owner)
            page = self.client.get(reverse('match_detail', args=[self.match.pk]))
            self.assertContains(page, 'Your report')
            self.assertContains(page, 'Their report')
            self.assertContains(page, 'Backpack')
            self.assertContains(page, 'Bags')
            self.assertContains(page, 'Your station, Your district')
            self.assertContains(page, 'Their town, Their district')
            self.assertContains(page, date_label)
            self.assertContains(page, 'Open chat')
            self.assertNotContains(page, 'YOUR_PRIVATE_DESCRIPTION')
            self.assertNotContains(page, 'SECRET_FOUND_DESCRIPTION')
            self.assertNotContains(page, 'YOUR_PRIVATE_COLOUR')
            self.assertNotContains(page, 'YOUR_PRIVATE_BRAND')
            self.assertNotContains(page, 'SECRET_FOUND_COLOUR')
            self.assertNotContains(page, 'SECRET_FOUND_BRAND')
            self.assertNotContains(page, 'secret-match-photo.png')
            self.assertNotContains(page, 'LEGACY_PRIVATE_ANSWER')
            self.assertNotContains(page, 'LEGACY_PRIVATE_PROOF')
            self.assertNotContains(page, 'Verified')
            self.assertNotContains(page, 'Not verified')
            self.assertNotContains(page, 'Submit verification')
        legacy_verification.refresh_from_db()
        self.assertEqual(legacy_verification.unique_mark, 'LEGACY_PRIVATE_ANSWER')
        self.assertEqual(legacy_verification.proof_of_ownership, 'LEGACY_PRIVATE_PROOF')

        self.client.force_login(self.outsider)
        self.assertEqual(
            self.client.get(reverse('match_detail', args=[self.match.pk])).status_code,
            404,
        )

    def test_chat_deletion_hides_only_for_user_until_a_new_message_arrives(self):
        conversation = conversation_for(self.match)
        Message.objects.create(
            conversation=conversation,
            sender=self.bob,
            body='Original message',
        )
        self.client.force_login(self.alice)
        confirmation = self.client.get(
            reverse('chat_moderation', args=[self.match.pk, 'delete']),
        )
        self.assertContains(confirmation, 'does not delete messages')
        self.assertIsNone(conversation.hidden_for_user_one_at)
        self.client.post(
            reverse('chat_moderation', args=[self.match.pk, 'delete']),
            {'confirm': 'yes'},
        )
        conversation.refresh_from_db()
        self.assertIsNotNone(conversation.hidden_for_user_one_at)
        self.assertNotContains(self.client.get(reverse('chats')), 'bob')
        self.assertNotContains(
            self.client.get(reverse('dashboard')),
            'unread messages',
        )

        self.client.force_login(self.bob)
        self.assertContains(self.client.get(reverse('chats')), 'alice')
        acknowledge_chat(self.bob, self.match)
        self.client.post(
            reverse('send_message', args=[self.match.pk]),
            {'body': 'A new message'},
        )
        conversation.refresh_from_db()
        self.assertIsNone(conversation.hidden_for_user_one_at)
        self.client.force_login(self.alice)
        self.assertContains(self.client.get(reverse('chats')), 'bob')
        self.assertContains(
            self.client.get(reverse('dashboard')),
            'aria-label="1 unread chats">1</span>',
        )
        self.assertTrue(Message.objects.filter(body='Original message').exists())

    def test_block_confirmation_stops_messages_both_ways_and_unblock_restores_chat(self):
        for owner in (self.alice, self.bob):
            acknowledge_chat(owner, self.match)
        self.client.force_login(self.alice)
        confirmation = self.client.get(
            reverse('chat_moderation', args=[self.match.pk, 'block']),
        )
        self.assertContains(confirmation, 'Block bob?')
        self.assertFalse(UserBlock.objects.exists())
        self.client.post(
            reverse('chat_moderation', args=[self.match.pk, 'block']),
            {'confirm': 'yes'},
        )
        self.assertTrue(UserBlock.objects.filter(blocker=self.alice, blocked=self.bob).exists())
        self.assertContains(
            self.client.get(reverse('conversation', args=[self.match.pk])),
            'Messaging is unavailable',
        )
        self.client.post(
            reverse('send_message', args=[self.match.pk]),
            {'body': 'Alice cannot send'},
        )
        self.client.force_login(self.bob)
        blocked_send = self.client.post(
            reverse('send_message', args=[self.match.pk]),
            {'body': 'Bob cannot send'},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(blocked_send.status_code, 403)
        self.client.force_login(self.alice)
        self.assertEqual(
            self.client.get(
                reverse('chat_messages', args=[self.match.pk]),
            ).status_code,
            403,
        )
        self.assertFalse(Message.objects.exists())

        self.client.force_login(self.alice)
        self.client.post(
            reverse('chat_moderation', args=[self.match.pk, 'unblock']),
        )
        self.assertFalse(UserBlock.objects.exists())
        self.client.post(
            reverse('send_message', args=[self.match.pk]),
            {'body': 'Messages are available again'},
        )
        self.assertTrue(Message.objects.filter(body='Messages are available again').exists())

    def test_spam_flags_and_user_reports_are_visible_in_admin_with_status(self):
        self.client.force_login(self.alice)
        for action in ('spam', 'report'):
            response = self.client.get(
                reverse('chat_moderation', args=[self.match.pk, action]),
            )
            self.assertEqual(response.status_code, 200)
            self.client.post(
                reverse('chat_moderation', args=[self.match.pk, action]),
                {'reason': 'Repeated suspicious links'},
            )

        self.assertEqual(ChatModerationReport.objects.count(), 2)
        self.assertEqual(
            set(ChatModerationReport.objects.values_list('status', flat=True)),
            {ChatModerationReport.Status.OPEN},
        )
        admin = get_user_model().objects.create_superuser(
            username='moderation-admin',
            email='moderation-admin@example.com',
            password='StrongPass123!',
        )
        self.client.force_login(admin)
        admin_response = self.client.get(
            reverse('admin:reports_chatmoderationreport_changelist'),
        )
        self.assertEqual(admin_response.status_code, 200)
        self.assertContains(admin_response, 'Repeated suspicious links')
        self.assertContains(admin_response, 'Open')

    def test_nonparticipant_cannot_open_match_detail_or_moderation_actions(self):
        self.client.force_login(self.outsider)
        self.assertEqual(
            self.client.get(reverse('match_detail', args=[self.match.pk])).status_code,
            404,
        )
        for action in ('spam', 'report', 'block', 'delete', 'unblock'):
            with self.subTest(action=action):
                response = self.client.get(
                    reverse('chat_moderation', args=[self.match.pk, action]),
                )
                self.assertEqual(response.status_code, 404)

    def test_chat_moderation_actions_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.alice)
        for action, data in (
            ('spam', {'reason': ''}),
            ('report', {'reason': 'Unsafe conduct'}),
            ('block', {'confirm': 'yes'}),
            ('delete', {'confirm': 'yes'}),
        ):
            with self.subTest(action=action):
                response = client.post(
                    reverse('chat_moderation', args=[self.match.pk, action]),
                    data,
                )
                self.assertEqual(response.status_code, 403)

    def test_chats_merge_matches_for_the_same_pair_and_sort_by_message_time(self):
        first_conversation = conversation_for(self.match)
        first_message = Message.objects.create(
            conversation=first_conversation,
            sender=self.bob,
            body='First chat message',
        )
        Message.objects.filter(pk=first_message.pk).update(
            created_at=timezone.now() - timedelta(days=1),
        )

        lost = Report.objects.create(
            owner=self.alice,
            kind=Report.Kind.LOST,
            item_name='Wallet',
            category='Accessories',
            description='Small brown wallet',
        )
        found = Report.objects.create(
            owner=self.bob,
            kind=Report.Kind.FOUND,
            item_name='Wallet',
            category='Accessories',
            description='Brown wallet found',
        )
        second_match = PotentialMatch.objects.create(
            lost_report=lost,
            found_report=found,
            similarity_score=.85,
        )
        second_conversation = conversation_for(second_match)
        Message.objects.create(
            conversation=second_conversation,
            sender=self.bob,
            body='Latest chat message',
        )

        self.client.force_login(self.alice)
        response = self.client.get(reverse('chats'))
        self.assertEqual(response.content.count(b'class="chat-list-row"'), 1)
        self.assertContains(response, '<small>Backpack, Wallet</small>')
        self.assertContains(response, 'aria-label="1 unread chats">1</span>')

    def test_match_entry_points_share_pair_chat_and_valid_matches_keep_it_open(self):
        lost = Report.objects.create(
            owner=self.alice,
            kind=Report.Kind.LOST,
            item_name='Wallet',
            category='Accessories',
            description='Small brown wallet',
        )
        found = Report.objects.create(
            owner=self.bob,
            kind=Report.Kind.FOUND,
            item_name='Wallet',
            category='Accessories',
            description='Brown wallet found',
        )
        second_match = PotentialMatch.objects.create(
            lost_report=lost,
            found_report=found,
            similarity_score=.85,
        )
        conversation = conversation_for(self.match)
        self.assertEqual(conversation_for(second_match).pk, conversation.pk)
        acknowledge_chat(self.alice, self.match)
        self.client.force_login(self.alice)

        first_entry = self.client.get(
            reverse('conversation', args=[self.match.pk]),
        )
        second_entry = self.client.get(
            reverse('conversation', args=[second_match.pk]),
        )
        self.assertContains(first_entry, 'Backpack, Wallet')
        self.assertContains(second_entry, 'Backpack, Wallet')
        self.assertContains(second_entry, 'chat-messages')
        sent = self.client.post(
            reverse('send_message', args=[second_match.pk]),
            {'body': 'One message for both matches'},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(sent.status_code, 201)
        self.assertEqual(
            Message.objects.filter(conversation=conversation).count(),
            1,
        )
        notification = Notification.objects.get(
            recipient=self.bob,
            conversation=conversation,
            kind=Notification.Kind.NEW_MESSAGE,
        )
        self.client.post(
            reverse('send_message', args=[self.match.pk]),
            {'body': 'Still the same pair notification'},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.bob,
                conversation=conversation,
                kind=Notification.Kind.NEW_MESSAGE,
                read_at__isnull=True,
            ).count(),
            1,
        )
        report_response = self.client.post(
            reverse('chat_moderation', args=[second_match.pk, 'report']),
            {'reason': 'Pair-level concern'},
        )
        self.assertEqual(report_response.status_code, 302)
        self.assertTrue(
            ChatModerationReport.objects.filter(
                conversation=conversation,
                kind=ChatModerationReport.Kind.USER_REPORT,
            ).exists()
        )

        self.match.status = 'rejected'
        self.match.save(update_fields=['status'])
        self.assertEqual(
            self.client.get(
                reverse('conversation', args=[self.match.pk]),
            ).status_code,
            200,
        )
        second_match.status = 'rejected'
        second_match.save(update_fields=['status'])
        self.assertEqual(
            self.client.get(
                reverse('conversation', args=[self.match.pk]),
            ).status_code,
            404,
        )
        self.assertEqual(Message.objects.filter(conversation=conversation).count(), 2)

    def test_chat_is_marked_read_only_by_visible_chat_poll_and_reuses_pair_notification(self):
        conversation = conversation_for(self.match)
        message = Message.objects.create(
            conversation=conversation,
            sender=self.bob,
            body='Is there a small scratch?',
        )
        notification = Notification.objects.create(
            recipient=self.alice,
            match=self.match,
            conversation=conversation,
            kind=Notification.Kind.NEW_MESSAGE,
            title='New message from bob',
            body='bob sent a message.',
        )
        acknowledge_chat(self.alice, self.match)
        self.client.force_login(self.alice)

        navigation = self.client.get(reverse('dashboard'))
        self.assertContains(navigation, 'aria-label="1 unread chats">1</span>')
        self.assertContains(navigation, 'href="/chats/"')

        response = self.client.get(reverse('conversation', args=[self.match.pk]))
        self.assertContains(response, '<strong>bob</strong>')
        message.refresh_from_db()
        self.assertIsNone(message.read_at)
        notification.refresh_from_db()
        self.assertIsNone(notification.read_at)
        hidden_tab_poll = self.client.get(
            reverse('chat_messages', args=[self.match.pk]),
            {'after_id': message.pk},
        )
        self.assertEqual(hidden_tab_poll.status_code, 200)
        message.refresh_from_db()
        self.assertIsNone(message.read_at)
        visible_poll = self.client.get(
            reverse('chat_messages', args=[self.match.pk]),
            {'after_id': message.pk, 'visible': '1'},
        )
        self.assertEqual(visible_poll.status_code, 200)
        message.refresh_from_db()
        self.assertIsNotNone(message.read_at)
        notification.refresh_from_db()
        self.assertIsNotNone(notification.read_at)
        self.assertNotContains(
            self.client.get(reverse('dashboard')),
            'aria-label="1 unread chats">1</span>',
        )
        acknowledge_chat(self.bob, self.match)
        self.client.force_login(self.bob)
        self.client.post(
            reverse('send_message', args=[self.match.pk]),
            {'body': 'A new message after the chat was read'},
        )
        unread_notification = Notification.objects.get(
            recipient=self.alice,
            conversation=conversation,
            kind=Notification.Kind.NEW_MESSAGE,
            read_at__isnull=True,
        )
        self.assertEqual(unread_notification.pk, notification.pk)

    def test_nonparticipant_gets_404_for_chat_and_send(self):
        self.client.force_login(self.outsider)
        self.assertEqual(
            self.client.get(reverse('conversation', args=[self.match.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse('chat_messages', args=[self.match.pk]),
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse('send_message', args=[self.match.pk]),
                {'body': 'This should not be sent'},
            ).status_code,
            404,
        )
        self.assertFalse(Message.objects.exists())

    def test_empty_message_is_not_saved(self):
        self.client.force_login(self.alice)
        self.client.post(reverse('send_message', args=[self.match.pk]), {'body': '  \n '})
        self.assertFalse(Message.objects.exists())

    def test_sending_message_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.alice)
        response = client.post(
            reverse('send_message', args=[self.match.pk]),
            {'body': 'A message without a CSRF token'},
        )
        self.assertEqual(response.status_code, 403)

    def test_fetch_message_send_accepts_the_csrf_header(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.alice)
        acknowledge_chat(self.alice, self.match)
        chat_page = client.get(reverse('conversation', args=[self.match.pk]))
        csrf_token = str(chat_page.context['csrf_token'])

        response = client.post(
            reverse('send_message', args=[self.match.pk]),
            {'body': 'Sent with fetch'},
            HTTP_ACCEPT='application/json',
            HTTP_X_CSRFTOKEN=csrf_token,
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['message']['body'], 'Sent with fetch')

    def test_message_edits_and_unsends_are_live_without_exposing_unsent_text(self):
        acknowledge_chat(self.alice, self.match)
        acknowledge_chat(self.bob, self.match)
        message = Message.objects.create(
            conversation=conversation_for(self.match),
            sender=self.alice,
            body='Evidence text must stay private after unsending',
        )
        changed_after = (timezone.now() - timedelta(minutes=1)).isoformat()
        self.client.force_login(self.alice)
        edit_response = self.client.post(
            reverse('chat_message_action', args=[self.match.pk, message.pk]),
            {'action': 'edit', 'body': 'Updated message'},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(edit_response.status_code, 200)
        message.refresh_from_db()
        self.assertEqual(message.body, 'Updated message')
        self.assertIsNotNone(message.edited_at)

        self.client.force_login(self.bob)
        poll = self.client.get(
            reverse('chat_messages', args=[self.match.pk]),
            {'after_id': message.pk, 'changed_after': changed_after},
        )
        changed_message = next(
            item for item in poll.json()['changed_messages']
            if item['id'] == message.pk
        )
        self.assertEqual(changed_message['body'], 'Updated message')
        self.assertTrue(changed_message['edited'])

        self.client.force_login(self.alice)
        unsend_response = self.client.post(
            reverse('chat_message_action', args=[self.match.pk, message.pk]),
            {'action': 'unsend'},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(unsend_response.status_code, 200)
        self.assertEqual(unsend_response.json()['message']['body'], 'Message unsent')
        self.assertNotContains(
            unsend_response,
            'Updated message',
        )
        message.refresh_from_db()
        self.assertEqual(message.body, 'Updated message')
        self.assertIsNotNone(message.unsent_at)

        self.client.force_login(self.bob)
        unsent_poll = self.client.get(
            reverse('chat_messages', args=[self.match.pk]),
            {'after_id': message.pk, 'changed_after': changed_after},
        )
        self.assertNotContains(unsent_poll, 'Updated message')
        self.assertContains(unsent_poll, 'Message unsent')

    def test_message_pins_are_limited_and_delete_for_me_is_private(self):
        acknowledge_chat(self.alice, self.match)
        acknowledge_chat(self.bob, self.match)
        conversation = conversation_for(self.match)
        messages = [
            Message.objects.create(
                conversation=conversation,
                sender=self.bob,
                body=f'Pin candidate {index}',
            )
            for index in range(4)
        ]
        self.client.force_login(self.alice)
        for message in messages[:3]:
            response = self.client.post(
                reverse('chat_message_action', args=[self.match.pk, message.pk]),
                {'action': 'pin'},
                HTTP_ACCEPT='application/json',
            )
            self.assertEqual(response.status_code, 200)
        overflow = self.client.post(
            reverse('chat_message_action', args=[self.match.pk, messages[3].pk]),
            {'action': 'pin'},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(overflow.status_code, 409)
        self.assertEqual(MessagePin.objects.filter(conversation=conversation).count(), 3)

        hidden = self.client.post(
            reverse('chat_message_action', args=[self.match.pk, messages[0].pk]),
            {'action': 'delete_for_me'},
            HTTP_ACCEPT='application/json',
        )
        self.assertTrue(hidden.json()['deleted'])
        self.assertTrue(
            MessageHiddenFor.objects.filter(
                user=self.alice,
                message=messages[0],
            ).exists()
        )
        self.assertTrue(Message.objects.filter(pk=messages[0].pk).exists())
        self.assertNotContains(
            self.client.get(reverse('conversation', args=[self.match.pk])),
            'Pin candidate 0',
        )
        hidden_poll = self.client.get(
            reverse('chat_messages', args=[self.match.pk]),
            {'after_id': 0},
        )
        self.assertNotContains(hidden_poll, 'Pin candidate 0')

        self.client.force_login(self.bob)
        self.assertContains(
            self.client.get(reverse('conversation', args=[self.match.pk])),
            'Pin candidate 0',
        )
        live_poll = self.client.get(
            reverse('chat_messages', args=[self.match.pk]),
            {'after_id': 0, 'changed_after': (timezone.now() - timedelta(days=1)).isoformat()},
        )
        self.assertEqual(len(live_poll.json()['pinned_messages']), 3)

    def test_message_actions_check_ownership_access_and_csrf(self):
        acknowledge_chat(self.alice, self.match)
        message = Message.objects.create(
            conversation=conversation_for(self.match),
            sender=self.bob,
            body='Bob owns this message',
        )
        self.client.force_login(self.alice)
        forbidden = self.client.post(
            reverse('chat_message_action', args=[self.match.pk, message.pk]),
            {'action': 'edit', 'body': 'Alice cannot edit this'},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(forbidden.status_code, 403)

        old_message = Message.objects.create(
            conversation=conversation_for(self.match),
            sender=self.alice,
            body='Too old to edit',
        )
        Message.objects.filter(pk=old_message.pk).update(
            created_at=timezone.now() - timedelta(minutes=16),
        )
        expired_edit = self.client.post(
            reverse('chat_message_action', args=[self.match.pk, old_message.pk]),
            {'action': 'edit', 'body': 'Late edit'},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(expired_edit.status_code, 400)

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.bob)
        csrf_response = csrf_client.post(
            reverse('chat_message_action', args=[self.match.pk, message.pk]),
            {'action': 'unsend'},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(csrf_response.status_code, 403)

        self.client.force_login(self.outsider)
        not_found = self.client.post(
            reverse('chat_message_action', args=[self.match.pk, message.pk]),
            {'action': 'delete_for_me'},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(not_found.status_code, 404)

    def test_replies_are_stored_and_unavailable_quotes_cannot_be_replied_to(self):
        acknowledge_chat(self.alice, self.match)
        original = Message.objects.create(
            conversation=conversation_for(self.match),
            sender=self.bob,
            body='Original quoted text',
        )
        self.client.force_login(self.alice)
        response = self.client.post(
            reverse('send_message', args=[self.match.pk]),
            {'body': 'A reply', 'reply_to_id': original.pk},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(response.status_code, 201)
        reply = Message.objects.get(body='A reply')
        self.assertEqual(reply.reply_to_id, original.pk)
        self.assertEqual(response.json()['message']['reply_to']['body'], 'Original quoted text')
        self.assertContains(
            self.client.get(reverse('conversation', args=[self.match.pk])),
            'Original quoted text',
        )

        original.unsent_at = timezone.now()
        original.save(update_fields=['unsent_at', 'updated_at'])
        redacted_poll = self.client.get(
            reverse('chat_messages', args=[self.match.pk]),
            {
                'after_id': reply.pk,
                'changed_after': (timezone.now() - timedelta(minutes=1)).isoformat(),
            },
        )
        self.assertNotContains(redacted_poll, 'Original quoted text')
        self.assertContains(redacted_poll, 'Message unsent')

        MessageHiddenFor.objects.create(user=self.alice, message=original)
        unavailable = self.client.post(
            reverse('send_message', args=[self.match.pk]),
            {'body': 'Must not quote a hidden message', 'reply_to_id': original.pk},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(unavailable.status_code, 400)
        self.assertFalse(Message.objects.filter(body='Must not quote a hidden message').exists())

    def test_chat_acknowledgement_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.alice)
        response = client.post(
            reverse('conversation', args=[self.match.pk]),
            {'understand': 'on'},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            ChatAcknowledgement.objects.filter(
                conversation=conversation_for(self.match),
            ).exists()
        )

    def test_new_message_notifies_other_owner(self):
        self.client.force_login(self.alice)
        self.client.post(
            reverse('conversation', args=[self.match.pk]),
            {'understand': 'on'},
        )
        response = self.client.post(
            reverse('send_message', args=[self.match.pk]),
            {'body': 'Can you describe the backpack?'},
        )
        self.assertRedirects(response, reverse('conversation', args=[self.match.pk]))
        message = Message.objects.get(
            sender=self.alice,
            body='Can you describe the backpack?',
        )
        self.assertIsNone(message.read_at)
        notification = Notification.objects.get(
            recipient=self.bob,
            conversation=conversation_for(self.match),
            kind=Notification.Kind.NEW_MESSAGE,
        )
        self.assertIsNone(notification.match_id)
        self.assertEqual(notification.title, 'New message from alice')

        self.client.force_login(self.bob)
        notification_page = self.client.get(reverse('notifications'))
        self.assertContains(notification_page, 'New message from alice')
        self.assertContains(
            notification_page,
            f'href="{reverse("open_notification", args=[notification.pk])}"',
        )
        self.assertNotContains(notification_page, 'sent you a message about')
        self.assertContains(notification_page, '<time datetime=')
        opened = self.client.get(reverse('open_notification', args=[notification.pk]))
        self.assertRedirects(opened, reverse('conversation', args=[self.match.pk]))
        notification.refresh_from_db()
        self.assertIsNone(notification.read_at)

    def test_json_sends_reuse_pair_notification_and_update_its_time(self):
        acknowledge_chat(self.alice, self.match)
        conversation = conversation_for(self.match)
        original_message = Message.objects.create(
            conversation=conversation,
            sender=self.bob,
            body='Keep this existing message',
        )
        notification = Notification.objects.create(
            recipient=self.bob,
            match=self.match,
            conversation=conversation,
            kind=Notification.Kind.NEW_MESSAGE,
            title='New message from alice',
            body='Existing notification',
        )
        old_time = timezone.now() - timedelta(minutes=5)
        Notification.objects.filter(pk=notification.pk).update(created_at=old_time)

        self.client.force_login(self.alice)
        first_response = self.client.post(
            reverse('send_message', args=[self.match.pk]),
            {'body': 'First live message'},
            HTTP_ACCEPT='application/json',
        )

        self.assertEqual(first_response.status_code, 201)
        first_message_id = first_response.json()['message']['id']
        unread = Notification.objects.filter(
            recipient=self.bob,
            conversation=conversation,
            kind=Notification.Kind.NEW_MESSAGE,
            read_at__isnull=True,
        )
        self.assertEqual(unread.count(), 1)
        self.assertEqual(unread.get().pk, notification.pk)
        self.assertGreater(notification.created_at, old_time + timedelta(minutes=1))

        second_response = self.client.post(
            reverse('send_message', args=[self.match.pk]),
            {'body': 'Second live message'},
            HTTP_ACCEPT='application/json',
        )

        self.assertEqual(second_response.status_code, 201)
        self.assertGreater(
            second_response.json()['message']['id'],
            first_message_id,
        )
        notification.refresh_from_db()
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.bob,
                conversation=conversation,
                kind=Notification.Kind.NEW_MESSAGE,
                read_at__isnull=True,
            ).count(),
            1,
        )
        self.assertTrue(Message.objects.filter(pk=original_message.pk).exists())
        self.assertEqual(
            set(
                Message.objects.filter(conversation=conversation).values_list(
                    'body',
                    flat=True,
                )
            ),
            {
                'Keep this existing message',
                'First live message',
                'Second live message',
            },
        )

    def test_chat_message_poll_returns_new_messages_and_marks_read_only_when_visible(self):
        acknowledge_chat(self.alice, self.match)
        conversation = conversation_for(self.match)
        older_message = Message.objects.create(
            conversation=conversation,
            sender=self.bob,
            body='Already visible message',
        )
        self.client.force_login(self.alice)
        self.client.get(reverse('conversation', args=[self.match.pk]))
        new_message = Message.objects.create(
            conversation=conversation,
            sender=self.bob,
            body='New message from polling',
        )
        notification = Notification.objects.create(
            recipient=self.alice,
            match=self.match,
            conversation=conversation,
            kind=Notification.Kind.NEW_MESSAGE,
            title='New message from bob',
            body='A new message arrived.',
        )

        response = self.client.get(
            reverse('chat_messages', args=[self.match.pk]),
            {'after_id': older_message.pk},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item['id'] for item in response.json()['messages']],
            [new_message.pk],
        )
        new_message.refresh_from_db()
        notification.refresh_from_db()
        self.assertIsNone(new_message.read_at)
        self.assertIsNone(notification.read_at)
        visible_response = self.client.get(
            reverse('chat_messages', args=[self.match.pk]),
            {'after_id': new_message.pk, 'visible': '1'},
        )
        self.assertEqual(visible_response.json()['messages'], [])
        self.assertEqual(
            visible_response.json()['read_message_ids'],
            [],
        )
        new_message.refresh_from_db()
        notification.refresh_from_db()
        self.assertIsNotNone(new_message.read_at)
        self.assertIsNotNone(notification.read_at)
        self.assertEqual(
            self.client.get(
                reverse('chat_messages', args=[self.match.pk]),
                {'after_id': new_message.pk},
            ).json()['messages'],
            [],
        )

    def test_send_message_is_blocked_until_safety_acknowledgement(self):
        self.client.force_login(self.alice)
        self.client.post(
            reverse('send_message', args=[self.match.pk]),
            {'body': 'Must not be sent yet'},
        )
        self.assertEqual(
            self.client.post(
                reverse('send_message', args=[self.match.pk]),
                {'body': 'Must not be sent yet'},
                HTTP_ACCEPT='application/json',
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse('chat_messages', args=[self.match.pk]),
            ).status_code,
            403,
        )
        self.assertFalse(Message.objects.exists())

    def test_match_notifications_are_created_once_for_both_owners(self):
        create_match_notifications(self.match)
        create_match_notifications(self.match)
        notifications = Notification.objects.filter(
            match=self.match,
            kind=Notification.Kind.POTENTIAL_MATCH,
        )
        self.assertEqual(notifications.count(), 2)
        self.assertEqual(
            set(notifications.values_list('recipient_id', flat=True)),
            {self.alice.pk, self.bob.pk},
        )
        self.assertEqual(
            set(notifications.values_list('title', flat=True)),
            {'New match found: Backpack'},
        )

    def test_opening_notification_marks_it_read_and_opens_chat(self):
        notification = Notification.objects.create(
            recipient=self.alice,
            match=self.match,
            kind=Notification.Kind.POTENTIAL_MATCH,
            title='A possible match was found',
            body='Open the chat to verify it.',
        )
        self.client.force_login(self.alice)
        response = self.client.get(reverse('open_notification', args=[notification.pk]))
        self.assertRedirects(response, reverse('conversation', args=[self.match.pk]))
        notification.refresh_from_db()
        self.assertIsNotNone(notification.read_at)

    def test_navigation_shows_unread_notification_count(self):
        Notification.objects.create(
            recipient=self.alice,
            match=self.match,
            kind=Notification.Kind.POTENTIAL_MATCH,
            title='A possible match was found',
            body='Open the chat to verify it.',
        )
        self.client.force_login(self.alice)
        response = self.client.get(reverse('dashboard'))
        self.assertContains(response, 'nav-notification-count" aria-hidden="true">1</span>')
        self.assertContains(response, 'aria-label="1 new matches">1</span>')
        self.assertContains(response, 'aria-label="Open account menu"')
        self.assertContains(response, 'aria-label="Notifications, 1 unread"')
        self.assertContains(response, reverse('account_settings'), count=1)
        self.assertContains(response, reverse('notifications'), count=1)
        self.assertNotContains(response, 'class="nav-username"')
        chats = self.client.get(reverse('chats'))
        self.assertContains(chats, '<h1>alice</h1>')
        self.assertNotContains(chats, '<h1>Chats</h1>')
        self.assertNotContains(response, 'menu-bars')
        self.assertContains(response, 'method="post" action="/accounts/logout/"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_navigation_hides_account_menu_for_logged_out_users(self):
        response = self.client.get(reverse('home'))
        self.assertNotContains(response, 'class="account-menu"')
        self.assertNotContains(response, 'class="nav-actions"')
        self.assertNotContains(response, 'class="nav-username"')

    def test_incompatible_old_match_and_its_notifications_are_hidden_not_deleted(self):
        self.match.lost_report.item_name = 'laptop'
        self.match.lost_report.save(update_fields=['item_name'])
        self.match.found_report.item_name = 'mouse'
        self.match.found_report.item_type = Report.ItemType.MOUSE
        self.match.found_report.save(update_fields=['item_name', 'item_type'])
        chat = conversation_for(self.match)
        message = Message.objects.create(
            conversation=chat,
            sender=self.alice,
            body='Existing chat history',
        )
        notification = Notification.objects.create(
            recipient=self.alice,
            match=self.match,
            kind=Notification.Kind.NEW_MESSAGE,
            title='Old update',
            body='Old update body',
        )

        self.client.force_login(self.alice)
        self.assertNotContains(self.client.get(reverse('dashboard')), 'Open chat')
        self.assertNotContains(self.client.get(reverse('chats')), 'Backpack')
        self.assertNotContains(self.client.get(reverse('notifications')), 'Old update')
        from ai_matching.matching.pipeline import process_report_for_matches
        process_report_for_matches(self.match.lost_report)
        self.match.refresh_from_db()
        self.assertEqual(self.match.status, 'rejected')
        self.assertEqual(
            self.client.get(reverse('conversation', args=[self.match.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse('open_notification', args=[notification.pk])).status_code,
            404,
        )
        self.assertTrue(Conversation.objects.filter(pk=chat.pk).exists())
        self.assertTrue(Message.objects.filter(pk=message.pk).exists())
        self.assertTrue(Notification.objects.filter(pk=notification.pk).exists())

    def test_only_both_completion_confirmations_close_the_reports(self):
        verification = MatchVerification.objects.create(
            match=self.match,
            unique_mark='Small scratch inside',
            proof_of_ownership='Purchase receipt',
            status=MatchVerification.Status.NOT_VERIFIED,
            decided_by=self.bob,
        )
        for owner in (self.alice, self.bob):
            acknowledge_chat(owner, self.match)

        self.client.force_login(self.alice)
        first_confirmation = self.client.post(
            reverse('complete_return', args=[self.match.pk]),
            follow=True,
        )
        self.assertContains(first_confirmation, 'Return completed. Waiting for the other user.')
        self.assertContains(first_confirmation, 'Waiting for the other user')
        self.assertNotContains(first_confirmation, '>Return completed</button>')
        self.match.lost_report.refresh_from_db()
        self.match.found_report.refresh_from_db()
        self.assertEqual(self.match.lost_report.status, Report.Status.OPEN)
        self.assertEqual(self.match.found_report.status, Report.Status.OPEN)
        self.assertTrue(
            ReturnCompletion.objects.filter(match=self.match, user=self.alice).exists()
        )

        self.client.force_login(self.bob)
        final_confirmation = self.client.post(
            reverse('complete_return', args=[self.match.pk]),
            follow=True,
        )
        self.assertContains(final_confirmation, 'Item returned. Both reports have been closed.')
        self.assertContains(final_confirmation, 'Item returned')
        self.match.lost_report.refresh_from_db()
        self.match.found_report.refresh_from_db()
        self.assertEqual(self.match.lost_report.status, Report.Status.CLOSED)
        self.assertEqual(self.match.found_report.status, Report.Status.CLOSED)
        self.assertEqual(ReturnCompletion.objects.filter(match=self.match).count(), 2)
        verification.refresh_from_db()
        self.assertEqual(verification.status, MatchVerification.Status.NOT_VERIFIED)

    def test_return_requires_the_existing_chat_safety_acknowledgement(self):
        MatchVerification.objects.create(
            match=self.match,
            unique_mark='Small scratch inside',
            proof_of_ownership='Purchase receipt',
            status=MatchVerification.Status.NOT_VERIFIED,
            decided_by=self.bob,
        )
        self.client.force_login(self.alice)
        response = self.client.post(
            reverse('complete_return', args=[self.match.pk]),
            follow=True,
        )
        self.assertContains(response, 'Please read the chat safety note first.')
        self.assertFalse(ReturnCompletion.objects.filter(match=self.match).exists())
        self.match.lost_report.refresh_from_db()
        self.assertEqual(self.match.lost_report.status, Report.Status.OPEN)

        acknowledge_chat(self.alice, self.match)
        response = self.client.post(
            reverse('complete_return', args=[self.match.pk]),
            follow=True,
        )
        self.assertContains(response, 'Waiting for the other user')
        self.assertTrue(
            ReturnCompletion.objects.filter(match=self.match, user=self.alice).exists()
        )

    def test_return_completion_post_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.alice)
        response = client.post(reverse('complete_return', args=[self.match.pk]))
        self.assertEqual(response.status_code, 403)

    def test_report_cannot_be_closed_alone_while_a_match_is_active(self):
        self.client.force_login(self.alice)
        self.client.post(reverse('close_report', args=[self.match.lost_report_id]))
        self.match.lost_report.refresh_from_db()
        self.assertEqual(self.match.lost_report.status, Report.Status.OPEN)


class MergeUnreadMessageNotificationsMigrationTests(TransactionTestCase):
    migrate_from = ('reports', '0010_merge_unread_message_notifications')
    migrate_to = ('reports', '0012_contract_pair_conversations')

    def setUp(self):
        super().setUp()
        executor = MigrationExecutor(connection)
        executor.migrate([self.migrate_from])
        old_apps = executor.loader.project_state([self.migrate_from]).apps
        User = old_apps.get_model('auth', 'User')
        ReportModel = old_apps.get_model('reports', 'Report')
        PotentialMatchModel = old_apps.get_model('reports', 'PotentialMatch')
        NotificationModel = old_apps.get_model('reports', 'Notification')
        ConversationModel = old_apps.get_model('reports', 'Conversation')
        MessageModel = old_apps.get_model('reports', 'Message')
        AcknowledgementModel = old_apps.get_model(
            'reports',
            'ChatAcknowledgement',
        )
        ModerationReportModel = old_apps.get_model(
            'reports',
            'ChatModerationReport',
        )

        recipient = User.objects.create(username='migration-recipient')
        sender = User.objects.create(username='migration-sender')
        lost_report = ReportModel.objects.create(
            owner_id=recipient.pk,
            kind='lost',
            item_name='Bag',
            category='Bags',
            description='Lost bag',
        )
        found_report = ReportModel.objects.create(
            owner_id=sender.pk,
            kind='found',
            item_name='Bag',
            category='Bags',
            description='Found bag',
        )
        first_match = PotentialMatchModel.objects.create(
            lost_report_id=lost_report.pk,
            found_report_id=found_report.pk,
            similarity_score=.9,
        )
        second_lost_report = ReportModel.objects.create(
            owner_id=recipient.pk,
            kind='lost',
            item_name='Wallet',
            category='Accessories',
            description='Lost wallet',
        )
        second_found_report = ReportModel.objects.create(
            owner_id=sender.pk,
            kind='found',
            item_name='Wallet',
            category='Accessories',
            description='Found wallet',
        )
        second_match = PotentialMatchModel.objects.create(
            lost_report_id=second_lost_report.pk,
            found_report_id=second_found_report.pk,
            similarity_score=.85,
        )
        first_conversation = ConversationModel.objects.create(
            match_id=first_match.pk,
            hidden_for_lost_owner_at=None,
        )
        second_conversation = ConversationModel.objects.create(
            match_id=second_match.pk,
            hidden_for_lost_owner_at=None,
        )
        first_message = MessageModel.objects.create(
            conversation_id=first_conversation.pk,
            sender_id=sender.pk,
            body='First preserved message',
        )
        second_message = MessageModel.objects.create(
            conversation_id=second_conversation.pk,
            sender_id=recipient.pk,
            body='Second preserved message',
        )
        AcknowledgementModel.objects.create(
            user_id=recipient.pk,
            match_id=first_match.pk,
        )
        AcknowledgementModel.objects.create(
            user_id=recipient.pk,
            match_id=second_match.pk,
        )
        ModerationReportModel.objects.create(
            match_id=second_match.pk,
            reporter_id=recipient.pk,
            reported_user_id=sender.pk,
            kind='user_report',
            reason='Pair-level report',
        )
        first_notification = NotificationModel.objects.create(
            recipient_id=recipient.pk,
            match_id=first_match.pk,
            kind='new_message',
            title='New message from migration-sender',
            body='Notification from the first match',
        )
        latest_notification = NotificationModel.objects.create(
            recipient_id=recipient.pk,
            match_id=second_match.pk,
            kind='new_message',
            title='New message from migration-sender',
            body='Notification from the second match',
        )
        old_time = timezone.now() - timedelta(minutes=5)
        NotificationModel.objects.filter(pk=first_notification.pk).update(
            created_at=old_time,
        )
        NotificationModel.objects.filter(pk=latest_notification.pk).update(
            created_at=old_time + timedelta(minutes=1),
        )
        self.latest_id = latest_notification.pk
        self.message_ids = {first_message.pk, second_message.pk}
        self.duplicate_conversation_ids = {
            first_conversation.pk,
            second_conversation.pk,
        }

        MigrationExecutor(connection).migrate([self.migrate_to])

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_migration_merges_pair_chats_without_losing_messages(self):
        conversations = list(Conversation.objects.all())
        self.assertEqual(len(conversations), 1)
        conversation = conversations[0]
        self.assertLess(conversation.user_one_id, conversation.user_two_id)
        self.assertEqual(
            set(
                Message.objects.filter(conversation=conversation).values_list(
                    'pk',
                    flat=True,
                )
            ),
            self.message_ids,
        )
        self.assertEqual(
            Message.objects.filter(conversation=conversation).count(),
            2,
        )
        self.assertEqual(
            ChatAcknowledgement.objects.filter(
                conversation=conversation,
            ).count(),
            1,
        )
        self.assertEqual(
            ChatModerationReport.objects.get().conversation_id,
            conversation.pk,
        )

        unread_ids = list(
            Notification.objects.filter(
                kind=Notification.Kind.NEW_MESSAGE,
                read_at__isnull=True,
            ).values_list('pk', flat=True)
        )
        self.assertEqual(unread_ids, [self.latest_id])
        self.assertEqual(
            len(self.duplicate_conversation_ids.intersection({conversation.pk})),
            1,
        )
        self.assertEqual(Notification.objects.count(), 1)


class ReportItemTypeMigrationTests(TransactionTestCase):
    migrate_from = ('reports', '0013_messagehiddenfor_messagepin_message_edited_at_and_more')
    migrate_to = ('reports', '0014_report_item_type_and_private_details')

    def setUp(self):
        super().setUp()
        executor = MigrationExecutor(connection)
        executor.migrate([self.migrate_from])
        old_apps = executor.loader.project_state([self.migrate_from]).apps
        User = old_apps.get_model('auth', 'User')
        HistoricalReport = old_apps.get_model('reports', 'Report')
        owner = User.objects.create(username='item-type-migration-owner')
        known = HistoricalReport.objects.create(
            owner_id=owner.pk,
            kind='lost',
            item_name='Phone',
            category=' Phones ',
            description='Old phone report',
        )
        unknown = HistoricalReport.objects.create(
            owner_id=owner.pk,
            kind='found',
            item_name='Device',
            category='Electronics',
            description='Old unknown category',
        )
        self.report_ids = (known.pk, unknown.pk)
        MigrationExecutor(connection).migrate([self.migrate_to])

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_migration_maps_known_categories_and_preserves_old_values(self):
        known, unknown = [
            Report.objects.get(pk=report_id)
            for report_id in self.report_ids
        ]
        self.assertEqual(known.item_type, Report.ItemType.PHONES)
        self.assertEqual(known.legacy_category, ' Phones ')
        self.assertEqual(unknown.item_type, Report.ItemType.OTHER)
        self.assertEqual(unknown.legacy_category, 'Electronics')


class AccountSettingsTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            username='account-user',
            email='account@example.com',
            password='StrongPass123!',
        )
        self.other = User.objects.create_user(
            username='other-account',
            email='taken@example.com',
            password='StrongPass123!',
        )
        self.client.force_login(self.user)

    def test_account_link_is_available_and_profile_changes_need_current_password(self):
        dashboard = self.client.get(reverse('dashboard'))
        self.assertContains(dashboard, 'href="/account/">Account</a>')

        response = self.client.post(
            reverse('account_settings'),
            {
                'action': 'profile',
                'username': 'renamed-user',
                'email': 'new@example.com',
            },
        )
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.username, 'account-user')
        self.assertEqual(self.user.email, 'account@example.com')
        self.assertContains(response, 'Enter your current password')

    def test_profile_changes_validate_password_and_email_uniqueness(self):
        bad_password = self.client.post(
            reverse('account_settings'),
            {
                'action': 'profile',
                'username': 'renamed-user',
                'email': 'new@example.com',
                'current_password': 'incorrect',
            },
        )
        self.assertEqual(bad_password.status_code, 200)
        self.assertContains(bad_password, 'The current password is incorrect.')

        duplicate_email = self.client.post(
            reverse('account_settings'),
            {
                'action': 'profile',
                'username': 'account-user',
                'email': 'TAKEN@example.com',
                'current_password': 'StrongPass123!',
            },
        )
        self.assertEqual(duplicate_email.status_code, 200)
        self.assertContains(duplicate_email, 'An account with this email already exists.')
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'account@example.com')

        changed = self.client.post(
            reverse('account_settings'),
            {
                'action': 'profile',
                'username': 'renamed-user',
                'email': 'new@example.com',
                'current_password': 'StrongPass123!',
            },
        )
        self.assertRedirects(changed, reverse('account_settings'))
        self.user.refresh_from_db()
        self.assertEqual(self.user.username, 'renamed-user')
        self.assertEqual(self.user.email, 'new@example.com')

    def test_password_change_uses_django_form_and_keeps_user_logged_in(self):
        response = self.client.post(
            reverse('account_settings'),
            {
                'action': 'password',
                'old_password': 'StrongPass123!',
                'new_password1': 'NewStrongPass456!',
                'new_password2': 'NewStrongPass456!',
            },
        )
        self.assertRedirects(response, reverse('account_settings'))
        self.assertEqual(self.client.get(reverse('account_settings')).status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('NewStrongPass456!'))
        self.assertTrue(Client().login(
            username='account-user',
            password='NewStrongPass456!',
        ))
        self.assertFalse(Client().login(
            username='account-user',
            password='StrongPass123!',
        ))


class ProfileTests(TestCase):
    def setUp(self):
        self.media_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_dir.cleanup)
        media_settings = override_settings(MEDIA_ROOT=self.media_dir.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)

        User = get_user_model()
        self.user = User.objects.create_user(
            username='profile-owner',
            email='profile@example.com',
            password='StrongPass123!',
        )
        self.other = User.objects.create_user(
            username='another-user',
            email='another@example.com',
            password='StrongPass123!',
        )
        self.client.force_login(self.user)

    def make_photo(self, name='profile.png', image_format='PNG', size=(16, 16)):
        content = BytesIO()
        Image.new('RGB', size, color='blue').save(content, format=image_format)
        return SimpleUploadedFile(
            name,
            content.getvalue(),
            content_type='image/png' if image_format == 'PNG' else 'image/bmp',
        )

    def test_profile_requires_login_and_displays_owned_details(self):
        anonymous_client = Client()
        self.assertRedirects(
            anonymous_client.get(reverse('user_profile')),
            '/accounts/login/?next=/profile/',
        )
        self.assertRedirects(
            anonymous_client.get(reverse('profile_photo')),
            '/accounts/login/?next=/profile/photo/',
        )

        response = self.client.get(reverse('user_profile'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'profile-owner')
        self.assertContains(response, 'profile@example.com')
        self.assertContains(response, 'Not set')
        self.assertContains(response, 'profile-avatar-empty')
        self.assertContains(response, 'Add photo')
        self.assertContains(response, 'Save photo')
        self.assertContains(response, 'City or town')
        self.assertContains(response, 'id="profile-crop-canvas"')
        self.assertContains(response, 'id="profile-crop-zoom"')
        self.assertContains(response, 'Rotate 90 degrees')
        self.assertContains(response, 'Save crop')
        self.assertContains(response, 'static/profile-photo.js')

        place_response = self.client.post(
            reverse('user_profile'),
            {'action': 'save_place', 'place': 'Tirur'},
        )
        self.assertRedirects(place_response, reverse('user_profile'))
        self.assertEqual(Profile.objects.get(user=self.user).place, 'Tirur')

        self.client.force_login(self.other)
        other_response = self.client.get(reverse('user_profile'))
        self.assertContains(other_response, 'another-user')
        self.assertNotContains(other_response, 'profile-owner')

    def test_photo_upload_is_owner_only_and_can_be_removed(self):
        response = self.client.post(
            reverse('user_profile'),
            {'action': 'save_photo', 'photo': self.make_photo()},
        )
        self.assertRedirects(response, reverse('user_profile'))
        profile = Profile.objects.get(user=self.user)
        self.assertTrue(profile.photo)

        photo_response = self.client.get(reverse('profile_photo'))
        self.assertEqual(photo_response.status_code, 200)
        self.assertEqual(photo_response['Content-Type'], 'image/png')
        self.assertEqual(photo_response['Cache-Control'], 'private, no-store')
        self.assertTrue(b''.join(photo_response.streaming_content))

        menu_response = self.client.get(reverse('dashboard'))
        self.assertContains(menu_response, 'class="nav-profile-photo"')
        user_link = menu_response.content.index(b'>User</a>')
        account_link = menu_response.content.index(b'>Account</a>')
        sign_out = menu_response.content.index(b'>Sign out</button>')
        self.assertLess(user_link, account_link)
        self.assertLess(account_link, sign_out)
        profile_response = self.client.get(reverse('user_profile'))
        self.assertContains(profile_response, 'Change photo')
        self.assertContains(profile_response, 'Remove photo')

        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(reverse('profile_photo')).status_code,
            404,
        )

        self.client.force_login(self.user)
        photo_path = Path(profile.photo.path)
        removed = self.client.post(
            reverse('user_profile'),
            {'action': 'remove_photo'},
        )
        self.assertRedirects(removed, reverse('user_profile'))
        profile.refresh_from_db()
        self.assertFalse(profile.photo)
        self.assertFalse(photo_path.exists())
        self.assertEqual(self.client.get(reverse('profile_photo')).status_code, 404)

    def test_profile_photo_rejects_images_over_two_megabytes(self):
        upload = self.make_photo(
            'large.bmp',
            image_format='BMP',
            size=(1024, 1024),
        )
        self.assertGreater(upload.size, 2 * 1024 * 1024)
        response = self.client.post(
            reverse('user_profile'),
            {'action': 'save_photo', 'photo': upload},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Profile photos must be 2 MB or smaller.')
        self.assertFalse(Profile.objects.get(user=self.user).photo)


class MatchNotificationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        alice = User.objects.create_user(username='alice', password='StrongPass123!')
        bob = User.objects.create_user(username='bob', password='StrongPass123!')
        self.lost = Report.objects.create(
            owner=alice,
            kind='lost',
            item_name='Wallet',
            category='Accessories',
            description='Brown wallet',
        )
        Report.objects.create(
            owner=bob,
            kind='found',
            item_name='Wallet',
            category='Accessories',
            description='Brown wallet found',
        )

    @patch('ai_matching.matching.pipeline.compare_report_data')
    @patch('ai_matching.matching.pipeline.ensure_embeddings', return_value=([1], []))
    def test_pipeline_notifies_both_owners_only_when_match_is_new(self, _embeddings, compare):
        compare.return_value = {
            'status': 'potential_match',
            'final_score': .9,
            'individual_scores': {},
            'matched_details': [],
            'conflicting_details': [],
            'missing_details': [],
            'warnings': [],
        }
        from ai_matching.matching.pipeline import process_report_for_matches

        process_report_for_matches(self.lost)
        process_report_for_matches(self.lost)

        self.assertEqual(PotentialMatch.objects.count(), 1)
        match = PotentialMatch.objects.get()
        self.assertEqual(
            Notification.objects.filter(
                match=match,
                kind=Notification.Kind.POTENTIAL_MATCH,
            ).count(),
            2,
        )


class ItemNameMatchingTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.alice = User.objects.create_user(username='name-alice', password='StrongPass123!')
        self.bob = User.objects.create_user(username='name-bob', password='StrongPass123!')

    def test_item_names_match_exact_types_with_spacing_plurals_and_synonyms(self):
        self.assertTrue(item_names_match('   Gold   chain ', 'gold necklace'))
        self.assertTrue(item_names_match('Wallets', ' wallet '))
        self.assertTrue(item_names_match('mobile', 'PHONE'))
        self.assertFalse(item_names_match('phone', 'headphones'))

    def test_other_item_type_falls_back_to_the_existing_name_rule(self):
        from .item_names import item_types_match

        other = SimpleNamespace(item_type='Other', item_name='Wallet')
        phone = SimpleNamespace(item_type='Phones', item_name='wallet')
        laptop = SimpleNamespace(item_type='Laptops', item_name='Laptop')
        self.assertTrue(item_types_match(other, phone))
        self.assertFalse(item_types_match(other, laptop))

    @patch('ai_matching.matching.matching_engine.cosine_similarity', return_value=.8)
    @patch(
        'ai_matching.matching.matching_engine.compare_locations',
        return_value={'score': .8, 'matched': [], 'conflicts': [], 'missing': []},
    )
    def test_same_item_type_can_match_different_item_names(self, _location, _cosine):
        lost = Report.objects.create(
            owner=self.alice,
            kind=Report.Kind.LOST,
            item_name='Black ThinkPad',
            item_type=Report.ItemType.LAPTOPS,
            description='Laptop',
        )
        found = Report.objects.create(
            owner=self.bob,
            kind=Report.Kind.FOUND,
            item_name='Silver Dell',
            item_type=Report.ItemType.LAPTOPS,
            description='Laptop found',
        )
        from ai_matching.matching.matching_engine import compare_report_data

        result = compare_report_data(
            lost,
            found,
            lost_text_vector=[1],
            found_text_vector=[1],
            lost_image_vectors=[[1]],
            found_image_vectors=[[1]],
        )
        self.assertEqual(result['status'], 'potential_match')
        self.assertEqual(result['final_score'], .8)

    def test_different_known_item_types_do_not_match_even_when_names_match(self):
        lost = Report.objects.create(
            owner=self.alice,
            kind=Report.Kind.LOST,
            item_name='Personal item',
            item_type=Report.ItemType.LAPTOPS,
            description='Laptop',
        )
        found = Report.objects.create(
            owner=self.bob,
            kind=Report.Kind.FOUND,
            item_name='Personal item',
            item_type=Report.ItemType.MOUSE,
            description='Mouse',
        )
        from ai_matching.matching.matching_engine import compare_report_data

        result = compare_report_data(lost, found)
        self.assertEqual(result['status'], 'item_type_mismatch')

    @patch('ai_matching.matching.matching_engine.cosine_similarity', return_value=.8)
    @patch(
        'ai_matching.matching.matching_engine.compare_locations',
        return_value={'score': .8, 'matched': [], 'conflicts': [], 'missing': []},
    )
    def test_serial_similarity_boosts_score_and_conflicting_serial_halves_it(
        self,
        _location,
        _cosine,
    ):
        lost = Report.objects.create(
            owner=self.alice,
            kind=Report.Kind.LOST,
            item_name='Phone',
            item_type=Report.ItemType.PHONES,
            description='Phone',
            serial_number='AB-123',
        )
        found = Report.objects.create(
            owner=self.bob,
            kind=Report.Kind.FOUND,
            item_name='Mobile device',
            item_type=Report.ItemType.PHONES,
            description='Phone found',
            serial_number='ab 123',
        )
        from ai_matching.matching.matching_engine import compare_report_data

        same_serial_result = compare_report_data(
            lost,
            found,
            [1],
            [1],
            [[1]],
            [[1]],
        )
        self.assertEqual(same_serial_result['final_score'], .95)
        self.assertEqual(same_serial_result['status'], 'potential_match')
        self.assertNotIn('serial', same_serial_result['individual_scores'])
        self.assertNotIn('AB-123', str(same_serial_result))

        found.serial_number = 'different-456'
        different_serial_result = compare_report_data(
            lost,
            found,
            [1],
            [1],
            [[1]],
            [[1]],
        )
        self.assertEqual(different_serial_result['final_score'], .4)
        self.assertEqual(different_serial_result['status'], 'insufficient_information')
        self.assertNotIn('different-456', str(different_serial_result))

    def test_found_date_more_than_one_day_before_lost_date_is_ineligible(self):
        today = timezone.localdate()
        lost = Report.objects.create(
            owner=self.alice,
            kind=Report.Kind.LOST,
            item_name='Phone',
            item_type=Report.ItemType.PHONES,
            description='Phone',
            event_date=today,
        )
        found = Report.objects.create(
            owner=self.bob,
            kind=Report.Kind.FOUND,
            item_name='Phone',
            item_type=Report.ItemType.PHONES,
            description='Phone found',
            event_date=today - timedelta(days=2),
        )
        from ai_matching.matching.matching_engine import compare_report_data

        result = compare_report_data(lost, found)
        self.assertEqual(result['status'], 'event_date_mismatch')

        found.event_date = today - timedelta(days=1)
        self.assertNotEqual(
            compare_report_data(lost, found)['status'],
            'event_date_mismatch',
        )

    def test_embedding_text_includes_unique_marks_but_not_serial_number(self):
        from ai_matching.matching.embedding_service import report_text

        report = SimpleNamespace(
            item_name='Phone',
            item_type=Report.ItemType.PHONES,
            description='Black phone',
            colour='Black',
            brand='Example',
            unique_marks='Scratch near camera',
            serial_number='SERIAL_PRIVATE',
        )
        content = report_text(report)
        self.assertIn('Scratch near camera', content)
        self.assertNotIn('SERIAL_PRIVATE', content)

    @patch('ai_matching.matching.matching_engine.cosine_similarity')
    @patch('ai_matching.matching.matching_engine.compare_locations')
    def test_item_name_mismatch_returns_before_any_scoring(self, compare_locations, cosine):
        lost = Report.objects.create(
            owner=self.alice,
            kind='lost',
            item_name='laptop',
            category='Electronics',
            description='Laptop',
        )
        found = Report.objects.create(
            owner=self.bob,
            kind='found',
            item_name='mouse',
            category='Electronics',
            description='Mouse',
        )
        from ai_matching.matching.matching_engine import compare_report_data
        result = compare_report_data(
            lost,
            found,
            lost_text_vector=[1],
            found_text_vector=[1],
            lost_image_vectors=[[1]],
            found_image_vectors=[[1]],
        )
        self.assertEqual(result['status'], 'item_type_mismatch')
        self.assertEqual(result['individual_scores'], {})
        compare_locations.assert_not_called()
        cosine.assert_not_called()

    def test_laptop_and_mouse_do_not_match_or_create_a_notification(self):
        lost = Report.objects.create(
            owner=self.alice,
            kind='lost',
            item_name='laptop',
            category='Electronics',
            description='Laptop',
        )
        Report.objects.create(
            owner=self.bob,
            kind='found',
            item_name='mouse',
            category='Electronics',
            description='Mouse',
        )
        with patch('ai_matching.matching.pipeline.ensure_embeddings') as embeddings:
            from ai_matching.matching.pipeline import process_report_for_matches
            process_report_for_matches(lost)
        embeddings.assert_not_called()
        self.assertFalse(PotentialMatch.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def test_rejected_pair_stays_rejected_after_reprocessing(self):
        lost = Report.objects.create(
            owner=self.alice,
            kind='lost',
            item_name='laptop',
            category='Electronics',
            description='Laptop',
        )
        found = Report.objects.create(
            owner=self.bob,
            kind='found',
            item_name='mouse',
            category='Electronics',
            description='Mouse',
        )
        match = PotentialMatch.objects.create(
            lost_report=lost,
            found_report=found,
            similarity_score=.9,
        )
        from ai_matching.matching.pipeline import process_report_for_matches

        process_report_for_matches(lost)
        match.refresh_from_db()
        self.assertEqual(match.status, 'rejected')

        found.item_name = 'laptop'
        found.save(update_fields=['item_name'])
        with patch('ai_matching.matching.pipeline.ensure_embeddings') as embeddings:
            with patch('ai_matching.matching.pipeline.compare_report_data') as compare:
                process_report_for_matches(lost)
        match.refresh_from_db()
        self.assertEqual(match.status, 'rejected')
        embeddings.assert_not_called()
        compare.assert_not_called()

    @patch('reports.management.commands.reprocess_matching.process_report_for_matches')
    def test_reprocess_command_rejects_legacy_mismatches(self, process_report):
        lost = Report.objects.create(
            owner=self.alice,
            kind='lost',
            item_name='laptop',
            category='Electronics',
            description='Laptop',
        )
        found = Report.objects.create(
            owner=self.bob,
            kind='found',
            item_name='mouse',
            category='Electronics',
            description='Mouse',
        )
        match = PotentialMatch.objects.create(
            lost_report=lost,
            found_report=found,
            similarity_score=.9,
        )

        output = StringIO()
        call_command('reprocess_matching', stdout=output)
        match.refresh_from_db()
        self.assertEqual(match.status, 'rejected')
        self.assertIn(f'Rejected match {match.pk}: lost', output.getvalue())
        process_report.assert_called()

    @patch('ai_matching.matching.pipeline.compare_report_data')
    @patch('ai_matching.matching.pipeline.ensure_embeddings', return_value=([1], []))
    def test_gold_chain_and_gold_necklace_can_become_a_match(self, _embeddings, compare):
        lost = Report.objects.create(
            owner=self.alice,
            kind='lost',
            item_name='gold chain',
            category='Jewellery',
            description='Gold chain',
        )
        Report.objects.create(
            owner=self.bob,
            kind='found',
            item_name='gold necklace',
            category='Jewellery',
            description='Gold necklace',
        )
        compare.return_value = {
            'status': 'potential_match',
            'final_score': .9,
            'individual_scores': {},
            'matched_details': [],
            'conflicting_details': [],
            'missing_details': [],
            'warnings': [],
        }
        from ai_matching.matching.pipeline import process_report_for_matches
        process_report_for_matches(lost)
        self.assertEqual(PotentialMatch.objects.count(), 1)

    def test_gold_chain_and_hat_do_not_match(self):
        self.assertFalse(item_names_match('gold chain', 'hat'))
