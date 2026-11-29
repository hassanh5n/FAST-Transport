from pathlib import Path
import os
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent

load_dotenv(BASE_DIR.parent / ".env")

# ── Security ──────────────────────────────────────────────────────────────────
# No fallback — if this env var is missing, the app must not start.
SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]

DEBUG = False  # overridden per environment

ALLOWED_HOSTS = []  # overridden per environment

# ── Installed apps ────────────────────────────────────────────────────────────
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'corsheaders',
    'apps.transport',
    'rest_framework',
    'rest_framework_simplejwt',
]

# ── REST Framework ────────────────────────────────────────────────────────────
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'apps.transport.authentication.SharedJWTAuthentication',  # one user lookup per request
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    # Pagination — prevents timeout on large datasets
    'DEFAULT_PAGINATION_CLASS': 'apps.transport.pagination.OnePageNumberPagination',  # skips COUNT(*) for one-page lists
    'PAGE_SIZE': 500,
    # Brute-force guard for login and one-time codes (apps/transport/throttles.py).
    # Per IP, so a whole campus behind one NAT shares the "auth" budget: keep it
    # generous. Wrong-code guesses are capped separately in apps/transport/otp.py.
    'DEFAULT_THROTTLE_RATES': {
        'auth': '20/min',
        'otp': '10/min',
    },
}

# ── Middleware ────────────────────────────────────────────────────────────────
MIDDLEWARE = [
    'django.middleware.gzip.GZipMiddleware',  # first, so it compresses the final response
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    # Ends transport registrations of semesters whose end date passed (before the audit log)
    'apps.transport.middleware.SemesterRolloverMiddleware',
    # Admin role permissions + activity log (keep last, after CORS/auth)
    'apps.transport.middleware.AdminAccessMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'APP_DIRS': True,
        'OPTIONS': {'context_processors': [
            'django.template.context_processors.debug',
            'django.template.context_processors.request',
            'django.contrib.auth.context_processors.auth',
            'django.contrib.messages.context_processors.messages',
        ]},
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# ── Database ──────────────────────────────────────────────────────────────────
# Default config for local development.
# In production, prod.py overrides this entirely via DATABASE_URL.
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME':     os.environ['DATABASE_NAME'],
        'USER':     os.environ['DATABASE_USER'],
        'PASSWORD': os.environ['DATABASE_PASSWORD'],
        'HOST':     os.environ.get('DATABASE_HOST', 'localhost'),
        'PORT':     os.environ.get('DATABASE_PORT', '5432'),
        'OPTIONS': {'sslmode': 'require'},
    }
}

# ── Static files ──────────────────────────────────────────────────────────────
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
STATIC_URL  = '/static/'

# ── Email ─────────────────────────────────────────────────────────────────────
EMAIL_BACKEND      = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST         = 'smtp-relay.brevo.com'
EMAIL_PORT         = 587
EMAIL_USE_TLS      = True
EMAIL_HOST_USER    = 'a8d609001@smtp-brevo.com'
EMAIL_HOST_PASSWORD = os.environ['EMAIL_HOST_PASSWORD']
# The display name is quoted: Django 6 rejects an unquoted name containing a dot ("Fleetcentric.ai").
DEFAULT_FROM_EMAIL = '"Fleetcentric.ai" <hassannafees.4017@gmail.com>'

# ── Notification emails ──────────────────────────────────────────────────────
# Every Notification row is mirrored to the recipient's inbox (see
# apps/transport/emails.py). Off by default so nothing sends until a settings
# module opts in — dev leaves it off so local testing does not consume the
# Brevo free-tier daily quota that signup OTPs also draw from.
NOTIFICATION_EMAILS_ENABLED = False

# Skip staff recipients. Admin-facing notifications (fee-payment fan-out, the
# off-route geofence alert fired on every GPS ping) are high volume and would
# exhaust the daily email quota.
NOTIFICATION_EMAILS_SKIP_STAFF = True

# Link target in the email body. Overridden per environment.
FRONTEND_URL = os.environ.get('FRONTEND_URL', 'http://localhost:5173')

# Target of the "Open Fleetcentric.ai" button in every email. Always the live
# site, even from local runs, so emails look identical everywhere.
# Override with the EMAIL_PORTAL_URL env var if the deployment URL changes.
EMAIL_PORTAL_URL = os.environ.get('EMAIL_PORTAL_URL', 'https://fleetcentric-ai.vercel.app/')

