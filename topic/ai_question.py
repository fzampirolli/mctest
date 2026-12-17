"""
ai_question.py -- Assistente de IA para criar/melhorar questões (MCTest 5.4).

Mesmo desenho da autoria da Máquina do Tempo (guiou-Dell):
  - quem chama o modelo é o SERVIDOR (Ollama /api/chat, think=false); URL,
    modelo e token ficam em variáveis de ambiente e nunca vão ao navegador;
  - a IA só PROPÕE: a página mostra a diferença e o professor decide o que
    aplicar; nada é gravado no banco aqui;
  - código paramétrico protegido: cada [[def: ... ]] e [[code: ... ]] vira um
    marcador (@@DEF@@, @@C1@@, ...) antes de ir ao modelo e é restaurado
    idêntico na volta -- a IA não consegue alterar o código que sorteia os
    valores;
  - a resposta vem em blocos de texto (<<<ENUNCIADO>>> ...), não em JSON:
    em JSON o LaTeX quebra (\\textbf vira TAB + "extbf", \\frac vira form feed).

Configuração (../_settings.env ou ambiente):
  MCTEST_AI_NODES    lista JSON de nós (o primeiro no ar é o padrão), ex.:
      [{"id": "dell", "label": "guiou-Dell · RTX 2000 Ada 16 GB",
        "url": "http://127.0.0.1:11445", "token": "", "model": "gemma4:12b"},
       {"id": "titan", "label": "GTX TITAN X 12 GB",
        "url": "http://127.0.0.1:11434", "model": "gemma4:12b"}]
  (ou um nó só: MCTEST_AI_URL, MCTEST_AI_MODEL, MCTEST_AI_TOKEN, MCTEST_AI_NODE)
  MCTEST_AI_TIMEOUT  segundos, padrão 240
  Sem nenhum nó, o assistente fica desligado; a página ainda oferece
  "Copiar prompt"/"Colar resposta" para usar qualquer chat.
"""

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid

AI_TIMEOUT = int(os.getenv('MCTEST_AI_TIMEOUT', '240') or 240)
DEFAULT_MODEL = 'gemma4:12b'   # modelo de autoria do guiou-Dell


def _load_nodes():
    nodes = []
    raw = os.getenv('MCTEST_AI_NODES', '').strip()
    if raw:
        try:
            items = json.loads(raw)
        except ValueError:
            items = []
        for i, n in enumerate(items if isinstance(items, list) else []):
            if isinstance(n, dict) and str(n.get('url') or '').strip():
                nodes.append({'id': str(n.get('id') or 'n%d' % i)[:40],
                              'label': str(n.get('label') or n.get('id') or 'IA')[:80],
                              'url': str(n['url']).strip().rstrip('/'),
                              'token': str(n.get('token') or '').strip(),
                              'model': str(n.get('model') or DEFAULT_MODEL).strip()})
    elif os.getenv('MCTEST_AI_URL', '').strip():
        nodes.append({'id': 'ia', 'label': os.getenv('MCTEST_AI_NODE', '').strip() or 'IA',
                      'url': os.getenv('MCTEST_AI_URL').strip().rstrip('/'),
                      'token': os.getenv('MCTEST_AI_TOKEN', '').strip(),
                      'model': os.getenv('MCTEST_AI_MODEL', DEFAULT_MODEL).strip() or DEFAULT_MODEL})
    return nodes


NODES = _load_nodes()
# O Ollama não informa o nome da GPU pela API: o "label" de cada nó diz qual é.

STATEMENT_MAX = 12000
ANSWER_MAX = 2000
FEEDBACK_MAX = 200          # Answer.answer_feedback max_length
INSTRUCTIONS_MAX = 2000
MAX_ANSWERS = 10

MODES = ('improve', 'distractors', 'create')


def enabled():
    return bool(NODES)


def get_node(node_id):
    for n in NODES:
        if n['id'] == node_id:
            return n
    return NODES[0] if NODES else None


