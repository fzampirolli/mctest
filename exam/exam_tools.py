"""
Ferramentas da tela de prova 5.4 (tudo via JSON, nada muda o que já existe):

- preview:    sorteia UMA prova como um aluno a receberia, com o mesmo sorteio do
              Criar-Variações (Utils.drawQuestionsVariations: dificuldade, grupos,
              alternativas embaralhadas, questões paramétricas no sandbox),
              sem gravar nada no banco (as variações salvas não mudam).
- similarity: agrupa as questões dos tópicos da prova por semelhança de conteúdo:
              média de palavras em comum (TF-IDF local, numpy) e significado
              (embeddings bge-m3 de um nó de IA, MCTEST_AI_NODES); sem nó no ar, só TF-IDF.
              Devolve a árvore de agrupamento (average linkage) para a página
              cortar no limiar escolhido sem voltar ao servidor.
- apply_group: grava question_group nas questões que o professor pode editar.
"""
import hashlib
import json
import math
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request

import numpy as np
from django.utils.translation import gettext as _

from exam.UtilsLatex import Utils, ParametricQuestionError
from topic.models import Question

MAX_SIMILARITY_QUESTIONS = 800
TEXT_MAX = 2000              # caracteres de cada questão enviados ao modelo de embeddings
EMBED_BATCH = 32
EMBED_TIMEOUT = 90


# ---------------------------------------------------------------------------
# permissões
# ---------------------------------------------------------------------------
def can_edit_exam(request, exam):
    perms = request.user.get_group_permissions()
    if not perms or 'exam.change_exam' not in perms:
        return False
    return Utils.validateProf(exam, request.user) is None


def can_edit_question(request, q):
    """Mesma regra de salvar na tela da questão (topic.views.UpdateQuestion): só quem CRIOU a questão
    ou um COORDENADOR da disciplina dela. Outro professor da disciplina usa a questão, mas não a altera."""
    perms = request.user.get_group_permissions()
    if not perms or 'topic.change_question' not in perms:
        return False
    if q.question_who_created_id == request.user.pk:
        return True
    return any(request.user in d.discipline_coords.all() for d in q.topic.discipline.all())


def editable_ids(request, questions):
    """can_edit_question para muitas questões com poucas consultas (lista das parecidas)."""
    perms = request.user.get_group_permissions()
    if not perms or 'topic.change_question' not in perms:
        return set()
    from course.models import Discipline
    coord = set(Discipline.objects.filter(discipline_coords=request.user).values_list('pk', flat=True))
    out = set()
    for q in questions:
        if q.question_who_created_id == request.user.pk:
            out.add(q.pk)
        elif coord and q.topic and any(d.pk in coord for d in q.topic.discipline.all()):
            out.add(q.pk)
    return out


# ---------------------------------------------------------------------------
# prévia da prova
# ---------------------------------------------------------------------------
class _Collect(list):
    """Substitui request._messages durante a prévia: os avisos do sorteio voltam
    no JSON em vez de aparecerem na próxima página do professor."""

    def add(self, level, message, extra_tags=''):
        self.append(str(message))


