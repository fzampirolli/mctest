'''
=====================================================================
Copyright (C) 2018-2026 Francisco de Assis Zampirolli
from Federal University of ABC and individual contributors.
All rights reserved.

This file is part of MCTest 5.4.

Languages: Python, Django and many libraries described at
github.com/fzampirolli/mctest

You should cite some references included in vision.ufabc.edu.br
in any publication about it.

MCTest is free software: you can redistribute it and/or modify
it under the terms of the GNU Affero General Public License
(gnu.org/licenses/agpl-3.0.txt) as published by the Free Software
Foundation, either version 3 of the License, or (at your option)
any later version.

MCTest is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
GNU General Public License for more details.

=====================================================================
'''
import csv
import io
from datetime import datetime

# Django Imports
from django.utils.translation import gettext_lazy as _
from django.views import generic
from django.http import JsonResponse
from main.ui_version import UI54Mixin, is53, f54
from django.views.generic.edit import CreateView, UpdateView, DeleteView
from django.contrib.auth.models import Group
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin # Importante para segurança
from django.shortcuts import render, get_object_or_404, HttpResponseRedirect
from django.contrib import messages
from django.views.decorators.csrf import csrf_protect

# App Imports
# Removido import direto de 'account.models' para evitar conflito
from student.models import Student
from .forms import ClassroomCreateForm, ClassroomUpdateForm
from .models import Institute, Course, Discipline, Classroom

# Obtém a classe de Usuário correta
User = get_user_model()


@login_required
@permission_required('exam.change_exam', raise_exception=True)
def ImportClassroomsDiscipline(request, pk):
    discipline = get_object_or_404(Discipline, pk=pk)

    if request.method == 'POST':
        try:
            uploaded_file = request.FILES['myfileClassrooms']
        except KeyError:
            messages.error(request, _('ImportClassroomsDiscipline: choose a CSV following the model'))
            return render(request, 'exam/exam_errors.html', {})

        # 1. Tratamento de Encoding
        try:
            file_data = uploaded_file.read().decode('utf-8')
        except UnicodeDecodeError:
            uploaded_file.seek(0)
            file_data = uploaded_file.read().decode('latin-1')

        # 2. Sniffer (Detecção de separador)
        io_string = io.StringIO(file_data)
        try:
            dialect = csv.Sniffer().sniff(io_string.read(2048), delimiters=[',', ';'])
            io_string.seek(0)
            reader = csv.reader(io_string, dialect)
        except csv.Error:
            io_string.seek(0)
            reader = csv.reader(io_string, delimiter=';')

        # 3. Limpeza: Remove alunos das turmas existentes (comportamento original)
        for c in discipline.classrooms2.all():
            c.students.clear()

        # Links de navegação (Feedback)
        mystr4 = f'/course/discipline/{pk}/update'
        messages.info(request, _('Return to: ') + f'<a href="{mystr4}">link</a>', extra_tags='safe')
        messages.info(request, _('Discipline name') + ' >> ' + discipline.discipline_name, extra_tags='upper')

        # Variáveis auxiliares
        contALL = 0
        contFault = 0
        studentsFault = ''

        # Data para novas turmas
        data_atual = datetime.now()
        ano_quad = f"{data_atual.year}.{(data_atual.month + 3) // 4}"

        # 4. Loop de Importação
        for row in reader:
            if not row: continue

            r = [col.strip() for col in row]

            # Requer pelo menos ID, Nome, Email, Código, Sala, Tipo (6 colunas)
            if len(r) < 6:
                # Se for muito curto, ignora ou loga erro
                if len(r) > 1: print(f"Linha ignorada (incompleta): {r}")
                continue

            try:
                # --- Extração ---
                st_id = r[0]
                st_nome = r[1]
                st_email = r[2]
                class_code = r[3]
                class_room = r[4]
                class_type = r[5]

                # Professor é opcional (coluna 7)
                emailProf = r[6] if len(r) > 6 else None

                # Validação ID
                int(st_id)

                # Tratamento de Nome Grande
                if len(st_nome) > 39:
                    st_nome = st_nome[:39]
                    messages.info(request, f"### BIG ###: {r[1]} ==> {st_nome}")

                # --- PROFESSOR ---
                if emailProf:
                    # Verifica se o professor existe no sistema
                    prof = User.objects.filter(email=emailProf).first()

                    if not prof:
                        # Se não existe, loga o erro (conforme original)
                        # Nota: A lógica original tentava checar institute_url, removi para simplificar,
                        # mas se for vital, avise que recoloco.
                        messages.error(request, _('Teacher not registered: ') + emailProf)
                    else:
                        # Adiciona à disciplina se não estiver
                        if prof not in discipline.discipline_profs.all():
                            discipline.discipline_profs.add(prof)

                # --- ESTUDANTE (Update or Create) ---
                # Resolve o problema da variável 's' indefinida
                s, created = Student.objects.update_or_create(
                    student_ID=st_id,
                    defaults={
                        'student_name': st_nome,
                        'student_email': st_email,
                    }
                )
                contALL += 1

                # --- TURMA (Classroom) ---
                # Busca a turma APENAS dentro desta disciplina
                c, created_c = Classroom.objects.get_or_create(
                    discipline=discipline,
                    classroom_code=class_code,
                    defaults={
                        'classroom_room': class_room,
                        'classroom_type': class_type,
                        'classroom_days': ano_quad,
                    }
                )

                # --- VÍNCULOS ---

                # Adiciona Professor à Turma
                if emailProf and prof:
                    if prof not in c.classroom_profs.all():
                        c.classroom_profs.add(prof)

                # Adiciona Estudante à Turma (Agora 's' e 'c' existem com certeza)
                c.students.add(s)

            except Exception as e:
                contFault += 1
                studentsFault += str(row) + f' ({e})\n'

        # --- RELATÓRIO FINAL ---

        # 1. Turmas
        countClasses = 0
        for c in discipline.classrooms2.all():
            countClasses += 1
            messages.info(request, _('Classroom') + ' >> ' + c.classroom_code, extra_tags='upper')

            # Profs da turma
            for p in c.classroom_profs.all():
                mystr4 = f'PROF: {countClasses}; {p.first_name}; {p.last_name}; {p.email}'
                messages.info(request, mystr4)

            # Alunos da turma
            contS = 0
            for s in c.students.all():
                contS += 1
                mystr4 = f'{contS};    {s.student_ID}; {s.student_name}; {s.student_email}'
                messages.info(request, mystr4)

        # 2. Profs da Disciplina
        messages.info(request, _('Discipline profs'), extra_tags='upper')
        contS = 0
        for p in discipline.discipline_profs.all():
            contS += 1
            mystr4 = f'{contS};    {p.first_name}; {p.last_name}; {p.email}'
            messages.info(request, mystr4)

        # 3. Resumo
        messages.info(request, _('TOTAL'), extra_tags='upper')
        messages.info(request, _('Registered: ') + str(contALL))
        messages.info(request, _('Not registered: ') + str(contFault))
        if studentsFault:
            messages.info(request, str(studentsFault))

    return render(request, 'exam/exam_msg.html', {})