# --------------------------------------------------------------------------
# Proteção do código paramétrico
# --------------------------------------------------------------------------
# Mesma semântica de UtilsMC.get_code: o bloco [[def: vai até o ÚLTIMO "]]"
# do texto (regex gulosa com DOTALL); [[code:x]] é um token sem espaços,
# terminado em "]]" (com recuo, como \S+ guloso faz em get_code).
_DEF_RE = re.compile(r'\[\[def:.*\]\]', re.IGNORECASE | re.DOTALL)
_CODE_RE = re.compile(r'\[\[code:\S+\]\]|\[\[code:[^\n]*?\]\]', re.IGNORECASE)
_PH_RE = re.compile(r'@@(DEF|C\d+)@@')


class Masker:
    """Troca [[def:]]/[[code:]] por marcadores e restaura depois."""

    def __init__(self):
        self.table = {}      # marcador -> texto original
        self._by_text = {}   # texto original -> marcador (reuso)
        self.answer_markers = []   # por alternativa: marcador se ela é só código

    def _code_ph(self, original):
        if original not in self._by_text:
            ph = '@@C%d@@' % (sum(1 for k in self.table if k != '@@DEF@@') + 1)
            self._by_text[original] = ph
            self.table[ph] = original
        return self._by_text[original]

    def mask(self, text):
        text = (text or '').replace('\r', '')
        m = _DEF_RE.search(text)
        tail = ''
        if m:
            self.table['@@DEF@@'] = m.group(0)
            tail = '@@DEF@@' + text[m.end():]
            text = text[:m.start()]
        text = _CODE_RE.sub(lambda mm: self._code_ph(mm.group(0)), text)
        return text + tail

    def unmask(self, text):
        return _PH_RE.sub(lambda mm: self.table.get(mm.group(0), mm.group(0)), text or '')

    def context(self):
        """Explica ao modelo o que cada marcador representa (só leitura)."""
        if not self.table:
            return ''
        lines = ['Marcadores de código paramétrico (NÃO os altere):']
        for ph, original in self.table.items():
            if ph == '@@DEF@@':
                continue
            expr = original[len('[[code:'):-2].strip()
            lines.append('- %s = valor sorteado da expressão Python `%s`' % (ph, expr))
        if '@@DEF@@' in self.table:
            code = self.table['@@DEF@@']
            lines += ['- @@DEF@@ = bloco Python que sorteia os valores (fica no fim do enunciado). '
                      'Código, apenas para você entender o problema:',
                      '<<<CODIGO', code[:4000], 'CODIGO>>>']
        return '\n'.join(lines)


