"""Dados da tela "Minhas turmas": as turmas do professor agrupadas por instituto › curso › disciplina,
com validade (Período + 5 anos), alunos, exames e o espaço das variações dos exames. Só leitura."""
from django.db.models import Count, Sum
from django.db.models.functions import Length

from course.models import Classroom
from exam.models import VariationExam


def _first(qs, key):
    items = sorted(qs, key=key)
    return items[0] if items else None


def my_classrooms_data(user):
    rooms = list(Classroom.objects.filter(classroom_profs=user).distinct()
                 .select_related('discipline')
                 .prefetch_related('discipline__courses__institutes', 'discipline__discipline_coords', 'classroom_profs')
                 .annotate(n_students=Count('students', distinct=True), n_exams=Count('exams2', distinct=True))
                 .order_by('-pk'))
    # espaço das variações dos exames de cada turma
    kb = {}
    for r in (VariationExam.objects.filter(exam__classrooms__in=[c.pk for c in rooms])
              .values('exam__classrooms').annotate(b=Sum(Length('variation')))):
        kb[r['exam__classrooms']] = round((r['b'] or 0) / 1024.0)
    last = {}
    for c in rooms:
        dates = [e.exam_hour.date().isoformat() for e in c.exams2.all() if e.exam_hour]
        last[c.pk] = max(dates) if dates else ''
    out = []
    for c in rooms:
        d = c.discipline
        course = _first(d.courses.all(), lambda x: x.course_name) if d else None
        inst = _first(course.institutes.all(), lambda x: x.institute_name) if course else None
        profs = list(c.classroom_profs.all())
        out.append({
            'id': c.pk, 'code': c.classroom_code, 'room': c.classroom_room or '', 'period': c.classroom_days or '',
            'type': c.classroom_type or '',
            'inst': inst.institute_name if inst else '', 'course': course.course_name if course else '',
            'disc': d.discipline_name if d else '', 'disc_code': d.discipline_code if d else '', 'disc_id': d.pk if d else 0,
            'until': c.valid_until.isoformat() if c.valid_until else '', 'expired': c.expired, 'soon': c.expires_soon,
            'bad_period': c.valid_until is None,
            'students': c.n_students, 'exams': c.n_exams, 'last_exam': last[c.pk], 'kb': kb.get(c.pk, 0),
            'profs': [(p.get_full_name() or p.email or p.username) for p in profs][:8],
            'coord': user in d.discipline_coords.all() if d else False,
        })
    return out