@login_required
@permission_required('exam.change_exam', raise_exception=True)
def ImportProfsDiscipline(request, pk):
    discipline = get_object_or_404(Discipline, pk=pk)

    if request.method == 'POST':
        try:
            uploaded_file = request.FILES['myfileProfs']
        except KeyError:
            messages.error(request, _('ImportProfsDiscipline: choose a CSV following the model!'))
            return render(request, 'exam/exam_errors.html', {})

        # 1. Encoding
        try:
            file_data = uploaded_file.read().decode('utf-8')
        except UnicodeDecodeError:
            uploaded_file.seek(0)
            file_data = uploaded_file.read().decode('latin-1')

        # 2. Sniffer
        io_string = io.StringIO(file_data)
        try:
            dialect = csv.Sniffer().sniff(io_string.read(2048), delimiters=[',', ';'])
            io_string.seek(0)
            reader = csv.reader(io_string, dialect)
        except csv.Error:
            io_string.seek(0)
            reader = csv.reader(io_string, delimiter=';')

        group_prof, created_group = Group.objects.get_or_create(name='professor')

        cont_sucesso = 0
        erros_log = []

        # --- NOVO: Conjunto para guardar IDs dos novos professores adicionados ---
        new_prof_ids = set()

        for row in reader:
            if not row: continue

            r = [col.strip() for col in row]

            if len(r) < 3: continue

            try:
                first_name = r[0]
                last_name = r[1]
                email_prof = r[2].lower()

                # Bloquear Alunos
                if '@aluno.ufabc.edu.br' in email_prof:
                    erros_log.append(f"ALUNO BLOQUEADO: {email_prof}")
                    continue

                    # Busca ou Cria Usuário
                user = User.objects.filter(email=email_prof).first()

                if user:
                    user.first_name = first_name
                    user.last_name = last_name
                    user.save()
                else:
                    base_username = email_prof.split('@')[0][:20]
                    username = base_username
                    counter = 1
                    while User.objects.filter(username=username).exists():
                        username = f"{base_username}{counter}"
                        counter += 1

                    user = User.objects.create(
                        username=username,
                        email=email_prof,
                        first_name=first_name,
                        last_name=last_name,
                        is_active=True
                    )

                if group_prof not in user.groups.all():
                    user.groups.add(group_prof)

                # Adiciona à Disciplina e marca como NOVO
                if user not in discipline.discipline_profs.all():
                    discipline.discipline_profs.add(user)
                    new_prof_ids.add(user.id) # <--- Guardamos o ID aqui
                    cont_sucesso += 1

            except Exception as e:
                erros_log.append(f"Falha na linha {r}: {str(e)}")

        # Feedback
        mystr4 = f'/course/discipline/{pk}/update'
        messages.info(request, _('Return to: ') + f'<a href="{mystr4}">link</a>', extra_tags='safe')

        if erros_log:
            for err in erros_log:
                messages.warning(request, err)

        # --- LISTAGEM ORDENADA E DESTACADA ---
        messages.info(request, _('List of Professors'), extra_tags='upper')

        # 1. Ordena por nome
        all_profs = discipline.discipline_profs.all().order_by('first_name', 'last_name')

        contS = 0
        for p in all_profs:
            contS += 1

            # Formata os dados básicos
            prof_str = f"{p.first_name} {p.last_name} ({p.email})"

            # 2. Verifica se é novo e aplica estilo
            if p.id in new_prof_ids:
                # Destaque: Azul, Negrito e sufixo [NOVO]
                msg_html = f"<b><span style='color: #007bff;'>{contS}; {prof_str} [NOVO]</span></b>"
            else:
                # Normal
                msg_html = f"{contS}; {prof_str}"

            # Usa extra_tags='safe' para renderizar o HTML
            messages.info(request, msg_html, extra_tags='safe')

    return render(request, 'exam/exam_msg.html', {})