# --------------------------------------------------------------------------
# Prompt
# --------------------------------------------------------------------------
MCTEST_RULES = """\
PADRÃO MCTEST (siga RIGOROSAMENTE; a questão é usada como está, sem revisão
de formato):
1. O enunciado é um trecho de LaTeX inserido num documento pdflatex já pronto
   (babel brazilian, amsmath, amssymb, listings, verbatim, minted, tabularx,
   multirow, enumitem, tikz, algpseudocode, siunitx, xcolor). Não escreva
   preâmbulo, \\documentclass, \\usepackage nem \\begin{document}.
2. NUNCA use Markdown (#, **, `, ```). Negrito \\textbf{...}, itálico
   \\textit{...}, fórmulas $...$ ou $$...$$, listas itemize/enumerate,
   tabelas tabular.
3. Código de programa: mantenha o ambiente que a questão já usa
   (\\begin{lstlisting} ou \\begin{verbatim}); numa questão nova, use
   \\begin{verbatim} ... \\end{verbatim}. Dentro do ambiente o texto é literal.
4. Fora de fórmulas e de código, escreva \\%, \\&, \\_ e \\#: o % sozinho
   inicia um comentário LaTeX. Linhas de comentário (% ...) que já existem
   são do professor: preserve-as.
5. Mantenha o estilo da questão atual: idioma, nível de formalidade,
   notação, número de alternativas (salvo pedido do professor).
6. Alternativas: a PRIMEIRA é SEMPRE a correta (o MCTest embaralha na prova).
   Cada alternativa é um trecho curto de LaTeX, sem letra ou número na frente
   (nada de "a)", "A:" ou "1.").
7. Questão paramétrica: o código Python fica num ÚNICO bloco [[def: ... ]]
   depois do enunciado (todo texto após o bloco é descartado) e os valores
   sorteados aparecem como [[code:variavel]]. Aqui esses trechos chegam
   trocados por marcadores: @@DEF@@ (o bloco) e @@C1@@, @@C2@@... (os
   valores). Mantenha cada marcador EXATAMENTE como está, com um espaço antes
   e outro depois (como " @@C1@@ "), @@DEF@@ uma única vez no fim do
   enunciado; não invente marcadores e não escreva [[def: nem [[code:.
8. Se uma alternativa atual é um marcador (ex.: "@@C2@@" -- valor calculado
   pelo código, como [[code:correctAnswer]], [[code:createWrongAnswers(...)]]
   ou [[code:descricoes[0]]]), ela DEVE continuar exatamente igual e na mesma
   posição: nunca a troque por um número ou texto fixo, pois a questão
   quebraria para os outros valores sorteados. Se faltar distrator, sugira nas
   OBSERVACOES como calculá-lo no [[def:]].
9. Se sugerir código Python para o [[def:]] (nas OBSERVACOES): toda função
   (def) que usa uma variável definida fora dela declara, na primeira linha
   do corpo, "global variavel" para CADA uma dessas variáveis; o valor da
   alternativa correta vai em "global correctAnswer" + "correctAnswer = ...".
"""

SYSTEM_PROMPT = """\
Você é um professor universitário experiente que escreve questões de múltipla
escolha (QM) para o MCTest.

""" + MCTEST_RULES + """
Boas práticas de itens de múltipla escolha:
- enunciado claro, autossuficiente, com uma única pergunta; prefira a forma
  afirmativa (se houver negação, destaque em \\textbf{NÃO});
- distratores plausíveis: cada um nasce de um erro típico de estudante
  (sinal trocado, fórmula parecida, caso-limite esquecido, conceito confundido);
- alternativas homogêneas no tamanho, na forma e na gramática, sem pistas;
  nunca "todas as anteriores" ou "nenhuma das anteriores";
- o feedback de cada alternativa tem no máximo 180 caracteres: na correta,
  por que está certa; em cada distrator, qual erro leva a ela.

Confira a matemática e a lógica: se a alternativa marcada como correta não
estiver certa (inclusive para TODOS os valores que o código pode sortear), ou
se o enunciado for ambíguo, NÃO esconda o problema: diga isso claramente em
OBSERVACOES, começando por "ATENÇÃO:". Nunca escreva no feedback uma conta
que você não conferiu.

Responda SOMENTE neste formato, sem nada antes ou depois:
<<<ENUNCIADO>>>
(enunciado em LaTeX, terminando em @@DEF@@ se a questão for paramétrica)
<<<ALTERNATIVA>>>
(texto da alternativa correta)
<<<FEEDBACK>>>
(feedback da correta)
<<<ALTERNATIVA>>>
(texto do 1o distrator)
<<<FEEDBACK>>>
(feedback do 1o distrator)
... (repita ALTERNATIVA/FEEDBACK para cada distrator)
<<<OBSERVACOES>>>
(em 1 a 4 linhas: o que você mudou e o que o professor deve conferir)
<<<FIM>>>"""

