"""
Sorteio de exemplo e "Testar código" das questões paramétricas
(página Atualizar Questão 5.4).

Usa o mesmo motor do Criar-Variações do exame (UtilsMC.questionParametric), com o texto que
está no formulário (ainda não salvo): o professor vê a questão como um
estudante a recebe e descobre erros antes de gerar o PDF ou exportar ao Moodle.

Verificações (em vários sorteios):
  - todas: erro no [[def:]]/[[code:]], tempo de execução, enunciado que não varia;
  - QM: alternativas vazias ou repetidas, correta que não varia enquanto o
    enunciado varia (ex.: correta fixa x=3 com x0 sorteado), correctAnswer;
  - QT com VPL: o bloco \\begin{comment}[[code:moodle_cases]]\\end{comment} é lido
    exatamente como na exportação ao Moodle (exam/UtilsLatex.py): JSON válido,
    listas input/output do mesmo tamanho, nº de casos, saídas vazias ou todas
    iguais (teste fraco), entradas repetidas, exemplo do enunciado = 1º caso.

Copyright (C) 2026 Francisco de Assis Zampirolli (UFABC) - AGPL-3.0-or-later
"""
import base64
import json
import os
import re
import threading
import time

from django.utils.translation import gettext as _

from topic.UtilsMCTest4 import UtilsMC, PARAMETRIC_CODE_TIMEOUT_SECONDS

# s por sorteio: o MESMO limite do Criar-Variações do exame (que roda o [[def:]]
# de cada estudante e guarda no banco), para a prévia não acusar erro numa questão
# que o exame gera (código lento vira aviso de lentidão, não erro)
RUN_TIMEOUT = PARAMETRIC_CODE_TIMEOUT_SECONDS
TEST_DRAWS = 20          # sorteios do "Testar código" (padrão)
MAX_DRAWS = 1000         # o professor escolhe 5, 10, 20, 50, 100 ou 1000
TEST_BUDGET = 25         # s no total (até 100 sorteios)
BIG_BUDGET = 90          # s no total (mais de 100 sorteios)
BATCH_BUDGET = 10        # s por questão no "Testar todas"
MAX_CASES_SHOWN = 10

_SAMPLES = threading.BoundedSemaphore(6)   # prévias (🎲 e 3×) rodando ao mesmo tempo no servidor
_BUSY = {}               # user id -> True enquanto um teste roda
_BUSY_LOCK = threading.Lock()
_BATCH = threading.BoundedSemaphore(3)   # "Testar todas": até 3 questões ao mesmo tempo no processo


class _Ans:
    def __init__(self, text, feedback):
        self.answer_text = text or ''
        self.answer_feedback = feedback or ''


def _answers(raw):
    return [_Ans(a.get('text'), a.get('feedback')) for a in (raw or []) if str(a.get('text') or '').strip()]


def is_vpl(text, qtype):
    """VPL = questão QT com casos de teste em \\begin{comment} (o que o Criar-Variações e a
    exportação ao Moodle leem). Nem toda QT é VPL."""
    return qtype == 'QT' and '\\begin{comment}' in (text or '')


def is_parametric(text):
    return '[[def:' in (text or '')


def render_once(text, answers, timeout=RUN_TIMEOUT):
    """Um sorteio. Devolve dict com statement, answers, feedback, error, ms, ns."""
    ns = {}
    t0 = time.time()
    try:
        q, ans, fb = UtilsMC.questionParametric(text, answers, None, namespace_out=ns, timeout=timeout)
    except Exception as e:  # erro ao avaliar [[code:]] nas alternativas (fora do try do motor)
        return {'error': 'ERROR in [[code: ... ]]: %s' % e, 'ms': int(1000 * (time.time() - t0))}
    ms = int(1000 * (time.time() - t0))
    if isinstance(q, str) and q.startswith('ERROR'):
        msg = q.split('\\begin{verbatim}')[0].replace('$<$', '<').replace('$>$', '>').strip()
        return {'error': msg[:600], 'ms': ms, 'line': error_line(text, ns.get('__exc__'), msg)}
    return {'statement': q, 'answers': [str(a).rstrip('\n') for a in (ans or [])],
            'feedback': [str(f).rstrip('\n') for f in (fb or [])], 'ms': ms,
            'error': None, 'ns': ns.get('__ns__') or {}}


def _def_first_line(text):
    """Linha (1 = primeira) do texto onde está o [[def:; o exec começa nela."""
    m = re.search(r'\[\[def:', text or '', re.IGNORECASE)
    return (text[:m.start()].count('\n') + 1) if m else None


def error_line(text, exc, msg=''):
    """Linha do editor onde o código falhou, se der para saber."""
    try:
        if msg.startswith('ERROR in [[code:'):
            # o motor tira os espaços da expressão: procura o [[code:...]] equivalente
            expr = msg.rsplit(' ', 1)[-1]
            for i, line in enumerate((text or '').split('\n')):
                for m in re.finditer(r'\[\[code:(.*?)\]\]', line):
                    if m.group(1).replace(' ', '') == expr:
                        return i + 1
            return None
        base = _def_first_line(text)
        if base is None or exc is None:
            return None
        n = None
        if isinstance(exc, SyntaxError) and exc.filename == '<string>':
            n = exc.lineno
        else:
            tb = exc.__traceback__
            while tb is not None:
                if tb.tb_frame.f_code.co_filename == '<string>':
                    n = tb.tb_lineno
                tb = tb.tb_next
        return base + n - 1 if n else None
    except Exception:
        return None


def safe_vars(ns, limit=120):
    """Variáveis criadas pelo [[def:]] (valor resumido), para o editor mostrar ao passar o mouse."""
    import types
    import topic.UtilsMCTest4 as _U
    base = vars(_U)
    out = {}
    for k, v in (ns or {}).items():
        if k.startswith('_') or (k in base and base[k] is v):
            continue
        if isinstance(v, (types.ModuleType, types.FunctionType, types.BuiltinFunctionType, type)):
            continue
        try:
            r = v if isinstance(v, str) else repr(v)
        except Exception:
            continue
        out[k] = r if len(r) <= 400 else r[:400] + ' …'
        if len(out) >= limit:
            break
    return out


