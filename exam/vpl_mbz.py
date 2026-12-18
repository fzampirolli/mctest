"""
Gera um backup de atividade Moodle VPL (.mbz) pronto para importar, a partir
do linker.json e do students_variations.csv que o Criar-PDF já produz.

O professor restaura o .mbz no curso (Restaurar > arquivo .mbz) e ganha uma
atividade VPL autocontida: os scripts MCTest+VPL (V14) vão embutidos, sem
"Baseado em" outra atividade, junto com os casos de teste e as variações da prova.

Estrutura copiada de um backup real do Moodle 4.5 (atividade modelo
"MCTest+VPL+TesteMesa"). Os scripts vêm de VPL_modification/V14-AI-feedback,
com o feedback por IA desligado (exit 0 na linha 207 de vpl_evaluate.sh)
até o professor comentar essa linha e pôr a própria chave Groq.
"""
import io
import json
import os
import tarfile
import time
from xml.sax.saxutils import escape

from mctest.settings import BASE_DIR

VPL_SCRIPTS_DIR = os.path.join(BASE_DIR, 'VPL_modification', 'V14-AI-feedback')

# Ordem igual à da atividade modelo. linker.json e students_variations.csv
# são da prova; os demais vêm de VPL_SCRIPTS_DIR.
EXECUTION_FILES = [
    'vpl_run.sh', 'vpl_debug.sh', 'vpl_evaluate.sh', 'vpl_evaluate.cases',
    'students_variations.csv', 'linker.json',
    'vpl_utils.py', 'vpl_mctest.py', 'vpl_main.py', 'vpl_execution.sh',
    'linker_script.sh', 'interpreter.py', 'espalhador.py', 'README.md',
    'vpl_evaluate2019.cpp', 'morph.py', 'verificar_arquivo.py', 'genAI.sh',
]

# Versões antigas de propósito: um backup "mais novo" que o Moodle/VPL de
# destino gera aviso ou recusa; um mais antigo restaura em 4.1, 4.5, 5.x.
MOODLE_VERSION, MOODLE_RELEASE = '2022112800', '4.1'
VPL_MODULE_VERSION = '2022112800'

MODULE_ID, INSTANCE_ID, CONTEXT_ID, GRADE_ITEM_ID = 1, 1, 1, 1

XML_HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n'

STATIC_FILES = {
    'badges.xml': '<badges>\n</badges>',
    'completion.xml': '<course_completion>\n</course_completion>',
    'files.xml': '<files>\n</files>',
    'groups.xml': ('<groups>\n  <groupcustomfields>\n  </groupcustomfields>\n  <groupings>\n'
                   '    <groupingcustomfields>\n    </groupingcustomfields>\n  </groupings>\n</groups>'),
    'outcomes.xml': '<outcomes_definition>\n</outcomes_definition>',
    'questions.xml': '<question_categories>\n</question_categories>',
    'roles.xml': '<roles_definition>\n</roles_definition>',
    'scales.xml': '<scales_definition>\n</scales_definition>',
}
STATIC_ACTIVITY_FILES = {
    'roles.xml': '<roles>\n  <role_overrides>\n  </role_overrides>\n  <role_assignments>\n  </role_assignments>\n</roles>',
    'filters.xml': '<filters>\n  <filter_actives>\n  </filter_actives>\n  <filter_configs>\n  </filter_configs>\n</filters>',
    'calendar.xml': '<events>\n</events>',
    'grading.xml': '<areas>\n</areas>',
    'grade_history.xml': '<grade_history>\n  <grade_grades>\n  </grade_grades>\n</grade_history>',
    'competencies.xml': '<course_module_competencies>\n  <competencies>\n  </competencies>\n</course_module_competencies>',
    'inforef.xml': ('<inforef>\n  <grade_itemref>\n    <grade_item>\n      <id>%d</id>\n'
                    '    </grade_item>\n  </grade_itemref>\n</inforef>' % GRADE_ITEM_ID),
}


