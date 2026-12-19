"""
sandbox_runner.py -- roda a prévia/teste de uma questão paramétrica num PROCESSO NOVO.

Chamado por topic/param_check.py (run_isolated), nunca pelo site diretamente:

    [unshare --net] [setpriv --reuid mctest-sbx ...] prlimit ... python3 -I sandbox_runner.py <pasta>

Por que um processo novo (exec) e não um fork do Django: o fork herda a memória
do Django (SECRET_KEY, senha do banco e do e-mail, tokens dos nós de IA) e a
conexão aberta com o MySQL. Um código malicioso -- por exemplo, proposto por um
nó de IA comprometido -- poderia lê-los e devolvê-los na mensagem de erro, que
volta à IA na 2a tentativa. Aqui o processo começa limpo:
  - ambiente mínimo (sem nenhuma variável do _settings.env);
  - Django configurado em memória só com tradução, sem banco e sem segredos;
  - nenhum arquivo herdado do servidor (close_fds), stdout/stderr descartados;
  - em produção (servidor como root): sem rede, usuário sem privilégios e
    limites de memória, CPU, processos e tamanho de arquivo (ver param_check).

Entrada: <pasta>/in.json  {"fn": "_test"|"_sample_impl", "args": [...], "lang": "pt", "project": "/.../mctest"}
Saída:   <pasta>/out.json (JSON; nunca pickle: o servidor não desserializa objetos vindos daqui)

Copyright (C) 2026 Francisco de Assis Zampirolli (UFABC) - AGPL-3.0-or-later
"""
import json
import os
import sys
import tempfile

ALLOWED = ('_test', '_sample_impl')
WORKER_IDLE = 120     # s sem pedidos: o worker termina sozinho


def _setup(project, lang):
    sys.path.insert(0, project)
    # matplotlib precisa de uma pasta de configuração gravável
    os.environ['MPLCONFIGDIR'] = tempfile.mkdtemp(prefix='mctest-mpl-')
    os.environ.setdefault('MPLBACKEND', 'Agg')
    os.umask(0o002)   # figuras em tmp/ (grupo mctest-sbx): o próximo sorteio pode regravá-las

    import django
    from django.conf import settings
    lang = str(lang or 'en')[:10]
    settings.configure(
        USE_I18N=True, LANGUAGE_CODE=lang,
        LANGUAGES=(('en', 'English'), ('pt', 'Portugues')),
        LOCALE_PATHS=(os.path.join(project, 'locale'),),
        INSTALLED_APPS=['django.contrib.contenttypes', 'django.contrib.auth', 'django.contrib.messages'],
        SECRET_KEY='sandbox-' + os.urandom(16).hex(),
        DATABASES={},
    )
    django.setup()
    from django.utils import translation
    translation.activate(lang)


def _silence():
    """O que o código do professor/IA imprimir (ou ler com input()) não passa pelo servidor."""
    devnull = os.open(os.devnull, os.O_RDWR)
    os.dup2(devnull, 0)
    os.dup2(devnull, 1)
    os.dup2(devnull, 2)


def worker(project, lang):
    """Criar-Variações: UM processo atende várias questões (um django.setup() só).
    Protocolo: uma linha JSON por pedido em stdin, uma linha JSON por resposta em stdout.
      pedido   {"text": ..., "answers": [[texto, feedback], ...], "n": nº de alternativas ou null}
      resposta {"q": ..., "ans": [...], "fb": [...]}  ou  {"__error__": ...}
    "recycle": true na resposta = sobrou uma thread girando (loop infinito que o motor
    abandonou): o servidor descarta este worker."""
    import select
    import threading
    rfd, wfd = os.dup(0), os.dup(1)
    _setup(project, lang)
    _silence()
    from topic import param_check as P
    rbuf = b''

    def send(obj):
        data = (json.dumps(obj, default=str) + '\n').encode('utf-8')
        while data:
            data = data[os.write(wfd, data):]

    send({'ready': True})
    while True:
        while b'\n' not in rbuf:
            ready, _, _ = select.select([rfd], [], [], WORKER_IDLE)
            if not ready:
                os._exit(0)
            chunk = os.read(rfd, 1 << 16)
            if not chunk:
                os._exit(0)
            rbuf += chunk
        line, rbuf = rbuf.split(b'\n', 1)
        try:
            req = json.loads(line)
            res = P._exam_impl(req['text'], req.get('answers') or [], req.get('n'))
        except BaseException as e:  # noqa: B902 - qualquer falha vira mensagem
            res = {'__error__': '%s: %s' % (type(e).__name__, e)}
        if threading.active_count() > 1:
            res['recycle'] = True
        try:
            send(res)
        except (TypeError, ValueError) as e:
            send({'__error__': 'result: %s' % e})
        if res.get('recycle'):
            os._exit(0)


def main():
    if sys.argv[1] == '--worker':
        try:
            worker(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else 'en')
        finally:
            os._exit(0)
    work = sys.argv[1]
    with open(os.path.join(work, 'in.json'), encoding='utf-8') as f:
        req = json.load(f)
    out_path = os.path.join(work, 'out.json')
    fn_name = req.get('fn')
    if fn_name not in ALLOWED:
        raise SystemExit(2)
    _setup(req['project'], req.get('lang'))
    _silence()

    from topic import param_check as P
    fn = getattr(P, fn_name)
    try:
        res = fn(*req.get('args', []))
    except BaseException as e:  # noqa: B902 - qualquer falha vira mensagem
        res = {'__error__': '%s: %s' % (type(e).__name__, e)}
    try:
        data = json.dumps(res, default=str)
    except Exception as e:
        data = json.dumps({'__error__': 'result: %s' % e})
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(data)
    os._exit(0)


if __name__ == '__main__':
    main()