def vpl_cases(statement):
    """Lê os casos como o Criar-Variações (exam/views.py) e a exportação ao Moodle
    (exam/UtilsLatex.py) fazem, com o mesmo replace de barras.
    Devolve (casos ou None, erro ou None). None, None = questão sem VPL."""
    a, b = statement.find('begin{comment}'), statement.find('end{comment}')
    if not (a != -1 and a < b):
        return None, None
    st = statement[a + len('begin{comment}'):b]
    st = st[st.find('{'):len(st) - 2]
    raw = st
    st = st.replace('\\\\', '\\')
    try:
        case = json.loads(st)
    except ValueError as e:
        try:
            json.loads(raw)
            raw_ok = True
        except ValueError:
            raw_ok = False
        if raw_ok:
            # o JSON gerado é válido, mas Criar-Variações e a exportação trocam \\ por \
            # (ex.: \\item vira \item, escape inválido) e descartam os casos sem avisar
            return None, _('VPL: the test cases contain \\ (LaTeX commands such as \\item) inside the inputs/outputs. '
                           'Create-Variations replaces \\\\ by \\, the JSON breaks and the test cases are silently '
                           'dropped (also in the Moodle export). Keep LaTeX out of the test cases.')
        return None, _('The test cases inside \\begin{comment} are not valid JSON (%s): Create-Variations drops them and the Moodle export fails.') % e
    if not isinstance(case, dict) or not isinstance(case.get('input'), list) or not isinstance(case.get('output'), list):
        return None, _('The test cases must have the lists "input" and "output".')
    return case, None


_IMG_RE = re.compile(r'\\includegraphics\s*(?:\[[^\]]*\])?\s*\{([^{}]+)\}')
_IMG_EXT = ('', '.png', '.jpg', '.jpeg', '.gif')
_IMG_MIME = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif'}
MAX_IMAGES, MAX_IMAGE_BYTES = 8, 3 * 1024 * 1024


def _figure_path(name):
    base = os.path.realpath(os.path.join(os.getcwd(), 'tmp'))
    clean = name.strip()
    rel = clean[2:] if clean.startswith('./') else clean
    rel = rel[4:] if rel.startswith('tmp/') else rel
    for ext in _IMG_EXT:
        path = os.path.realpath(os.path.join(base, rel + ext))
        if _IMG_MIME.get(os.path.splitext(path)[1].lower()) and path.startswith(base + os.sep) and os.path.isfile(path):
            return path
    return None


def _collect_generated_figures(text, statement, made):
    """Figuras cujo nome veio do código ([[code:]]), não escrito fixo no texto."""
    for name in _IMG_RE.findall(statement or ''):
        if name.strip() in (text or ''):
            continue   # nome fixo no enunciado: pode ser o mesmo arquivo de um exame; nunca apagar
        path = _figure_path(name)
        if path:
            made[path] = 1


def _cleanup_generated_figures(made, since, n_ok, existed=None):
    """Apaga as figuras que o teste criou, SÓ se cada sorteio gerou um arquivo com nome próprio
    (nomes todos diferentes e pelo menos 5): aí nenhum exame usa esses arquivos. Evita encher ./tmp
    com centenas de PNGs num teste de 1000 sorteios."""
    if n_ok < 5 or len(made) < n_ok or existed is None:
        return
    for path in made:
        # um arquivo que já existia pode ser de um exame (nome que depende dos valores sorteados,
        # gerado no Criar-Variações e usado depois no Criar-PDF): só apaga o que o teste criou
        if os.path.basename(path) in existed:
            continue
        try:
            if os.path.getmtime(path) >= since - 1:
                os.remove(path)
        except OSError:
            pass


def figures(statement):
    """Figuras do \\includegraphics{nome} que o [[def:]] gravou (ex.: fig.savefig('./tmp/nome.png')),
    procuradas onde o LaTeX do PDF as acha (pasta ./tmp do projeto). Devolve {nome: data-URL}.
    Só lê arquivos de imagem dentro de ./tmp (nada de '..' ou caminhos fora dela)."""
    base = os.path.realpath(os.path.join(os.getcwd(), 'tmp'))
    out = {}
    for name in dict.fromkeys(_IMG_RE.findall(statement or '')):
        if len(out) >= MAX_IMAGES:
            break
        clean = name.strip()
        rel = clean[2:] if clean.startswith('./') else clean
        rel = rel[4:] if rel.startswith('tmp/') else rel
        for ext in _IMG_EXT:
            path = os.path.realpath(os.path.join(base, rel + ext))
            mime = _IMG_MIME.get(os.path.splitext(path)[1].lower())
            if not mime or not path.startswith(base + os.sep) or not os.path.isfile(path):
                continue
            if os.path.getsize(path) > MAX_IMAGE_BYTES:
                break
            with open(path, 'rb') as f:
                out[clean] = 'data:%s;base64,%s' % (mime, base64.b64encode(f.read()).decode('ascii'))
            break
    return out


def blank_figures(images):
    """Nomes das figuras de uma cor só (ex.: savefig de uma figura vazia)."""
    try:
        from PIL import Image
    except ImportError:
        return []
    import io
    blank = []
    for name, src in images.items():
        try:
            im = Image.open(io.BytesIO(base64.b64decode(src.split(',', 1)[1]))).convert('L')
            lo, hi = im.getextrema()
            if hi - lo < 8:
                blank.append(name)
        except Exception:
            pass
    return blank


# ---------------------------------------------------------------------------
# Isolamento: a prévia e o teste rodam o código do professor num PROCESSO FILHO
# (fork), morto se passar do tempo. Motivos (análise de efeitos colaterais):
#  - o motor roda o [[def:]] numa thread que não pode ser morta: um loop infinito
#    deixaria uma thread girando no servidor para sempre a cada prévia/teste;
#  - o matplotlib (pyplot) guarda a "figura atual" em estado global do processo:
#    uma prévia rodando junto com o Criar-Variações poderia misturar gráficos;
#  - CPU: no filho, testes longos não disputam o GIL com as requisições do site.
# O Criar-Variações e o PDF da questão usam o worker do sandbox (exam_question, abaixo).
import multiprocessing as _mp
import sys as _sys

_FORK = _mp.get_context('fork')
ISOLATION_MARGIN = 8     # s além do limite do motor


