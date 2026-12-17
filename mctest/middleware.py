from django.core.cache import cache
from django.utils import timezone

class ActiveUserMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            # Salva no cache que este usuário foi visto AGORA
            # O cache expira automaticamente em 300 segundos (5 minutos)
            cache.set(f'last_seen_{request.user.id}', timezone.now(), 300)

        response = self.get_response(request)
        return response

class CookieLanguageMiddleware:
    """Idioma da interface escolhido pelo usuário no topo da página (cookie "mctest_lang": pt ou en).
    Sem o cookie vale o LANGUAGE_CODE do servidor — o idioma do navegador é ignorado de propósito,
    para que nada mude para quem não escolheu."""
    COOKIE = 'mctest_lang'
    CHOICES = ('pt', 'en')

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings
        from django.utils import translation
        lang = request.COOKIES.get(self.COOKIE)
        if lang not in self.CHOICES:
            lang = settings.LANGUAGE_CODE or 'pt-br'
        translation.activate(lang)   # sempre ativa: a thread pode vir de outra requisição em outro idioma
        request.LANGUAGE_CODE = translation.get_language()
        response = self.get_response(request)
        response.headers.setdefault('Content-Language', request.LANGUAGE_CODE)
        return response
