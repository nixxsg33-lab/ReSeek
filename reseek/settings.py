from pathlib import Path
import os
from urllib.parse import parse_qs, unquote, urlparse
from dotenv import load_dotenv
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')
ON_VERCEL = bool(os.getenv('VERCEL'))
# Debug is off on Vercel unless DJANGO_DEBUG says otherwise.
DEBUG = os.getenv('DJANGO_DEBUG', 'false' if ON_VERCEL else 'true').lower() == 'true'
SECRET_KEY = os.getenv('DJANGO_SECRET_KEY', 'dev-only-replace-before-deployment')
if not DEBUG and SECRET_KEY == 'dev-only-replace-before-deployment':
    raise ImproperlyConfigured('Set DJANGO_SECRET_KEY in production')
ALLOWED_HOSTS = os.getenv('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',')
CSRF_TRUSTED_ORIGINS = ['https://*.devtunnels.ms']
if ON_VERCEL:
    ALLOWED_HOSTS.append('.vercel.app')
    CSRF_TRUSTED_ORIGINS.append('https://*.vercel.app')
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
INSTALLED_APPS = [
    'django.contrib.admin', 'django.contrib.auth', 'django.contrib.contenttypes',
    'django.contrib.sessions', 'django.contrib.messages', 'django.contrib.staticfiles', 'reports',
]
MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware', 'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware', 'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware', 'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]
ROOT_URLCONF = 'reseek.urls'
TEMPLATES = [{'BACKEND':'django.template.backends.django.DjangoTemplates', 'DIRS':[BASE_DIR / 'templates'],
    'APP_DIRS':True, 'OPTIONS':{'context_processors':[
    'django.template.context_processors.request','django.contrib.auth.context_processors.auth',
    'django.contrib.messages.context_processors.messages',
    'reports.context_processors.unread_notification_count']}}]
WSGI_APPLICATION = 'reseek.wsgi.application'
DATABASE_URL = os.getenv('DATABASE_URL', '')
if DATABASE_URL:
    # Online database (Neon).
    url = urlparse(DATABASE_URL)
    DATABASES = {'default': {'ENGINE': 'django.db.backends.postgresql',
        'NAME': url.path.lstrip('/'), 'USER': unquote(url.username or ''),
        'PASSWORD': unquote(url.password or ''), 'HOST': url.hostname,
        'PORT': url.port or 5432,
        'OPTIONS': {'sslmode': parse_qs(url.query).get('sslmode', ['require'])[0]},
        'DISABLE_SERVER_SIDE_CURSORS': True}}
elif os.getenv('DB_ENGINE', 'postgresql') == 'postgresql':
    DATABASES = {'default': {'ENGINE':'django.db.backends.postgresql',
        'NAME':os.getenv('DB_NAME','reseek'), 'USER':os.getenv('DB_USER','postgres'),
        'PASSWORD':os.getenv('DB_PASSWORD',''), 'HOST':os.getenv('DB_HOST','localhost'),
        'PORT':os.getenv('DB_PORT','5432')}}
else:
    DATABASES = {'default': {'ENGINE':'django.db.backends.sqlite3', 'NAME':BASE_DIR / 'db.sqlite3'}}
AUTH_PASSWORD_VALIDATORS = [{'NAME':'django.contrib.auth.password_validation.' + name} for name in [
    'UserAttributeSimilarityValidator','MinimumLengthValidator','CommonPasswordValidator','NumericPasswordValidator']]
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Kolkata'
USE_I18N = True
USE_TZ = True
STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
# Photos go to private Vercel Blob when it is configured, else the media folder.
STORAGES = {
    'default': {'BACKEND': (
        'reseek.storage.PrivateBlobStorage'
        if os.getenv('BLOB_READ_WRITE_TOKEN') or os.getenv('BLOB_STORE_ID')
        else 'django.core.files.storage.FileSystemStorage'
    )},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
LOGGING = {
    'version': 1, 'disable_existing_loggers': False,
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'loggers': {'django.request': {'handlers': ['console'], 'level': 'ERROR'}},
}
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
LOGIN_URL = '/accounts/login/'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/accounts/login/'
DATA_UPLOAD_MAX_MEMORY_SIZE = 32 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

# Email: without EMAIL_HOST_USER, emails are printed in the terminal.
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
EMAIL_BACKEND = (
    'django.core.mail.backends.smtp.EmailBackend' if EMAIL_HOST_USER
    else 'django.core.mail.backends.console.EmailBackend'
)
EMAIL_HOST = 'smtp.gmail.com'
EMAIL_PORT = 587
EMAIL_USE_TLS = True
DEFAULT_FROM_EMAIL = EMAIL_HOST_USER or 'noreply@reseek.local'