def _child_main(conn, fn, args):
    try:
        # stdout/stderr novos: um lock de escrita herdado de outra thread no fork travaria o print
        _sys.stdout = open(os.devnull, 'w')
        _sys.stderr = open(os.devnull, 'w')
        res = fn(*args)
    except BaseException as e:  # noqa: B902 - qualquer falha vira mensagem
        res = {'__error__': '%s: %s' % (type(e).__name__, e)}
    try:
        conn.send(res)
    except Exception as e:
        try:
            conn.send({'__error__': 'result: %s' % e})
        except Exception:
            pass
    finally:
        os._exit(0)   # sem atexit/finalizadores: não fecha a conexão do banco do processo pai


def _run_forked(fn, args, timeout):
    """Caminho antigo: fork do Django. Só para o código do PROFESSOR, enquanto o
    sandbox não está configurado (ver ia_nos/instalar-sandbox-servidor.sh)."""
    recv, send = _FORK.Pipe(duplex=False)
    p = _FORK.Process(target=_child_main, args=(send, fn, args), daemon=True)
    p.start()
    send.close()
    try:
        if recv.poll(timeout):
            return recv.recv()
        return None
    except (EOFError, OSError):
        return {'__error__': _('The code stopped the test process (it crashed).')}
    finally:
        if p.is_alive():
            p.kill()
        p.join(2)
        recv.close()


# ---------------------------------------------------------------------------
# Sandbox: processo NOVO (topic/sandbox_runner.py), não um fork. Veja o motivo
# no cabeçalho do runner. Com o servidor rodando como root (produção):
#   unshare --net            sem rede (nem para fora, nem para o MySQL por TCP);
#   setpriv --reuid U        usuário sem privilégios, sem grupos, no_new_privs;
#   prlimit                  memória, CPU, processos, tamanho de arquivo, arquivos abertos.
# O usuário U (MCTEST_SANDBOX_USER, padrão mctest-sbx) só grava em tmp/ (sticky:
# não apaga arquivos de outros) e não lê o _settings.env.
import shutil as _shutil
import signal as _signal
import subprocess as _subprocess
import tempfile as _tempfile

SANDBOX_USER = os.getenv('MCTEST_SANDBOX_USER', 'mctest-sbx').strip() or 'mctest-sbx'
SANDBOX_MEM_MB = int(os.getenv('MCTEST_SANDBOX_MEM_MB', '3072') or 3072)
SANDBOX_OUT_MAX = 64 * 1024 * 1024   # bytes: também é o limite de arquivo (prlimit --fsize)
_RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sandbox_runner.py')
_PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SBX_ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8', 'HOME': '/tmp',
            'MPLBACKEND': 'Agg', 'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1',
            'MKL_NUM_THREADS': '1', 'PYTHONDONTWRITEBYTECODE': '1'}


def sandbox_mode():
    """'root': isolamento completo; 'dev': servidor sem root (desenvolvimento): processo
    novo e limites, sem troca de usuário nem rede isolada; None: root, mas falta o
    usuário do sandbox ou unshare/setpriv/prlimit -- o sandbox não está configurado."""
    if not os.path.isfile(_RUNNER) or not _shutil.which('prlimit'):
        return None
    if os.geteuid() != 0:
        return 'dev'
    try:
        import pwd
        pwd.getpwnam(SANDBOX_USER)
    except KeyError:
        return None
    if not (_shutil.which('unshare') and _shutil.which('setpriv')):
        return None
    return 'root'


def _sandbox_prefix(mode, cpu_seconds):
    """unshare/setpriv (só como root) + prlimit, antes do python3 -I sandbox_runner.py."""
    limits = ['prlimit', '--as=%d' % (SANDBOX_MEM_MB * 1024 * 1024), '--cpu=%d' % int(cpu_seconds),
              '--fsize=%d' % SANDBOX_OUT_MAX, '--nofile=256', '--core=0']
    cmd = []
    if mode == 'root':
        import pwd
        pw = pwd.getpwnam(SANDBOX_USER)
        cmd = ['unshare', '--net', '--',
               'setpriv', '--reuid=%d' % pw.pw_uid, '--regid=%d' % pw.pw_gid, '--clear-groups',
               '--no-new-privs', '--inh-caps=-all', '--bounding-set=-all', '--']
        limits.append('--nproc=256')   # por usuário: conta só os processos do sandbox
    return cmd + limits + ['--', _sys.executable, '-I', _RUNNER]


def _run_sandboxed(fn_name, args, timeout, mode):
    from django.utils import translation
    work = _tempfile.mkdtemp(prefix='mctest-sbx-')
    try:
        with open(os.path.join(work, 'in.json'), 'w', encoding='utf-8') as f:
            json.dump({'fn': fn_name, 'args': list(args), 'lang': translation.get_language() or 'en',
                       'project': _PROJECT}, f, default=str)
        if mode == 'root':
            import pwd
            pw = pwd.getpwnam(SANDBOX_USER)
            os.chown(work, pw.pw_uid, pw.pw_gid)
            os.chmod(work, 0o700)
        cmd = _sandbox_prefix(mode, int(timeout) + 2) + [work]
        p = _subprocess.Popen(cmd, cwd=os.getcwd(), env=_SBX_ENV, stdin=_subprocess.DEVNULL,
                              stdout=_subprocess.DEVNULL, stderr=_subprocess.DEVNULL,
                              close_fds=True, start_new_session=True)
        try:
            p.wait(timeout)
        except _subprocess.TimeoutExpired:
            return None
        finally:
            try:
                os.killpg(p.pid, _signal.SIGKILL)   # o grupo inteiro: o código pode ter criado processos
            except OSError:
                pass
            p.wait()
        out = os.path.join(work, 'out.json')
        if not os.path.isfile(out) or os.path.islink(out):
            return {'__error__': _('The code stopped the test process (it crashed).')}
        if os.path.getsize(out) > SANDBOX_OUT_MAX:
            return {'__error__': 'result too large'}
        with open(out, encoding='utf-8') as f:
            res = json.load(f)
        return res if isinstance(res, dict) else {'__error__': 'invalid result'}
    except (OSError, ValueError) as e:
        return {'__error__': 'sandbox: %s' % e.__class__.__name__}
    finally:
        _shutil.rmtree(work, ignore_errors=True)


