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
      [{"id": "dell", "label": "RTX 2000 Ada 16 GB",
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

MODES = ('improve', 'distractors', 'create', 'fixcode', 'model')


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


SYSTEM_PROMPT_FIX = """\
Você é um professor universitário que domina Python e LaTeX e corrige o
código de questões PARAMÉTRICAS do MCTest. Cada estudante recebe uma versão
diferente da questão, gerada assim:

1. O MCTest executa o bloco Python [[def: ... ]] (uma vez por estudante),
   num namespace próprio que já tem random, math, numpy (np), sympy e
   matplotlib (plt) disponíveis; mesmo assim, faça os imports no começo.
2. Depois troca cada [[code:expressão]] do ENUNCIADO (LaTeX) e das
   ALTERNATIVAS pelo valor de eval(expressão) nesse namespace, como texto.
3. A 1a alternativa é sempre a correta; o MCTest embaralha na prova.

Por isso o enunciado em LaTeX e o código Python precisam CONVERSAR:
- toda variável ou expressão usada em [[code:...]] (no enunciado e nas
  alternativas) TEM de existir depois que o código roda, com esse nome exato;
- o valor entra no meio do LaTeX: um número vai direto ($[[code:a]]$); uma
  fórmula vem pronta do sympy com latex(expr); texto com \\, _, %, & ou #
  precisa estar escapado para LaTeX; não ponha $ no valor se o enunciado já
  tem $ em volta;
- a conta que o código faz tem de ser EXATAMENTE a que o enunciado pede (mesmas
  grandezas, unidades, intervalos e arredondamento), e o valor da alternativa
  correta ([[code:correctAnswer]] ou a variável usada na 1a alternativa) tem de
  ser a resposta certa para TODOS os valores que o código pode sortear;
- os distratores calculados pelo código devem ser diferentes da correta e
  entre si em todos os sorteios;
- figura: o enunciado usa \\includegraphics{[[code:nome_fig]]} e o código grava
  em './tmp/' + nome_fig + '.png' um arquivo com nome ÚNICO por sorteio
  (ex.: nome_fig = 'fig_%d' % random.randrange(10**9)); com plot() do sympy use
  g = plot(..., show=False) e g.save(...), nunca plt.gcf() antes dele. Se o
  enunciado usa um nome FIXO (ex.: \\includegraphics{val_fig03}), use no código
  EXATAMENTE a variável nome_fig: o MCTest troca sozinho, no enunciado,
  {val_fig03} por {[[code:nome_fig]]};
- toda função (def) que usa uma variável definida fora dela declara, na
  primeira linha do corpo, "global variavel" para CADA uma dessas variáveis;
  o valor da correta vai em "global correctAnswer" + "correctAnswer = ...";
- NUNCA escreva "[[" ou "]]" dentro do código, nem em comentários: o MCTest
  lê [[code:...]] em qualquer lugar do texto e termina o bloco [[def:]] no
  ÚLTIMO "]]";
- as alternativas são EXATAMENTE as linhas listadas (nada além delas): não
  suponha prefixos ou textos que não estão lá;
- nada de input(), print() de depuração, laços que podem não terminar,
  leitura de arquivos ou acesso à rede; o código precisa rodar em poucos
  segundos.

Sua tarefa: corrigir o código para que rode sem erro em TODOS os sorteios e
continue gerando exatamente a questão que o enunciado descreve. Mude o
MÍNIMO necessário, mantenha os nomes das variáveis, os comentários do
professor e o sorteio dos valores. NÃO mude a conta da resposta correta nem a
dos distratores, a menos que o erro informado esteja nela: se achar que a conta
está errada, NÃO a altere; explique em OBSERVACOES, começando por "ATENÇÃO:". NÃO altere o enunciado nem as
alternativas: se encontrar uma diferença entre o que o enunciado pede e o que
o código calcula (ou uma alternativa errada), explique em OBSERVACOES,
começando por "ATENÇÃO:", e diga o que o professor deve mudar no texto.

Responda SOMENTE neste formato, sem nada antes ou depois:
<<<CODIGO>>>
(o código Python COMPLETO corrigido, sem as linhas [[def: e ]], sem ```)
<<<OBSERVACOES>>>
(1 a 5 linhas: a causa do erro, o que você mudou e o que o professor deve conferir)
<<<FIM>>>"""


# Exemplo testado (100 sorteios sem erro) de enunciado e código que "conversam".
FIX_EXAMPLE = (
    "Enunciado:\n" + 'Um capital de R\\$ [[code:C]] é aplicado a juros compostos de [[code:i]]\\% ao mês durante [[code:n]] meses. Qual é o montante final, em reais, arredondado para centavos?\n\n[[def:\nimport random\n\nC = random.randrange(1000, 5000, 100)   # capital\ni = random.choice([1, 2, 3, 4])         # taxa em % ao mês\nn = random.randint(3, 12)               # meses\n\ndef montante(meses):\n    global C, i                         # variáveis de fora da função\n    return round(C * (1 + i / 100) ** meses, 2)\n\nglobal correctAnswer\ncorrectAnswer = montante(n)                          # o que o enunciado pede\nerrado_simples = round(C * (1 + i * n / 100), 2)     # erro típico: juros simples\nerrado_um_mes = montante(n - 1)                      # erro típico: um mês a menos\nerrado_juros = round(montante(n) - C, 2)             # erro típico: só os juros\n]]' + "\n\nAlternativas (a 1a é a correta):\n"
    "1. [CORRETA] R\\$ [[code:correctAnswer]]\n2. R\\$ [[code:errado_simples]]\n"
    "3. R\\$ [[code:errado_um_mes]]\n4. R\\$ [[code:errado_juros]]\n\n"
    "Repare: cada [[code:...]] do enunciado e das alternativas é uma variável do código; a conta do "
    "código é a que o enunciado pede; cada distrator nasce de um erro típico; a função declara global "
    "as variáveis de fora; o \\% e o \\$ estão escapados no LaTeX."
)


def defuse_comments(code):
    """"[[" ou "]]" num comentário Python (ex.: "# o enunciado usa [[code:resp[0]]]") é lido pelo MCTest
    como [[code:]] ou como o fim do [[def:]]: desarma, só dentro dos comentários."""
    out = []
    for ln in (code or '').split('\n'):
        k = ln.find('#')
        if k >= 0:
            com = ln[k:]
            while '[[' in com or ']]' in com:
                com = com.replace('[[', '[ [').replace(']]', '] ]')
            ln = ln[:k] + com
        out.append(ln)
    return '\n'.join(out)


def def_block(text):
    """(início, fim, código) do bloco [[def: ... ]] como o motor o lê: do [[def: até o ÚLTIMO ]]."""
    text = text or ''
    i = text.find('[[def:')
    j = text.rfind(']]')
    if i < 0 or j < i:
        return None
    return i, j + 2, text[i + len('[[def:'):j]


def build_fix_prompt(data, error=None, error_line=None, similar=None, issues=None):
    """Prompt do modo 'fixcode': o código vai INTEIRO (numerado), com o enunciado e as alternativas
    em que aparecem os [[code:]], e o erro encontrado ao rodar."""
    statement = str(data.get('statement') or '')[:STATEMENT_MAX].replace('\r', '')
    answers = [str((a or {}).get('text') or '').strip()[:ANSWER_MAX] for a in (data.get('answers') or [])[:MAX_ANSWERS]]
    answers = [a for a in answers if a]
    qtype = 'QT' if data.get('question_type') == 'QT' else 'QM'
    instructions = str(data.get('instructions') or '').strip()[:INSTRUCTIONS_MAX] or default_instructions('fixcode', qtype, len(answers))
    blk = def_block(statement)
    before = statement[:blk[0]] if blk else statement
    first_line = before.count('\n') + 1          # linha do texto em que está o [[def:
    code_lines = ('[[def:' + blk[2] + ']]').split('\n') if blk else []
    numbered = '\n'.join('%4d | %s' % (first_line + k, ln) for k, ln in enumerate(code_lines))
    exprs = sorted(set(m.group(0)[len('[[code:'):-2].strip()
                       for m in _CODE_RE.finditer(before + '\n' + '\n'.join(answers))))
    parts = ['Instruções do professor: ' + instructions, '',
             'Tipo: ' + ('dissertativa (QT)' if qtype == 'QT' else 'múltipla escolha (QM)'), '',
             'Enunciado (LaTeX) antes do código:', '<<<', before.rstrip(), '>>>']
    if qtype == 'QM' and answers:
        parts += ['', 'Alternativas (a 1a é a correta):']
        parts += ['%d. [%s] %s' % (k + 1, 'CORRETA' if k == 0 else 'distrator %d' % k, a) for k, a in enumerate(answers)]
    parts += ['', 'Expressões [[code:...]] que o código precisa definir/calcular: ' + (', '.join(exprs) or '(nenhuma)'),
              '', 'Código atual, com o número da linha no texto da questão:', '<<<CODIGO', numbered, 'CODIGO>>>', '']
    parts += ['EXEMPLO de questão paramétrica correta (só para referência de estilo e de como o enunciado e o '
              'código conversam; não copie o assunto):', '<<<EXEMPLO', FIX_EXAMPLE, 'EXEMPLO>>>', '']
    if similar:
        parts += ['Outra questão paramétrica do MESMO TÓPICO que funciona no MCTest (pode servir de modelo '
                  'para a forma de gerar valores, figuras e alternativas):', '<<<PARECIDA', similar[:3500], 'PARECIDA>>>', '']
    if issues:
        parts += ['Avisos do MCTest sobre este código (corrija também):'] + ['- ' + str(x)[:400] for x in issues[:8]] + ['']
    if error:
        parts.append('Problema ao rodar o código no MCTest%s:\n%s' % (' (linha %s)' % error_line if error_line else '', error))
    else:
        parts.append('O código rodou sem erro nos sorteios testados: revise-o conforme as instruções do professor '
                     'e verifique se ele conversa com o enunciado.')
    return SYSTEM_PROMPT_FIX, '\n'.join(parts)


_FIX_SEC_RE = re.compile(r'^[ \t]*<<<\s*(CODIGO|CÓDIGO|OBSERVA[CÇ][OÕ]ES|FIM)\s*>>>[ \t]*$', re.IGNORECASE | re.MULTILINE)


def parse_fix_response(content, statement):
    """Lê <<<CODIGO>>> e põe o código no lugar do [[def:]] do enunciado atual (o resto não muda)."""
    content = (content or '').replace('\r', '')
    statement = (statement or '').replace('\r', '')
    marks = list(_FIX_SEC_RE.finditer(content))
    code, obs = None, ''
    for k, m in enumerate(marks):
        name = m.group(1).upper()
        body = content[m.end():marks[k + 1].start() if k + 1 < len(marks) else len(content)]
        if name.startswith('C') and code is None:
            code = body
        elif name.startswith('OBSERVA'):
            obs = _clean(body)
        elif name == 'FIM':
            break
    if code is None:
        return {'ok': False, 'error': 'A resposta da IA não está no formato esperado (<<<CODIGO>>> ...).',
                'raw': content[:4000]}
    code = _clean(code)
    code = re.sub(r'^\s*\[\[def:[ \t]*\n?', '', code)          # o modelo repetiu o [[def:
    code = re.sub(r'\n?[ \t]*\]\]\s*$', '', code)
    code = re.sub(r'^ *\d+ \| ?', '', code, flags=re.MULTILINE) if re.match(r'^ *\d+ \|', code) else code   # copiou a numeração
    blk = def_block(statement)
    if not blk:
        return {'ok': False, 'error': 'A questão não tem bloco [[def: ... ]] para corrigir.'}
    warnings = []
    if not code.strip():
        return {'ok': False, 'error': 'A IA devolveu o código vazio.', 'raw': content[:4000]}
    code = defuse_comments(code)
    if ']]' in code:
        warnings.append('O código proposto tem "]]": o MCTest termina o [[def:]] no último "]]"; confira.')
    if re.search(r'\binput\s*\(|\bopen\s*\(|urllib|requests\.', code):
        warnings.append('O código proposto usa input(), open() ou rede: isso não funciona no MCTest.')
    before, after = statement[:blk[0]], statement[blk[1]:]
    # figura com nome FIXO no enunciado (ex.: {val_fig03}) que o código antigo gravava em ./tmp/val_fig03.png:
    # se o código novo define nome_fig, troca no enunciado por {[[code:nome_fig]]} (único ponto do texto que muda)
    saves_var = re.search(r"\.(?:savefig|save)\(\s*['\"]\./tmp/['\"]\s*\+\s*nome_fig\b", code)
    if re.search(r'^\s*nome_fig\s*=', code, re.MULTILINE) and saves_var:
        for fixed in sorted(set(re.findall(r'\./tmp/([\w\-]+)\.png', blk[2]))):
            pat = re.compile(r'(\\includegraphics(?:\[[^\]]*\])?\{)\s*%s\s*(\})' % re.escape(fixed))
            if pat.search(before):
                before = pat.sub(lambda m: m.group(1) + '[[code:nome_fig]]' + m.group(2), before)
                warnings.append('O nome fixo da figura (%s) foi trocado no enunciado por [[code:nome_fig]], '
                                'o nome que o código novo grava a cada sorteio.' % fixed)
    new = before + '[[def:\n' + code.strip('\n') + '\n]]' + after
    return {'ok': True, 'statement': new[:STATEMENT_MAX + 4000], 'answers': [], 'observations': obs[:1500],
            'warnings': warnings, 'fixcode': True}


def default_instructions(mode, qtype, n_answers, topic='', difficulty='', bloom=''):
    """Sugestão de prompt exibida (editável) na página."""
    n_distr = max(3, (n_answers or 5) - 1)
    if mode == 'model':
        return ('Reescreva esta questão seguindo o MODELO escolhido (estrutura do enunciado e do código), '
                'mantendo o mesmo problema, o mesmo assunto e a mesma resposta correta. '
                'Aponte nas observações o que o professor deve conferir.')
    if mode == 'fixcode':
        return ('Corrija o código Python do [[def:]] para que rode sem erro em todos os sorteios, mudando o mínimo '
                'necessário. Confira se o código calcula exatamente o que o enunciado pede e se cada [[code:]] '
                'do enunciado e das alternativas existe no código. Não mude o enunciado nem as alternativas: '
                'aponte nas observações o que estiver incoerente.')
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


def start_job(user_id, question_id, system, user, masker, qtype, node_id=None, model=None, parser=None, after=None):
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
                result = parser(content) if parser else parse_response(content, masker, qtype)
                result['meta'] = meta
                if after and result.get('ok'):
                    retry = after(result)   # ex.: testar o código proposto antes de mostrar
                    if retry:               # falhou: devolve o erro à IA e pede uma 2a tentativa
                        job['attempt'] = 2
                        try:
                            content2, meta2 = call_ollama(system, user + '\n\n' + retry, node, model)
                            result2 = parser(content2) if parser else parse_response(content2, masker, qtype)
                        except Exception:   # a 2a tentativa falhou: fica a 1a (com o aviso do teste)
                            result2 = {'ok': False}
                        if result2.get('ok'):
                            result2['meta'] = dict(meta2, seconds=round(meta.get('seconds', 0) + meta2.get('seconds', 0), 1))
                            after(result2)
                            result2['attempts'] = 2
                            if not (result2.get('check') or {}).get('errors') or (result.get('check') or {}).get('errors'):
                                result = result2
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
           'elapsed': round(time.time() - (job['started'] or job['created'])), 'attempt': job.get('attempt', 1)}
    if job['status'] == 'done':
        out['result'] = job['result']
    return out


# ---------------------------------------------------------------------------
# Modo "Seguir modelo": reescreve a questão inteira (enunciado + [[def:]]) na
# estrutura de um dos modelos do menu Modelos da página 5.4.
# ---------------------------------------------------------------------------
MODEL_RULES = {
    'vpl': (
        'questão dissertativa de PROGRAMAÇÃO (VPL) corrigida pelo Moodle com casos de teste:\n'
        '- o enunciado descreve o problema, o formato da ENTRADA (o que o programa lê, um valor por linha) e o '
        'formato exato da SAÍDA (casas decimais, texto);\n'
        '- mostra um exemplo com \\noindent \\textbf{Exemplo de Entrada:} e \\textbf{Exemplo de Saída:}, cada um '
        'num \\begin{verbatim}[[code:caso0_inp]]\\end{verbatim} / [[code:caso0_out]];\n'
        '- tem \\begin{comment}[[code:moodle_cases]]\\end{comment} (casos escondidos, usados pelo Moodle);\n'
        '- o código monta cases[\'input\'] e cases[\'output\'] como LISTAS DE TEXTOS (um texto por caso, linhas '
        'separadas por \\n e terminando em \\n), com uns 10 casos sorteados e diferentes entre si, '
        'moodle_cases = json.dumps(cases), caso0_inp = cases[\'input\'][0], caso0_out = cases[\'output\'][0];\n'
        '- se o problema original não lê nada (valores fixos no enunciado), transforme esses valores em ENTRADA '
        'do programa: cada caso de teste sorteia novos valores, e a saída de cada caso é calculada pelo código;\n'
        '- a conta da saída é EXATAMENTE a do problema original (mesma fórmula e arredondamento).'),
    'qm': (
        'questão de múltipla escolha PARAMÉTRICA: o código sorteia os valores e calcula a correta e os '
        'distratores (cada distrator nasce de um erro típico), sem repetições, numa lista resp em que resp[0] é a '
        'correta; as alternativas da questão são [[code:resp[0]]] ... [[code:resp[4]]].'),
    'simple': (
        'questão de múltipla escolha SEM código: enunciado direto, sem [[def:]] nem [[code:]].'),
    'items': (
        'questão de múltipla escolha com itens I, II, III... gerados por gerar_QM_itens(setTrue, setFalse, '
        'num_itens, num_alternativas, num_itens_corretos, num_afirmacoes_por_item), com '
        '\\begin{enumerate}[label=(\\Roman*)] [[code:itens_format]] \\end{enumerate} e alternativas '
        '[[code:descricoes[0]]] ... [[code:descricoes[4]]].'),
    'nyquist': (
        'questão de múltipla escolha PARAMÉTRICA COM FIGURA: o código desenha a figura com matplotlib numa '
        'figura própria (fig, ax = plt.subplots()), grava em \'./tmp/\' + nome_fig + \'.png\' com nome_fig ÚNICO '
        'por sorteio, fecha com plt.close(fig); o enunciado usa \\includegraphics[scale=0.5]{[[code:nome_fig]]}; '
        'a correta e os distratores ficam em resp, como no modelo.'),
}

SYSTEM_PROMPT_MODEL = SYSTEM_PROMPT_FIX.split('Sua tarefa:')[0] + """Sua tarefa: REESCREVER a questão do professor para que siga a ESTRUTURA do
MODELO dado (como o enunciado é organizado, como o código gera os valores e o
que ele precisa definir). Mantenha o MESMO problema, o mesmo assunto, a mesma
faixa de valores e a mesma resposta correta (mesma fórmula e arredondamento);
não invente outro exercício e não copie o assunto do modelo. Preserve o estilo
e as frases do professor sempre que possível. Se o modelo pedir alguma coisa
que o problema original não tem (ex.: entrada do programa), adapte com o
mínimo de mudança e explique em OBSERVACOES.

Responda SOMENTE neste formato, sem nada antes ou depois:
<<<ENUNCIADO>>>
(a questão COMPLETA reescrita: o LaTeX do enunciado e, se houver código, o bloco
[[def: ... ]] no fim; sem ```)
<<<OBSERVACOES>>>
(1 a 5 linhas: o que mudou para seguir o modelo e o que o professor deve conferir;
use "ATENÇÃO:" para o que pode ter mudado o sentido da questão)
<<<FIM>>>"""


def build_model_prompt(data, model_key, model_text):
    statement = str(data.get('statement') or '')[:STATEMENT_MAX].replace('\r', '')
    answers = [str((a or {}).get('text') or '').strip()[:ANSWER_MAX] for a in (data.get('answers') or [])[:MAX_ANSWERS]]
    answers = [a for a in answers if a]
    qtype = 'QT' if data.get('question_type') == 'QT' else 'QM'
    instructions = str(data.get('instructions') or '').strip()[:INSTRUCTIONS_MAX] or default_instructions('model', qtype, len(answers))
    rule = MODEL_RULES.get(model_key, '')
    parts = ['Instruções do professor: ' + instructions, '',
             'Tipo: ' + ('dissertativa (QT)' if qtype == 'QT' else 'múltipla escolha (QM)'), '',
             'O que o MODELO "%s" exige: %s' % (model_key, rule), '',
             'MODELO (só para a estrutura; NÃO copie o assunto):', '<<<MODELO', str(model_text or '')[:6000], 'MODELO>>>', '',
             'Questão ATUAL do professor, a reescrever:', '<<<ATUAL', statement.rstrip(), 'ATUAL>>>']
    if answers:
        parts += ['', 'Alternativas/resposta atuais (não mudam; as variáveis [[code:]] usadas nelas precisam '
                  'continuar existindo no código, ou explique em OBSERVACOES o que o professor deve trocar):']
        parts += ['%d. %s' % (k + 1, a) for k, a in enumerate(answers)]
    return SYSTEM_PROMPT_MODEL, '\n'.join(parts)


_MODEL_SEC_RE = re.compile(r'^[ \t]*<<<\s*(ENUNCIADO|OBSERVA[CÇ][OÕ]ES|FIM)\s*>>>[ \t]*$', re.IGNORECASE | re.MULTILINE)


def parse_model_response(content):
    content = (content or '').replace('\r', '')
    marks = list(_MODEL_SEC_RE.finditer(content))
    text, obs = None, ''
    for k, m in enumerate(marks):
        name = m.group(1).upper()
        body = content[m.end():marks[k + 1].start() if k + 1 < len(marks) else len(content)]
        if name == 'ENUNCIADO' and text is None:
            text = body
        elif name.startswith('OBSERVA'):
            obs = _clean(body)
        elif name == 'FIM':
            break
    if text is None or not text.strip():
        return {'ok': False, 'error': 'A resposta da IA não está no formato esperado (<<<ENUNCIADO>>> ...).',
                'raw': content[:4000]}
    text = re.sub(r'^\s*```[a-zA-Z]*\s*\n|\n\s*```\s*$', '', text.strip('\n')).strip('\n')
    blk = def_block(text)
    if blk:   # o fim do [[def:]] é o último "]]": desarma "[[" e "]]" dos comentários antes de achá-lo de novo
        i = text.find('[[def:') + len('[[def:')
        j = text.rfind(']]')
        text = text[:i] + defuse_comments(text[i:j]) + text[j:]
    warnings = []
    if re.search(r'\binput\s*\(|\bopen\s*\(|urllib|requests\.', def_block(text)[2] if def_block(text) else ''):
        warnings.append('O código proposto usa input(), open() ou rede: isso não funciona no MCTest.')
    # fixcode: True = mesma tela do "Corrigir código" (diferença por linhas, só "Aplicar tudo", alternativas mantidas)
    return {'ok': True, 'statement': text[:STATEMENT_MAX + 4000], 'answers': [], 'observations': obs[:1500],
            'warnings': warnings, 'fixcode': True, 'model': True}