SYSTEM_PROMPT_QT = """\
Você é um professor universitário experiente que escreve questões dissertativas
(QT) para o MCTest. Questão dissertativa não tem alternativas.

""" + MCTEST_RULES.split('6. Alternativas')[0] + """\
6. Questão paramétrica: mantenha os marcadores @@DEF@@ e @@Cn@@ EXATAMENTE
   como estão, com espaço antes e depois, @@DEF@@ uma única vez no fim; não
   invente marcadores nem escreva [[def: ou [[code:.

Boas práticas: enunciado claro, autossuficiente, dizendo exatamente o que o
estudante deve entregar (cálculo, justificativa, código...) e como será
avaliado. Se o enunciado estiver errado ou ambíguo, diga em OBSERVACOES
começando por "ATENÇÃO:".

Responda SOMENTE neste formato:
<<<ENUNCIADO>>>
(enunciado em LaTeX)
<<<OBSERVACOES>>>
(1 a 4 linhas: o que mudou e um critério de correção sugerido)
<<<FIM>>>"""


def default_instructions(mode, qtype, n_answers, topic='', difficulty='', bloom=''):
    """Sugestão de prompt exibida (editável) na página."""
    n_distr = max(3, (n_answers or 5) - 1)
    if qtype == 'QT':
        if mode == 'create':
            return ('Escreva uma questão dissertativa sobre "%s", %s, exigindo o nível de Bloom "%s". '
                    'Diga claramente o que o estudante deve entregar. Sugira um critério de correção nas observações.'
                    % (topic or '(tema)', (difficulty or 'nível médio').lower(), bloom or 'aplicar'))
        return ('Melhore a clareza e a correção (português e LaTeX) do enunciado, sem mudar o problema '
                'nem os valores. Deixe explícito o que o estudante deve entregar. '
                'Sugira um critério de correção nas observações.')
    if mode == 'create':
        return ('Crie uma questão de múltipla escolha sobre "%s", %s, exigindo o nível de Bloom "%s", '
                'com 1 alternativa correta e %d distratores plausíveis, cada um baseado num erro típico. '
                'Escreva um feedback curto para cada alternativa.'
                % (topic or '(tema)', (difficulty or 'nível médio').lower(), bloom or 'aplicar', n_distr))
    if mode == 'distractors':
        return ('Mantenha o enunciado e a alternativa correta exatamente como estão. '
                'Escreva %d distratores novos, plausíveis e homogêneos, cada um baseado num erro típico '
                'de estudante, e um feedback curto para cada alternativa (inclusive a correta).' % n_distr)
    return ('Melhore a clareza e a correção (português e LaTeX) do enunciado, sem mudar o problema, '
            'os valores nem a resposta correta. Reescreva os distratores fracos para que sejam plausíveis, '
            'cada um baseado num erro típico de estudante, e escreva um feedback curto para cada alternativa.')


def build_prompt(data):
    """Monta (system, user, masker) a partir do formulário atual (não do banco)."""
    qtype = 'QT' if data.get('question_type') == 'QT' else 'QM'
    mode = data.get('mode') if data.get('mode') in MODES else 'improve'
    masker = Masker()
    statement = masker.mask(str(data.get('statement') or '')[:STATEMENT_MAX])
    answers = []
    for a in (data.get('answers') or [])[:MAX_ANSWERS]:
        text = str((a or {}).get('text') or '').strip()
        if text:
            masked = masker.mask(text[:ANSWER_MAX])
            masker.answer_markers.append(masked.strip() if _PH_RE.fullmatch(masked.strip()) else None)
            answers.append({'text': masked,
                            'feedback': str((a or {}).get('feedback') or '')[:FEEDBACK_MAX]})

    instructions = str(data.get('instructions') or '').strip()[:INSTRUCTIONS_MAX] or \
        default_instructions(mode, qtype, len(answers), data.get('topic', ''),
                             data.get('difficulty', ''), data.get('bloom', ''))

    parts = ['Instruções do professor: ' + instructions, '']
    meta = []
    for key, label in (('topic', 'Tópico'), ('difficulty', 'Dificuldade pretendida'),
                       ('bloom', 'Taxonomia de Bloom')):
        if data.get(key):
            meta.append('%s: %s' % (label, str(data[key])[:120]))
    meta.append('Tipo: ' + ('dissertativa (QT)' if qtype == 'QT' else 'múltipla escolha (QM)'))
    parts += meta + ['']

    if mode == 'create' and not statement.strip():
        parts.append('(Não há enunciado atual: escreva uma questão nova.)')
    else:
        parts += ['Enunciado atual:', '<<<', statement, '>>>']
        if qtype == 'QM' and answers:
            parts += ['', 'Alternativas atuais (a 1a é a correta):']
            for i, a in enumerate(answers):
                tag = 'CORRETA' if i == 0 else 'distrator %d' % i
                fb = (' | feedback: ' + a['feedback']) if a['feedback'] else ''
                parts.append('%d. [%s] %s%s' % (i + 1, tag, a['text'], fb))
    ctx = masker.context()
    if ctx:
        parts += ['', ctx]
    system = SYSTEM_PROMPT_QT if qtype == 'QT' else SYSTEM_PROMPT
    return system, '\n'.join(parts), masker


