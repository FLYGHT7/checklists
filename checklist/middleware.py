from django.utils.deprecation import MiddlewareMixin
from django.conf import settings as django_settings
import secrets
from django.utils import translation
from django.shortcuts import redirect
from django.urls import reverse

ALLOWED_LANGUAGES = {'es', 'en'}
LANGUAGE_COOKIE = 'django_language'

# Paths that unverified users are allowed to access
_VERIFICATION_WHITELIST = (
    '/verify-email/',
    '/login/',
    '/logout/',
    '/register/',
    '/favicon.ico',
    '/static/',
    '/media/',
    '/admin/',
    '/settings/email/confirm/',
)


class EmailVerificationMiddleware(MiddlewareMixin):
    """
    Redirects authenticated users who have not verified their email address
    to the 'verify_email_sent' page, blocking access to all other views.
    """

    def process_request(self, request):
        if not request.user.is_authenticated:
            return None

        # Staff and superusers bypass email verification
        if request.user.is_staff or request.user.is_superuser:
            return None

        path = request.path
        if any(path.startswith(prefix) for prefix in _VERIFICATION_WHITELIST):
            return None

        try:
            if request.user.userprofile.email_verified:
                return None
        except Exception:
            # Profile missing — let signal create it, don't block
            return None

        return redirect(reverse('verify_email_sent'))

class LanguageMiddleware(MiddlewareMixin):
    """
    Sets the language of each request: the session's, else the cookie's (it
    outlives logout), else the browser's, else Spanish. The change_language view
    writes the first two.

    Do not cache it per process: gunicorn runs several workers and each one
    would keep its own, possibly stale, copy (issue #74).
    """

    def process_request(self, request):
        language = request.session.get('language')
        if language not in ALLOWED_LANGUAGES:
            # Django checks the cookie, then Accept-Language, then LANGUAGE_CODE.
            language = translation.get_language_from_request(request)
        request.LANGUAGE_CODE = language
        translation.activate(language)
        return None

    def process_template_response(self, request, response):
        """
        Asegurarse de que el idioma esté disponible en el contexto de la plantilla
        """
        if hasattr(response, 'context_data') and response.context_data is not None:
            response.context_data['LANGUAGE_CODE'] = request.LANGUAGE_CODE
        return response


class SecurityHeadersMiddleware:
    """
    Adds HTTP security headers to every response.

    Scripts: a per-request nonce replaces 'unsafe-inline'. Every inline
    <script> in the templates must carry nonce="{{ request.csp_nonce }}" and
    inline on*= handlers are not allowed (use data-* hooks handled in
    static/js/inline-actions.js).
    Styles: 'unsafe-inline' is still allowed (many style="" attributes and
    crispy-forms output); lower risk than inline scripts.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def build_csp(nonce):
        return (
            "default-src 'self'; "
            f"script-src 'self' 'nonce-{nonce}' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
            "font-src 'self' https://cdn.jsdelivr.net https://fonts.gstatic.com; "
            # Avatars/answer media may live on Supabase or be user-provided URLs;
            # data:/blob: are used for local upload previews.
            "img-src 'self' data: blob: https:; "
            "media-src 'self' data: blob: https:; "
            "connect-src 'self'; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "form-action 'self'; "
            "frame-ancestors 'none';"
        )

    def __call__(self, request):
        request.csp_nonce = secrets.token_urlsafe(16)
        response = self.get_response(request)
        response['X-Content-Type-Options'] = 'nosniff'
        response['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        response['Permissions-Policy'] = 'geolocation=(), camera=(), microphone=()'
        response['Content-Security-Policy'] = self.build_csp(request.csp_nonce)
        return response