def _num(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def preview(request, exam):
    out = {'ok': True,
           'exam': {'id': exam.pk, 'name': exam.exam_name, 'flow': exam.exam_print,
                    'date': exam.exam_hour.strftime('%d/%m/%Y') if exam.exam_hour else '',
                    'instructions': exam.exam_instructions or '',
                    'eco': exam.exam_print_eco, 'stylesheet': exam.exam_stylesheet,
                    'answers': _num(exam.exam_number_of_anwsers_question, 5),
                    'per_block': _num(exam.exam_max_questions_square, 10),
                    'blocks_h': _num(exam.exam_max_squares_horizontal, 1),
                    'n_qm': Utils.getNumMCQuestions(exam),
                    'n_qt': _num(exam.exam_number_of_questions_text),
                    'by_diff': [_num(getattr(exam, 'exam_number_of_questions_var%d' % i)) for i in range(1, 6)],
                    'variations': _num(exam.exam_variations),
                    'discipline': '', 'classroom': ''},
           'questions': [], 'warnings': []}
    cls = exam.classrooms.all()
    if cls:
        c = cls[0]
        out['exam']['discipline'] = getattr(c.discipline, 'discipline_name', '') or ''
        out['exam']['classroom'] = getattr(c, 'classroom_code', '') or ''

    if exam.exam_print == 'answ':      # Fluxo 1: só a folha de respostas, não há sorteio
        return out

    orig = getattr(request, '_messages', None)
    request._messages = _Collect()
    t0 = time.time()
    try:
        if not Utils.validateNumQuestions(request, exam):
            out['ok'] = False
            out['error'] = ' '.join(request._messages) or _('The questions of the exam are not enough for the attributes.')
            return out
        if not exam.classrooms.exists():   # the draw needs a classroom (Utils.getTopics)
            out['ok'] = False
            out['error'] = _('This exam has no classroom (its old classroom was deleted). Choose a new classroom in Classrooms List and save, or use Reapply to create a new exam from this one.')
            return out
        try:
            db = Utils.drawQuestionsVariations(request, exam, request.user, Utils.getTopics(exam))
        except ParametricQuestionError as e:
            out['ok'] = False
            out['error'] = _('Parametric question #%(id)s failed to generate: its code has an error or took too long. '
                             'Open it, fix it and try again.') % {'id': e.question_id}
            out['question_id'] = e.question_id
            return out
        out['warnings'] = list(request._messages)
    finally:
        if orig is not None:
            request._messages = orig
        else:
            del request._messages
    out['ms'] = int((time.time() - t0) * 1000)

    ids = []
    for q in (db[0] if db else []):
        if not isinstance(q, (list, tuple)) or len(q) < 8:
            continue
        ids.append(q[1])
        out['questions'].append({'number': q[0], 'id': q[1], 'topic': q[2], 'type': 'QM', 'difficulty': q[4],
                                 'short': q[5], 'text': q[6],
                                 # [índice original, texto, feedback]; o índice 0 é a correta
                                 'answers': [{'text': a[1], 'correct': str(a[0]) == '0'} for a in q[7]]})
    for item in (db[1:] if db else []):
        q = item[0] if item else None
        if not isinstance(q, (list, tuple)) or len(q) < 7:
            continue
        ids.append(q[1])
        out['questions'].append({'number': q[0], 'id': q[1], 'topic': q[2], 'type': 'QT', 'difficulty': q[4],
                                 'short': q[5], 'text': q[6], 'answers': []})
    meta = {q.pk: q for q in Question.objects.filter(pk__in=ids)}
    for q in out['questions']:
        m = meta.get(q['id'])
        q['group'] = (m.question_group or '').strip() if m else ''
        q['parametric'] = bool(m and m.question_parametric == 'yes')
    if exam.exam_print in ('both', 'ques') and len([q for q in out['questions'] if q['type'] == 'QM']) < out['exam']['n_qm']:
        out['warnings'].append(_('Fewer multiple-choice questions were drawn than the exam asks for: '
                                 'check the difficulties and the groups of the questions.'))
    return out


# ---------------------------------------------------------------------------
# similaridade
# ---------------------------------------------------------------------------
_LATEX_CMD = re.compile(r'\\[a-zA-Z]+\*?(\[[^\]]*\])?')
_WORD = re.compile(r'[^\W\d_]{2,}|\d+', re.UNICODE)
_STOP = set("""
a o as os um uma uns umas de do da dos das no na nos nas em por para com sem sob sobre entre e ou que se ao aos
à às é ser são foi era como mais menos muito qual quais quando onde seu sua seus suas este esta isto esse essa isso
aquele aquela não sim também já ou the of and to in is it for on with as by an be are this that from at or which
what if then than its was were can will each into out using use valor valores seja sejam abaixo acima seguinte
seguintes dado dada dados dadas considere assinale alternativa alternativas correta incorreta resposta respostas
""".split())


def similarity_text(q):
    t = q.question_text or ''
    cut = t.find('[[def:')
    if cut >= 0:
        t = t[:cut]
    t = re.sub(r'\[\[code:(.*?)\]\](?!\])', r' \1 ', t)
    t = re.sub(r'(?m)(^|[^\\])%.*$', r'\1', t)                       # comentários LaTeX
    t = re.sub(r'\\begin\{comment\}.*?\\end\{comment\}', ' ', t, flags=re.S)
    t = _LATEX_CMD.sub(' ', t).replace('{', ' ').replace('}', ' ').replace('$', ' ')
    first = ''
    if q.question_type == 'QM':
        a = q.answers2.all()[:1]
        if a:
            first = _LATEX_CMD.sub(' ', a[0].answer_text or '')
    s = ' '.join(((q.question_short_description or '') + ' . ' + t + ' . ' + first).split())
    return s[:TEXT_MAX]


def _norm(t):
    t = unicodedata.normalize('NFKD', t.lower())
    return ''.join(c for c in t if not unicodedata.combining(c))


def _tfidf(texts):
    docs = []
    for t in texts:
        w = [x for x in _WORD.findall(_norm(t)) if x not in _STOP]
        docs.append(w + ['%s_%s' % (w[i], w[i + 1]) for i in range(len(w) - 1)])
    df = {}
    for d in docs:
        for tok in set(d):
            df[tok] = df.get(tok, 0) + 1
    vocab = {tok: i for i, tok in enumerate(sorted(df, key=lambda k: -df[k])[:30000])}
    n = len(docs)
    m = np.zeros((n, max(1, len(vocab))), dtype=np.float32)
    for r, d in enumerate(docs):
        for tok in d:
            j = vocab.get(tok)
            if j is not None:
                m[r, j] += 1.0
    idf = np.array([math.log((1 + n) / (1 + df[tok])) + 1 for tok in sorted(vocab, key=vocab.get)] or [1.0],
                   dtype=np.float32)
    m = np.log1p(m) * idf
    return m


_EMB_CACHE = {}
_EMB_LOCK = threading.Lock()


def _embed_node():
    """Primeiro nó de IA no ar com um modelo de embeddings (bge-m3 de preferência)."""
    try:
        from topic import ai_question as AI
    except Exception:
        return None, None
    for node in AI.NODES:
        try:
            data = AI._get_json(node, '/api/tags', timeout=3)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            continue
        names = []
        for m in data.get('models') or []:
            name, caps = str(m.get('name') or ''), m.get('capabilities')
            if (caps is not None and 'embedding' in caps) or (caps is None and re.search(r'embed|bge|minilm|nomic', name, re.I)):
                names.append(name)
        if names:
            names.sort(key=lambda n: (0 if 'bge-m3' in n else 1, n))
            return node, names[0]
    return None, None


def _embed(node, model, texts):
    from topic import ai_question as AI
    keys = [hashlib.sha1((model + '\0' + t).encode('utf-8')).hexdigest() for t in texts]
    with _EMB_LOCK:
        missing = [i for i, k in enumerate(keys) if k not in _EMB_CACHE]
    for s in range(0, len(missing), EMBED_BATCH):
        part = missing[s:s + EMBED_BATCH]
        body = json.dumps({'model': model, 'input': [texts[i] for i in part], 'truncate': True}).encode('utf-8')
        headers = dict(AI._headers(node))
        headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(node['url'] + '/api/embed', data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=EMBED_TIMEOUT) as resp:
            vecs = json.load(resp).get('embeddings') or []
        if len(vecs) != len(part):
            raise ValueError('embeddings: %d of %d' % (len(vecs), len(part)))
        with _EMB_LOCK:
            for i, v in zip(part, vecs):
                _EMB_CACHE[keys[i]] = np.asarray(v, dtype=np.float32)
            if len(_EMB_CACHE) > 50000:
                _EMB_CACHE.clear()
    with _EMB_LOCK:
        return np.vstack([_EMB_CACHE[k] for k in keys])


def _cosine(m):
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    u = m / norms
    s = np.clip(u @ u.T, -1.0, 1.0)
    return s


def _average_linkage(sim):
    """Agrupamento hierárquico (média): lista de fusões [a, b, similaridade], em ordem
    decrescente de similaridade; a e b são índices de cluster (0..n-1 folhas, n+k a k-ésima fusão)."""
    n = sim.shape[0]
    if n < 2:
        return []
    s = sim.astype(np.float64).copy()
    np.fill_diagonal(s, -np.inf)
    size = np.ones(n)
    label = list(range(n))
    alive = np.ones(n, dtype=bool)
    merges = []
    for k in range(n - 1):
        flat = int(np.argmax(s))
        i, j = divmod(flat, n)
        best = s[i, j]
        if not np.isfinite(best):
            break
        merges.append([label[i], label[j], round(float(best), 4)])
        # a união fica no lugar de i; j sai
        row = (s[i] * size[i] + s[j] * size[j]) / (size[i] + size[j])
        s[i, :] = row
        s[:, i] = row
        s[i, i] = -np.inf
        s[j, :] = -np.inf
        s[:, j] = -np.inf
        size[i] += size[j]
        alive[j] = False
        label[i] = n + k
    return merges


def similarity(request, exam, engine='auto'):
    topics = exam.topics.all()
    qs = (Question.objects.filter(topic__in=topics).distinct().order_by('id')
          .select_related('topic').prefetch_related('answers2', 'topic__discipline'))
    total = qs.count()
    qs = list(qs[:MAX_SIMILARITY_QUESTIONS])
    selected = set(exam.questions.values_list('id', flat=True))
    can = editable_ids(request, qs)
    items = [{'id': q.pk, 'short': q.question_short_description or '', 'topic': q.topic.topic_text if q.topic else '',
              'type': q.question_type, 'difficulty': str(q.question_difficulty), 'group': (q.question_group or '').strip(),
              'parametric': q.question_parametric == 'yes', 'selected': q.pk in selected,
              'editable': q.pk in can} for q in qs]
    out = {'ok': True, 'items': items, 'total': total, 'limited': total > len(items), 'merges': [], 'nn': [],
           'need': [_num(getattr(exam, 'exam_number_of_questions_var%d' % i)) for i in range(1, 6)],
           'need_qt': _num(exam.exam_number_of_questions_text)}
    if len(qs) < 2:
        out['engine'] = 'none'
        return out
    texts = [similarity_text(q) for q in qs]
    t0 = time.time()
    # palavras em comum (TF-IDF) sempre; com um nó de IA, a média com o significado (embeddings).
    # Calibrado com os grupos que os professores já deram (12 provas): o híbrido acerta mais
    # que cada um sozinho (F1 0,61 contra 0,57-0,59), com limiar 0,35; só TF-IDF, 0,20.
    sim = _cosine(_tfidf(texts))
    info = {'engine': 'tfidf', 'model': 'TF-IDF', 'node': '', 'default_threshold': 0.20}
    if engine != 'tfidf':
        node, model = _embed_node()
        if node:
            try:
                emb = _cosine(_embed(node, model, texts))
                sim = 0.5 * sim + 0.5 * np.clip((emb - 0.5) / 0.5, 0.0, 1.0)
                info = {'engine': 'hybrid', 'model': model, 'node': node.get('label') or node.get('id'),
                        'default_threshold': 0.35}
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
                out['engine_error'] = str(e)[:200]
    out.update(info)
    out['merges'] = _average_linkage(sim)
    s2 = sim.copy()
    np.fill_diagonal(s2, -np.inf)
    nn = np.argmax(s2, axis=1)
    out['nn'] = [[int(j), round(float(s2[i, j]), 4)] for i, j in enumerate(nn)]
    out['ms'] = int((time.time() - t0) * 1000)
    return out


# ---------------------------------------------------------------------------
# aplicar um grupo
# ---------------------------------------------------------------------------
def apply_group(request, ids, group):
    group = ' '.join(str(group or '').split())[:50]
    done, skipped = [], []
    for q in Question.objects.filter(pk__in=[_num(i) for i in ids][:200]):
        if not can_edit_question(request, q):
            skipped.append(q.pk)
            continue
        if (q.question_group or '').strip() != group:
            q.question_group = group
            q.save(update_fields=['question_group'])
        done.append(q.pk)
    return {'ok': True, 'group': group, 'updated': done, 'skipped': skipped}


# ---------------------------------------------------------------------------
# montar a prova por pedido ("vagas"): RAG = busca por significado + julgamento da IA
# ---------------------------------------------------------------------------
# Cada linha do pedido é uma VAGA. As questões escolhidas para uma vaga recebem o mesmo grupo:
# o sorteio pega uma por grupo, então cada aluno recebe uma questão de cada vaga. Para o sorteio
# ser justo, as questões de uma vaga devem avaliar a mesma coisa com dificuldade parecida.
COMPOSE_MAX_SLOTS = 20
COMPOSE_CANDIDATES = 12
COMPOSE_MIN_ACC_N = 10          # correções mínimas para o índice de acerto valer


def _exam_questions(exam):
    return list(Question.objects.filter(topic__in=exam.topics.all()).distinct().order_by('id')
                .select_related('topic').prefetch_related('answers2', 'topic__discipline')[:MAX_SIMILARITY_QUESTIONS])


def _q_meta(q, selected, can):
    n_corr, n_ok = q.question_correction_count or 0, q.question_correct_count or 0
    a, b = q.question_IRT_a_discrimination or 0.0, q.question_IRT_b_ability
    return {'id': q.pk, 'short': q.question_short_description or '', 'topic': q.topic.topic_text if q.topic else '',
            'type': q.question_type, 'difficulty': str(q.question_difficulty), 'bloom': q.question_bloom_taxonomy or '',
            'group': (q.question_group or '').strip(), 'parametric': q.question_parametric == 'yes',
            'answers': len(q.answers2.all()), 'selected': q.pk in selected, 'editable': q.pk in can,
            'acc': round(100.0 * n_ok / n_corr) if n_corr >= COMPOSE_MIN_ACC_N else None, 'acc_n': n_corr,
            'irt_b': round(b, 2) if (a and a > 0 and b is not None) else None}


def _type_ok(q, qtype):
    """Filtro de tipo do Montar por pedido: QM, QT (qualquer dissertativa) ou VPL (QT com casos de teste)."""
    if qtype == 'QM':
        return q.question_type != 'QT'
    if qtype == 'QT':
        return q.question_type == 'QT'
    if qtype == 'VPL':
        from topic.param_check import is_vpl
        return is_vpl(q.question_text, q.question_type)
    return True


def compose_retrieve(request, exam, slots, qtype=''):
    slots = [' '.join(str(s or '').split())[:300] for s in (slots or [])][:COMPOSE_MAX_SLOTS]
    slots = [s for s in slots if s]
    qs = [q for q in _exam_questions(exam) if _type_ok(q, qtype)]
    out = {'ok': True, 'slots': [], 'engine': 'tfidf', 'qtype': qtype, 'model': 'TF-IDF', 'node': '',
           'n_answers': _num(exam.exam_number_of_anwsers_question, 5), 'ai': False}
    if not slots or not qs:
        out['ok'] = bool(slots)
        if not slots:
            out['error'] = _('Write at least one line: one line per question slot.')
        elif not qs:
            out['ok'] = False
            out['error'] = _('The topics of this exam have no question of this type.')
        return out
    texts = [similarity_text(q) for q in qs]
    m = _tfidf(texts + slots)
    m = m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-9)
    score = m[len(texts):] @ m[:len(texts)].T                          # vagas x questões
    node, model = _embed_node()
    if node:
        try:
            e = _embed(node, model, texts + slots)
            e = e / np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-9)
            emb = e[len(texts):] @ e[:len(texts)].T
            # pergunta x questão: cossenos do bge-m3 ficam mais baixos que entre questões
            score = 0.4 * score + 0.6 * np.clip((emb - 0.35) / 0.45, 0.0, 1.0)
            out.update({'engine': 'hybrid', 'model': model, 'node': node.get('label') or node.get('id')})
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            out['engine_error'] = str(e)[:200]
    try:
        from topic import ai_question as AI
        out['ai'] = AI.enabled()
    except Exception:
        pass
    selected = set(exam.questions.values_list('id', flat=True))
    can = editable_ids(request, qs)
    for si, text in enumerate(slots):
        order = np.argsort(-score[si])[:COMPOSE_CANDIDATES]
        cands = []
        for j in order:
            meta = _q_meta(qs[j], selected, can)
            meta['score'] = round(float(score[si, j]), 3)
            cands.append(meta)
        out['slots'].append({'text': text, 'candidates': cands})
    return out