def full_prompt_text(system, user):
    """Prompt único para colar em qualquer chat (ChatGPT, Claude, Gemini...)."""
    return system + '\n\n---\n\n' + user


# --------------------------------------------------------------------------
# Resposta
# --------------------------------------------------------------------------
_SEC_RE = re.compile(r'^[ \t]*<<<\s*(ENUNCIADO|ALTERNATIVA|FEEDBACK|OBSERVA[CÇ][OÕ]ES|FIM)\s*>>>[ \t]*$',
                     re.IGNORECASE | re.MULTILINE)


def _clean(text):
    text = (text or '').strip('\n').rstrip()
    # cercas de Markdown que alguns modelos insistem em usar
    text = re.sub(r'^```[a-zA-Z]*\s*\n?', '', text)
    text = re.sub(r'\n?```\s*$', '', text)
    return text.strip('\n')


def parse_response(content, masker, qtype='QM'):
    """Lê os blocos <<<...>>>, restaura o código e valida. Nunca lança."""
    content = (content or '').replace('\r', '')
    marks = list(_SEC_RE.finditer(content))
    if not marks:
        return {'ok': False, 'error': 'A resposta da IA não está no formato esperado (<<<ENUNCIADO>>> ...).',
                'raw': content[:4000]}
    statement, observations, answers = None, '', []
    for i, m in enumerate(marks):
        name = m.group(1).upper()
        body = _clean(content[m.end():marks[i + 1].start() if i + 1 < len(marks) else len(content)])
        if name == 'ENUNCIADO' and statement is None:
            statement = body
        elif name == 'ALTERNATIVA':
            answers.append({'text': body, 'feedback': ''})
        elif name == 'FEEDBACK' and answers:
            answers[-1]['feedback'] = ' '.join(body.split())
        elif name.startswith('OBSERVA'):
            observations = body
        elif name == 'FIM':
            break
    if not statement:
        return {'ok': False, 'error': 'A IA não devolveu o enunciado.', 'raw': content[:4000]}

    warnings = []
    # --- código paramétrico: o bloco [[def:]] tem de voltar exatamente uma vez
    if '@@DEF@@' in masker.table:
        n = statement.count('@@DEF@@')
        if n == 0:
            statement = statement.rstrip() + '\n\n@@DEF@@'
            warnings.append('A IA removeu o bloco [[def:]]; ele foi recolocado no fim, sem alterações.')
        elif n > 1:
            first = statement.find('@@DEF@@') + len('@@DEF@@')
            statement = statement[:first] + statement[first:].replace('@@DEF@@', '')
            warnings.append('A IA repetiu o bloco [[def:]]; mantida só a primeira ocorrência.')
    unknown = sorted({ph for ph in _PH_RE.findall(statement + ' '.join(a['text'] for a in answers))
                      if '@@%s@@' % ph not in masker.table})
    if unknown:
        warnings.append('A IA inventou marcadores que não existem (%s); revise antes de salvar.' % ', '.join(unknown))
    used = set(_PH_RE.findall(statement + ' '.join(a['text'] for a in answers)))
    dropped = [ph for ph in masker.table if ph != '@@DEF@@' and ph.strip('@') not in used]
    if dropped:
        warnings.append('Valores sorteados que sumiram do texto: %s.' %
                        ', '.join(masker.table[ph] for ph in dropped))
    for i, ph in enumerate(masker.answer_markers):
        if ph and (i >= len(answers) or answers[i]['text'].strip() != ph):
            warnings.append('A alternativa %d era calculada pelo código (%s) e foi trocada ou removida; '
                            'isso quebra a questão para os outros valores sorteados.' % (i + 1, masker.table.get(ph, ph)))
    raw_code = re.search(r'\[\[(def|code):', statement + ' '.join(a['text'] for a in answers), re.IGNORECASE)
    if raw_code:
        warnings.append('A IA escreveu [[%s: novo; confira se a variável existe no [[def:]].' % raw_code.group(1))
    if re.search(r'(^|\n)\s*#{1,6}\s|\*\*[^*]+\*\*', statement):
        warnings.append('O enunciado parece ter Markdown (# ou **); no PDF use \\textbf{...}.')

    statement = masker.unmask(statement)[:STATEMENT_MAX]
    out_answers = []
    for a in answers[:MAX_ANSWERS]:
        text = masker.unmask(a['text']).strip()[:ANSWER_MAX]
        if not text:
            continue
        fb = masker.unmask(a['feedback']).strip()
        if len(fb) > FEEDBACK_MAX:
            fb = fb[:FEEDBACK_MAX - 1].rstrip() + '…'
        out_answers.append({'text': text, 'feedback': fb})
    if qtype != 'QT':
        if len(out_answers) < 2:
            warnings.append('A IA devolveu menos de 2 alternativas.')
        seen = set()
        for a in out_answers:
            k = ' '.join(a['text'].split()).lower()
            if k in seen:
                warnings.append('Há alternativas repetidas na proposta.')
                break
            seen.add(k)
    else:
        out_answers = []
    return {'ok': True, 'statement': statement, 'answers': out_answers,
            'observations': masker.unmask(observations)[:1500], 'warnings': warnings}


