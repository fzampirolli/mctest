# Uso: env -i HOME="$HOME" PATH=/usr/bin:/bin DJANGO_SETTINGS_MODULE=mctest.local_settings <venv>/bin/python3 manage.py shell < testsuite/validacao_v54/validate54.py
# Roda numa transação desfeita no fim: não altera o banco. Usa a disciplina de demonstração (pk 59) e a turma DEMO-A1 (pk 999).
# Validação dos fluxos de gravação das telas 5.4, tudo dentro de uma transação desfeita no fim.
import io, re, traceback
from django.conf import settings
settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
from django.db import transaction
from django.test import Client
from django.test.utils import setup_test_environment
setup_test_environment()
from django.core.files.uploadedfile import SimpleUploadedFile
from account.models import User
from course.models import Institute, Course, Discipline, Classroom
from student.models import Student
from topic.models import Topic, Question
from exam.models import Exam

R = []
def check(name, cond, info=''):
    R.append((name, bool(cond), info)); print(('  OK  ' if cond else '  FAIL') + ' ' + name + ('' if cond else '  -> ' + str(info)[:300]))

def fdata(form):
    d = {}
    for name in form.fields:
        v = form[name].value()
        if v is None: continue
        if isinstance(v, bool):
            if v: d[name] = 'on'
        elif isinstance(v, (list, tuple)): d[name] = [str(x) for x in v]
        else: d[name] = str(v)
    return d

def errs(r):
    try:
        f = r.context['form']; return f.errors.as_json()
    except Exception:
        return r.status_code

class Rollback(Exception): pass

d = Discipline.objects.get(pk=59)
coord = d.discipline_coords.first()
admin = User.objects.filter(is_superuser=True).first()
room = Classroom.objects.get(pk=999)
C = Client(SERVER_NAME='localhost'); C.force_login(coord); C.get('/ui-version/5.4/?next=/')
A = Client(SERVER_NAME='localhost'); A.force_login(admin); A.get('/ui-version/5.4/?next=/')