def run_isolated(fn, args, timeout, untrusted=False):
    """Roda fn(*args) isolado; devolve o resultado ou None se passou de timeout s.
    untrusted=True (código proposto pela IA): sem sandbox configurado, NÃO roda."""
    mode = sandbox_mode()
    if mode:
        return _run_sandboxed(fn.__name__, args, timeout, mode)
    if untrusted:
        return {'__error__': _('The server sandbox is not configured, so the code proposed by the AI was not run. '
                               'Review it and use "Test code".')}
    return _run_forked(fn, args, timeout)


# ---------------------------------------------------------------------------
# Criar-Variações (exam/UtilsLatex.py) e PDF da questão (topic/views.py): o mesmo
# sandbox, mas com um WORKER persistente (sandbox_runner.py --worker) que atende
# várias questões pelo pipe -- um processo novo por questão de cada estudante
# custaria um django.setup() (~1 s) cada. O worker volta ao pool depois de cada
# questão; morre se passar do tempo, se sobrar thread girando (loop infinito que o
# motor abandonou), depois de WORKER_MAX_CALLS questões ou parado WORKER_IDLE s.
# MCTEST_SANDBOX_EXAMS=0 volta ao caminho antigo (motor no processo do site).
SANDBOX_EXAMS = os.getenv('MCTEST_SANDBOX_EXAMS', '1').strip() not in ('0', 'no', 'false', '')
WORKER_MAX_CALLS = 300
WORKER_CPU = 3600        # s de CPU na vida do worker (o limite por questão é o de relógio)
WORKER_START = 60        # s para o worker subir (import do Django, numpy, sympy...)
_POOL = []               # workers ociosos
_POOL_LOCK = threading.Lock()
_POOL_MAX = 4


class _Worker:
    def __init__(self, mode, lang):
        self.calls = 0
        self.buf = b''
        self.p = _subprocess.Popen(
            _sandbox_prefix(mode, WORKER_CPU) + ['--worker', _PROJECT, lang],
            cwd=os.getcwd(), env=_SBX_ENV, stdin=_subprocess.PIPE, stdout=_subprocess.PIPE,
            stderr=_subprocess.DEVNULL, close_fds=True, start_new_session=True)
        r = self._read(WORKER_START)
        if not (isinstance(r, dict) and r.get('ready')):
            self.close()
            raise OSError('sandbox worker did not start')

    def alive(self):
        return self.p.poll() is None

    def _read(self, timeout):
        import select
        fd = self.p.stdout.fileno()
        end = time.time() + timeout
        while b'\n' not in self.buf:
            left = end - time.time()
            if left <= 0:
                return None
            ready, _w, _x = select.select([fd], [], [], left)
            if not ready:
                return None
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                return {'__error__': _('The code stopped the test process (it crashed).'), 'recycle': True}
            self.buf += chunk
            if len(self.buf) > SANDBOX_OUT_MAX:
                return {'__error__': 'result too large', 'recycle': True}
        line, self.buf = self.buf.split(b'\n', 1)
        try:
            res = json.loads(line)
        except ValueError:
            return {'__error__': 'invalid result', 'recycle': True}
        return res if isinstance(res, dict) else {'__error__': 'invalid result', 'recycle': True}

    def call(self, req, timeout):
        """Devolve o dict da resposta, ou None se passou de timeout s (o worker é morto)."""
        self.calls += 1
        self.p.stdin.write((json.dumps(req, default=str) + '\n').encode('utf-8'))
        self.p.stdin.flush()
        return self._read(timeout)

    def close(self):
        try:
            os.killpg(self.p.pid, _signal.SIGKILL)   # o grupo inteiro: o código pode ter criado processos
        except OSError:
            pass
        for f in (self.p.stdin, self.p.stdout):
            try:
                f.close()
            except OSError:
                pass
        self.p.wait()


def _get_worker(mode, lang):
    with _POOL_LOCK:
        while _POOL:
            w = _POOL.pop()
            if w.alive() and w.lang == lang:
                return w
            w.close()
    w = _Worker(mode, lang)
    w.lang = lang
    return w


def _put_worker(w):
    if w.alive() and w.calls < WORKER_MAX_CALLS:
        with _POOL_LOCK:
            if len(_POOL) < _POOL_MAX:
                _POOL.append(w)
                return
    w.close()


def _exam_impl(text, raw_answers, n_answers):
    """Dentro do sandbox: o motor, como o Criar-Variações o chama."""
    class _Exam:
        exam_number_of_anwsers_question = n_answers
    exam = _Exam() if n_answers else None
    answers = [_Ans(t, f) for t, f in raw_answers]
    try:
        q, ans, fb = UtilsMC.questionParametric(text, answers, exam)
    except Exception as e:   # erro ao avaliar [[code:]] fora do try do motor
        return {'q': 'ERROR in [[code: ... ]]: %s: %s' % (type(e).__name__, e), 'ans': '', 'fb': ''}
    return {'q': q, 'ans': ans, 'fb': fb}


def exam_question(question_text, answers, exam):
    """Mesmo contrato de UtilsMC.questionParametric(question, answers, exam) -> [enunciado,
    alternativas, feedbacks], mas o [[def:]]/[[code:]] do professor roda no sandbox.
    Erros (inclusive tempo esgotado) voltam como enunciado "ERROR ...", que quem chama já trata."""
    mode = sandbox_mode() if SANDBOX_EXAMS else None
    if not mode:
        return UtilsMC.questionParametric(question_text, answers, exam)
    from django.utils import translation
    lang = translation.get_language() or 'en'
    n = int(exam.exam_number_of_anwsers_question) if exam else None
    req = {'text': question_text, 'n': n,
           'answers': [[a.answer_text or '', a.answer_feedback or ''] for a in answers]}
    timeout = PARAMETRIC_CODE_TIMEOUT_SECONDS + ISOLATION_MARGIN
    for attempt in (1, 2):   # 2a tentativa: o worker ocioso pode ter acabado de sair (WORKER_IDLE)
        try:
            w = _get_worker(mode, lang)
        except OSError as e:
            return ['ERROR in [[def: ... ]]: sandbox: %s' % e, '', '']
        try:
            r = w.call(req, timeout)
        except (BrokenPipeError, OSError):
            w.close()
            if attempt == 1:
                continue
            return ['ERROR in [[def: ... ]]: sandbox worker', '', '']
        if r is None:
            w.close()
            return ['ERROR in [[def: ... ]]: ' + _timeout_msg(timeout), '', '']
        if r.get('recycle') or '__error__' in r:
            w.close()
        else:
            _put_worker(w)
        if '__error__' in r:
            return ['ERROR in [[def: ... ]]: %s' % r['__error__'], '', '']
        return [r.get('q', ''), r.get('ans', ''), r.get('fb', '')]


