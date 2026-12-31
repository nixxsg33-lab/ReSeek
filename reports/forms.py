from zoneinfo import ZoneInfo

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.utils import timezone

from .models import Profile, Report


ITEM_TYPE_SUGGESTIONS = tuple(
    value for value, _ in Report.ItemType.choices
)

SERIAL_ITEM_TYPES = {
    Report.ItemType.PHONES,
    Report.ItemType.LAPTOPS,
    Report.ItemType.TABLETS,
    Report.ItemType.CAMERAS,
}


def india_today():
    return timezone.localdate(timezone=ZoneInfo('Asia/Kolkata'))


class AccountSettingsForm(forms.ModelForm):
    email = forms.EmailField(required=True)
    current_password = forms.CharField(
        required=False,
        label='Current password',
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}),
        help_text='Required only when changing your username or email.',
    )

    class Meta:
        model = get_user_model()
        fields = ('username', 'email')

    def clean_email(self):
        email = self.cleaned_data['email']
        users = get_user_model().objects.filter(email__iexact=email)
        if self.instance.pk:
            users = users.exclude(pk=self.instance.pk)
        if users.exists():
            raise forms.ValidationError('An account with this email already exists.')
        return email

    def clean(self):
        cleaned_data = super().clean()
        username = cleaned_data.get('username')
        email = cleaned_data.get('email')
        changed = (
            username != self.instance.username
            or email != self.instance.email
        )
        current_password = cleaned_data.get('current_password')
        if changed and not current_password:
            self.add_error('current_password', 'Enter your current password to change your username or email.')
        elif changed and not self.instance.check_password(current_password):
            self.add_error('current_password', 'The current password is incorrect.')
        return cleaned_data


class ProfilePhotoForm(forms.ModelForm):
    class Meta:
        model = Profile
        fields = ('photo',)
        widgets = {
            'photo': forms.FileInput(attrs={
                'accept': 'image/*',
                'class': 'profile-file-input',
            }),
        }

    def clean_photo(self):
        photo = self.cleaned_data.get('photo')
        if photo and photo.size > 2 * 1024 * 1024:
            raise forms.ValidationError('Profile photos must be 2 MB or smaller.')
        return photo


class ProfilePlaceForm(forms.ModelForm):
    class Meta:
        model = Profile
        fields = ('place',)
        widgets = {
            'place': forms.TextInput(attrs={'placeholder': 'City or town'}),
        }


class RegistrationForm(UserCreationForm):
    email = forms.EmailField(required=True)
    accepted_safety = forms.BooleanField(
        required=True,
        label='I have read the Disclaimer and Safety tips',
    )

    class Meta(UserCreationForm.Meta):
        model = get_user_model()
        fields = ('username', 'email')

    def clean_email(self):
        email = self.cleaned_data['email']
        if get_user_model().objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('An account with this email already exists.')
        return email

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name != 'accepted_safety':
                field.widget.attrs.setdefault(
                    'placeholder',
                    {
                        'username': 'Choose a username',
                        'email': 'you@example.com',
                    }.get(name, 'Enter a password'),
                )


class ReportForm(forms.ModelForm):
    item_type = forms.CharField(
        label='Item type',
        widget=forms.TextInput(attrs={
            'placeholder': 'Choose an item type',
            'list': 'report-item-type-suggestions',
        }),
    )

    class Meta:
        model = Report
        fields = [
            'kind',
            'item_type',
            'item_name',
            'colour',
            'brand',
            'description',
            'event_date',
            'event_time',
            'date_is_approximate',
            'serial_number',
            'unique_marks',
            'country',
            'state',
            'district',
            'city',
            'area',
            'landmark',
            'additional_location_details',
        ]
        widgets = {
            'item_name': forms.TextInput(attrs={'placeholder': 'Black leather wallet'}),
            'colour': forms.TextInput(attrs={'placeholder': 'Black'}),
            'brand': forms.TextInput(attrs={'placeholder': 'Fossil (optional)'}),
            'description': forms.Textarea(attrs={
                'rows': 4,
                'placeholder': 'Describe the item and its identifying details.',
            }),
            'event_date': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'event_time': forms.TimeInput(attrs={'type': 'time'}),
            'serial_number': forms.TextInput(attrs={
                'placeholder': 'Serial number or IMEI (optional)',
            }),
            'unique_marks': forms.Textarea(attrs={
                'rows': 3,
                'placeholder': 'Describe private identifying marks (optional).',
            }),
            'additional_location_details': forms.Textarea(attrs={'rows': 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.item_type_suggestions = ITEM_TYPE_SUGGESTIONS
        self.fields['country'].initial = 'India'
        self.fields['kind'].label = 'Report type'
        self.fields['kind'].help_text = 'Choose Lost if you lost the item, or Found if you found it.'
        self.fields['event_date'].required = True
        self.fields['event_date'].widget.attrs['max'] = india_today().isoformat()
        self.fields['state'].required = True
        self.fields['district'].required = True
        self.fields['event_time'].label = 'Time'
        self.fields['city'].label = 'Town'
        self.fields['serial_number'].label = 'Serial / IMEI'
        self.fields['unique_marks'].label = 'Unique marks'
        self.fields['date_is_approximate'].label = 'The event date is approximate'

    def clean_item_type(self):
        item_type = self.cleaned_data['item_type'].strip().casefold()
        known_types = {
            value.casefold(): value
            for value in ITEM_TYPE_SUGGESTIONS
        }
        if item_type not in known_types:
            raise forms.ValidationError('Choose an item type from the suggestions.')
        return known_types[item_type]

    def clean_event_date(self):
        event_date = self.cleaned_data['event_date']
        if event_date > india_today():
            raise forms.ValidationError('The event date cannot be in the future.')
        return event_date

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('item_type') not in SERIAL_ITEM_TYPES:
            cleaned_data['serial_number'] = ''
        return cleaned_data


class PhotoForm(forms.Form):
    image = forms.ImageField(required=False)

    def clean_image(self):
        image = self.cleaned_data.get('image')
        if image and image.size > 5 * 1024 * 1024:
            raise forms.ValidationError('Each photo must be at most 5 MB.')
        return image


class ReactivatingLoginForm(AuthenticationForm):
    """Signing in reactivates an account that its owner deactivated."""

    def clean(self):
        User = get_user_model()
        user = User.objects.filter(
            username=self.cleaned_data.get('username'),
            is_active=False,
            profile__self_deactivated=True,
        ).first()
        if user and user.check_password(self.cleaned_data.get('password') or ''):
            user.is_active = True
            user.save(update_fields=['is_active'])
            profile = user.profile
            user.reports.filter(
                pk__in=profile.closed_on_deactivation,
                status=Report.Status.CLOSED,
            ).update(status=Report.Status.OPEN)
            profile.self_deactivated = False
            profile.closed_on_deactivation = []
            profile.save(update_fields=['self_deactivated', 'closed_on_deactivation'])
        return super().clean()