def _questions_from_linker(linker_text):
    """[(arquivo, peso, linguagens)] da primeira variação do linker.json."""
    try:
        variations = json.loads(linker_text).get('variations') or []
        out = []
        for q in variations[0].get('questions', []):
            out.append((str(q.get('file', 'Q%s' % q.get('number', len(out) + 1))),
                        str(q.get('weight', '1')),
                        [str(l) for l in (q.get('language') or ['all'])]))
        return out
    except Exception:
        return []


def _intro_html(exam_name, questions, compare_url, is_en):
    """Descrição da atividade, no estilo da Prova1 da UFABC, sem dados locais."""
    langs = sorted({l for _, _, ls in questions for l in ls if l != 'all'})
    langs_txt = ', '.join(langs) if langs else 'py, java, cpp, c, js, r'
    if is_en:
        t = dict(title='Instructions for %s (individual assessment):',
                 p1='This exam is individualised by name and has parametric questions: write the code that passes '
                    'the test cases of your version. Your statement is in your PDF and, when the questions have one, '
                    'also in the comments shown when you click Evaluate.',
                 tool='Use this tool to compare your outputs with the expected ones:',
                 tool_link='MCTest - Comparison tool', content='Questions:', weight='weight',
                 rules='Naming and submission rules:', exactly='Name the files <strong>EXACTLY</strong> as:',
                 for_q='question', star='Replace the asterisk with the language used (e.g. <strong>%s</strong>).',
                 new='To create another file in the submission editor: Edit &#10132; + &#10132; New')
    else:
        t = dict(title='Instruções para %s (avaliação individual):',
                 p1='Esta prova é individualizada nominalmente e contém questões parametrizadas: desenvolva o código '
                    'para passar nos casos de teste da sua versão. O seu enunciado está no seu PDF e, quando as questões '
                    'o trazem, também nos comentários que aparecem ao clicar em Avaliar.',
                 tool='Utilize a ferramenta a seguir para validar as saídas da sua solução:',
                 tool_link='MCTest - Ferramenta de Comparação', content='Conteúdo da avaliação:', weight='peso',
                 rules='Regras de nomenclatura e submissão:', exactly='Os arquivos devem ser nomeados <strong>EXATAMENTE</strong> como:',
                 for_q='questão', star='Substitua o asterisco pela linguagem utilizada (ex.: <strong>%s</strong>).',
                 new='Para criar outro arquivo no ambiente de submissão: Editar &#10132; + &#10132; Novo')

    items = ''.join('<li><code>%s.*</code> (%s %d, %s %s)</li>\n' % (escape(f), t['for_q'], i + 1, t['weight'], escape(w))
                    for i, (f, w, _) in enumerate(questions))
    return (
        '<div style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; border: 1px solid #e1e1e1; '
        'padding: 20px; border-radius: 8px; background-color: #f9f9f9;">\n'
        '<p style="font-size: 1.1em; font-weight: bold;">%s</p>\n' % (t['title'] % escape(exam_name)) +
        '<p>%s</p>\n' % t['p1'] +
        '<p>%s</p>\n' % t['tool'] +
        '<p style="margin-left: 20px;"><a style="color: #007bff; font-weight: bold;" href="%s" target="_blank" '
        'rel="noopener">&#128279; %s</a></p>\n' % (escape(compare_url), t['tool_link']) +
        '<div style="background-color: #fff3cd; border-left: 5px solid #ffecb5; padding: 15px; margin-top: 15px;">\n'
        '<p style="margin-top: 0; font-weight: bold; color: #856404;">&#9888;&#65039; %s</p>\n' % t['rules'] +
        '<p>%s</p>\n<ul>\n%s</ul>\n' % (t['exactly'], items) +
        '<p style="font-style: italic; font-size: 0.9em;">%s<br>%s</p>\n' % (t['star'] % escape(langs_txt), t['new']) +
        '</div>\n</div>'
    )