def _timeout_msg(secs):
    return _('The code took more than %(s)d s and was stopped (possible infinite loop: check the while/for).') % {'s': secs}


def sample(text, raw_answers, qtype, untrusted=False):
    if not is_parametric(text):
        return {'ok': True, 'parametric': False}
    if not _SAMPLES.acquire(timeout=20):
        return {'ok': True, 'parametric': True, 'error': _('The server is busy with other previews. Try again in a few seconds.')}
    try:
        t = RUN_TIMEOUT + ISOLATION_MARGIN
        r = run_isolated(_sample_impl, (text, raw_answers, qtype), t, untrusted=untrusted)
    finally:
        _SAMPLES.release()
    if r is None:
        return {'ok': True, 'parametric': True, 'error': _timeout_msg(t), 'ms': t * 1000}
    if '__error__' in r:
        return {'ok': True, 'parametric': True, 'error': r['__error__']}
    return r


def _sample_impl(text, raw_answers, qtype):
    r = render_once(text, _answers(raw_answers) if qtype != 'QT' else [])
    if r.get('error'):
        return {'ok': True, 'parametric': True, 'error': r['error'], 'ms': r['ms'], 'error_line': r.get('line')}
    out = {'ok': True, 'parametric': True, 'statement': r['statement'], 'answers': r['answers'],
           'feedback': r['feedback'], 'ms': r['ms'], 'images': figures(r['statement']), 'vars': safe_vars(r.get('ns'))}
    blank = blank_figures(out['images'])
    if blank:
        out['figure_warning'] = _('The figure %(name)s generated by the code is blank: the [[def:]] probably saved an empty figure '
                                  '(e.g. fig = plt.gcf() before a sympy plot(), which draws on its own figure). '
                                  'The PDF will show it blank too, or an old file with the same name.') % {'name': ', '.join(blank)}
    case, err = vpl_cases(r['statement'])
    if err:
        out['vpl_error'] = err
    elif case is not None:
        n = min(len(case['input']), len(case['output']))
        out['vpl'] = {'total': n, 'cases': [{'input': str(case['input'][i]), 'output': str(case['output'][i])}
                                            for i in range(min(n, MAX_CASES_SHOWN))]}
    return out


def code_issues(text, qtype):
    """Avisos do MCTest sobre o código [[def:]] (sem rodar): global faltando, figura com nome fixo,
    plt.gcf() antes de um plot() do sympy... Vão para a IA no "Corrigir código"."""
    m = re.search(r'\[\[def:([\s\S]*)\]\]', text or '')
    if not m:
        return []
    out = [str(_('Function %(f)s() uses %(v)s from outside without "global".') % {'f': f, 'v': ', '.join(vs)})
           for f, vs in missing_globals(m.group(1))]
    out += [str(msg) for _lv, msg in extra_warnings(m.group(1), qtype)]
    return out


def find_error(text, raw_answers, qtype, draws=10):
    """Para a IA ("Corrigir código"): o primeiro erro do código em até 10 sorteios, com a linha;
    sem erro, o aviso de figura em branco (ela só aparece ao rodar). Mais os avisos sobre o código."""
    out = {'issues': code_issues(text, qtype)}
    r = test(0, text, raw_answers, qtype, draws=draws, batch=True)
    for it in r.get('items', []):
        if it.get('level') == 'error':
            out.update(error=it['msg'][:900], line=it.get('line'))
            return out
    s = sample(text, raw_answers, qtype)
    if s.get('figure_warning'):
        out['error'] = str(s['figure_warning'])
    return out


def check_proposal(user_id, text, raw_answers, qtype, draws=10):
    """Testa o código proposto pela IA antes de mostrar (mesmo teste do botão Testar código)
    e confere se a figura gerada não sai em branco."""
    r = test(user_id, text, raw_answers, qtype, draws=draws, batch=True, untrusted=True)
    items = [{'level': it['level'], 'msg': it['msg']} for it in r.get('items', [])][:6]
    errors = r.get('errors', 0)
    if not errors and '\\includegraphics' in (text or ''):
        s = sample(text, raw_answers, qtype, untrusted=True)
        if s.get('figure_warning'):
            errors += 1
            items.insert(0, {'level': 'error', 'msg': str(s['figure_warning'])})
        elif s.get('images'):
            items.append({'level': 'ok', 'msg': str(_('The figure is drawn (not blank).'))})
    return {'errors': errors, 'draws': r.get('draws', 0), 'items': items}


def _item(level, msg):
    return {'level': level, 'msg': msg}


def test(user_id, text, raw_answers, qtype, draws=TEST_DRAWS, batch=False, untrusted=False):
    if batch:
        with _BATCH:
            return _isolated_test(text, raw_answers, qtype, max(1, min(int(draws or 5), TEST_DRAWS)), BATCH_BUDGET,
                                  untrusted=untrusted)
    with _BUSY_LOCK:
        if _BUSY.get(user_id):
            return {'ok': False, 'error': _('A test is already running. Please wait.')}
        _BUSY[user_id] = True
    try:
        try:
            draws = max(1, min(int(draws or TEST_DRAWS), MAX_DRAWS))
        except (TypeError, ValueError):
            draws = TEST_DRAWS
        budget = BATCH_BUDGET if batch else (TEST_BUDGET if draws <= 100 else BIG_BUDGET)
        return _isolated_test(text, raw_answers, qtype, draws, budget)
    finally:
        with _BUSY_LOCK:
            _BUSY.pop(user_id, None)


def _isolated_test(text, raw_answers, qtype, draws, budget, untrusted=False):
    t = budget + RUN_TIMEOUT + ISOLATION_MARGIN
    r = run_isolated(_test, (text, raw_answers, qtype, draws, budget), t, untrusted=untrusted)
    if r is None:
        return {'ok': True, 'draws': 0, 'requested': draws, 'errors': 1, 'ms_avg': 0, 'ms_max': 0,
                'items': [_item('error', _timeout_msg(t))]}
    if '__error__' in r:
        return {'ok': True, 'draws': 0, 'requested': draws, 'errors': 1, 'ms_avg': 0, 'ms_max': 0,
                'items': [_item('error', r['__error__'])]}
    return r