@login_required
@permission_required('exam.change_exam', raise_exception=True)
def ImportStudentsClassroom(request, pk):
    classroom = get_object_or_404(Classroom, pk=pk)

    if request.method == 'POST':
        try:
            # O nome do input no HTML deve ser 'myfileClassrooms' ou 'myfile' (ajuste conforme seu template)
            uploaded_file = request.FILES.get('myfileClassrooms') or request.FILES.get('myfile')
            if not uploaded_file:
                raise KeyError
        except KeyError:
            messages.error(request, _('ImportStudentsClassroom: choose a CSV following the model'))
            return render(request, 'exam/exam_errors.html', {})

        # 1. Tratamento de Encoding
        try:
            # Tenta ler como UTF-8
            file_data = uploaded_file.read().decode('utf-8')
        except UnicodeDecodeError:
            # Se falhar, tenta Latin-1 (comum em Excel antigo/Windows)
            uploaded_file.seek(0)
            file_data = uploaded_file.read().decode('latin-1')

        # 2. Sniffer (Detecção automática de separador , ou ;)
        io_string = io.StringIO(file_data)
        try:
            dialect = csv.Sniffer().sniff(io_string.read(2048), delimiters=[',', ';'])
            io_string.seek(0)
            reader = csv.reader(io_string, dialect)
        except csv.Error:
            io_string.seek(0)
            reader = csv.reader(io_string, delimiter=';') # Fallback padrão

        # Limpa os alunos atuais da turma antes de importar (Lógica original mantida)
        classroom.students.clear()

        messages.info(request, _('Classroom students') + ' >> ' + classroom.classroom_code, extra_tags='upper')

        contS = 0
        erros_log = []

        for row in reader:
            if not row: continue

            # Limpeza básica dos campos
            r = [col.strip() for col in row]

            # Requer pelo menos 2 colunas (ID, Nome)
            if len(r) < 2:
                continue

            try:
                # Extração de dados
                student_id = r[0]
                nome = r[1]
                email = r[2] if len(r) > 2 else ""

                # Validação: ID deve ser numérico
                int(student_id)

                # Tratamento de Nomes Grandes (> 39 chars)
                if len(nome) > 39:
                    # Lógica simplificada de corte preservando o último sobrenome se possível
                    partes = nome.split()
                    if len(partes) > 1:
                        ultimo_nome = partes[-1]
                        limite_base = 38 - len(ultimo_nome) # 38 pra deixar espaço pro espaço
                        nome_base = " ".join(partes[:-1])
                        nome = f"{nome_base[:limite_base]} {ultimo_nome}"
                    else:
                        nome = nome[:39]

                    messages.info(request, f"### BIG ###: {r[1]} ==> {nome}")

                # UPDATE OR CREATE: Atualiza se existir, Cria se não existir
                # Isso substitui todo aquele bloco de try/except/delete/filter
                student, created = Student.objects.update_or_create(
                    student_ID=student_id,
                    defaults={
                        'student_name': nome,
                        'student_email': email,
                    }
                )

                # Adiciona à turma
                classroom.students.add(student)

                contS += 1
                msg_aluno = f"{contS}; {student.student_ID}; {student.student_name}; {student.student_email}"
                messages.info(request, msg_aluno)

            except ValueError:
                messages.error(request, _('ImportStudentsClassroom: ID must be digits only: ') + f"{r[0]}; {r[1]}")
                erros_log.append(r)
            except Exception as e:
                erros_log.append(f"Erro na linha {r}: {e}")

        if erros_log:
            messages.warning(request, f"Total de erros: {len(erros_log)}")

    # Botão de Voltar
    link_voltar = f'/course/classroom/{pk}'
    texto_botao = _('Back to Classroom Detail')
    html_botao = f'{texto_botao} <a href="{link_voltar}" class="btn btn-outline-primary">Link</a>'

    messages.info(request, ' ')
    messages.info(request, html_botao, extra_tags='safe')

    return render(request, 'exam/exam_msg.html', {})

