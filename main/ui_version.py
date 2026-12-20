"""Versão das telas (v5.3 = telas antigas, v5.4 = telas novas), escolhida pelo botão do menu.

A escolha fica na sessão e num cookie (1 ano). ?version=5.3 / ?version=5.4 na URL vale só para aquela
página e tem prioridade (os links e redirecionamentos internos já usam isso). Só muda a aparência:
as regras do servidor (permissões, validade das turmas, sandbox) valem nas duas versões.
"""
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl

from django.http import HttpResponseRedirect
from django.utils.http import url_has_allowed_host_and_scheme

VERSIONS = ('5.3', '5.4')
DEFAULT = '5.4'
KEY = 'mctest_ui_version'


def get_ui_version(request):
    v = request.GET.get('version')
    if v in VERSIONS:
        return v
    try:
        v = request.session.get(KEY)
    except Exception:
        v = None
    if v not in VERSIONS:
        v = request.COOKIES.get(KEY)
    return v if v in VERSIONS else DEFAULT


def is53(request):
    return get_ui_version(request) == '5.3'


def ui_version(request):
    """context processor: {{ ui_version }} em todos os templates."""
    return {'ui_version': get_ui_version(request), 'ui_version_saved': _saved(request)}


def _saved(request):
    try:
        v = request.session.get(KEY)
    except Exception:
        v = None
    if v not in VERSIONS:
        v = request.COOKIES.get(KEY)
    return v if v in VERSIONS else DEFAULT


def set_ui_version(request, v):
    """/ui-version/<v>/?next=<url>: grava a escolha e volta para a mesma tela (sem ?version=)."""
    if v not in VERSIONS:
        v = DEFAULT
    nxt = request.GET.get('next') or '/'
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        nxt = '/'
    p = urlsplit(nxt)
    q = [(k, x) for k, x in parse_qsl(p.query, keep_blank_values=True) if k != 'version']
    nxt = urlunsplit(('', '', p.path, urlencode(q), p.fragment))
    try:
        request.session[KEY] = v
    except Exception:
        pass
    r = HttpResponseRedirect(nxt)
    r.set_cookie(KEY, v, max_age=365 * 24 * 3600, samesite='Lax')
    return r


class UI54Mixin:
    """Views de classe: na v5.4 usam `template_name_54` (se definido); na v5.3, o template_name antigo."""
    template_name_54 = None

    def get_template_names(self):
        if self.template_name_54 and not is53(self.request):
            return [self.template_name_54]
        return super().get_template_names()


def f54(form, **kw):
    """contexto do form54.html: campos de linha inteira = os pedidos + textareas + <select multiple>"""
    wide = list(kw.pop('wide', []))
    for name, bf in form.fields.items():
        w = bf.widget
        if getattr(w, 'allow_multiple_selected', False) or w.__class__.__name__ == 'Textarea':
            wide.append(name)
    kw.setdefault('advanced', [])
    kw.setdefault('help', {})
    return dict(kw, wide=wide)
