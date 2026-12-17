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

_BUSY = {}               # user id -> True enquanto um teste roda
_BUSY_LOCK = threading.Lock()
_BATCH = threading.BoundedSemaphore(3)   # "Testar todas": até 3 questões ao mesmo tempo no processo


class _Ans:
    def __init__(self, text, feedback):
        self.answer_text = text or ''
        self.answer_feedback = feedback or ''


def _answers(raw):
    return [_Ans(a.get('text'), a.get('feedback')) for a in (raw or []) if str(a.get('text') or '').strip()]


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
        return {'error': msg[:600], 'ms': ms}
    return {'statement': q, 'answers': [str(a).rstrip('\n') for a in (ans or [])],
            'feedback': [str(f).rstrip('\n') for f in (fb or [])], 'ms': ms,
            'error': None, 'ns': ns.get('__ns__') or {}}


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


def sample(text, raw_answers, qtype):
    if not is_parametric(text):
        return {'ok': True, 'parametric': False}
    r = render_once(text, _answers(raw_answers) if qtype != 'QT' else [])
    if r.get('error'):
        return {'ok': True, 'parametric': True, 'error': r['error'], 'ms': r['ms']}
    out = {'ok': True, 'parametric': True, 'statement': r['statement'], 'answers': r['answers'],
           'feedback': r['feedback'], 'ms': r['ms'], 'images': figures(r['statement'])}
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


def _item(level, msg):
    return {'level': level, 'msg': msg}


def test(user_id, text, raw_answers, qtype, draws=TEST_DRAWS, batch=False):
    if batch:
        with _BATCH:
            return _test(text, raw_answers, qtype, max(1, min(int(draws or 5), TEST_DRAWS)), BATCH_BUDGET)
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
        return _test(text, raw_answers, qtype, draws, budget)
    finally:
        with _BUSY_LOCK:
            _BUSY.pop(user_id, None)


def _test(text, raw_answers, qtype, draws=TEST_DRAWS, budget=TEST_BUDGET):
    if not is_parametric(text):
        return {'ok': True, 'items': [_item('info', _('This question has no [[def:]] code: nothing to test.'))], 'draws': 0}
    answers = _answers(raw_answers) if qtype != 'QT' else []
    uses_correct = any('correctAnswer' in a.answer_text for a in answers)
    items, runs, errors = [], [], []
    t_start = time.time()
    for i in range(draws):
        if time.time() - t_start > budget:
            break
        r = render_once(text, answers)
        runs.append(r)
        if r.get('error'):
            errors.append((i + 1, r['error']))
            if len(errors) >= 3:
                break
    n = len(runs)
    ok_runs = [r for r in runs if not r.get('error')]
    stopped_early = n < draws and len(errors) < 3
    ms = [r['ms'] for r in runs]
    stats = {'draws': n, 'requested': draws, 'errors': len(errors), 'ms_avg': int(sum(ms) / n) if n else 0, 'ms_max': max(ms) if ms else 0}

    # erros
    if errors:
        first = errors[0]
        items.append(_item('error', _('The code failed in %(n)d of %(t)d draws. First error (draw %(i)d): %(e)s')
                           % {'n': len(errors), 't': n, 'i': first[0], 'e': first[1]}))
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


def static_warnings(text, parametric_flag, qtype, n_answers):
    """Lista de (nível, mensagem) sem executar o código."""
    text = text or ''
    w = []
    nc = '\n'.join(_re.sub(r'(^|[^\\])%.*$', r'\1', l) for l in text.split('\n'))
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
        for f, vs in missing_globals(m.group(1)):
            w.append(('warn', _('Function %(f)s() uses %(v)s from outside without "global".') % {'f': f, 'v': ', '.join(vs)}))
        if qtype == 'QT' and 'moodle_cases' in m.group(1) and 'begin{comment}' not in text:
            w.append(('warn', _('VPL: moodle_cases is built, but there is no \\begin{comment}[[code:moodle_cases]]\\end{comment}.')))
    if qtype == 'QM' and n_answers < 2:
        w.append(('error', _('Multiple choice with fewer than 2 answers.')))
    return w
