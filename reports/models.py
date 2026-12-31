from django.conf import settings
from django.db import models
from django.utils import timezone


class Profile(models.Model):
    self_deactivated = models.BooleanField(default=False)
    closed_on_deactivation = models.JSONField(default=list, blank=True)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='profile',
    )
    photo = models.ImageField(upload_to='profiles/%Y/%m/', blank=True)
    place = models.CharField(max_length=120, blank=True)

    def __str__(self):
        return f'{self.user} profile'


class Report(models.Model):
    class ItemType(models.TextChoices):
        PHONES = 'Phones', 'Phones'
        WATCHES = 'Watches', 'Watches'
        WALLETS = 'Wallets', 'Wallets'
        BAGS = 'Bags', 'Bags'
        KEYS = 'Keys', 'Keys'
        LAPTOPS = 'Laptops', 'Laptops'
        TABLETS = 'Tablets', 'Tablets'
        EARPHONES = 'Earphones', 'Earphones'
        CHARGERS = 'Chargers', 'Chargers'
        COMPUTER_ACCESSORIES = 'Computer accessories', 'Computer accessories'
        CAMERAS = 'Cameras', 'Cameras'
        JEWELLERY = 'Jewellery', 'Jewellery'
        GLASSES = 'Glasses', 'Glasses'
        ID_CARDS = 'ID cards', 'ID cards'
        DOCUMENTS = 'Documents', 'Documents'
        BANK_CARDS = 'Bank cards', 'Bank cards'
        BOOKS = 'Books', 'Books'
        CLOTHING = 'Clothing', 'Clothing'
        SHOES = 'Shoes', 'Shoes'
        UMBRELLAS = 'Umbrellas', 'Umbrellas'
        BOTTLES = 'Bottles', 'Bottles'
        TOYS = 'Toys', 'Toys'
        SPORTS_ITEMS = 'Sports items', 'Sports items'
        VEHICLES = 'Vehicles', 'Vehicles'
        PETS = 'Pets', 'Pets'
        MOUSE = 'Mouse', 'Mouse'
        KEYBOARD = 'Keyboard', 'Keyboard'
        MONITOR = 'Monitor', 'Monitor'
        OTHER = 'Other', 'Other'

    class Kind(models.TextChoices):
        LOST = 'lost', 'Lost'
        FOUND = 'found', 'Found'
    class Status(models.TextChoices):
        OPEN = 'open', 'Open'
        RETURNED = 'returned', 'Returned'
        CLOSED = 'closed', 'Closed'

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='reports')
    kind = models.CharField(max_length=5, choices=Kind.choices)
    item_name = models.CharField(max_length=120)
    item_type = models.CharField(
        max_length=80,
        choices=ItemType.choices,
        default=ItemType.OTHER,
    )
    legacy_category = models.CharField(max_length=80, blank=True, default='')
    description = models.TextField()
    colour = models.CharField(max_length=60, blank=True)
    brand = models.CharField(max_length=80, blank=True)
    event_date = models.DateField(null=True, blank=True)
    event_time = models.TimeField(null=True, blank=True)
    serial_number = models.CharField(max_length=120, blank=True)
    unique_marks = models.TextField(blank=True)
    date_is_approximate = models.BooleanField(default=False)
    country = models.CharField(max_length=80, default='India', blank=True)
    state = models.CharField(max_length=100, blank=True)
    district = models.CharField(max_length=100, blank=True)
    city = models.CharField(max_length=100, blank=True)
    area = models.CharField(max_length=120, blank=True)
    landmark = models.CharField(max_length=160, blank=True)
    additional_location_details = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['kind', 'status', 'item_type'])]

    @property
    def location_data(self):
        return {k: getattr(self, k) for k in ('country','state','district','city','area','landmark')}

    @property
    def category(self):
        return self.item_type

    @category.setter
    def category(self, value):
        known_types = {
            item_type.casefold(): item_type
            for item_type, _ in self.ItemType.choices
        }
        self.item_type = known_types.get(
            str(value or '').strip().casefold(),
            self.ItemType.OTHER,
        )

    def __str__(self):
        return f'{self.kind}: {self.item_name}'

class ReportPhoto(models.Model):
    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name='photos')
    image = models.ImageField(upload_to='reports/%Y/%m/')
    uploaded_at = models.DateTimeField(auto_now_add=True)

class ReportEmbedding(models.Model):
    class Modality(models.TextChoices):
        TEXT = 'text', 'Text'
        IMAGE = 'image', 'Image'
    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name='embeddings')
    photo = models.ForeignKey(ReportPhoto, null=True, blank=True, on_delete=models.CASCADE, related_name='embeddings')
    modality = models.CharField(max_length=10, choices=Modality.choices)
    model_name = models.CharField(max_length=100)
    vector = models.JSONField()
    content_hash = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['report','photo','modality','model_name'], name='uniq_report_embedding_source')]
        indexes = [models.Index(fields=['report','modality'])]


class GeminiEmbeddingCall(models.Model):
    class Modality(models.TextChoices):
        TEXT = 'text', 'Text'
        IMAGE = 'image', 'Image'

    report = models.ForeignKey(
        Report,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='gemini_embedding_calls',
    )
    modality = models.CharField(max_length=10, choices=Modality.choices)
    succeeded = models.BooleanField()
    token_count = models.PositiveIntegerField(null=True, blank=True)
    called_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-called_at']


