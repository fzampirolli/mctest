"""Criar prova (5.4): assistente em 3 passos — nome + turma, fluxo, pré-preenchimento.

Toda prova fica abaixo de turmas (de uma mesma disciplina). O professor já sai daqui com a prova
configurada para o fluxo escolhido e cai na tela 5.4 da prova (que pode abrir a prévia ou o
Montar por pedido com IA). A tela antiga continua em ?version=5.3.
"""
import datetime
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.utils.translation import gettext as _

from course.models import Classroom, Discipline
from exam.models import Exam
from topic.models import Question, Topic

FLOWS = ('answ', 'both', 'ques')
LIBRARY_MAX = 300
START = ('', 'preview', 'compose', 'similar')
COPY_FIELDS = ['exam_number_of_questions_var1', 'exam_number_of_questions_var2', 'exam_number_of_questions_var3',
               'exam_number_of_questions_var4', 'exam_number_of_questions_var5', 'exam_number_of_anwsers_question',
               'exam_number_of_questions_text', 'exam_variations', 'exam_max_questions_square',
               'exam_max_squares_horizontal', 'exam_stylesheet', 'exam_print', 'exam_print_eco', 'exam_term',
               'exam_instructions']


def can_create(user):
    perms = user.get_group_permissions()
    return bool(perms) and 'exam.add_exam' in perms


def allowed_classrooms(user):
    """A mesma regra do formulário antigo (ExamCreateForm): coordenador vê todas as turmas das
    disciplinas que coordena; professor, as turmas da disciplina em que ele é professor da turma."""
    ids = set(Classroom.objects.filter(discipline__discipline_coords=user).values_list('pk', flat=True))
    ids |= set(Classroom.objects.filter(discipline__discipline_profs=user, classroom_profs=user).values_list('pk', flat=True))
    if not ids:
        ids = set(Classroom.objects.filter(classroom_profs=user).values_list('pk', flat=True))
    # turma vencida (Período + 5 anos) não recebe exame novo
    ids -= {c.pk for c in Classroom.objects.filter(pk__in=ids).only('pk', 'classroom_days') if c.expired}
    return (Classroom.objects.filter(pk__in=ids).select_related('discipline')
            .prefetch_related('classroom_profs').order_by('discipline__discipline_name', '-pk'))


def visible_exams(user, discipline):
    """Exames da disciplina que o professor pode ver (biblioteca para reaplicar): os dele e os das
    turmas da disciplina em que ele é professor ou coordenador (a mesma regra de Utils.validateProf)."""
    ids = (Exam.objects.filter(classrooms__discipline=discipline)
           .filter(Q(exam_who_created=user) | Q(classrooms__discipline__discipline_profs=user)
                   | Q(classrooms__discipline__discipline_coords=user)).values('pk'))
    # os exames do próprio professor aparecem SEMPRE, mesmo os que ficaram sem turma (turma apagada):
    # a disciplina deles vem dos tópicos
    orphans = (Exam.objects.filter(exam_who_created=user, classrooms__isnull=True, topics__discipline=discipline)
               .values('pk'))
    return Exam.objects.filter(Q(pk__in=ids) | Q(pk__in=orphans)).order_by('-pk')


def _num(v, default=0):
    try:
        return max(0, int(str(v).strip()))
    except (TypeError, ValueError):
        return default


def _classroom_json(c):
    return {'id': c.pk, 'discipline': c.discipline_id, 'code': c.classroom_code or '', 'room': c.classroom_room or '',
            'days': c.classroom_days or '', 'type': _(c.get_classroom_type_display()) if c.classroom_type else '',
            'students': c.students.count(),
            'profs': ', '.join((p.get_full_name() or p.email or p.username) for p in c.classroom_profs.all())[:120],
            'exams': c.exams2.count(),
            'exam_list': [{'id': e.pk, 'name': e.exam_name or '', 'flow': e.exam_print,
                           'date': e.exam_hour.date().isoformat() if e.exam_hour else ''}
                          for e in c.exams2.order_by('-pk')[:12]]}