# ── Maps providers ──────────────────────────────────────────────────────────
# Override these in deployment to use an institution-approved or self-hosted
# OSRM/Nominatim-compatible service. The browser never receives these URLs.
# A Valhalla server: it can keep a route to main roads, which OSRM cannot.
MAP_ROUTING_URL = os.environ.get('MAP_ROUTING_URL', 'https://valhalla1.openstreetmap.de').rstrip('/')
# Traffic incidents (accidents, closures, construction) from Google Maps via OpenWeb Ninja.
# Fetched by the server at most once per TRAFFIC_ALERTS_REFRESH_SECONDS and shared by
# every user, so the request count does not grow with the number of people online.
OPENWEBNINJA_API_KEY = os.environ.get('OPENWEBNINJA_API_KEY', '')
TRAFFIC_ALERTS_REFRESH_SECONDS = int(os.environ.get('TRAFFIC_ALERTS_REFRESH_SECONDS', '300'))
# Smallest road the bus keeps to: motorway, trunk, primary, secondary, tertiary, unclassified, residential.
# It turns onto smaller roads only for a stop farther than MAP_STOP_WALK_M from every main road.
MAP_MAIN_ROAD_CLASS = os.environ.get('MAP_MAIN_ROAD_CLASS', 'secondary')
# A stop within this walk of the main-road line is served there; the bus does not detour to its pin.
MAP_STOP_WALK_M = int(os.environ.get('MAP_STOP_WALK_M', '500'))
# Most locations the routing server takes in one request (the public Valhalla server allows 10).
MAP_ROUTING_MAX_LOCATIONS = int(os.environ.get('MAP_ROUTING_MAX_LOCATIONS', '10'))
# Stop ETAs count back from these when a route's campus stop has no time of its own.
# Students can only sign up with these email domains (exact match, not
# subdomains). Comma-separated in the environment. Faculty signup is not
# restricted yet, and staff-created accounts (drivers, admins) never go
# through signup.
SIGNUP_EMAIL_DOMAINS = [
    d.strip().lower().lstrip('@')
    for d in os.environ.get('SIGNUP_EMAIL_DOMAINS', 'nu.edu.pk').split(',')
    if d.strip()
]

CAMPUS_MORNING_ARRIVAL = os.environ.get('CAMPUS_MORNING_ARRIVAL', '08:00')
CAMPUS_EVENING_DEPARTURE = os.environ.get('CAMPUS_EVENING_DEPARTURE', '16:00')
MAP_GEOCODING_URL = os.environ.get('MAP_GEOCODING_URL', 'https://nominatim.openstreetmap.org').rstrip('/')
MAP_GEOCODING_USER_AGENT = os.environ.get('MAP_GEOCODING_USER_AGENT', 'FAST-Transport/1.0')

# ── Crime-risk map (separate from student Incident reports) ────────────────
# The feed must be an institution-approved/licensed GeoJSON or JSON endpoint;
# no public endpoint is assumed because CPLC/Sindh Police publish aggregate
# statistics rather than geocoded events.
CRIME_RISK_FEED_URL = os.environ.get('CRIME_RISK_FEED_URL', '').strip()
CRIME_RISK_FEED_TOKEN = os.environ.get('CRIME_RISK_FEED_TOKEN', '').strip()
CRIME_RISK_FEED_SOURCE_NAME = os.environ.get('CRIME_RISK_FEED_SOURCE_NAME', 'external-crime-feed')
CRIME_RISK_WINDOW_DAYS = int(os.environ.get('CRIME_RISK_WINDOW_DAYS', '90'))
CRIME_RISK_CELL_DEGREES = float(os.environ.get('CRIME_RISK_CELL_DEGREES', '0.005'))
# min_lat,min_lng,max_lat,max_lng; keep the extent limited to the Karachi
# service area so a misconfigured feed cannot create a world-sized grid.
CRIME_RISK_BBOX = os.environ.get('CRIME_RISK_BBOX', '24.60,66.70,25.35,67.50')

# ── Time zone ─────────────────────────────────────────────────────────────────
# Karachi time. Without this Django uses America/Chicago: a deadline typed as
# 23:59 was saved 11 hours late, semesters ended at Chicago midnight and emails
# quoted Chicago times. Values are still stored in UTC (USE_TZ), so rows saved
# before this keep their exact moment.
TIME_ZONE = 'Asia/Karachi'
USE_TZ = True

# ── CORS ──────────────────────────────────────────────────────────────────────
# Set in dev.py / prod.py — never allow all in base.
CORS_ALLOW_ALL_ORIGINS = False

# ── Logging ───────────────────────────────────────────────────────────────────
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '[{asctime}] {levelname} {name} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'INFO',
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': os.environ.get('DJANGO_LOG_LEVEL', 'INFO'),
            'propagate': False,
        },
        'apps.transport': {
            'handlers': ['console'],
            'level': 'DEBUG',
            'propagate': False,
        },
    },
}

# Server-side password rules for signup and password reset (Django's built-ins).
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# Lets users sign in with their username or their signup email.
AUTHENTICATION_BACKENDS = ['apps.transport.backends.UsernameOrEmailBackend']

# ── JWT ───────────────────────────────────────────────────────────────────────
from datetime import timedelta
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME':  timedelta(hours=1),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'UPDATE_LAST_LOGIN': True,
}