def _file_xml(tag, name, content):
    return ('      <%s id="">\n        <name>%s</name>\n        <content>%s</content>\n'
            '        <encoding>0</encoding>\n      </%s>\n' % (tag, escape(name), escape(content), tag))


def _vpl_xml(name, intro, maxfiles, files):
    lst = '\n'.join(EXECUTION_FILES)
    fields = [
        ('name', name), ('shortdescription', ''), ('intro', intro), ('introformat', '1'),
        ('startdate', '0'), ('duedate', '0'), ('maxfiles', str(maxfiles)), ('maxfilesize', '0'),
        ('requirednet', ''), ('password', ''), ('grade', '100'), ('visiblegrade', '1'),
        ('usevariations', '0'), ('variationtitle', ''), ('basedon', '0'), ('basedonname', '$@NULL@$'),
        ('run', '0'), ('debug', '0'), ('evaluate', '1'), ('evaluateonsubmission', '0'),
        ('automaticgrading', '1'),
        # VPL 5: sem isto o e-mail do estudante não chega ao jail e o MCTest não acha a variação.
        # Versões antigas do VPL ignoram o campo.
        ('senduserinfo', '1'),
        ('maxexetime', '60'), ('restrictededitor', '0'), ('activity_mode', '0'),
        ('maxexememory', '1073741824'), ('maxexefilesize', '134217728'), ('maxexeprocesses', '0'),
        ('jailservers', ''), ('worktype', '0'), ('timemodified', str(int(time.time()))),
        ('freeevaluations', '0'), ('reductionbyevaluation', '0'), ('sebrequired', '0'), ('sebkeys', ''),
        ('runscript', ''), ('debugscript', ''), ('evaluator', '$@NULL@$'), ('run_mode', '0'),
        ('evaluation_mode', '0'),
    ]
    body = ''.join('    <%s>%s</%s>\n' % (k, escape(v), k) for k, v in fields)
    ex = _file_xml('execution_file', 'execution_files.lst', lst)
    ex += _file_xml('execution_file', 'execution_files.lst.keep', lst)
    ex += ''.join(_file_xml('execution_file', 'execution_files/' + n, files[n]) for n in EXECUTION_FILES)
    return (XML_HEAD +
            '<activity id="%d" moduleid="%d" modulename="vpl" contextid="%d">\n  <vpl id="%d">\n'
            % (INSTANCE_ID, MODULE_ID, CONTEXT_ID, INSTANCE_ID) +
            body +
            '    <required_files>\n    </required_files>\n'
            '    <execution_files>\n' + ex + '    </execution_files>\n'
            '    <variations>\n    </variations>\n    <overrides>\n    </overrides>\n'
            '    <assigned_overrides>\n    </assigned_overrides>\n    <submissions>\n    </submissions>\n'
            '  </vpl>\n</activity>')


def _module_xml():
    return (XML_HEAD +
            '<module id="%d" version="%s">\n  <modulename>vpl</modulename>\n  <sectionid>1</sectionid>\n'
            '  <sectionnumber>0</sectionnumber>\n  <idnumber></idnumber>\n  <added>%d</added>\n'
            '  <score>0</score>\n  <indent>0</indent>\n'
            # Importada oculta: o professor confere datas e arquivos antes de liberar.
            '  <visible>0</visible>\n  <visibleoncoursepage>1</visibleoncoursepage>\n  <visibleold>0</visibleold>\n'
            '  <groupmode>0</groupmode>\n  <groupingid>0</groupingid>\n  <completion>0</completion>\n'
            '  <completiongradeitemnumber>$@NULL@$</completiongradeitemnumber>\n  <completionpassgrade>0</completionpassgrade>\n'
            '  <completionview>0</completionview>\n  <completionexpected>0</completionexpected>\n'
            '  <availability>$@NULL@$</availability>\n  <showdescription>0</showdescription>\n'
            '  <downloadcontent>1</downloadcontent>\n  <lang></lang>\n  <tags>\n  </tags>\n</module>'
            % (MODULE_ID, VPL_MODULE_VERSION, int(time.time())))