_JOBS = {}
_JOBS_LOCK = threading.Lock()

_JUDGE_SYSTEM = (
    "Você é um professor experiente que monta provas justas. Para cada VAGA de uma prova, recebe um pedido "
    "do professor e questões candidatas de um banco de questões. Cada aluno recebe UMA questão sorteada de cada vaga, "
    "então todas as questões aceitas numa vaga precisam avaliar a MESMA habilidade, com dificuldade parecida. "
    "Aceite uma candidata só se ela avalia exatamente o que o pedido descreve (não basta ser do mesmo assunto). "
    "Responda SOMENTE com JSON, sem texto fora dele, no formato: "
    '{"items": [{"id": 123, "ok": true, "why": "motivo curto, até 15 palavras"}]}. '
    "Inclua todas as candidatas recebidas, na mesma ordem.")


def _judge_prompt(slot_text, cands, qmap):
    parts = ['PEDIDO DA VAGA: ' + slot_text, '', 'CANDIDATAS:']
    for c in cands:
        q = qmap.get(c['id'])
        if not q:
            continue
        parts.append('--- id %d (tipo %s, dificuldade %s)' % (q.pk, q.question_type, q.question_difficulty))
        parts.append(similarity_text(q)[:700])
    return '\n'.join(parts)


def _parse_judge(content):
    i, j = content.find('{'), content.rfind('}')
    if i < 0 or j <= i:
        raise ValueError('no JSON')
    data = json.loads(content[i:j + 1])
    res = {}
    for it in data.get('items') or []:
        try:
            res[int(it.get('id'))] = {'ok': bool(it.get('ok')), 'why': str(it.get('why') or '')[:200]}
        except (TypeError, ValueError):
            continue
    return res