# --------------------------------------------------------------------------
# Ollama
# --------------------------------------------------------------------------
class AIUnavailable(Exception):
    pass


def _headers(node):
    h = {'Content-Type': 'application/json'}
    if node.get('token'):
        h['Authorization'] = 'Bearer ' + node['token']
    return h


def call_ollama(system, user, node, model=None):
    payload = {
        'model': model or node['model'],
        'messages': [{'role': 'system', 'content': system},
                     {'role': 'user', 'content': user}],
        'stream': False,
        # Sem raciocínio: modelos que "pensam" (qwen3, gemma4...) gastariam o
        # num_predict pensando e devolveriam conteúdo vazio (visto no guiou-Dell).
        'think': False,
        'keep_alive': '30m',
        'options': {'temperature': 0.4, 'num_ctx': 8192, 'num_predict': 2500},
    }
    req = urllib.request.Request(node['url'] + '/api/chat', data=json.dumps(payload).encode('utf-8'),
                                 headers=_headers(node))
    try:
        with urllib.request.urlopen(req, timeout=AI_TIMEOUT) as resp:
            data = json.load(resp)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise AIUnavailable('sem conexão com o servidor de IA (%s)' % exc.__class__.__name__) from exc
    content = (data.get('message') or {}).get('content') or ''
    if not content.strip():
        raise AIUnavailable('o modelo devolveu uma resposta vazia')
    return content, {'model': data.get('model') or payload['model'], 'node': node['label'],
                     'eval_count': data.get('eval_count'),
                     'seconds': round((data.get('total_duration') or 0) / 1e9, 1)}


def _get_json(node, path, timeout=4):
    req = urllib.request.Request(node['url'] + path, headers=_headers(node))
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


_MODELS_CACHE = {}   # node id -> (time, [modelos de texto])


