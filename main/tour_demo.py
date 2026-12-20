"""Links dos tours para as telas reais dos dados de demonstração (disciplina DEMO-101, dados fictícios).

/tour/demo/<item>/ procura o objeto pelo nome (os ids mudam de um banco para outro) e redireciona
para a tela dele. Sem login: vai para o login e volta. Professor que ainda não está na DEMO-101
(ex.: cadastrado depois da importação) pode se incluir com um clique (POST).
"""
from django.contrib.auth.views import redirect_to_login
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _

from course.models import Classroom, Discipline
from exam.models import Exam
from topic.models import Question, Topic

DEMO_CODE = 'DEMO-101'
QUESTIONS = {
    'nyquist': 'Amostragem de Nyquist',
    'desconto': 'Preço com desconto',
    'impares': 'Itens com números ímpares',
    'derivada': 'Derivada do produto',
    'media': 'Média de notas (texto a melhorar)',
    'parcelas': 'Parcelas sem juros (formato antigo)',
    'multiplos': 'Soma dos múltiplos (VPL)',
    'matriz': 'Soma dos elementos da matriz (VPL)',
}
EXAMS = {'prova': 'Prova 1 (demo)', 'prova-vpl': 'Prova VPL (demo)'}


def _target(item, d):
    """Devolve (url, nome) da tela do item, ou None se o objeto não existir neste banco."""
    if item == 'disciplina':
        return '/course/discipline/%d/' % d.pk, d.discipline_name
    if item == 'turma':
        c = Classroom.objects.filter(discipline=d, classroom_code='DEMO-A1').first()
        return c and ('/course/classroom/%d/update' % c.pk, c.classroom_code)
    if item == 'novo-exame':   # assistente Novo exame com a turma da demonstração já marcada
        c = Classroom.objects.filter(discipline=d, classroom_code='DEMO-A1').first()
        return c and ('/exam/exam/create/?room=%d' % c.pk, c.classroom_code)
    if item == 'topico':
        t = Topic.objects.filter(discipline=d).order_by('pk').first()
        return t and ('/topic/topic/%d' % t.pk, t.topic_text)
    if item.startswith('q-') and item[2:] in QUESTIONS:
        q = Question.objects.filter(topic__discipline=d, question_short_description=QUESTIONS[item[2:]]).first()
        return q and ('/topic/question/%d/update/?version=5.4' % q.pk, q.question_short_description)
    if item in EXAMS:
        e = Exam.objects.filter(classrooms__discipline=d, exam_name=EXAMS[item]).distinct().first()
        return e and ('/exam/exam/%d/update/?version=5.4' % e.pk, e.exam_name)
    raise Http404


def tour_demo(request, item):
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path(), login_url=reverse('login'))
    d = Discipline.objects.filter(discipline_code=DEMO_CODE).first()
    if d is None:
        return render(request, 'tour_demo.html', {'state': 'missing'}, status=404)
    target = _target(item, d)
    if not target:
        return render(request, 'tour_demo.html', {'state': 'missing'}, status=404)
    url, name = target
    if d.discipline_profs.filter(pk=request.user.pk).exists():
        return redirect(url)
    is_prof = request.user.groups.filter(name='professor').exists() or request.user.is_superuser
    if request.method == 'POST' and is_prof:
        d.discipline_profs.add(request.user)
        return redirect(url)
    back = '/#tour-vpl' if item in ('prova-vpl', 'q-matriz', 'q-multiplos') else '/#tour'
    return render(request, 'tour_demo.html', {'state': 'join' if is_prof else 'noprof', 'name': name, 'discipline': d, 'back': back})