@login_required
def exam_create(request):
    from main.ui_version import is53
    old = request.POST.get('ui') != '5.4' if request.method == 'POST' else is53(request)
    if old or not can_create(request.user):
        from exam.views import ExamCreate
        return ExamCreate.as_view()(request)
    rooms = list(allowed_classrooms(request.user))
    if request.method == 'POST':
        return _create(request, rooms)
    if not rooms:   # toda prova fica abaixo de uma turma: sem turma, primeiro criar a turma
        messages.info(request, _('To create an exam you need a classroom first: create your classroom and then the exam.'))
        return HttpResponseRedirect('/course/classroom/create/?next=/exam/exam/create/')
    discs = {}

    def disc_json(dd):
        # instituto / curso da disciplina, para a árvore Instituto > Curso > Disciplina > Turma
        course = dd.courses.all().order_by('course_name').first()
        inst = course.institutes.all().order_by('institute_name').first() if course else None
        return {'id': dd.pk, 'name': dd.discipline_name, 'code': dd.discipline_code, 'classrooms': [],
                'course': {'id': course.pk, 'name': course.course_name, 'code': course.course_code} if course else None,
                'institute': {'id': inst.pk, 'name': inst.institute_name, 'code': inst.institute_code} if inst else None}
    # todas as disciplinas do professor, mesmo as sem turma dele (para levá-lo a criar a turma)
    for dd in (Discipline.objects.filter(Q(discipline_profs=request.user) | Q(discipline_coords=request.user))
               .distinct().order_by('discipline_name').prefetch_related('courses__institutes')):
        discs[dd.pk] = disc_json(dd)
    for c in rooms:
        d = discs.get(c.discipline_id) or discs.setdefault(c.discipline_id, disc_json(c.discipline))
        d['classrooms'].append(_classroom_json(c))
    data = {'disciplines': sorted(discs.values(), key=lambda d: (not d['classrooms'], d['name'].lower())),
            'today': datetime.date.today().isoformat(),
            'reapply': _reapply_from(request, discs),
            # back from Create classroom (➕): reopen the discipline and tick the new classroom
            'start_discipline': _num(request.GET.get('discipline')) or None,
            'new_room': request.GET.get('newroom') == '1',
            'start_room': _num(request.GET.get('room')) or None,   # 🆕 Exame from My classrooms
            'new_classroom_url': '/course/classroom/create/?next=/exam/exam/create/&discipline=',
            'instructions': _('Turn off the phone.'), 'info_url': request.path + 'info/'}
    return render(request, 'exam/exam_create54.html', {'data_json': json.dumps(data, ensure_ascii=False)})


def _reapply_from(request, discs):
    try:
        src = Exam.objects.get(pk=int(request.GET.get('from') or 0))
    except (Exam.DoesNotExist, ValueError):
        return None
    room = src.classrooms.select_related('discipline').first()
    if not room or room.discipline_id not in discs or not visible_exams(request.user, room.discipline).filter(pk=src.pk).exists():
        return None
    return {'id': src.pk, 'name': src.exam_name or '', 'discipline': room.discipline_id,
            'classrooms': list(src.classrooms.values_list('pk', flat=True))}


@login_required
def exam_create_info(request):
    """Tópicos da disciplina (com as questões, para o MCTest contar o que dá para sortear) e provas
    anteriores para copiar."""
    if not can_create(request.user):
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    # a disciplina (com turma do professor), ou a de uma turma dele
    rooms = allowed_classrooms(request.user)
    try:
        if request.GET.get('discipline'):
            c = rooms.filter(discipline_id=int(request.GET['discipline'])).first()
        else:
            c = rooms.get(pk=int(request.GET.get('classroom') or 0))
    except (Classroom.DoesNotExist, ValueError):
        c = None
    if c is None:
        return JsonResponse({'ok': False, 'error': 'classroom'}, status=404)
    d = c.discipline
    topics = list(d.topics2.all().order_by('topic_text'))
    qs = (Question.objects.filter(topic__in=topics).distinct()
          .values_list('pk', 'topic_id', 'question_type', 'question_difficulty', 'question_group', 'question_parametric'))
    # [id, topic, 1 = dissertativa, dificuldade, grupo, paramétrica]
    questions = [[pk, t, 1 if ty == 'QT' else 0, _num(dif, 1), (g or '').strip(), 1 if p == 'yes' else 0]
                 for pk, t, ty, dif, g, p in qs]
    exams = []
    lib = (visible_exams(request.user, d)[:LIBRARY_MAX].select_related('exam_who_created')
           .prefetch_related('classrooms', 'topics')
           .annotate(n_q=Count('questions', distinct=True), n_corr=Count('studentExams2', distinct=True)))
    for e in lib:
        who = e.exam_who_created
        exams.append({'id': e.pk, 'name': e.exam_name or '', 'flow': e.exam_print,
                      'date': e.exam_hour.date().isoformat() if e.exam_hour else '',
                      'classrooms': ', '.join(x.classroom_code for x in e.classrooms.all())[:60],
                      'mine': e.exam_who_created_id == request.user.pk,
                      'author': ((who.get_full_name() or who.email or who.username) if who else '')[:60],
                      'corrected': e.n_corr,
                      'n_qm': sum(_num(getattr(e, 'exam_number_of_questions_var%d' % i)) for i in range(1, 6)),
                      'n_qt': _num(e.exam_number_of_questions_text), 'variations': _num(e.exam_variations),
                      'topics': [t.pk for t in e.topics.all()],
                      'd': [_num(getattr(e, 'exam_number_of_questions_var%d' % i)) for i in range(1, 6)],
                      'answers': _num(e.exam_number_of_anwsers_question, 5) or 5,
                      'per_block': _num(e.exam_max_questions_square, 10) or 10,
                      'blocks_h': _num(e.exam_max_squares_horizontal, 1) or 1,
                      'instructions': e.exam_instructions or '', 'term': e.exam_term or 't1',
                      'stylesheet': e.exam_stylesheet or 'Hor',
                      'n_questions': e.n_q})
    return JsonResponse({'ok': True, 'discipline': {'id': d.pk, 'name': d.discipline_name, 'code': d.discipline_code},
                         'topics': [{'id': t.pk, 'name': t.topic_text} for t in topics],
                         'questions': questions, 'exams': exams})