@login_required
def ClassroomStudentDelete(request, pk1, pk2):
    # Verificação de permissão simplificada e pythonica
    if not request.user.has_perm('exam.change_exam'):
        return HttpResponseRedirect("/")

    classroom = get_object_or_404(Classroom, pk=pk1)
    student = get_object_or_404(Student, pk=pk2)
    if not _can_manage_classroom(request.user, classroom):
        if request.GET.get('format') == 'json':
            return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
        return HttpResponseRedirect("/")

    # Verifica se o aluno está na turma antes de remover
    if request.GET.get('format') == 'json':   # tela 5.4: remove sem recarregar (só por POST)
        if request.method != 'POST':
            return JsonResponse({'ok': False, 'error': 'POST'}, status=405)
        classroom.students.remove(student)
        return JsonResponse({'ok': True, 'n': classroom.students.count()})
    if student in classroom.students.all():
        classroom.students.remove(student)

    return render(request, 'classroom/classroom_detail.html', {'classroom': classroom})


@login_required
@csrf_protect
def ClassroomStudentCreate(request, pk):
    if not request.user.has_perm('exam.change_exam'):
        return HttpResponseRedirect("/")

    classroom = get_object_or_404(Classroom, pk=pk)
    as_json = request.GET.get('format') == 'json'
    if not _can_manage_classroom(request.user, classroom):
        if as_json:
            return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
        return HttpResponseRedirect("/")

    if as_json:   # tela 5.4: adiciona sem sair da página
        sid = (request.POST.get('student_ID') or '').strip()
        name = (request.POST.get('student_name') or '').strip()
        email = (request.POST.get('student_email') or '').strip()
        if request.method != 'POST' or not sid or not name or not email:
            return JsonResponse({'ok': False, 'error': str(_('Fill in ID, name and e-mail.'))}, status=400)
        s, created = Student.objects.get_or_create(student_ID=sid, defaults={'student_name': name, 'student_email': email})
        classroom.students.add(s)
        return JsonResponse({'ok': True, 'created': created, 'n': classroom.students.count(),
                             'student': {'id': s.pk, 'ID': s.student_ID, 'name': s.student_name, 'email': s.student_email}})

    if request.method == 'POST':
        # Uso seguro de getlist (assume que o form envia arrays)
        ids = request.POST.getlist('student_ID')
        names = request.POST.getlist('student_name')
        emails = request.POST.getlist('student_email')

        if ids:
            id_val = ids[0]
            name_val = names[0]
            email_val = emails[0]

            # Tenta pegar existente ou criar
            # Lógica corrigida para evitar race condition
            s, created = Student.objects.get_or_create(
                student_ID=id_val,
                defaults={'student_name': name_val, 'student_email': email_val}
            )

            classroom.students.add(s)

            action = "Created" if created else "Added"
            messages.info(request, f"{action} student ID: {id_val}; name: {s.student_name}; email: {s.student_email}")

    return render(request, 'exam/exam_msg.html', {})
# --- CLASSROOM VIEWS ---

def _can_manage_classroom(user, classroom):
    """quem pode mexer nos alunos da turma: professor da turma, professor/coordenador da disciplina ou admin"""
    d = classroom.discipline
    return bool(user.is_superuser or classroom.classroom_profs.filter(pk=user.pk).exists() or
                (d and (d.discipline_profs.filter(pk=user.pk).exists() or d.discipline_coords.filter(pk=user.pk).exists())))


def _crumb(discipline):
    """instituto › curso › disciplina (o primeiro curso/instituto em ordem alfabética), para o cabeçalho 5.4"""
    if not discipline:
        return {}
    course = sorted(discipline.courses.all(), key=lambda c: c.course_name)
    course = course[0] if course else None
    inst = sorted(course.institutes.all(), key=lambda i: i.institute_name) if course else []
    inst = inst[0] if inst else None
    return {'discipline': discipline, 'course': course, 'institute': inst}


class ClassroomUpdate(UI54Mixin, LoginRequiredMixin, generic.UpdateView):
    form_class = ClassroomUpdateForm
    model = Classroom # Faltou especificar o model aqui ou no queryset
    template_name = 'classroom/classroom_update.html'
    template_name_54 = 'classroom/classroom_update_54.html'
    success_url = '/course/classroomsmy'

    def get_form_kwargs(self):
        kwargs = super(ClassroomUpdate, self).get_form_kwargs()
        kwargs['user'] = self.request.user
        # 5.4: a lista de alunos traz só os da turma (marcar/desmarcar); novos entram por CSV ou "Adicionar aluno".
        # A 5.3 lista todos os alunos do sistema.
        kwargs['only_own_students'] = not is53(self.request)
        return kwargs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['crumb'] = _crumb(self.object.discipline)
        ctx['n_exams'] = self.object.exams2.count()
        return ctx

    def form_valid(self, form):
        # Validação de segurança
        if not (self.request.user in form.instance.discipline.discipline_profs.all() or
                self.request.user in form.instance.discipline.discipline_coords.all()):
            messages.error(self.request, _('ClassroomUpdate: The teacher is not registered in a Discipline'))
            return render(self.request, 'exam/exam_errors.html', {})
        return super(ClassroomUpdate, self).form_valid(form)

    def get_queryset(self):
        c1 = Classroom.objects.filter(discipline__discipline_profs=self.request.user)
        c2 = Classroom.objects.filter(discipline__discipline_coords=self.request.user)
        return (c1 | c2).distinct()