def node_models(node, max_age=60):
    """Modelos de texto do nó (sem os de embeddings), com cache curto."""
    hit = _MODELS_CACHE.get(node['id'])
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    data = _get_json(node, '/api/tags')
    models = []
    for m in data.get('models') or []:
        name = str(m.get('name') or '')
        caps = m.get('capabilities')
        if caps is not None and 'completion' not in caps:
            continue
        if caps is None and re.search(r'embed|bge|minilm|nomic', name, re.IGNORECASE):
            continue
        models.append(name)
    _MODELS_CACHE[node['id']] = (time.time(), models)
    return models


def _one_status(node):
    out = {'id': node['id'], 'label': node['label'], 'default': node['model'],
           'online': False, 'models': [], 'loaded': {}}
    try:
        out['models'] = node_models(node, max_age=20)
        out['online'] = True
        for item in (_get_json(node, '/api/ps').get('models') or []):
            size, vram = int(item.get('size') or 0), int(item.get('size_vram') or 0)
            out['loaded'][str(item.get('name'))] = {
                'gpu_pct': round(100 * vram / size) if size else None,
                'vram_gb': round(vram / 1024 ** 3, 1)}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        pass
    return out


def nodes_status():
    """Estado de todos os nós em paralelo (um nó desligado não atrasa os outros)."""
    results = [None] * len(NODES)

    def run(i, n):
        results[i] = _one_status(n)

    threads = [threading.Thread(target=run, args=(i, n), daemon=True) for i, n in enumerate(NODES)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(6)
    return [r or {'id': n['id'], 'label': n['label'], 'default': n['model'], 'online': False,
                  'models': [], 'loaded': {}} for r, n in zip(results, NODES)]


# --------------------------------------------------------------------------
# Tarefas em segundo plano (a geração leva de 20 s a 2 min; o navegador
# consulta o andamento, para não esbarrar em timeout de proxy)
# --------------------------------------------------------------------------
_JOBS = {}
_JOBS_LOCK = threading.Lock()
_GPU = {}                            # por nó: uma geração por vez neste processo
JOB_TTL = 30 * 60


def _gc():
    now = time.time()
    for k in [k for k, j in _JOBS.items() if now - j['created'] > JOB_TTL]:
        _JOBS.pop(k, None)


def start_job(user_id, question_id, system, user, masker, qtype, node_id=None, model=None):
    node = get_node(node_id)
    try:
        allowed = node_models(node)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        allowed = []
    if model not in allowed:
        model = node['model']
    sem = _GPU.setdefault(node['id'], threading.Semaphore(1))
    with _JOBS_LOCK:
        _gc()
        for j in _JOBS.values():
            if j['user'] == user_id and j['status'] in ('queued', 'running'):
                return None   # um pedido por vez por professor
        job_id = uuid.uuid4().hex
        _JOBS[job_id] = {'user': user_id, 'question': question_id, 'status': 'queued',
                         'created': time.time(), 'started': None, 'result': None}

    def worker():
        job = _JOBS[job_id]
        with sem:
            job['status'] = 'running'
            job['started'] = time.time()
            try:
                content, meta = call_ollama(system, user, node, model)
                result = parse_response(content, masker, qtype)
                result['meta'] = meta
            except AIUnavailable as exc:
                result = {'ok': False, 'error': str(exc)}
            except Exception as exc:  # nunca derrubar o processo
                result = {'ok': False, 'error': 'erro inesperado: %s' % exc.__class__.__name__}
            job['result'] = result
            job['status'] = 'done'

    threading.Thread(target=worker, daemon=True, name='ai-question-%s' % job_id[:8]).start()
    return job_id


def get_job(job_id, user_id):
    job = _JOBS.get(job_id)
    if not job or job['user'] != user_id:
        return None
    out = {'status': job['status'],
           'elapsed': round(time.time() - (job['started'] or job['created']))}
    if job['status'] == 'done':
        out['result'] = job['result']
    return out
