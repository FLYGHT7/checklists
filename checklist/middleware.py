from django.utils.deprecation import MiddlewareMixin
from django.conf import settings as django_settings
import logging
import secrets
from django.core.cache import cache
from django.utils import translation
from django.shortcuts import redirect
from django.urls import reverse

_ALLOWED_LANGUAGES = {'es', 'en'}

# Configurar logging
logger = logging.getLogger(__name__)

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

class CachedLanguageMiddleware(MiddlewareMixin):
    """
    Middleware optimizado para manejar el cambio de idioma con caché
    """
    
    def process_request(self, request):
        # Generar una clave de caché basada en la sesión
        session_key = request.session.session_key
        if not session_key:
            # Si no hay sesión, crear una
            request.session.create()
            session_key = request.session.session_key
            
        cache_key = f"user_language_{session_key}"
        
        # Verificar si hay un cambio explícito de idioma
        if 'set_language' in request.GET or 'language' in request.POST:
            # Procesar el cambio de idioma — validate against allowed values
            language = request.POST.get('language', request.GET.get('set_language', 'es'))
            if language not in _ALLOWED_LANGUAGES:
                language = 'es'
            request.session['language'] = language
            # Guardar en caché
            cache.set(cache_key, language, 60 * 60 * 24)  # 24 horas
            logger.debug(f"Middleware: Idioma cambiado a {language}")
        else:
            # Intentar obtener el idioma de la caché
            language = cache.get(cache_key)
            
            if language is None:
                # Si no está en caché, obtener de la sesión o usar el predeterminado
                language = request.session.get('language', 'es')
                # Guardar en caché para futuras solicitudes
                cache.set(cache_key, language, 60 * 60 * 24)  # 24 horas
                logger.debug(f"Middleware: Idioma establecido a {language} (desde sesión)")
            else:
                # No registrar nada si se obtuvo de la caché para reducir logs
                pass
        
        # Establecer el idioma en el request para que esté disponible en las plantillas
        request.LANGUAGE_CODE = language
        
        # Establecer en el contexto global para que esté disponible en todas las plantillas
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