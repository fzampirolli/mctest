"""Tela "Minhas questões": as questões do professor numa árvore instituto › curso › disciplina › tópico.

A página traz só a árvore com as contagens (rápido mesmo com milhares de questões); as questões de uma
disciplina vêm por JSON quando o professor a abre, e a busca procura em todas as questões dele no servidor.
Só leitura: editar e apagar continuam nas telas de cada questão."""
from django.contrib.auth.decorators import login_required
from django.db.models import BooleanField, Case, Count, Q, Value, When
from django.http import JsonResponse

from course.models import Discipline
from topic.models import Question

SEARCH_MAX = 200


def _first(items, key):
    items = sorted(items, key=key)
    return items[0] if items else None


def _flags(qs):
    # VPL = QT com casos de teste em \begin{comment} (topic.param_check.is_vpl); paramétrica = [[def:
    return qs.annotate(
        is_vpl=Case(When(Q(question_type='QT') & Q(question_text__contains='\\begin{comment}'), then=Value(True)),
                    default=Value(False), output_field=BooleanField()),
        is_par=Case(When(question_text__contains='[[def:', then=Value(True)), default=Value(False), output_field=BooleanField()))


def _home_discipline(topic, mine):
    """A disciplina em que a questão aparece: a primeira (por nome) entre as do professor; senão a primeira."""
    ds = list(topic.discipline.all())
    return _first([d for d in ds if d.pk in mine], lambda d: d.discipline_name) or _first(ds, lambda d: d.discipline_name)


def tree_data(user):
    """Árvore com contagens: instituto › curso › disciplina › tópico (sem as questões)."""
    mine = set(Discipline.objects.filter(Q(discipline_profs=user) | Q(discipline_coords=user)).values_list('pk', flat=True))
    # .order_by(): sem a ordenação padrão do modelo, que junta as disciplinas e duplicaria as contagens
    rows = (_flags(Question.objects.filter(question_who_created=user)).order_by().values('topic_id')
            .annotate(n=Count('pk'), qm=Count('pk', filter=Q(question_type='QM')),
                      vpl=Count('pk', filter=Q(is_vpl=True)), par=Count('pk', filter=Q(is_par=True))))
    by_topic = {r['topic_id']: r for r in rows}
    from topic.models import Topic
    topics = Topic.objects.filter(pk__in=by_topic.keys()).order_by('pk').prefetch_related('discipline__courses__institutes')
    discs = {}
    for t in topics:
        d = _home_discipline(t, mine)
        key = d.pk if d else 0
        if key not in discs:
            course = _first(d.courses.all(), lambda c: c.course_name) if d else None
            inst = _first(course.institutes.all(), lambda i: i.institute_name) if course else None
            discs[key] = {'id': key, 'name': d.discipline_name if d else '', 'code': d.discipline_code if d else '',
                          'course': course.course_name if course else '', 'inst': inst.institute_name if inst else '',
                          'topics': []}
        c = by_topic[t.pk]
        discs[key]['topics'].append({'id': t.pk, 'name': t.topic_text, 'n': c['n'], 'qm': c['qm'], 'qt': c['n'] - c['qm'],
                                     'vpl': c['vpl'], 'par': c['par']})
    out = list(discs.values())
    for d in out:
        d['topics'].sort(key=lambda t: t['name'].lower())
        d['n'] = sum(t['n'] for t in d['topics'])
    return out


def _rows(qs):
    # contagens em duas consultas agrupadas (mais rápido que dois COUNT DISTINCT com JOIN em cada questão)
    qs = list(_flags(qs).select_related('topic').defer('question_text'))
    ids = [q.pk for q in qs]
    from topic.models import Answer
    from exam.models import Exam
    n_ans = dict(Answer.objects.filter(question_id__in=ids).order_by().values('question').annotate(n=Count('pk')).values_list('question', 'n'))
    n_ex = dict(Exam.questions.through.objects.filter(question_id__in=ids).values('question').annotate(n=Count('pk')).values_list('question', 'n'))
    for q in qs:
        q.n_answers = n_ans.get(q.pk, 0)
        q.n_exams = n_ex.get(q.pk, 0)
    out = []
    for q in qs:
        corr = q.question_correction_count or 0
        out.append({'id': q.pk, 'short': q.question_short_description or '', 'type': q.question_type or '',
                    'vpl': q.is_vpl, 'par': q.is_par, 'diff': q.question_difficulty or '', 'group': q.question_group or '',
                    'answers': q.n_answers, 'exams': q.n_exams, 'topic': q.topic_id, 'topic_name': q.topic.topic_text if q.topic else '',
                    'updated': q.question_last_update.isoformat() if q.question_last_update else '',
                    'corr': corr, 'rate': round(100.0 * (q.question_correct_count or 0) / corr) if corr else None})
    return out


@login_required
def myquestions_data(request):
    """GET ?discipline=<id> → as questões do professor nessa disciplina; ?q=<texto> → busca em todas."""
    user = request.user
    base = Question.objects.filter(question_who_created=user)
    q = (request.GET.get('q') or '').strip()
    if q:
        f = Q(question_short_description__icontains=q) | Q(question_group__icontains=q) | Q(topic__topic_text__icontains=q)
        if q.lstrip('#').isdigit():
            f |= Q(pk=int(q.lstrip('#')))
        if len(q) >= 3:
            f |= Q(question_text__icontains=q)   # também no enunciado
        rows = _rows(base.filter(f).order_by('topic__topic_text', 'pk')[:SEARCH_MAX])
        return JsonResponse({'ok': True, 'questions': rows, 'limited': len(rows) >= SEARCH_MAX})
    try:
        did = int(request.GET.get('discipline') or 0)
    except ValueError:
        return JsonResponse({'ok': False}, status=400)
    tops = [t['id'] for d in tree_data(user) if d['id'] == did for t in d['topics']]
    rows = _rows(base.filter(topic_id__in=tops).order_by('topic__topic_text', 'question_short_description', 'pk'))
    return JsonResponse({'ok': True, 'questions': rows})


def create_tree(user):
    """Disciplinas do professor (professor ou coordenador) com instituto, curso e tópicos, para escolher o
    tópico da questão nova; n = quantas questões do professor já há no tópico."""
    from topic.models import Topic
    ds = (Discipline.objects.filter(Q(discipline_profs=user) | Q(discipline_coords=user)).distinct()
          .prefetch_related('courses__institutes'))
    mine = dict(Question.objects.filter(question_who_created=user).order_by().values('topic_id')
                .annotate(n=Count('pk')).values_list('topic_id', 'n'))
    tops = {}
    for t in Topic.objects.filter(discipline__in=ds).order_by('pk').distinct().prefetch_related('discipline'):
        for d in t.discipline.all():
            tops.setdefault(d.pk, []).append({'id': t.pk, 'name': t.topic_text, 'n': mine.get(t.pk, 0)})
    out = []
    for d in ds:
        course = _first(d.courses.all(), lambda c: c.course_name)
        inst = _first(course.institutes.all(), lambda i: i.institute_name) if course else None
        ts = sorted(tops.get(d.pk, []), key=lambda t: t['name'].lower())
        out.append({'id': d.pk, 'name': d.discipline_name, 'code': d.discipline_code or '',
                    'course': course.course_name if course else '', 'inst': inst.institute_name if inst else '',
                    'topics': ts})
    return out