def _grades_xml(name):
    now = int(time.time())
    return (XML_HEAD +
            '<activity_gradebook>\n  <grade_items>\n    <grade_item id="%d">\n'
            '      <categoryid>$@NULL@$</categoryid>\n      <itemname>%s</itemname>\n'
            '      <itemtype>mod</itemtype>\n      <itemmodule>vpl</itemmodule>\n'
            '      <iteminstance>%d</iteminstance>\n      <itemnumber>0</itemnumber>\n'
            '      <iteminfo>$@NULL@$</iteminfo>\n      <idnumber></idnumber>\n      <calculation>$@NULL@$</calculation>\n'
            '      <gradetype>1</gradetype>\n      <grademax>100.00000</grademax>\n      <grademin>0.00000</grademin>\n'
            '      <scaleid>$@NULL@$</scaleid>\n      <outcomeid>$@NULL@$</outcomeid>\n'
            '      <gradepass>0.00000</gradepass>\n      <multfactor>1.00000</multfactor>\n'
            '      <plusfactor>0.00000</plusfactor>\n      <aggregationcoef>0.00000</aggregationcoef>\n'
            '      <aggregationcoef2>0.00000</aggregationcoef2>\n      <weightoverride>0</weightoverride>\n'
            '      <sortorder>1</sortorder>\n      <display>0</display>\n      <decimals>$@NULL@$</decimals>\n'
            '      <hidden>0</hidden>\n      <locked>0</locked>\n      <locktime>0</locktime>\n'
            '      <needsupdate>0</needsupdate>\n      <timecreated>%d</timecreated>\n'
            '      <timemodified>%d</timemodified>\n      <grade_grades>\n      </grade_grades>\n'
            '    </grade_item>\n  </grade_items>\n  <grade_letters>\n  </grade_letters>\n</activity_gradebook>'
            % (GRADE_ITEM_ID, escape(name), INSTANCE_ID, now, now))


def _moodle_backup_xml(filename, name, wwwroot):
    now = int(time.time())
    act = 'vpl_%d' % MODULE_ID
    root_settings = [('filename', filename), ('users', '0'), ('anonymize', '0'), ('role_assignments', '0'),
                     ('activities', '1'), ('blocks', '0'), ('files', '1'), ('filters', '0'), ('comments', '0'),
                     ('badges', '0'), ('calendarevents', '0'), ('userscompletion', '0'), ('logs', '0'),
                     ('grade_histories', '0'), ('questionbank', '0'), ('groups', '0'), ('competencies', '0'),
                     ('customfield', '0'), ('contentbankcontent', '0'), ('xapistate', '0'), ('legacyfiles', '0')]
    s = ''.join('      <setting>\n        <level>root</level>\n        <name>%s</name>\n'
                '        <value>%s</value>\n      </setting>\n' % (k, escape(v)) for k, v in root_settings)
    for k, v in (('included', '1'), ('userinfo', '0')):
        s += ('      <setting>\n        <level>activity</level>\n        <activity>%s</activity>\n'
              '        <name>%s_%s</name>\n        <value>%s</value>\n      </setting>\n' % (act, act, k, v))
    return (XML_HEAD +
            '<moodle_backup>\n  <information>\n'
            '    <name>%s</name>\n    <moodle_version>%s</moodle_version>\n    <moodle_release>%s</moodle_release>\n'
            '    <backup_version>%s</backup_version>\n    <backup_release>%s</backup_release>\n'
            '    <backup_date>%d</backup_date>\n    <mnet_remoteusers>0</mnet_remoteusers>\n'
            '    <include_files>1</include_files>\n'
            '    <include_file_references_to_external_content>0</include_file_references_to_external_content>\n'
            '    <original_wwwroot>%s</original_wwwroot>\n'
            '    <original_site_identifier_hash>mctest</original_site_identifier_hash>\n'
            '    <original_course_id>1</original_course_id>\n    <original_course_format>topics</original_course_format>\n'
            '    <original_course_fullname>MCTest</original_course_fullname>\n'
            '    <original_course_shortname>MCTest</original_course_shortname>\n'
            '    <original_course_startdate>0</original_course_startdate>\n    <original_course_enddate>0</original_course_enddate>\n'
            '    <original_course_contextid>1</original_course_contextid>\n    <original_system_contextid>1</original_system_contextid>\n'
            '    <details>\n      <detail backup_id="mctest%d">\n        <type>activity</type>\n        <format>moodle2</format>\n'
            '        <interactive>1</interactive>\n        <mode>10</mode>\n        <execution>1</execution>\n'
            '        <executiontime>0</executiontime>\n      </detail>\n    </details>\n'
            '    <contents>\n      <activities>\n        <activity>\n          <moduleid>%d</moduleid>\n'
            '          <sectionid>1</sectionid>\n          <modulename>vpl</modulename>\n          <title>%s</title>\n'
            '          <directory>activities/%s</directory>\n          <insubsection></insubsection>\n'
            '        </activity>\n      </activities>\n    </contents>\n'
            '    <settings>\n%s    </settings>\n  </information>\n</moodle_backup>'
            % (escape(filename), MOODLE_VERSION, MOODLE_RELEASE, MOODLE_VERSION, MOODLE_RELEASE, now,
               escape(wwwroot), now, MODULE_ID, escape(name), act, s))


