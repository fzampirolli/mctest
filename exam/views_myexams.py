"""Dados da tela "Meus exames": os exames do professor agrupados por instituto › curso › disciplina,
com turmas (e validade), alunos corrigidos e o espaço ocupado pelas variações. Só leitura."""
from django.db.models import Count, Sum
from django.db.models.functions import Length

from exam.models import Exam, StudentExam, VariationExam


def _first(qs, key):
    items = sorted(qs, key=key)
    return items[0] if items else None


def my_exams_data(user):
    exams = list(Exam.objects.filter(exam_who_created=user)
                 .prefetch_related('classrooms__discipline__courses__institutes', 'topics__discipline__courses__institutes')
                 .order_by('-pk'))
    ids = [e.pk for e in exams]
    var = {r['exam']: r for r in VariationExam.objects.filter(exam_id__in=ids).values('exam')
           .annotate(n=Count('pk'), b=Sum(Length('variation')))}
    corr = dict(StudentExam.objects.filter(exam_id__in=ids).values('exam').annotate(n=Count('pk')).values_list('exam', 'n'))
    out = []
    for e in exams:
        rooms = list(e.classrooms.all())
        disc = rooms[0].discipline if rooms else None
        if disc is None:   # exame sem turma: a disciplina vem dos tópicos
            for t in e.topics.all():
                disc = _first(t.discipline.all(), lambda d: d.discipline_name)
                if disc:
                    break
        course = _first(disc.courses.all(), lambda c: c.course_name) if disc else None
        inst = _first(course.institutes.all(), lambda i: i.institute_name) if course else None
        v = var.get(e.pk) or {}
        active = [c for c in rooms if not c.expired]
        out.append({
            'id': e.pk, 'name': e.exam_name or '', 'flow': e.exam_print or '',
            'date': e.exam_hour.date().isoformat() if e.exam_hour else '', 'term': e.exam_term or '',
            'inst': inst.institute_name if inst else '', 'course': course.course_name if course else '',
            'disc': disc.discipline_name if disc else '', 'disc_code': disc.discipline_code if disc else '',
            'disc_id': disc.pk if disc else 0,
            'rooms': [{'id': c.pk, 'code': c.classroom_code, 'period': c.classroom_days or '', 'expired': c.expired,
                       'until': c.valid_until.isoformat() if c.valid_until else ''} for c in rooms],
            'orphan': not rooms, 'expired': bool(rooms) and not active,
            'corrected': corr.get(e.pk, 0), 'var_n': v.get('n') or 0,
            'kb': round((v.get('b') or 0) / 1024.0),
            'freeable': bool(v.get('n')) and not active,   # recommended: no active classroom
            'active': bool(active),
            'variations': e.exam_variations or '',
        })
    return out
