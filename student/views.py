# Create your views here.
from django.contrib import messages
from django.shortcuts import render, get_object_or_404
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views import generic
from django.views.generic.edit import CreateView, UpdateView, DeleteView

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Q
from django.http import HttpResponseRedirect

from course.models import Classroom
from main.ui_version import UI54Mixin, is53, f54
from student.models import Student


def visible_classrooms(user):
    """turmas cujos alunos o usuário pode ver: professor da turma, professor/coordenador da disciplina; admin vê todas"""
    if user.is_superuser:
        return Classroom.objects.all()
    return Classroom.objects.filter(Q(classroom_profs=user) | Q(discipline__discipline_profs=user) |
                                    Q(discipline__discipline_coords=user)).distinct()


def visible_students(user):
    if user.is_superuser:
        return Student.objects.all()
    return Student.objects.filter(classrooms2__in=visible_classrooms(user)).distinct()


# from .models import Institute, Course, Discipline, Classroom
# from .resources import StudentResource

class StudentListView(UI54Mixin, LoginRequiredMixin, generic.ListView):
    model = Student
    fields = '__all__'
    # paginate_by = 100
    template_name = 'student/student_list.html'
    template_name_54 = 'student/student_list_54.html'
    success_url = '/student/students'

    def get_queryset(self):   # só os alunos das turmas do professor (antes: todos, sem login)
        return visible_students(self.request.user)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if not is53(self.request):
            rooms = {}
            for sid, code, cid in (Classroom.students.through.objects
                                   .filter(classroom__in=visible_classrooms(self.request.user))
                                   .values_list('student_id', 'classroom__classroom_code', 'classroom_id')):
                rooms.setdefault(sid, []).append([cid, code])
            ctx['rows'] = [{'id': s.pk, 'ID': s.student_ID, 'name': s.student_name, 'email': s.student_email,
                            'rooms': rooms.get(s.pk, [])}
                           for s in self.object_list.order_by('student_name')]
        return ctx


class StudentDetailView(UI54Mixin, LoginRequiredMixin, generic.DetailView):
    model = Student
    fields = '__all__'
    template_name = 'student/student_detail.html'
    template_name_54 = 'student/student_detail_54.html'

    def get_queryset(self):
        return visible_students(self.request.user)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if not is53(self.request):
            from exam.models import StudentExam
            s, u = self.object, self.request.user
            ctx['rooms'] = (s.classrooms2.filter(pk__in=visible_classrooms(u)).select_related('discipline')
                            .order_by('-classroom_days', 'classroom_code'))
            ctx['results'] = (StudentExam.objects.filter(student=s, exam__classrooms__in=visible_classrooms(u))
                              .select_related('exam').distinct().order_by('-exam__exam_hour', '-pk'))
        return ctx


class StudentUpdate(UI54Mixin, LoginRequiredMixin, UpdateView):
    model = Student
    template_name = 'student/student_update.html'
    template_name_54 = 'form54.html'
    fields = '__all__'
    success_url = '/student/{student_id}'

    def get_queryset(self):
        return visible_students(self.request.user)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        o = self.object
        ctx['f54'] = f54(ctx['form'], icon='✏️', title=_('Edit student') + ' ' + o.student_name,
                         back='/student/student/%d/' % o.pk, save='💾 ' + str(_('Save')),
                         sub=_('The student is the same in all classrooms: a change here appears in all of them.'),
                         help={'student_ID': _('Registration number (RA). It is printed in the answer sheet and read in the correction.')})
        return ctx

    def get_success_url(self):
        if not is53(self.request):
            messages.success(self.request, _('Saved.'))
        return reverse('student:student-detail', kwargs={
            'pk': self.object.pk,
        })

    def form_valid(self, form):
        id = form.cleaned_data['student_ID']
        name = form.cleaned_data['student_name']
        email = form.cleaned_data['student_email']
        pk = self.object.pk
        studentsEqual = []
        count = 0
        for s in Student.objects.filter(student_ID=id):
            if pk != s.pk:
                if name != s.student_name or email != s.student_email:
                    studentsEqual.append(s)
                    count += 1

        if count:
            messages.error(self.request,
                           _("StudentUpdate: There is already student(s) with ID ") + id + ":" + str(studentsEqual))
            return render(self.request, 'exam/exam_errors.html', {})

        return super(StudentUpdate, self).form_valid(form)


class StudentCreate(CreateView):
    model = Student
    template_name = 'student/student_create.html'
    fields = '__all__'

    # form_class = CreateStudentForm
    # success_url = '/classroom/{classroom_id}'

    def form_valid(self, form):
        id = form.cleaned_data['student_ID']
        name = form.cleaned_data['student_name']
        email = form.cleaned_data['student_email']
        pk = self.object.pk
        classroom = get_object_or_404(Classroom, pk=pk)
        studentsEqual = []
        count = 0
        for s in Student.objects.filter(student_ID=id):
            if id != s.pk:
                if name != s.student_name or email != s.student_email:
                    studentsEqual.append(s)
                    count += 1
                    if not Student.objects.filter(student_ID=id):
                        s_add = Student.objects.create(
                            student_ID=id,
                            student_name=name,
                            student_email=email,
                        )

        if count:
            messages.error(self.request,
                           _("StudentCreate: There is already student(s) with ID ") + id + ":" + str(studentsEqual))
            return render(self.request, 'exam/exam_errors.html', {})

        return super(StudentCreate, self).form_valid(form)

    def __init__(self, *args, **kwargs):
        pk = self.kwargs['pk']
        classroom = get_object_or_404(Classroom, pk=pk)


class StudentDelete(UI54Mixin, LoginRequiredMixin, DeleteView):
    model = Student
    template_name = 'student/student_confirm_delete.html'
    template_name_54 = 'delete54.html'
    success_url = '/student/students'

    def get_queryset(self):   # só staff apaga aluno (o template já só mostrava o botão para staff)
        if not self.request.user.is_staff:
            return Student.objects.none()
        return visible_students(self.request.user).filter(pk=self.kwargs['pk'])

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from exam.models import StudentExam
        s = self.object
        nr, ne = s.classrooms2.count(), StudentExam.objects.filter(student=s).count()
        ctx['d54'] = {'icon': '🎓', 'title': _('Delete student'), 'name': s.student_name, 'sub': s.student_ID,
                      'back': '/student/student/%d/' % s.pk, 'confirm': s.student_ID,
                      'stats': [(nr, _('classrooms'), False), (ne, _('corrected exams'), True)],
                      'notes': [(_('The student leaves all classrooms.'), False)] +
                               ([(_('The grades and answers of the corrected exams of this student are deleted too.'), True)] if ne else []) +
                               [(_('To take the student out of only one classroom, use Remove in the classroom.'), False)]}
        return ctx