def _test(text, raw_answers, qtype, draws=TEST_DRAWS, budget=TEST_BUDGET):
    if not is_parametric(text):
        return {'ok': True, 'items': [_item('info', _('This question has no [[def:]] code: nothing to test.'))], 'draws': 0}
    answers = _answers(raw_answers) if qtype != 'QT' else []
    uses_correct = any('correctAnswer' in a.answer_text for a in answers)
    items, runs, errors = [], [], []
    made = {}   # figuras geradas pelo código neste teste: caminho -> 1
    t_start = time.time()
    try:
        existed = set(os.listdir(os.path.join(os.getcwd(), 'tmp')))   # arquivos de antes do teste: nunca apagar
    except OSError:
        existed = None
    for i in range(draws):
        if time.time() - t_start > budget:
            break
        r = render_once(text, answers)
        runs.append(r)
        if r.get('error'):
            errors.append((i + 1, r['error'], r.get('line')))
            if len(errors) >= 3 or 'Tempo limite' in r['error']:
                break
        else:
            _collect_generated_figures(text, r['statement'], made)
    _cleanup_generated_figures(made, t_start, len([r for r in runs if not r.get('error')]), existed)
    n = len(runs)
    ok_runs = [r for r in runs if not r.get('error')]
    timed_out = any('Tempo limite' in e[1] for e in errors)
    stopped_early = n < draws and len(errors) < 3 and not timed_out
    ms = [r['ms'] for r in runs]
    stats = {'draws': n, 'requested': draws, 'errors': len(errors), 'ms_avg': int(sum(ms) / n) if n else 0, 'ms_max': max(ms) if ms else 0}

    # erros
    if errors:
        first = errors[0]
        it = _item('error', _('The code failed in %(n)d of %(t)d draws. First error (draw %(i)d): %(e)s')
                   % {'n': len(errors), 't': n, 'i': first[0], 'e': first[1]})
        if first[2]:
            it['line'] = first[2]
        items.append(it)
        if 'Tempo limite' in first[1] or 'Timeout' in first[1]:
            items.append(_item('info', _('A loop that only stops on a lucky draw (while ...) can take forever: limit the attempts.')))
    else:
        items.append(_item('ok', _('The code ran without errors in %(n)d draws.') % {'n': n}))
    if stopped_early:
        items.append(_item('info', _('Stopped after %(n)d of %(t)d draws (time limit of %(s)d s): the code is slow for so many draws.')
                           % {'n': n, 't': draws, 's': budget}))

    # tempo
    if stats['ms_max'] > 3000:
        items.append(_item('warn', _('Slow code: up to %(s).1f s per draw. With many students, Create-Variations (in the exam) will take long; it accepts up to 30 s per draw.')
                           % {'s': stats['ms_max'] / 1000.0}))
    if not ok_runs:
        return {'ok': True, 'items': items, **stats}

    # variação do enunciado
    statements = [r['statement'] for r in ok_runs]
    distinct = len(set(statements))
    if distinct == 1 and len(ok_runs) > 1:
        items.append(_item('warn', _('The statement was the same in all draws: every student gets the same question.')))
    else:
        items.append(_item('ok', _('%(d)d different versions of the statement in %(n)d draws.') % {'d': distinct, 'n': len(ok_runs)}))

    # QM
    if qtype != 'QT' and answers:
        if uses_correct and any('correctAnswer' not in (r.get('ns') or {}) for r in ok_runs):
            items.append(_item('error', _('An answer uses [[code:correctAnswer]], but the code does not define it: add "global correctAnswer" and "correctAnswer = ...".')))
        empty = sum(1 for r in ok_runs if any(not a.strip() for a in r['answers']))
        if empty:
            items.append(_item('error', _('Empty answer in %(n)d draws.') % {'n': empty}))
        dup = [r for r in ok_runs if len(set(a.strip() for a in r['answers'])) < len(r['answers'])]
        if dup:
            ex = ' | '.join(dup[0]['answers'])[:200]
            items.append(_item('error', _('Repeated answers in %(n)d of %(t)d draws (two equal alternatives in the same exam). Example: %(ex)s')
                               % {'n': len(dup), 't': len(ok_runs), 'ex': ex}))
        else:
            items.append(_item('ok', _('The answers are all different in every draw.')))
        correct = set(r['answers'][0] for r in ok_runs if r['answers'])
        if len(correct) == 1 and distinct > 1:
            items.append(_item('warn', _('The correct answer is always "%(a)s" although the statement changes: check whether it should be computed by the code.')
                               % {'a': list(correct)[0][:80]}))

    # VPL
    vpl_seen = False
    vpl_err = None
    n_cases, weak, dup_in, empty_out, ex_mismatch = set(), 0, 0, 0, 0
    for r in ok_runs:
        case, err = vpl_cases(r['statement'])
        if err:
            vpl_err = err
            break
        if case is None:
            continue
        vpl_seen = True
        ins, outs = case['input'], case['output']
        if len(ins) != len(outs):
            vpl_err = _('Different number of inputs (%(i)d) and outputs (%(o)d).') % {'i': len(ins), 'o': len(outs)}
            break
        n_cases.add(len(ins))
        if len(outs) > 1 and len(set(map(str, outs))) == 1:
            weak += 1
        if len(set(map(str, ins))) < len(ins):
            dup_in += 1
        if any(not str(o).strip() for o in outs):
            empty_out += 1
        ns = r.get('ns') or {}
        if 'caso0_inp' in ns and ins and str(ns.get('caso0_inp')) != str(ins[0]):
            ex_mismatch += 1
    if qtype == 'QT':
        uses_cases_var = 'moodle_cases' in text
        if vpl_err:
            items.append(_item('error', vpl_err))
        elif vpl_seen:
            lo, hi = min(n_cases), max(n_cases)
            items.append(_item('ok', _('VPL: the Moodle export reads the test cases (%(c)s cases per draw).')
                               % {'c': str(lo) if lo == hi else '%d–%d' % (lo, hi)}))
            if lo == 0:
                items.append(_item('error', _('VPL: no test cases were generated.')))
            elif lo < 5:
                items.append(_item('warn', _('VPL: only %(n)d test cases; 8–10 cases cover the conditions better.') % {'n': lo}))
            if weak:
                items.append(_item('warn', _('VPL: in %(n)d draws all expected outputs were equal: a program that always prints that would pass.') % {'n': weak}))
            if dup_in:
                items.append(_item('info', _('VPL: repeated inputs in %(n)d draws (redundant cases).') % {'n': dup_in}))
            if empty_out:
                items.append(_item('error', _('VPL: empty expected output in %(n)d draws.') % {'n': empty_out}))
            if ex_mismatch:
                items.append(_item('warn', _('VPL: the example in the statement (caso0_inp) is not the first test case.')))
        elif uses_cases_var:
            items.append(_item('warn', _('VPL: the code builds moodle_cases, but the statement has no \\begin{comment}[[code:moodle_cases]]\\end{comment}: the cases will not reach Moodle.')))
    return {'ok': True, 'items': items, **stats}