try:
    with transaction.atomic():
        print('== Disciplina')
        r = C.get('/course/discipline/59/update'); f = fdata(r.context['form']); f['discipline_name'] = 'Fundamentos (teste)'
        r = C.post('/course/discipline/59/update', f)
        check('editar disciplina salva e volta aos detalhes', r.status_code == 302 and Discipline.objects.get(pk=59).discipline_name == 'Fundamentos (teste)', errs(r))
        csv = 'Nome, Sobrenome, Email\nTeste, Validacao, teste.validacao@exemplo.edu.br\n'
        r = C.post('/course/discipline/59/import/', {'myfile': SimpleUploadedFile('p.csv', csv.encode())})
        check('CSV de professores inclui o professor', d.discipline_profs.filter(email='teste.validacao@exemplo.edu.br').exists(), r.status_code)

        print('== Turma')
        r = C.get('/course/classroom/create/?discipline=59'); f = fdata(r.context['form'])
        f.update({'discipline': '59', 'classroom_code': 'VAL-54', 'classroom_room': 'S-1', 'classroom_type': 'TClass'})
        r = C.post('/course/classroom/create/?discipline=59', f)
        new = Classroom.objects.filter(classroom_code='VAL-54', discipline=d).first()
        check('criar turma e ir para a aba Estudantes', new and r.status_code == 302 and '#students' in r['Location'], errs(r))
        if new:
            csv = 'ID; Nome; Email\n99000001; Aluno Validacao Um; v1@exemplo.edu.br\n99000002; Aluno Validacao Dois; v2@exemplo.edu.br\n'
            r = C.post('/course/classroom/%d/import/' % new.pk, {'myfile': SimpleUploadedFile('a.csv', csv.encode())})
            check('CSV de estudantes (;) inclui 2', new.students.filter(student_ID__in=['99000001', '99000002']).count() == 2, r.status_code)
            csv = 'ID, Nome, Email\n99000003, Aluno Validacao Tres, v3@exemplo.edu.br\n'
            r = C.post('/course/classroom/%d/import/' % new.pk, {'myfile': SimpleUploadedFile('b.csv', csv.encode())})
            check('CSV de estudantes (,) inclui 1', new.students.filter(student_ID='99000003').exists(), r.status_code)
            r = C.post('/course/classroom/%d/createNewStudent/?format=json' % new.pk, {'student_ID': '99000004', 'student_name': 'Aluno Quatro', 'student_email': 'v4@exemplo.edu.br'})
            j = r.json() if r.status_code == 200 else {}
            check('incluir um aluno (JSON)', j.get('ok') and new.students.filter(student_ID='99000004').exists(), r.content[:200])
            st = Student.objects.get(student_ID='99000004')
            r = C.post('/course/classroom/%d/student/%d/delete?format=json' % (new.pk, st.pk))
            check('remover aluno da turma (JSON)', r.status_code == 200 and not new.students.filter(pk=st.pk).exists(), r.content[:200])
            r = C.get('/course/classroom/%d/update' % new.pk); f = fdata(r.context['form']); f['classroom_room'] = 'S-2'
            r = C.post('/course/classroom/%d/update' % new.pk, f)
            check('editar turma salva', Classroom.objects.get(pk=new.pk).classroom_room == 'S-2', errs(r))
            r = C.post('/course/classroom/%d/delete/' % new.pk)
            check('apagar turma', not Classroom.objects.filter(pk=new.pk).exists(), r.status_code)

        print('== Tópico')
        r = C.get('/topic/topic/create/?discipline=59'); f = fdata(r.context['form']); f.update({'topic_text': 'Topico validacao 54', 'discipline': ['59']})
        r = C.post('/topic/topic/create/?discipline=59', f)
        t = Topic.objects.filter(topic_text='Topico validacao 54').first()
        check('criar tópico', t is not None, errs(r))
        r = C.post('/topic/topic/create/?discipline=59', f)
        check('tópico com nome repetido: erro no próprio formulário', r.status_code == 200 and r.context['form'].errors, r.status_code)
        if t:
            r = C.get('/topic/topic/%d/update' % t.pk); f = fdata(r.context['form']); f['topic_description'] = 'desc v'
            r = C.post('/topic/topic/%d/update' % t.pk, f)
            check('editar tópico', Topic.objects.get(pk=t.pk).topic_description == 'desc v', errs(r))

            print('== Questão')
            r = C.get('/topic/question/create/?topic=%d' % t.pk); f = fdata(r.context['form'])
            f.update({'topic': str(t.pk), 'question_short_description': 'Questao validacao', 'question_text': 'Quanto e 1+1?', 'question_type': 'QM', 'ui': '5.4'})
            r = C.post('/topic/question/create/?topic=%d' % t.pk, f)
            q = Question.objects.filter(question_short_description='Questao validacao').first()
            check('criar questão (assistente simples)', q is not None, errs(r))
            if q:
                for u in ('/topic/question/%d' % q.pk, '/topic/question/%d/update/' % q.pk, '/topic/question/%d/delete/' % q.pk):
                    check('abrir ' + u, C.get(u).status_code == 200)
                r = C.post('/topic/question/%d/delete/' % q.pk)
                check('apagar questão', not Question.objects.filter(pk=q.pk).exists(), r.status_code)
            r = C.post('/topic/topic/%d/delete/' % t.pk)
            check('apagar tópico', not Topic.objects.filter(pk=t.pk).exists(), r.status_code)

        print('== Exame')
        r = C.get('/exam/exam/create/?room=999')
        check('abrir Novo exame', r.status_code == 200)
        ex0 = Exam.objects.filter(exam_who_created=coord).count()
        form_html = r.content.decode()
        names = sorted(set(re.findall(r'name="([a-zA-Z_0-9]+)"', form_html)))
        print('     campos do assistente:', ', '.join(names)[:400])
        R.append(('(info) campos do assistente', True, ''))

        print('== Aluno')
        st = room.students.first()
        r = C.get('/student/student/%d/update' % st.pk); f = fdata(r.context['form']); old = st.student_name; f['student_name'] = old + ' X'
        r = C.post('/student/student/%d/update' % st.pk, f)
        check('editar aluno', Student.objects.get(pk=st.pk).student_name == old + ' X', errs(r))

        print('== Instituto / Curso (admin)')
        r = A.get('/course/institute/create/'); f = fdata(r.context['form']); f.update({'institute_name': 'Inst Validacao', 'institute_code': 'IVAL', 'institute_url': 'www.exemplo.edu.br'})
        r = A.post('/course/institute/create/', f)
        i = Institute.objects.filter(institute_code='IVAL').first()
        check('criar instituto', i is not None, errs(r))
        r = A.get('/course/course/create/'); f = fdata(r.context['form']); f.update({'course_name': 'Curso Validacao', 'course_code': 'CVAL'})
        if i: f['institutes'] = [str(i.pk)]
        r = A.post('/course/course/create/', f)
        c = Course.objects.filter(course_code='CVAL').first()
        check('criar curso', c is not None, errs(r))
        if c:
            r = A.post('/course/course/%d/delete/' % c.pk); check('apagar curso', not Course.objects.filter(pk=c.pk).exists(), r.status_code)
        if i:
            r = A.post('/course/institute/%d/delete/' % i.pk); check('apagar instituto', not Institute.objects.filter(pk=i.pk).exists(), r.status_code)
        raise Rollback()
except Rollback:
    pass
except Exception:
    traceback.print_exc()
print('\nRESUMO: %d OK, %d FALHA' % (sum(1 for x in R if x[1]), sum(1 for x in R if not x[1])))
print('rollback conferido:', Discipline.objects.get(pk=59).discipline_name, '| turma VAL-54 existe?', Classroom.objects.filter(classroom_code='VAL-54').exists())