class ClassroomDetailView(UI54Mixin, LoginRequiredMixin, generic.DetailView):
    model = Classroom
    template_name = 'classroom/classroom_detail.html'
    template_name_54 = 'classroom/classroom_detail_54.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        c = self.object
        ctx['crumb'] = _crumb(c.discipline)
        ctx['can_manage'] = _can_manage_classroom(self.request.user, c)
        ctx['students'] = c.students.all().order_by('student_name')
        ctx['exams'] = c.exams2.all().select_related('exam_who_created').order_by('-exam_hour', '-pk')
        return ctx
    # Sugestão: Adicionar get_queryset aqui também para evitar que profs vejam turmas de outros


class ClassroomCreate(UI54Mixin, LoginRequiredMixin, generic.CreateView):
    form_class = ClassroomCreateForm
    template_name = 'classroom/classroom_create.html'
    template_name_54 = 'classroom/classroom_create_54.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if not is53(self.request):   # instituto › curso de cada disciplina, para o seletor
            ctx['disc_info'] = {d.pk: ' › '.join(x for x in [
                getattr(_crumb(d).get('institute'), 'institute_name', ''), getattr(_crumb(d).get('course'), 'course_name', '')] if x)
                for d in ctx['form'].fields['discipline'].queryset.prefetch_related('courses__institutes')}
        return ctx
    success_url = '/course/classroomsmy'

    def get_form_kwargs(self):
        kwargs = super(ClassroomCreate, self).get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def get_initial(self):
        # vindo do assistente Nova prova: a disciplina já escolhida
        initial = super().get_initial()
        if self.request.GET.get('discipline', '').isdigit():
            initial['discipline'] = int(self.request.GET['discipline'])
        if not is53(self.request):   # período atual (data do servidor): AAAA.Q, quadrimestre 1..3
            import datetime as _dt
            t = _dt.date.today()
            initial.setdefault('classroom_days', '%d.%d' % (t.year, (t.month + 3) // 4))
        return initial

    def get_success_url(self):
        # ?next=/exam/exam/create/ : depois de criar a turma, volta para criar a prova
        from django.utils.http import url_has_allowed_host_and_scheme
        nxt = self.request.GET.get('next') or self.request.POST.get('next') or ''
        if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={self.request.get_host()}):
            return nxt
        if not is53(self.request):   # 5.4: a turma nova abre na aba Alunos, para importar o CSV
            messages.success(self.request, _('Classroom created. Now include the students (CSV or one by one).'))
            return '/course/classroom/%d/update#students' % self.object.pk
        return super().get_success_url()

    def form_valid(self, form):
        # Nota: form.instance.discipline pode ser None se o form não tiver setado ainda,
        # mas como é Create e o form salva, deve estar ok se o campo for obrigatório.
        if form.instance.discipline and not (
                self.request.user in form.instance.discipline.discipline_profs.all() or
                self.request.user in form.instance.discipline.discipline_coords.all()):
            messages.error(self.request, _('ClassroomCreate: The teacher is not registered in a Discipline'))
            return render(self.request, 'exam/exam_errors.html', {})

        return super(ClassroomCreate, self).form_valid(form)


class ClassroomDelete(LoginRequiredMixin, generic.DeleteView):
    model = Classroom
    template_name = 'classroom/classroom_confirm_delete.html'
    success_url = '/course/classroomsmy'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        # exames que ficam sem turma (só tinham esta) e os que continuam em outras turmas
        rows = []
        for e in self.object.exams2.all().select_related('exam_who_created').prefetch_related('classrooms').order_by('-pk'):
            others = [c for c in e.classrooms.all() if c.pk != self.object.pk]
            rows.append({'exam': e, 'others': others, 'mine': e.exam_who_created_id == self.request.user.pk})
        ctx['exam_rows'] = rows
        ctx['n_orphans'] = sum(1 for r in rows if not r['others'])
        ctx['n_students'] = self.object.students.count()
        return ctx

    def get_template_names(self):
        from main.ui_version import is53
        return ['classroom/classroom_confirm_delete_53.html' if is53(self.request) else self.template_name]

    def form_valid(self, form):
        classroom = self.object
        if self.request.user not in classroom.discipline.discipline_profs.all():
            messages.error(self.request, _('ClassroomDelete: The teacher is not registered in a Discipline'))
            return render(self.request, 'exam/exam_errors.html', {})
        return super(ClassroomDelete, self).form_valid(form)

    def get_queryset(self):
        qs = super().get_queryset()
        c1 = qs.filter(discipline__discipline_profs=self.request.user)
        c2 = qs.filter(discipline__discipline_coords=self.request.user)
        return (c1 | c2).distinct()


class ClassroomListView(LoginRequiredMixin, generic.ListView):
    model = Classroom
    template_name = 'classroom/classroom_list.html'

    # REMOVIDO: def form_valid (não existe em ListView)

    def get_queryset(self):
        # Filtra para mostrar apenas o que o usuário pode ver
        c1 = Classroom.objects.filter(discipline__discipline_profs=self.request.user)
        c2 = Classroom.objects.filter(discipline__discipline_coords=self.request.user)
        return (c1 | c2).order_by('classroom_code').distinct()


class LoanedClassroomByUserListView(LoginRequiredMixin, generic.ListView):
    model = Classroom
    template_name = 'classroom/classroom_list_who_created_user.html'

    # REMOVIDO: def form_valid (não existe em ListView)

    def get_queryset(self):
        return Classroom.objects.filter(classroom_profs=self.request.user).order_by('classroom_code').distinct()

    def get_context_data(self, **kwargs):
        # tela "Minhas turmas" agrupada por instituto › curso › disciplina (course/views_myclassrooms.py)
        ctx = super().get_context_data(**kwargs)
        from course.views_myclassrooms import my_classrooms_data
        from main.ui_version import is53
        if not is53(self.request):
            ctx['my_rooms'] = my_classrooms_data(self.request.user)
        return ctx

    def get_template_names(self):
        from main.ui_version import is53
        return ['classroom/classroom_list_who_created_user_53.html' if is53(self.request) else self.template_name]

#########################################################################
# IMPORTANTE: Adicionado LoginRequiredMixin para segurança
#########################################################################

_INST_FIELDS = ['institute_name', 'institute_code', 'institute_logo', 'institute_url', 'institute_exams_generated',
                'institute_exams_corrected', 'institute_questions_corrected']
_INST_ADV = ['institute_exams_generated', 'institute_exams_corrected', 'institute_questions_corrected']


class _StaffOnly:
    """criar/editar/apagar instituto e curso: só staff (os templates já só mostravam o formulário para staff)"""
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.is_staff:
            if is53(request):
                return super().dispatch(request, *args, **kwargs)   # 5.3: o template mostra o aviso
            messages.error(request, _('Only admin can update/create/delete institutes/courses/disciplines'))
            return HttpResponseRedirect(self.denied_url)
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        if not request.user.is_staff:
            return HttpResponseRedirect(self.denied_url)
        return super().post(request, *args, **kwargs)


def _institute_rows():
    from django.db.models import Count
    out = []
    for i in (Institute.objects.all().prefetch_related('courses2__disciples2', 'institute_coords')
              .annotate(n_courses=Count('courses2', distinct=True)).order_by('institute_name')):
        discs = {d.pk for c in i.courses2.all() for d in c.disciples2.all()}
        out.append({'id': i.pk, 'name': i.institute_name, 'code': i.institute_code, 'url': i.institute_url or '',
                    'logo': i.institute_logo or '', 'courses': i.n_courses, 'discs': len(discs),
                    'gen': i.institute_exams_generated, 'corr': i.institute_exams_corrected,
                    'qcorr': i.institute_questions_corrected,
                    'coords': [(u.get_full_name() or u.email) for u in i.institute_coords.all()][:4]})
    return out


class InstituteListView(UI54Mixin, generic.ListView):
    model = Institute
    template_name = 'institute/institute_list.html'
    template_name_54 = 'institute/institute_list_54.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if not is53(self.request):
            ctx['rows'] = _institute_rows()
        return ctx


class InstituteDetailView(UI54Mixin, generic.DetailView):
    model = Institute
    template_name = 'institute/institute_detail.html'
    template_name_54 = 'institute/institute_detail_54.html'
    fields = _INST_FIELDS

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if not is53(self.request):
            from django.db.models import Count
            ctx['courses'] = (self.object.courses2.all().annotate(n_d=Count('disciples2', distinct=True))
                              .prefetch_related('course_coords').order_by('course_name'))
        return ctx


class _InstituteForm54:
    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        o = getattr(self, 'object', None)
        ctx['f54'] = f54(ctx['form'], icon='✏️' if o else '➕',
                         title=(_('Edit institute') + ' ' + o.institute_name) if o else _('New institute'),
                         back='/course/institute/%d/' % o.pk if o else '/course/institutes/',
                         save='💾 ' + str(_('Save')) if o else '➕ ' + str(_('Create institute')),
                         advanced=_INST_ADV,
                         help={'institute_logo': _('Name of the logo image file used in the PDF header.'),
                               'institute_url': _('Address without http://, for example www.ufabc.edu.br')},
                         deny='' if self.request.user.is_staff else _('Only admin can update/create/delete institutes/courses/disciplines'))
        return ctx

    def get_success_url(self):
        if not is53(self.request):
            messages.success(self.request, _('Saved.'))
            return '/course/institute/%d/' % self.object.pk
        return super().get_success_url()


class InstituteUpdate(UI54Mixin, _InstituteForm54, LoginRequiredMixin, _StaffOnly, UpdateView):
    model = Institute
    template_name = 'institute/institute_update.html'
    template_name_54 = 'form54.html'
    fields = _INST_FIELDS
    success_url = '/course/institutes'
    denied_url = '/course/institutes/'


class InstituteCreate(UI54Mixin, _InstituteForm54, LoginRequiredMixin, _StaffOnly, CreateView):
    model = Institute
    template_name = 'institute/institute_create.html'
    template_name_54 = 'form54.html'
    fields = _INST_FIELDS
    success_url = '/course/institutes'
    denied_url = '/course/institutes/'


class InstituteDelete(UI54Mixin, LoginRequiredMixin, _StaffOnly, DeleteView):
    model = Institute
    template_name = 'institute/institute_confirm_delete.html'
    template_name_54 = 'delete54.html'
    success_url = '/course/institutes'
    denied_url = '/course/institutes/'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        i = self.object
        nc = i.courses2.count()
        ctx['d54'] = {'icon': '🏛️', 'title': _('Delete institute'), 'name': i.institute_name, 'sub': i.institute_code,
                      'back': '/course/institute/%d/' % i.pk, 'confirm': i.institute_code or i.institute_name,
                      'stats': [(nc, _('courses'), False)],
                      'notes': [(_('Courses and disciplines are not deleted: they only stop being linked to this institute.'), False)]}
        return ctx

#########################################################################

def _course_rows():
    from django.db.models import Count
    out = []
    for c in (Course.objects.all().prefetch_related('institutes', 'course_coords')
              .annotate(n_d=Count('disciples2', distinct=True)).order_by('course_name')):
        insts = [i.institute_name for i in c.institutes.all()] or ['']
        for inst in sorted(insts):
            out.append({'id': c.pk, 'name': c.course_name, 'code': c.course_code, 'inst': inst, 'discs': c.n_d,
                        'coords': [(u.get_full_name() or u.email) for u in c.course_coords.all()][:4]})
    return out


class CourseListView(UI54Mixin, generic.ListView):
    model = Course
    template_name = 'course/course_list.html'
    template_name_54 = 'course/course_list_54.html'

    def get_queryset(self):
        if not is53(self.request):
            return Course.objects.none()
        return Course.objects.all().order_by('course_name').distinct()

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if not is53(self.request):
            ctx['rows'] = _course_rows()
        return ctx


class CourseDetailView(UI54Mixin, generic.DetailView):
    model = Course
    fields = ['institutes', 'course_name', 'course_code']
    template_name = 'course/course_detail.html'
    template_name_54 = 'course/course_detail_54.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if not is53(self.request):
            from django.db.models import Count
            u = self.request.user
            ds = list(self.object.disciples2.all().prefetch_related('discipline_coords')
                      .annotate(n_r=Count('classrooms2', distinct=True), n_t=Count('topics2', distinct=True))
                      .order_by('discipline_name'))
            for d in ds:
                d.can_edit = u.is_authenticated and (u.is_superuser or u in d.discipline_coords.all())
            ctx['disciplines'] = ds
        return ctx


class _CourseForm54:
    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        o = getattr(self, 'object', None)
        ctx['f54'] = f54(ctx['form'], icon='✏️' if o else '➕',
                         title=(_('Edit course') + ' ' + o.course_name) if o else _('New course'),
                         back='/course/course/%d/' % o.pk if o else '/course/courses/',
                         save='💾 ' + str(_('Save')) if o else '➕ ' + str(_('Create course')),
                         deny='' if self.request.user.is_staff else _('Only admin can update/create/delete institutes/courses/disciplines'))
        return ctx

    def get_success_url(self):
        if not is53(self.request):
            messages.success(self.request, _('Saved.'))
            return '/course/course/%d/' % self.object.pk
        return super().get_success_url()


class CourseUpdate(UI54Mixin, _CourseForm54, LoginRequiredMixin, _StaffOnly, UpdateView):
    model = Course
    fields = ['institutes', 'course_name', 'course_code']
    template_name = 'course/course_update.html'
    template_name_54 = 'form54.html'
    success_url = '/course/courses'
    denied_url = '/course/courses/'


class CourseCreate(UI54Mixin, _CourseForm54, LoginRequiredMixin, _StaffOnly, CreateView):
    model = Course
    fields = ['institutes', 'course_name', 'course_code']
    template_name = 'course/course_create.html'
    template_name_54 = 'form54.html'
    success_url = '/course/courses'
    denied_url = '/course/courses/'


class CourseDelete(UI54Mixin, LoginRequiredMixin, _StaffOnly, DeleteView):
    model = Course
    template_name = 'course/course_confirm_delete.html'
    template_name_54 = 'delete54.html'
    success_url = '/course/courses'
    denied_url = '/course/courses/'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        c = self.object
        nd = c.disciples2.count()
        ctx['d54'] = {'icon': '🎓', 'title': _('Delete course'), 'name': c.course_name, 'sub': c.course_code,
                      'back': '/course/course/%d/' % c.pk, 'confirm': c.course_code or c.course_name,
                      'stats': [(nd, _('disciplines'), False)],
                      'notes': [(_('Disciplines are not deleted: they only stop being linked to this course.'), False)]}
        return ctx

#########################################################################

def _discipline_rows(user):
    """Lista de disciplinas 5.4: uma linha por curso da disciplina (instituto › curso › disciplina)."""
    from django.db.models import Count
    ds = (Discipline.objects.all().prefetch_related('courses__institutes', 'discipline_coords')
          .annotate(n_profs=Count('discipline_profs', distinct=True), n_rooms=Count('classrooms2', distinct=True),
                    n_topics=Count('topics2', distinct=True)).order_by('discipline_name'))
    mine_p = set(Discipline.objects.filter(discipline_profs=user).values_list('pk', flat=True)) if user.is_authenticated else set()
    mine_c = set(Discipline.objects.filter(discipline_coords=user).values_list('pk', flat=True)) if user.is_authenticated else set()
    out = []
    for d in ds:
        base = {'id': d.pk, 'name': d.discipline_name, 'code': d.discipline_code, 'profs': d.n_profs, 'rooms': d.n_rooms,
                'topics': d.n_topics, 'coords': [(u.get_full_name() or u.email) for u in d.discipline_coords.all()][:6],
                'prof': d.pk in mine_p, 'coord': d.pk in mine_c,
                'can_edit': bool(user.is_superuser or d.pk in mine_c), 'can_delete': bool(user.is_superuser)}
        pairs = [(i.institute_name, c.course_name) for c in d.courses.all() for i in c.institutes.all()] or \
                [('', c.course_name) for c in d.courses.all()] or [('', '')]
        for inst, course in sorted(set(pairs)):
            out.append(dict(base, inst=inst, course=course))
    return out


class DisciplineListView(UI54Mixin, generic.ListView):
    model = Discipline
    template_name = 'discipline/discipline_list.html'
    template_name_54 = 'discipline/discipline_list_54.html'

    def get_queryset(self):
        if not is53(self.request):   # a 5.4 monta a árvore com _discipline_rows
            return Discipline.objects.none()
        return Discipline.objects.all().order_by('discipline_name').distinct()

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if not is53(self.request):
            ctx['rows'] = _discipline_rows(self.request.user)
        return ctx


class DisciplineDetailView(UI54Mixin, generic.DetailView):
    model = Discipline
    fields = '__all__'
    template_name = 'discipline/discipline_detail.html'
    template_name_54 = 'discipline/discipline_detail_54.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        d, u = self.object, self.request.user
        ctx['crumb'] = _crumb(d)
        ctx['is_coord'] = bool(u.is_authenticated and (u.is_superuser or d.discipline_coords.filter(pk=u.pk).exists()))
        ctx['is_prof'] = bool(u.is_authenticated and d.discipline_profs.filter(pk=u.pk).exists())
        if not is53(self.request):
            from django.db.models import Count
            ctx['topics'] = d.topics2.all().annotate(n_q=Count('questions2', distinct=True)).order_by('topic_text')
            ctx['rooms'] = (d.classrooms2.all().prefetch_related('classroom_profs')
                            .annotate(n_st=Count('students', distinct=True), n_ex=Count('exams2', distinct=True))
                            .order_by('-classroom_days', 'classroom_code'))
        return ctx


class _DisciplineCoordOnly:
    """só o coordenador da disciplina (ou o admin) altera a disciplina — vale nas duas versões"""
    def get_queryset(self):
        u = self.request.user
        return Discipline.objects.all() if u.is_superuser else Discipline.objects.filter(discipline_coords=u).distinct()


class DisciplineUpdate(UI54Mixin, LoginRequiredMixin, _DisciplineCoordOnly, UpdateView):
    model = Discipline
    template_name = 'discipline/discipline_update.html'
    template_name_54 = 'discipline/discipline_update_54.html'
    fields = '__all__'
    success_url = '/course/disciplines'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['crumb'] = _crumb(self.object)
        return ctx

    def get_success_url(self):
        if not is53(self.request):
            messages.success(self.request, _('Discipline saved.'))
            return '/course/discipline/%d/' % self.object.pk
        return super().get_success_url()


class DisciplineCreate(UI54Mixin, LoginRequiredMixin, CreateView):
    model = Discipline
    fields = '__all__'
    template_name = 'discipline/discipline_create.html'
    template_name_54 = 'discipline/discipline_create_54.html'
    success_url = '/course/disciplines'

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.is_staff:   # o template já só mostrava o form para staff
            return HttpResponseRedirect('/course/disciplines/')
        return super().dispatch(request, *args, **kwargs)

    def get_success_url(self):
        if not is53(self.request):
            messages.success(self.request, _('Discipline created.'))
            return '/course/discipline/%d/' % self.object.pk
        return super().get_success_url()


class DisciplineDelete(UI54Mixin, LoginRequiredMixin, DeleteView):
    model = Discipline
    template_name = 'discipline/discipline_confirm_delete.html'
    template_name_54 = 'discipline/discipline_confirm_delete_54.html'
    success_url = '/course/disciplines'

    def get_queryset(self):   # o template já só mostrava o botão para o admin
        return Discipline.objects.all() if self.request.user.is_superuser else Discipline.objects.none()

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from django.db.models import Count
        d = self.object
        ctx['n_rooms'] = d.classrooms2.count()
        ctx['n_students'] = d.classrooms2.aggregate(n=Count('students', distinct=True))['n']
        ctx['n_topics'] = d.topics2.count()
        return ctx