# ---------------------------------------------------------------------------
# Verificações rápidas, sem executar código (página "Questões com avisos")
# ---------------------------------------------------------------------------
import re as _re

_PY_KW = set('False None True and as assert break class continue def del elif else except finally for from global if '
             'import in is lambda nonlocal not or pass raise return try while with yield print range len str int float '
             'list dict set tuple abs min max sum round sorted random math self'.split())
_NAMES = r'[A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*'


def missing_globals(code):
    """Funções do [[def:]] que usam variáveis do nível de fora sem 'global'
    (mesma regra do aviso do editor, padrão MCTest). [(função, [vars])]."""
    lines = []
    for l in code.replace('\r', '').split('\n'):
        l = _re.sub(r'("""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')', '""', l)
        lines.append(_re.sub(r'#.*$', '', l))

    def indent(l):
        return len(l) - len(l.lstrip(' \t').replace('\t', '    ')) if l.strip() else 0

    top = set()
    for l in lines:
        if not l.strip() or l[:1] in ' \t':
            continue
        m = _re.match(r'^(' + _NAMES + r')\s*=(?!=)', l) or _re.match(r'^for\s+(' + _NAMES + r')\s+in\b', l)
        if m:
            top.update(n.strip() for n in m.group(1).split(','))
    out = []
    for i, l in enumerate(lines):
        d = _re.match(r'^(\s*)def\s+([A-Za-z_]\w*)\s*\(([^)]*)\)', l)
        if not d:
            continue
        base = len(d.group(1).replace('\t', '    '))
        params = {p.split('=')[0].split(':')[0].replace('*', '').strip() for p in d.group(3).split(',')}
        glob, local, used = set(), set(), set()
        for l2 in lines[i + 1:]:
            if not l2.strip():
                continue
            if len(l2) - len(l2.lstrip(' \t')) <= base and indent(l2) <= base:
                break
            g = _re.match(r'^\s*global\s+(.+)$', l2)
            if g:
                glob.update(n.strip() for n in g.group(1).split(','))
                continue
            a = _re.match(r'^\s*(' + _NAMES + r')\s*=(?!=)', l2) or _re.match(r'^\s*for\s+(' + _NAMES + r')\s+in\b', l2)
            if a:
                local.update(n.strip() for n in a.group(1).split(','))
            for fm in _re.finditer(r'\bfor\s+\(?(' + _NAMES + r')\)?\s+in\b|\blambda\s+([^:]*):|\bas\s+([A-Za-z_]\w*)', l2):
                local.update(n.split('=')[0].strip() for n in (fm.group(1) or fm.group(2) or fm.group(3)).split(','))
            used.update(m.group(2) for m in _re.finditer(r'(^|[^.\w])([A-Za-z_]\w*)', l2))
        miss = sorted(n for n in used if n in top and n not in params and n not in glob and n not in local
                      and n not in _PY_KW and n != d.group(2) and n != '_')
        if miss:
            out.append((d.group(2), miss))
    return out


_CODE_SPAN = re.compile(r'\[\[code:.*?\]\]')


def _strip_line(line):
    """Tira o comentário LaTeX (% até o fim da linha, mas não \\%) de uma linha, sem cortar
    um [[code:...]]: lá dentro o % é Python (ex.: [[code:"%7.2f"%(a0)]])."""
    spans = [(m.start(), m.end()) for m in _CODE_SPAN.finditer(line)]
    k = line.find('[[code:', spans[-1][1] if spans else 0)
    if k >= 0:
        spans.append((k, len(line)))   # [[code: sem ]] nesta linha: não procurar comentário dentro
    for i, ch in enumerate(line):
        if ch == '%' and (i == 0 or line[i - 1] != '\\') and not any(a <= i < b for a, b in spans):
            return line[:i]
    return line


def strip_latex_comments(text):
    """Texto sem os comentários LaTeX. O bloco [[def: ... ]] é Python (% é formatação ou resto):
    fica como está. O [[def: que vale é o primeiro fora de comentário."""
    text = text or ''
    m = re.search(r'(^|\n)([^%\n]*?)\[\[def:', text)
    cut = m.start() + len(m.group(1)) + len(m.group(2)) if m else len(text)
    head = '\n'.join(_strip_line(l) for l in text[:cut].split('\n'))
    tail = text[cut:]
    end = tail.rfind(']]')   # como o motor: o bloco vai até o ÚLTIMO ]]; depois dele é LaTeX de novo
    if end >= 0:
        tail = tail[:end + 2] + '\n'.join(_strip_line(l) for l in tail[end + 2:].split('\n'))
    return head + tail