def _judge_run(job_id, slots, qmap, node_id, model):
    from topic import ai_question as AI
    node = AI.get_node(node_id)
    sem = AI._GPU.setdefault(node['id'], threading.Semaphore(1))   # uma geração por vez por GPU, como na questão
    for si, s in enumerate(slots):
        try:
            with sem:
                content, info = AI.call_ollama(_JUDGE_SYSTEM, _judge_prompt(s['text'], s['candidates'], qmap), node, model or None)
            verdicts = _parse_judge(content)
            with _JOBS_LOCK:
                _JOBS[job_id]['slots'][si] = {'ok': True, 'verdicts': verdicts, 'model': info.get('model'), 'seconds': info.get('seconds')}
        except Exception as e:   # um nó fora do ar ou uma resposta ruim não derruba as outras vagas
            with _JOBS_LOCK:
                _JOBS[job_id]['slots'][si] = {'ok': False, 'error': str(e)[:200]}
    with _JOBS_LOCK:
        _JOBS[job_id]['done'] = True


def compose_nodes():
    """GPUs / modelos, como no seletor da tela da questão."""
    try:
        from topic import ai_question as AI
        if not AI.enabled():
            return {'ok': True, 'nodes': []}
        return {'ok': True, 'nodes': AI.nodes_status()}
    except Exception as e:
        return {'ok': False, 'error': str(e)[:200], 'nodes': []}