def _fail(request, msg):
    messages.error(request, msg)
    return HttpResponseRedirect(request.path)


def _create(request, rooms):
    P = request.POST
    name = ' '.join((P.get('exam_name') or '').split())[:20]
    if not name:
        return _fail(request, _('Write the name of the exam.'))
    by_id = {c.pk: c for c in rooms}
    chosen = [by_id[i] for i in {_num(x) for x in P.getlist('classrooms')} if i in by_id]
    if not chosen:
        return _fail(request, _('Choose at least one classroom: every exam belongs to classrooms.'))
    discipline = chosen[0].discipline
    if any(c.discipline_id != discipline.pk for c in chosen):
        return _fail(request, _('The classrooms of an exam must be of the same discipline.'))
    flow = P.get('flow') if P.get('flow') in FLOWS else 'both'
    topic_ids = {t.pk: t for t in discipline.topics2.all()}
    topics = [topic_ids[i] for i in {_num(x) for x in P.getlist('topics')} if i in topic_ids]
    src = None
    if P.get('copy_from'):
        src = visible_exams(request.user, discipline).filter(pk=_num(P.get('copy_from'))).first()
    try:
        date = datetime.date.fromisoformat(P.get('date') or '')
    except ValueError:
        date = datetime.date.today()

    with transaction.atomic():
        e = Exam(exam_name=name, exam_who_created=request.user, exam_student_feedback='no',
                 exam_hour=datetime.datetime(date.year, date.month, date.day, 2, 0))
        if src:   # configuração da prova anterior (não copia a correção nem as variações)
            for f in COPY_FIELDS:
                setattr(e, f, getattr(src, f))
        e.exam_print = flow
        e.exam_instructions = (P.get('instructions') if P.get('instructions') is not None else e.exam_instructions or '').strip()
        if P.get('term') in ('t1', 't2', 't3'):
            e.exam_term = P.get('term')
        e.exam_variations = str(min(_num(P.get('variations'), 2) or 1, 100))
        e.exam_number_of_anwsers_question = str(min(max(_num(P.get('answers'), 5), 2), 10))
        if flow in ('answ', 'both'):   # folha de respostas: blocos e apresentação (como no PDF)
            e.exam_max_questions_square = str(min(max(_num(P.get('per_block'), 10), 1), 99))
            e.exam_max_squares_horizontal = str(min(max(_num(P.get('blocks_h'), 1), 1), 9))
            if P.get('stylesheet') in ('Hor', 'Ver'):
                e.exam_stylesheet = P.get('stylesheet')
        if flow == 'answ':
            e.exam_number_of_questions_var1 = str(min(_num(P.get('n_answ'), 20), 300))
            for i in range(2, 6):
                setattr(e, 'exam_number_of_questions_var%d' % i, '0')
            e.exam_number_of_questions_text = '0'
        else:
            for i in range(1, 6):
                setattr(e, 'exam_number_of_questions_var%d' % i, str(min(_num(P.get('d%d' % i)), 300)) if flow == 'both' else '0')
            e.exam_number_of_questions_text = str(min(_num(P.get('n_qt')), 100))
        e.save()
        e.classrooms.set(chosen)
        if flow != 'answ':
            e.topics.set(topics)
            mode = P.get('questions_mode') or 'all'
            if mode == 'all':
                e.questions.set(Question.objects.filter(topic__in=topics).distinct())
            elif mode == 'copy' and src:
                e.questions.set(src.questions.filter(topic__in=topics))
    nxt = P.get('start') if P.get('start') in START else ''
    url = '/exam/exam/%d/update/?version=5.4&created=1' % e.pk
    if nxt:
        url += '&start=' + nxt
    return HttpResponseRedirect(url)