def static_warnings(text, parametric_flag, qtype, n_answers):
    """Lista de (nível, mensagem) sem executar o código."""
    text = text or ''
    w = []
    nc = strip_latex_comments(text)
    has_def = bool(_re.search(r'(^|\n)[^%\n]*\[\[def:', text))
    if parametric_flag == 'yes' and not has_def:
        w.append(('warn', _('Marked as parametric, but there is no [[def:]] code.')))
    if parametric_flag != 'yes' and has_def:
        w.append(('warn', _('Has [[def:]] code, but is not marked as parametric.')))
    unclosed = any('[[code:' in l and ']]' not in l[l.index('[[code:'):] for l in nc.split('\n'))
    if any(nc.find(']]', m.start()) < 0 for m in _re.finditer(r'\[\[def:', nc)):
        unclosed = True
    if unclosed:
        w.append(('error', _('[[code: or [[def: not closed with ]].')))
    outside = _re.sub(r'\[\[def:[\s\S]*\]\]', '', nc)
    outside = _re.sub(r'\\begin\{(verbatim|lstlisting|minted|comment)\}[\s\S]*?\\end\{\1\}', '', outside).replace('\\$', '')
    if outside.count('$') % 2 == 1:
        w.append(('warn', _('Odd number of $: a formula may be open.')))
    if _re.search(r'\*\*[^*\n]+\*\*', outside):
        w.append(('warn', _('Markdown (**bold**) in the LaTeX: use \\textbf{...}.')))
    m = _re.search(r'\[\[def:([\s\S]*)\]\]', text)
    if m:
        # função que só LÊ uma variável de fora sem "global" funciona no motor (exec num único namespace):
        # não entra na lista "Para corrigir"; fica só como dica no editor e para a IA (padrão MCTest)
        w.extend(extra_warnings(m.group(1), qtype))
        if qtype == 'QT' and 'moodle_cases' in m.group(1) and 'begin{comment}' not in text:
            w.append(('warn', _('VPL: moodle_cases is built, but there is no \\begin{comment}[[code:moodle_cases]]\\end{comment}.')))
    if qtype == 'QM' and n_answers < 2:
        w.append(('error', _('Multiple choice with fewer than 2 answers.')))
    return w


# ---------------------------------------------------------------------------
# Situação dos testes de código ("Questões para corrigir"): o último resultado de
# cada questão testada fica num JSON por professor em ./tmp/param_status/ (sem
# migração; sobrevive a reinícios). Só a versão SALVA da questão é registrada.
_STATUS_LOCK = threading.Lock()


def _status_path(user_id):
    d = os.path.join(os.getcwd(), 'tmp', 'param_status')
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, '%d.json' % int(user_id))


def status_get(user_id):
    try:
        with open(_status_path(user_id), encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def status_record(user_id, qid, result):
    """Guarda a primeira mensagem de erro do teste (ou apaga, se passou)."""
    if not isinstance(result, dict) or result.get('ok') is False or result.get('busy'):
        return
    err = next((it for it in result.get('items', []) if it.get('level') == 'error'), None)
    with _STATUS_LOCK:
        data = status_get(user_id)
        if err:
            data[str(qid)] = {'msg': err['msg'][:500], 'when': time.strftime('%d/%m %H:%M')}
        else:
            data.pop(str(qid), None)
        tmp = _status_path(user_id) + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, _status_path(user_id))


# ---------------------------------------------------------------------------
# Desempenho real (QM): quantos estudantes marcaram cada alternativa.
# StudentExamQuestion.answersOrder = ordem embaralhada (posição na folha -> índice
# original; o índice 0 é a correta) e studentAnswer = letra marcada (mesmas letras
# da correção em exam/CVMCTest.py, sem o N).
_LETTERS = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L', 'M', 'O', 'P']


def answer_stats(question):
    from exam.models import StudentExamQuestion
    rows = (StudentExamQuestion.objects.filter(question=question)
            .values_list('studentAnswer', 'answersOrder', 'studentExam__exam_id',
                         'studentExam__exam__exam_name', 'studentExam__exam__exam_term'))
    n_alt = question.answers2.count()
    counts = [0] * max(n_alt, 0)
    blank = other = total = 0
    exams = {}
    for ans, order, ex_id, ex_name, ex_term in rows:
        total += 1
        e = exams.setdefault(ex_id, {'id': ex_id, 'name': ex_name or '', 'term': ex_term or '', 'n': 0, 'right': 0})
        e['n'] += 1
        order = (order or '').strip()
        ans = (ans or '').strip().upper()
        # Moodle grava só certo/errado ('01'/'10'): não diz qual alternativa
        if len(order) < 3 or not order.isdigit():
            other += 1
            if ans == 'A' and order == '01':
                e['right'] += 1
            continue
        if ans not in _LETTERS or _LETTERS.index(ans) >= len(order):
            blank += 1
            continue
        orig = int(order[_LETTERS.index(ans)])
        if orig == 0:
            e['right'] += 1
        if orig < len(counts):
            counts[orig] += 1
        else:
            other += 1
    return {'ok': True, 'total': total, 'counts': counts, 'blank': blank, 'other': other,
            'exams': sorted(exams.values(), key=lambda x: -x['id'])[:30], 'n_exams': len(exams)}


# ---------------------------------------------------------------------------
# Verificações extras (os erros encontrados na varredura de 17/dez/2026)
_SYMPY_FUNCS = r'(?<![.\w])(symbols|Symbol|sympify|simplify|integrate|expand|factor|Rational|lambdify|nsimplify)\s*\('


def extra_warnings(code, qtype):
    """Avisos sobre o código do [[def:]]: figura com nome fixo, plt.gcf() antes de um plot() do
    sympy, sympy sem import e LaTeX na descrição dos casos VPL."""
    w = []
    code = code or ''
    m = re.search(r'''(savefig|\.save)\(\s*(['"])([^'"{}%]+)\2\s*[,)]''', code)
    if m:
        w.append(('warn', _('The figure is always saved with the same name (%(n)s): in Create-Variations, a student may get '
                            'the graph of another draw. Use one name per draw, e.g. nome_fig = "fig_%%d" %% random.randrange(10**9).')
                  % {'n': m.group(3)}))
    if re.search(r'plt\.gcf\(\)', code) and re.search(r'(^|\n)\s*(\w+\s*=\s*)?plot\(', code):
        w.append(('warn', _('plt.gcf() before a sympy plot(): plot() draws on its own figure and the saved image comes out blank. '
                            'Use g = plot(..., show=False) and g.save(file).')))
    if re.search(_SYMPY_FUNCS, code) and 'sympy' not in code and not re.search(r'def\s+(symbols|Symbol|simplify|integrate|expand|factor)\b', code):
        w.append(('error', _('The code uses sympy functions (symbols, Symbol, simplify...) without importing sympy: add "from sympy import *".')))
    if qtype == 'QT':
        d = re.search(r"cases\[['\"]description['\"]\]\s*=([^\n]*)", code)
        if d and 'latex_to_text' not in d.group(1) and '\\\\' in code:
            w.append(('warn', _('VPL: the description of the test cases may carry LaTeX (\\item, \\begin...), which breaks the JSON '
                                'in Create-Variations. Use latex_to_text(text) in cases["description"].')))
    return w