def compose_judge_start(request, exam, slots, choice=''):
    """slots: [{text, candidates: [{id}]}] como devolvido por compose_retrieve. Roda em segundo plano."""
    try:
        from topic import ai_question as AI
        if not AI.enabled():
            return {'ok': False, 'error': _('No AI server is configured.')}
    except Exception:
        return {'ok': False, 'error': _('No AI server is configured.')}
    allowed = {q.pk: q for q in _exam_questions(exam)}
    clean = []
    for s in (slots or [])[:COMPOSE_MAX_SLOTS]:
        cands = [{'id': _num(c.get('id'))} for c in (s.get('candidates') or [])[:COMPOSE_CANDIDATES] if _num(c.get('id')) in allowed]
        clean.append({'text': ' '.join(str(s.get('text') or '').split())[:300], 'candidates': cands})
    job_id = hashlib.sha1(('%s-%s-%s' % (request.user.pk, exam.pk, time.time())).encode()).hexdigest()[:16]
    with _JOBS_LOCK:
        for k in [k for k, v in _JOBS.items() if time.time() - v['t'] > 3600]:
            del _JOBS[k]
        _JOBS[job_id] = {'user': request.user.pk, 'exam': exam.pk, 't': time.time(), 'done': False, 'slots': {}}
    node_id, _sep, model = str(choice or '').partition('|')
    node = AI.get_node(node_id or None)
    if model and model not in (next((n for n in AI.nodes_status() if n['id'] == node['id']), {}).get('models') or [model]):
        model = ''
    threading.Thread(target=_judge_run, args=(job_id, clean, allowed, node['id'], model), daemon=True).start()
    return {'ok': True, 'job': job_id, 'total': len(clean)}