def build_vpl_mbz(path_mbz, activity_name, linker_path, students_csv_path, compare_url, is_en=False):
    """Escreve path_mbz. Devolve True se gerou o arquivo."""
    with open(linker_path, encoding='utf-8') as f:
        linker = f.read()
    students = ''
    if students_csv_path and os.path.exists(students_csv_path):
        with open(students_csv_path, encoding='utf-8') as f:
            students = f.read()

    files = {}
    for n in EXECUTION_FILES:
        if n == 'linker.json':
            files[n] = linker
        elif n == 'students_variations.csv':
            files[n] = students
        else:
            with open(os.path.join(VPL_SCRIPTS_DIR, n), encoding='utf-8') as f:
                files[n] = f.read()

    questions = _questions_from_linker(linker)
    name = activity_name.strip() or 'MCTest VPL'
    filename = os.path.basename(path_mbz)
    act_dir = 'activities/vpl_%d/' % MODULE_ID

    entries = {'moodle_backup.xml': _moodle_backup_xml(filename, name, compare_url.rsplit('/', 1)[0]),
               'moodle_backup.log': ''}
    entries.update({k: XML_HEAD + v for k, v in STATIC_FILES.items()})
    entries[act_dir + 'module.xml'] = _module_xml()
    entries[act_dir + 'vpl.xml'] = _vpl_xml(name, _intro_html(name, questions, compare_url, is_en),
                                            max(len(questions), 1), files)
    entries[act_dir + 'grades.xml'] = _grades_xml(name)
    entries.update({act_dir + k: XML_HEAD + v for k, v in STATIC_ACTIVITY_FILES.items()})

    now = int(time.time())
    blobs = {k: v.encode('utf-8') for k, v in entries.items()}
    index = 'Moodle archive file index. Count: %d\n' % (len(blobs) + 2)
    index += 'activities/\td\t0\t?\n%s\td\t0\t?\n' % act_dir
    index += ''.join('%s\tf\t%d\t%d\n' % (k, len(b), now) for k, b in sorted(blobs.items()))
    blobs['.ARCHIVE_INDEX'] = index.encode('utf-8')

    with tarfile.open(path_mbz, 'w:gz', format=tarfile.USTAR_FORMAT) as tar:
        for k in sorted(blobs):
            info = tarfile.TarInfo(k)
            info.size, info.mtime, info.mode = len(blobs[k]), now, 0o644
            tar.addfile(info, io.BytesIO(blobs[k]))
    return os.path.exists(path_mbz)