class PotentialMatch(models.Model):
    lost_report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name='lost_matches')
    found_report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name='found_matches')
    similarity_score = models.FloatField()
    individual_scores = models.JSONField(default=dict)
    matched_details = models.JSONField(default=list)
    conflicting_details = models.JSONField(default=list)
    missing_details = models.JSONField(default=list)
    warnings = models.JSONField(default=list)
    status = models.CharField(max_length=32, default='potential_match')
    algorithm_version = models.CharField(max_length=32, default='1.0')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['lost_report','found_report'], name='uniq_lost_found_pair')]
        ordering = ['-similarity_score','-created_at']

    def __str__(self):
        return f'{self.lost_report_id} ↔ {self.found_report_id} ({self.similarity_score:.3f})'


class Notification(models.Model):
    class Kind(models.TextChoices):
        POTENTIAL_MATCH = 'potential_match', 'Potential match'
        NEW_MESSAGE = 'new_message', 'New message'
        REPORT_UPDATED = 'report_updated', 'Report details updated'

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reseek_notifications',
    )
    kind = models.CharField(max_length=32, choices=Kind.choices)
    title = models.CharField(max_length=160)
    body = models.CharField(max_length=500)
    match = models.ForeignKey(
        PotentialMatch,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='notifications',
    )
    conversation = models.ForeignKey(
        'Conversation',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='notifications',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['recipient', 'match'],
                condition=models.Q(kind='potential_match'),
                name='uniq_potential_match_notif',
            ),
            models.UniqueConstraint(
                fields=['recipient', 'conversation'],
                condition=models.Q(
                    kind='new_message',
                    read_at__isnull=True,
                ),
                name='uniq_unread_message_notif_per_pair',
            ),
        ]
        indexes = [
            models.Index(
                fields=['recipient', 'read_at', 'created_at'],
                name='reports_notif_user_read_idx',
            ),
        ]


class Conversation(models.Model):
    user_one = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reseek_conversations_as_user_one',
    )
    user_two = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reseek_conversations_as_user_two',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    hidden_for_user_one_at = models.DateTimeField(null=True, blank=True)
    hidden_for_user_two_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['user_one', 'user_two'],
                name='uniq_reseek_conversation_user_pair',
            ),
        ]


class UserBlock(models.Model):
    blocker = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reseek_blocks_made',
    )
    blocked = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reseek_blocks_received',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['blocker', 'blocked'],
                name='uniq_reseek_user_block',
            ),
            models.CheckConstraint(
                condition=~models.Q(blocker=models.F('blocked')),
                name='reseek_no_self_block',
            ),
        ]


class ChatModerationReport(models.Model):
    class Kind(models.TextChoices):
        SPAM = 'spam', 'Flag as spam'
        USER_REPORT = 'user_report', 'Report user'

    class Status(models.TextChoices):
        OPEN = 'open', 'Open'
        REVIEWING = 'reviewing', 'Reviewing'
        RESOLVED = 'resolved', 'Resolved'
        DISMISSED = 'dismissed', 'Dismissed'

    match = models.ForeignKey(
        PotentialMatch,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='moderation_reports',
    )
    conversation = models.ForeignKey(
        Conversation,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='moderation_reports',
    )
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reseek_moderation_reports_made',
    )
    reported_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reseek_moderation_reports_received',
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    reason = models.TextField(max_length=1000, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.OPEN,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']


class Message(models.Model):
    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        related_name='messages',
    )
    reply_to = models.ForeignKey(
        'self',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='replies',
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reseek_messages',
    )
    body = models.TextField(max_length=4000)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)
    edited_at = models.DateTimeField(null=True, blank=True)
    unsent_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['created_at']
        indexes = [
            models.Index(
                fields=['conversation', 'created_at'],
                name='reports_msg_conv_created_idx',
            ),
            models.Index(
                fields=['conversation', 'updated_at'],
                name='reports_msg_conv_updated_idx',
            ),
        ]


class MessagePin(models.Model):
    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        related_name='pinned_messages',
    )
    message = models.OneToOneField(
        Message,
        on_delete=models.CASCADE,
        related_name='pin',
    )
    pinned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['pinned_at', 'pk']


class MessageHiddenFor(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reseek_hidden_messages',
    )
    message = models.ForeignKey(
        Message,
        on_delete=models.CASCADE,
        related_name='hidden_for',
    )
    hidden_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'message'],
                name='uniq_user_hidden_message',
            ),
        ]


class ChatAcknowledgement(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reseek_chat_acknowledgements',
    )
    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        related_name='acknowledgements',
    )
    acknowledged_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'conversation'],
                name='uniq_user_conversation_chat_ack',
            ),
        ]


class MatchVerification(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        VERIFIED = 'verified', 'Verified'
        NOT_VERIFIED = 'not_verified', 'Not verified'

    match = models.OneToOneField(
        PotentialMatch,
        on_delete=models.CASCADE,
        related_name='verification',
    )
    unique_mark = models.TextField(max_length=2000)
    proof_of_ownership = models.TextField(max_length=2000)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='reseek_verification_decisions',
    )
    updated_at = models.DateTimeField(auto_now=True)


class ReturnCompletion(models.Model):
    match = models.ForeignKey(
        PotentialMatch,
        on_delete=models.CASCADE,
        related_name='return_completions',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reseek_return_completions',
    )
    completed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['match', 'user'],
                name='uniq_match_user_return_completion',
            ),
        ]