def compose_judge_status(request, exam, job_id):
    with _JOBS_LOCK:
        j = _JOBS.get(str(job_id or ''))
        if not j or j['user'] != request.user.pk or j['exam'] != exam.pk:
            return {'ok': False, 'error': 'job not found'}
        return {'ok': True, 'done': j['done'], 'slots': {str(k): v for k, v in j['slots'].items()}}


def compose_apply(request, exam, slots, rebuild):
    """slots: [{name, ids}]. Dá o grupo de cada vaga às questões dela e as marca na prova.
    rebuild: a prova passa a ter SÓ essas questões, e as quantidades por dificuldade (e de QT)
    viram o número de vagas de cada nível, para que cada aluno receba uma questão de cada vaga."""
    from django.db import transaction
    if exam.exam_print == 'answ':
        return {'ok': False, 'error': _('Flow 1 (answer sheet only) has no questions drawn by MCTest.')}
    allowed = {q.pk: q for q in _exam_questions(exam)}
    can = editable_ids(request, list(allowed.values()))
    plan, names, errors = [], set(), []
    for s in (slots or [])[:COMPOSE_MAX_SLOTS]:
        name = ' '.join(str(s.get('name') or '').split())[:50]
        ids = [_num(i) for i in (s.get('ids') or [])][:50]
        qs = [allowed[i] for i in ids if i in allowed]
        if not name or not qs:
            continue
        if name in names:
            errors.append(_('Two slots have the same group name: %(g)s') % {'g': name})
        names.add(name)
        locked = [q.pk for q in qs if q.pk not in can and (q.question_group or '').strip() != name]
        if locked:
            errors.append(_('Slot %(g)s: you cannot change the group of the questions %(ids)s '
                            '(only their creator or a coordinator of the discipline can).') % {'g': name, 'ids': ', '.join('#%d' % i for i in locked)})
        types = {q.question_type for q in qs}
        diffs = {str(q.question_difficulty) for q in qs}
        if len(types) > 1:
            errors.append(_('Slot %(g)s mixes multiple-choice and written questions.') % {'g': name})
        if len(diffs) > 1:
            errors.append(_('Slot %(g)s mixes difficulty levels (%(d)s): the draw by difficulty needs one level per slot.')
                          % {'g': name, 'd': ', '.join(sorted(diffs))})
        plan.append({'name': name, 'qs': qs, 'type': next(iter(types)), 'diff': next(iter(diffs))})
    if not plan:
        return {'ok': False, 'error': _('Choose at least one question in a slot.')}
    if errors:
        return {'ok': False, 'error': '\n'.join(str(e) for e in errors)}
    before = {'questions': exam.questions.count(),
              'by_diff': [_num(getattr(exam, 'exam_number_of_questions_var%d' % i)) for i in range(1, 6)],
              'qt': _num(exam.exam_number_of_questions_text)}
    with transaction.atomic():
        for p in plan:
            for q in p['qs']:
                if (q.question_group or '').strip() != p['name']:
                    q.question_group = p['name']
                    q.save(update_fields=['question_group'])
        ids = [q.pk for p in plan for q in p['qs']]
        if rebuild:
            exam.questions.set(ids)
            for d in range(1, 6):
                setattr(exam, 'exam_number_of_questions_var%d' % d,
                        str(sum(1 for p in plan if p['type'] == 'QM' and p['diff'] == str(d))))
            exam.exam_number_of_questions_text = str(sum(1 for p in plan if p['type'] == 'QT'))
            exam.save()
        else:
            exam.questions.add(*ids)
    after = {'questions': exam.questions.count(),
             'by_diff': [_num(getattr(exam, 'exam_number_of_questions_var%d' % i)) for i in range(1, 6)],
             'qt': _num(exam.exam_number_of_questions_text)}
    # o que o Criar-Variações vai achar da prova agora
    orig = getattr(request, '_messages', None)
    request._messages = _Collect()
    try:
        Utils.validateNumQuestions(request, exam)
        warnings = list(request._messages)
    finally:
        if orig is not None:
            request._messages = orig
        else:
            del request._messages
    return {'ok': True, 'before': before, 'after': after, 'slots': len(plan), 'warnings': warnings}


# ---------------------------------------------------------------- variations: space and lifecycle
# The grades do not depend on the variations once corrected (StudentExam / StudentExamQuestion keep the
# answer and the order of the alternatives); the variations only serve to print, to read the QR codes and
# for the feedback. When the exam has no classroom left (or all of them expired: Period + 5 years), its
# author can delete them to free space; Create Variations draws new ones if they are needed again.
def storage_info(request, exam):
    from django.db.models import Count, Sum
    from django.db.models.functions import Length
    agg = exam.variationsExams2.aggregate(n=Count('pk'), b=Sum(Length('variation')))
    rooms = list(exam.classrooms.all())
    students = sum(c.students.count() for c in rooms)
    active = [c for c in rooms if not c.expired]
    is_author = exam.exam_who_created_id == request.user.pk
    # the author can always delete them; with an active classroom the confirmation warns harder
    # (sheets already printed and not corrected yet could no longer be read)
    can_free = bool(agg['n']) and is_author
    why = _('Only the author of the exam can free this space.') if agg['n'] and not is_author else ''
    try:
        wanted = int(exam.exam_variations or 0)
    except ValueError:
        wanted = 0
    return {'ok': True, 'n': agg['n'] or 0, 'mb': round((agg['b'] or 0) / 1048576.0, 1), 'kb': round((agg['b'] or 0) / 1024.0),
            'students': students, 'rooms': len(rooms), 'active_rooms': len(active), 'wanted': wanted,
            'is_author': is_author, 'can_free': can_free, 'why': why,
            'archived': not active, 'corrected': exam.studentExams2.count()}


def free_variations(request, exam):
    info = storage_info(request, exam)
    if not info['can_free']:
        return {'ok': False, 'error': info['why'] or _('There are no variations to delete.')}
    n = info['n']
    exam.variationsExams2.all().delete()
    return {'ok': True, 'deleted': n, 'mb': info['mb'],
            'message': _('%(n)d variations deleted (%(mb)s MB freed). Grades and answers of the students were kept.') % {'n': n, 'mb': info['mb']}}
