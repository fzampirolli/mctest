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
###################################################################
import json
import os, re
import random

# Create your views here.
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.files.storage import FileSystemStorage
from django.forms import Textarea
from django.forms.models import inlineformset_factory
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views import generic
from django.views.generic.edit import UpdateView, DeleteView
from django.views.static import serve
# ai_assist: comentado uso em question_update.html - incluir na versão MCTest 5.4
from django.views.decorators.csrf import csrf_exempt
from language_tool_python import LanguageTool
import autopep8
from django.contrib import messages
from main.ui_version import UI54Mixin, is53, f54
import datetime


###################################################################
from exam.UtilsLatex import Utils, ParametricQuestionError
from .forms import UpdateQuestionForm, QuestionCreateForm, TopicCreateForm, TopicUpdateForm
from django.utils.html import format_html

from topic.utils_pdf import PDFGenerator

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required, permission_required
from django.shortcuts import render, HttpResponseRedirect
# Certifique-se de importar seus models e utils corretamente
from .models import Question, Answer, Topic, Discipline
from topic.UtilsMCTest4 import UtilsMC

User = get_user_model()

from copy import copy

from course.models import Discipline  # Certifique-se de importar Discipline
from django.db.models import Count, Q

@login_required
@csrf_exempt
def see_question_PDF(request, pk):
    if request.user.get_group_permissions():
        perm = [p for p in request.user.get_group_permissions()]
        if 'exam.change_exam' not in perm:
            return HttpResponseRedirect("/")
    else:
        return HttpResponseRedirect("/")

    question = get_object_or_404(Question, pk=pk)
    context = {"questions": question}

    if request.POST:
        Utils.validateProfByQuestion(question, request.user)

        # --- CONSTRUÇÃO DO CONTEÚDO LATEX ---
        q = question
        latex_content = ""

        # Cabeçalho e Metadados
        latex_content += Utils.getBegin()
        latex_content += "\\noindent\\Huge{MCTest}\\normalsize\\vspace{5mm}\\\\\n"
        latex_content += "\\noindent\\textbf{Topic:} %s\\\\\n" % q.topic.topic_text
        latex_content += "\\noindent\\textbf{Group:} %s\\\\\n" % q.question_group
        latex_content += "\\noindent\\textbf{Short Description:} %s\\\\\n" % q.question_short_description
        latex_content += "\\noindent\\textbf{Type:} %s\\\\\n" % q.question_type
        latex_content += "\\noindent\\textbf{Difficulty:} %s\\\\\n" % q.question_difficulty
        latex_content += "\\noindent\\textbf{Bloom taxonomy:} %s\\\\\n" % q.question_bloom_taxonomy
        latex_content += "\\noindent\\textbf{Last update:} %s\\\\\n" % q.question_last_update
        latex_content += "\\noindent\\textbf{Who created:} %s\\\\\n" % q.question_who_created
        latex_content += "\\noindent\\textbf{Parametric:} %s\\\\\n" % q.question_parametric.upper()

        # Integração VPL
        st = q.question_text
        a, b = st.find('begin{comment}'), st.find('end{comment}')
        if a < b and a != -1:
            latex_content += "\\noindent\\textbf{Integration:} %s\\\\\n" % 'Moodle+VPL'

        # ID da Questão
        ss1 = "\n\\hspace{-15mm}{\\small {\\color{green}\\#%s}} \\hspace{-1mm}"
        ss = ss1 % str(q.id).zfill(4)
        latex_content += "%s %s." % (ss, 1)

        # Lógica Paramétrica
        quest = ""
        ans = []
        feedback_ans = []

        if q.question_parametric == 'no':
            quest = q.question_text + '\n'
            if q.question_type == "QM":
                # Garante lista
                ans = [a.answer_text + '\n' for a in q.answers()]
        else:
            # Paramétrica
            try:
                answers_input = list(q.answers()) if q.question_type == "QM" else []
                [quest, ans, feedback_ans] = PCHK.exam_question(q.question_text, answers_input, [])

                if quest == "":
                    messages.error(request, _('UtilsMC.questionParametric: forbidden words found.'))
                    return render(request, 'exam/exam_errors.html', {})

                # questionParametric devolve uma string começando com "ERROR"
                # (erro no código [[def: ...]], incluindo timeout por loop
                # infinito) em vez de levantar uma exceção -- sem esta checagem,
                # o texto de erro (técnico, com traceback/código Python) seguia
                # direto para o PDF gerado, em vez de mostrar um aviso claro.
                if isinstance(quest, str) and quest.startswith('ERROR'):
                    print(f"see_question_PDF: erro ao gerar questão paramétrica {q.id}: {quest}")
                    question_url = request.build_absolute_uri(f'/topic/question/{q.id}/update/')
                    messages.error(request, _(
                        'This parametric question (#%(id)s) could not be generated '
                        'automatically -- its code has an error or took too long to '
                        'run (possible infinite loop). Fix the question here: '
                        '<a href="%(url)s" target="_blank" rel="noopener noreferrer">%(url)s</a>'
                    ) % {'id': q.id, 'url': question_url})
                    return render(request, 'exam/exam_errors.html', {'title': _('Error generating question')})
            except Exception as e:
                messages.error(request, f"Error generating parametric question: {e}")
                return render(request, 'exam/exam_errors.html', {})

        # Adiciona enunciado
        if isinstance(quest, list):
            quest = ''.join(quest)
        latex_content += r' %s' % quest

        # Adiciona Alternativas (Múltipla Escolha)
        latex_content += "\n\n\\vspace{2mm}\\begin{oneparchoices}\\hspace{-3mm}\n"

        if ans:
            import random
            # Copia para não alterar a lista original caso seja reutilizada
            ans_copy = list(ans)
            random.shuffle(ans_copy)

            for idx, a in enumerate(ans_copy):
                # Lógica original assume que ans[0] é a correta antes do shuffle
                # Se ans vier do BD, a correta é a que tem sort=0 ou similar, mas aqui estamos seguindo a lógica
                # de que a lista 'ans' gerada pelo UtilsMC coloca a certa no index 0.
                is_correct = (a == ans[0])

                if is_correct:
                    latex_content += "\\choice \\hspace{-2.0mm}{\\tiny{\\color{blue}\#%s}}%s" % (idx, a)
                else:
                    latex_content += "\\choice \\hspace{-2.0mm}{\\tiny{\\color{red}*%s}}%s" % (idx, a)

                try:
                    # Tenta recuperar feedback
                    original_idx = ans.index(a)
                    if feedback_ans and len(feedback_ans) > original_idx:
                        fb = feedback_ans[original_idx]
                        if fb and fb != '\n':
                            latex_content += '[' + fb + ']'
                except:
                    pass

        latex_content += "\\end{oneparchoices}\\vspace{0mm}\n"
        latex_content += "\\end{document}"

        # --- GERAÇÃO DO PDF (USANDO CLASSE SEGURA) ---
        generator = PDFGenerator()

        final_path = generator.generate(
            latex_content=latex_content,
            filename_base=request.user.username,
            destination_folder_name='pdfQuestion'
        )

        if final_path and os.path.exists(final_path):
            return serve(request, os.path.basename(final_path), os.path.dirname(final_path))
        else:
            messages.error(request, "Error generating PDF file.")
            return render(request, 'exam/exam_errors.html', {})

    return render(request, 'template_da_questao.html', context)



@login_required
def ai_assist(request):
    # (URL desativada em topic/urls.py.) Era @csrf_exempt, sem login, e executava o
    # [[def:]] com exec() no processo do site: agora exige login e CSRF, e o código só
    # é COMPILADO (erros de sintaxe), nunca executado; para rodar, use o "Testar
    # código" da página 5.4 (sandbox, topic/param_check.py).
    if request.method == 'POST':
        question_text = request.POST.get('question_text', '')
        language_choice = request.POST.get('language_choice', 'pt-BR')  # Valor padrão ou qualquer outra lógica que você preferir

        # Identificar e salvar partes do texto entre [[code: e ]]
        blocks = []
        blocks_text = []
        contador = 0
        start = question_text.find('[[code:')
        while start != -1:
            end = question_text.find(']]', start)
            if end != -1:
                block = question_text[start:end + 2]
                blocks.append(block)
                text = "X" + str(contador).zfill(3) + "X"
                blocks_text.append(text)
                question_text = question_text[:start] + text + question_text[end + 2:]
                start = question_text.find('[[code:', end - 7)
                contador += 1
            else:
                break

        # Identificar e salvar partes do texto entre [[def: e ]]
        start = question_text.find('[[def:')
        while start != -1:
            end = question_text.find(']]', start)
            if end != -1:
                code_python = question_text[start:end + 2]

                # Remover a primeira e a última linha do código
                code_lines = code_python.split('\n')
                first_line = code_lines.pop(0)
                last_line = code_lines.pop(-1)

                # Corrigir o código sem a primeira e última linha
                code_python_correct = autopep8.fix_code('\n'.join(code_lines))

                try:
                    # Só compila (sintaxe): nunca executa código do professor no processo do site
                    compile(code_python_correct, '<def>', 'exec')
                    code_python_correct = first_line + '\n' + code_python_correct + last_line
                    code_python_correct += (f"\n% ==============\n% Código compilado (sem erros de sintaxe)!\n")
                except Exception as e:
                    # Incluir a primeira e última linha novamente
                    code_python_correct = first_line + '\n' + code_python_correct + last_line
                    code_python_correct += (f"\n% ==========================\n% Erro ao executar o código: \n% {e}\n")

                blocks.append(code_python_correct)
                text = "X" + str(contador).zfill(3) + "X"
                blocks_text.append(text)
                question_text = question_text[:start] + text + question_text[end + 2:]
                start = question_text.find('[[def:', end - 6)
                contador += 1
            else:
                break

        # Inicializar a ferramenta de correção ortográfica
        tool = LanguageTool(language_choice)

        # Corrigir os erros de ortografia apenas na parte não ignorada
        matches = tool.check(question_text)
        suggested_text = tool.correct(question_text)

        # Restaurar as partes ignoradas
        for block, text in zip(blocks, blocks_text):
            suggested_text = suggested_text.replace(text, block)  # Mantém [[code: e ]]

        return JsonResponse({'suggested_text': suggested_text})
    else:
        return JsonResponse({'error': 'Método não permitido'}, status=405)

def similar_question_ai(request, pk):
    question_to_copy = get_object_or_404(Question, pk=pk)

    if request.method == 'POST':
        text = question_to_copy.question_short_description
        if len(text) > 47:
            text = text[:47] + '-cp'
        else:
            text += '-cp'

        # Copiar a questão
        new_question = copy(question_to_copy)
        new_question.pk = None
        new_question.question_short_description = text
        new_question.question_who_created = request.user
        # vai para o prompt da llm: question_to_copy.question_text
        # retorno_llm deve ser validado
        # new_question.question_text = retorno_llm
        new_question.save()

        # Copiar as respostas relacionadas
        lista_respostas = []
        for answer in question_to_copy.answers2.all():
            lista_respostas.append("A: "+ answer.answer_text)

        if lista_respostas:
            # concatenar com retorno_llm + lista_respostas
            pass

        # pede para gerar questao similar com AI para qq caso:
        # QM
        # QM paramétrico (com código python na descrição)
        # QT
        # QT paramétrico

        lista_respostas = []
        for answer in question_to_copy.answers2.all():
            copied_answer = copy(answer)
            copied_answer.pk = None  # Limpar a chave primária
            copied_answer.question = new_question
            # copied_answer.answer = answer_ai
            copied_answer.save()

        messages.error(request, format_html(
            _('The question has been successfully duplicated! You can <a href="../../{}/update/">view and edit the duplicated question here</a>.'),
            new_question.id))

    return render(request, 'exam/exam_msg.html', {})


def copy_question(request, pk):
    question_to_copy = get_object_or_404(Question, pk=pk)

    if request.method == 'POST':
        text = question_to_copy.question_short_description
        if len(text) > 47:
            text = text[:47] + '-cp'
        else:
            text += '-cp'

        # Copiar a questão
        new_question = copy(question_to_copy)
        new_question.pk = None
        new_question.question_short_description = text
        new_question.question_who_created = request.user
        new_question.save()

        # Copiar as respostas relacionadas
        for answer in question_to_copy.answers2.all():
            copied_answer = copy(answer)
            copied_answer.pk = None  # Limpar a chave primária
            copied_answer.question = new_question
            copied_answer.save()

        messages.error(request, format_html(
            _('The question has been successfully duplicated! You can <a href="../../{}/update/">view and edit the duplicated question here</a>.'),
            new_question.id))

    return render(request, 'exam/exam_msg.html', {})

from django.http import JsonResponse
import json

@login_required
def save_question_Json(request, pk):
    """
    Exporta apenas os dados essenciais das questões do professor logado.
    Formato 'Slim': Sem IDs de banco, sem dados de usuário, apenas conteúdo.
    """
    # 1. Filtra questões criadas pelo usuário
    questions_qs = Question.objects.filter(question_who_created=request.user).select_related('topic')

    export_data = []

    for q in questions_qs:
        # 2. Constrói o objeto da questão (apenas dados conteudistas)
        q_data = {
            "topic_text": q.topic.topic_text, # Usa o TEXTO do tópico, não o ID
            "type": q.question_type,
            "difficulty": q.question_difficulty,
            "group": q.question_group,
            "short_desc": q.question_short_description,
            "text": q.question_text,
            "parametric": q.question_parametric,
            "answers": []
        }

        # 3. Adiciona as respostas
        for ans in q.answers2.all(): # ou Answer.objects.filter(question=q)
            q_data["answers"].append({
                "text": ans.answer_text,
                "feedback": ans.answer_feedback
            })

        export_data.append(q_data)

    # 4. Retorna o arquivo JSON para download
    response = HttpResponse(
        json.dumps(export_data, indent=2, ensure_ascii=False),
        content_type='application/json'
    )
    response['Content-Disposition'] = f'attachment; filename="{request.user.username}_questions_slim.json"'
    return response

@login_required
@permission_required('exam.change_exam', raise_exception=True)
def ImportQuestionsJson(request):
    if request.method == 'POST':
        try:
            uploaded_file = request.FILES['myfile']
            data = json.load(uploaded_file)
        except Exception as e:
            messages.error(request, _('Error reading JSON: ') + str(e))
            return render(request, 'exam/exam_errors.html', {})

        if not data:
            messages.error(request, _('JSON file is empty.'))
            return render(request, 'exam/exam_errors.html', {})

        questions_created = []
        questions_equal = []
        topic_cache = {}

        for item in data:
            topic_text = item.get('topic_text', '').strip()
            question_text = item.get('text', '').strip()

            if not topic_text or not question_text:
                continue

            # Prepara snippet
            txt_snippet = (question_text[:100] + '...') if len(question_text) > 100 else question_text
            txt_snippet = txt_snippet.replace('\n', ' ').replace('\r', '')

            # 1. Validação do Tópico
            if topic_text in topic_cache:
                topic = topic_cache[topic_text]
            else:
                try:
                    topic = Topic.objects.get(topic_text=topic_text)
                    has_permission = False
                    for d in topic.discipline.all():
                        if request.user in d.discipline_profs.all() or request.user in d.discipline_coords.all():
                            has_permission = True
                            break
                    if not has_permission:
                        print(f"Skipped: No permission for topic {topic_text}")
                        continue
                    topic_cache[topic_text] = topic
                except Topic.DoesNotExist:
                    continue

            # 2. Verificação de Duplicatas
            existing_q = Question.objects.filter(
                topic=topic,
                question_text=question_text,
                topic__discipline__discipline_profs=request.user
            ).first()

            if existing_q:
                answers_data = item.get('answers', [])
                if answers_data:
                    first_ans_text = answers_data[0].get('text', '')
                    first_ans_db = existing_q.answers2.first() or Answer.objects.filter(question=existing_q).first()

                    if first_ans_db and first_ans_db.answer_text == first_ans_text:
                        # Salva ID e Texto
                        questions_equal.append({'id': str(existing_q.pk), 'text': txt_snippet})
                        continue

            # 3. Criação da Questão
            try:
                is_parametric = 'yes' if '[[def:' in question_text else 'no'

                new_q = Question.objects.create(
                    topic=topic,
                    question_who_created=request.user,
                    question_text=question_text,
                    question_type=item.get('type', 'QM'),
                    question_difficulty=item.get('difficulty', 1),
                    question_group=item.get('group', ''),
                    question_short_description=item.get('short_desc', '')[:50],
                    question_parametric=is_parametric,
                    question_last_update=datetime.date.today(),
                    question_bloom_taxonomy='remember'
                )

                for ans in item.get('answers', []):
                    Answer.objects.create(
                        question=new_q,
                        answer_text=ans.get('text', ''),
                        answer_feedback=ans.get('feedback', '')
                    )

                questions_created.append({
                    'id': str(new_q.pk),
                    'topic': topic.topic_text,
                    'parametric': is_parametric,
                    'text': txt_snippet
                })

            except Exception as e:
                print(f"Error creating question JSON: {e}")
                continue

        # 4. Relatório Final Melhorado

        # --- NOVAS ---
        if questions_created:
            messages.success(request, '<br>', extra_tags='safe')
            messages.success(request, _('Questions Created Successfully:'))

            for item in questions_created[:20]:
                url = f"/topic/question/{item['id']}/update/"
                link_html = f"<a href='{url}' target='_blank' style='text-decoration: underline; font-weight: bold;'>{item['id']}</a>"

                msg = f"ID: {link_html} - Topic: {item['topic']} - Parametric: {item['parametric']}<br>" \
                      f"<small style='color: #555; font-style: italic; margin-left: 15px;'>\"{item['text']}\"</small>"
                messages.info(request, msg, extra_tags='safe')

            if len(questions_created) > 20:
                messages.info(request, f"... and {len(questions_created) - 20} more.")

        # --- DUPLICADAS ---
        if questions_equal:
            messages.warning(request, '<br>', extra_tags='safe')
            messages.warning(request, _('Skipped similar question(s) already in DB:'))

            for item in questions_equal[:20]:
                qid = item['id']
                url = f"/topic/question/{qid}/update/"
                link_html = f"<a href='{url}' target='_blank' style='text-decoration: underline; color: #856404;'>{qid}</a>"

                msg = f"ID: {link_html} <br>" \
                      f"<small style='margin-left: 15px;'>\"{item['text']}\"</small>"
                messages.warning(request, msg, extra_tags='safe')

            if len(questions_equal) > 20:
                messages.warning(request, f"... and {len(questions_equal) - 20} more.", extra_tags='safe')

        if not questions_created and not questions_equal:
            messages.warning(request, '<br>', extra_tags='safe')
            messages.warning(request, _('No questions were processed or permissions denied.'))

    return render(request, 'exam/exam_msg.html', {})

@login_required
@permission_required('exam.change_exam', raise_exception=True)
def ImportQuestions(request):
    if request.method == 'POST':
        try:
            uploaded_file = request.FILES['myfile']
        except KeyError:
            messages.error(request, _('ImportQuestions: choose a TXT file following the model!'))
            return render(request, 'exam/exam_errors.html', {})

        try:
            listao = UtilsMC.questionsReadFiles(request, uploaded_file)
        except Exception as e:
            messages.error(request, _('Error reading file: ') + str(e))
            return render(request, 'exam/exam_errors.html', {})

        if not listao:
            if not messages.get_messages(request):
                messages.error(request, _('No questions found or invalid format.'))
            return render(request, 'exam/exam_errors.html', {})

        questions_created = []
        questions_equal = []
        topic_cache = {}

        for qq in listao:
            topic_text = qq.get('c', '').strip()
            question_text = qq.get('q', '').strip()
            answers_text = qq.get('a', [])

            if not topic_text:
                continue

            # Prepara um snippet (trecho) do texto para exibição (ex: primeiros 100 chars)
            txt_snippet = (question_text[:100] + '...') if len(question_text) > 100 else question_text
            # Remove quebras de linha para não quebrar o layout da mensagem
            txt_snippet = txt_snippet.replace('\n', ' ').replace('\r', '')

            # 2. Verificação de Duplicatas
            is_duplicate = False
            existing_questions = Question.objects.filter(
                topic__topic_text=topic_text,
                question_text=question_text,
                topic__discipline__discipline_profs=request.user
            )

            for q in existing_questions:
                if answers_text:
                    first_answer_db = q.answers2.first() or Answer.objects.filter(question=q).first()
                    if first_answer_db and first_answer_db.answer_text == answers_text[0]:
                        is_duplicate = True
                        # Salva ID e o Texto para mostrar no log
                        questions_equal.append({'id': str(q.pk), 'text': txt_snippet})
                        break

            if is_duplicate:
                continue

            # 3. Validação do Tópico (Cache)
            if topic_text in topic_cache:
                topic = topic_cache[topic_text]
            else:
                try:
                    topic = Topic.objects.get(topic_text=topic_text)
                    has_permission = False
                    for d in topic.discipline.all():
                        if request.user in d.discipline_profs.all() or request.user in d.discipline_coords.all():
                            has_permission = True
                            break
                    if not has_permission:
                        messages.error(request, _("ImportQuestions: Teacher is not associated with any discipline for topic: ") + topic_text)
                        return render(request, 'exam/exam_errors.html', {})
                    topic_cache[topic_text] = topic
                except Topic.DoesNotExist:
                    messages.error(request, "\n" +  _("ImportQuestions: Topic does not exist (Create it first): ") + topic_text)
                    return render(request, 'exam/exam_errors.html', {})

            # 4. Definição de Parametros
            q_type = 'QM'
            difficulty = 1
            type_code = qq.get('t', 'QM')
            if type_code == 'QM': difficulty = 3
            elif type_code == 'QH': difficulty = 5
            elif type_code == 'QT':
                difficulty = 5
                q_type = 'QT'

            # 5. Criação
            try:
                is_parametric = 'yes' if '[[def:' in question_text else 'no'

                new_q = Question.objects.create(
                    topic=topic,
                    question_group=qq.get('st', ''),
                    question_short_description=f"{topic_text}{str(qq.get('n', 0)).zfill(3)}",
                    question_text=question_text,
                    question_type=q_type,
                    question_difficulty=difficulty,
                    question_bloom_taxonomy='remember',
                    question_last_update=datetime.date.today(),
                    question_who_created=request.user,
                    question_parametric=is_parametric,
                )

                # Salva dados completos para o relatório
                questions_created.append({
                    'id': str(new_q.pk),
                    'topic': topic.topic_text,
                    'parametric': is_parametric,
                    'text': txt_snippet
                })

                for ans_text in answers_text:
                    Answer.objects.create(question=new_q, answer_text=ans_text, answer_feedback='')

            except Exception as e:
                messages.error(request, f"Error creating question: {str(e)}")
                return render(request, 'exam/exam_errors.html', {})

        # 6. Relatório Final Melhorado

        # --- QUESTÕES NOVAS ---
        if questions_created:
            messages.success(request, '<br>', extra_tags='safe')
            messages.success(request, _('Questions Created Successfully:'))

            for item in questions_created[:20]:
                qid = item['id']
                url = f"/topic/question/{qid}/update/"
                link_html = f"<a href='{url}' target='_blank' style='text-decoration: underline; font-weight: bold;'>{qid}</a>"

                # Layout: ID (Link) - Topic - Parametric
                #         "Texto da questão..."
                msg = f"ID: {link_html} - Topic: {item['topic']} - Parametric: {item['parametric']}<br>" \
                      f"<small style='color: #555; font-style: italic; margin-left: 15px;'>\"{item['text']}\"</small>"

                messages.info(request, msg, extra_tags='safe')

            if len(questions_created) > 20:
                messages.info(request, f"... and {len(questions_created) - 20} more.")

        # --- QUESTÕES EXISTENTES (PULADAS) ---
        if questions_equal:
            messages.warning(request, '<br>', extra_tags='safe')
            messages.warning(request, _('Skipped similar question(s) already in DB:'))

            # Mostra detalhes das primeiras 20 duplicadas
            for item in questions_equal[:20]:
                qid = item['id']
                url = f"/topic/question/{qid}/update/"
                link_html = f"<a href='{url}' target='_blank' style='text-decoration: underline; color: #856404;'>{qid}</a>"

                msg = f"ID: {link_html} <br>" \
                      f"<small style='margin-left: 15px;'>\"{item['text']}\"</small>"

                messages.warning(request, msg, extra_tags='safe')

            if len(questions_equal) > 20:
                messages.warning(request, f"... and {len(questions_equal) - 20} more.", extra_tags='safe')

        if not questions_created and not questions_equal:
            messages.warning(request, '<br>', extra_tags='safe')
            messages.warning(request, _('No questions were processed.'))

    return render(request, 'exam/exam_msg.html', {})

@login_required
def ImportQuestionsImage(request):
    if request.user.get_group_permissions():
        perm = [p for p in request.user.get_group_permissions()]
        if not 'exam.change_exam' in perm:
            return HttpResponseRedirect("/")
    else:
        return HttpResponseRedirect("/")

    if request.method == 'POST':

        try:
            file = request.FILES['myfile']
        except:
            messages.error(request, _('ImportQuestionsImage: choose a PNG following the model!'))
            return render(request, 'exam/exam_errors.html', {})

        fs = FileSystemStorage()
        file0 = str(file.name)
        file0 = file0.replace(' ', '')

        file0 = re.sub('[^A-Za-z0-9._-]+', '', file0)  # remove special characters

        filename = fs.save(file0, file)

        # problem with permission ...
        path = os.getcwd()
        getuser = path.split('/')
        getuser = getuser[2]
        getuser = getuser + ':' + getuser
        os.system('mv ' + filename + ' ' + path + '/tmp/')
        os.system('chown -R ' + getuser + ' ' + path)
        #os.system('chgrp -R ' + getuser + ' ' + path)

        messages.error(request, _('Image imported successfully! ') + filename)

    # return HttpResponseRedirect("../")
    return render(request, 'exam/exam_msg.html', {})


#######################################################################
def _can_coord_topic(user, topic):
    return user.is_superuser or topic.discipline.filter(discipline_coords=user).exists()


def _topic_rows(user):
    from django.db.models import Count, Q as _Q
    ts = (Topic.objects.filter(_Q(discipline__discipline_profs=user) | _Q(discipline__discipline_coords=user)).distinct()
          .prefetch_related('discipline__discipline_coords').annotate(n_q=Count('questions2', distinct=True),
          n_mine=Count('questions2', filter=_Q(questions2__question_who_created=user), distinct=True)).order_by())
    out = []
    for t in ts:
        for d in t.discipline.all():
            out.append({'id': t.pk, 'text': t.topic_text, 'desc': t.topic_description or '', 'q': t.n_q, 'mine': t.n_mine,
                        'disc': d.discipline_name, 'disc_code': d.discipline_code, 'disc_id': d.pk,
                        'coord': user.is_superuser or user in d.discipline_coords.all()})
    return out


class TopicListView(UI54Mixin, LoginRequiredMixin, generic.ListView):
    model = Topic
    fields = '__all__'
    template_name_54 = 'topic/topic_list_54.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if not is53(self.request):
            ctx['rows'] = _topic_rows(self.request.user)
        return ctx

    # paginate_by = 10

    def get_queryset(self):
        # if len(Topic.objects.filter(discipline__discipline_coords=self.request.user)):
        #     lista = Topic.objects.filter(discipline__discipline_coords=self.request.user)
        #     return lista.order_by('topic_text').distinct()
        # if len(Topic.objects.filter(discipline__discipline_profs=self.request.user)):
        #     lista = Topic.objects.filter(discipline__discipline_profs=self.request.user)
        #     return lista.order_by('topic_text').distinct()

        t1 = Topic.objects.filter(discipline__discipline_profs=self.request.user)
        t2 = Topic.objects.filter(discipline__discipline_coords=self.request.user)
        return (t1 | t2).order_by('topic_text').distinct()


class _TopicForm54:
    """5.4: erros (nome repetido, não é coordenador) aparecem no próprio formulário, não numa página de erro"""
    def _err(self, form, field, msg):
        if is53(self.request):
            messages.error(self.request, msg)
            return render(self.request, 'exam/exam_errors.html', {})
        form.add_error(field, msg)
        return self.form_invalid(form)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        o = getattr(self, 'object', None)
        ctx['f54'] = f54(ctx['form'], icon='✏️' if o else '➕',
                         title=(_('Edit topic') + ' ' + o.topic_text) if o else _('New topic'),
                         sub=_('Only the coordinator of the discipline creates and edits its topics.'),
                         back='/topic/topic/%d' % o.pk if o else '/topic/topics/',
                         save='💾 ' + str(_('Save')) if o else '➕ ' + str(_('Create topic')))
        return ctx

    def get_success_url(self):
        if not is53(self.request):
            messages.success(self.request, _('Saved.'))
            return '/topic/topic/%d' % self.object.pk
        return super().get_success_url()


class TopicUpdate(UI54Mixin, _TopicForm54, LoginRequiredMixin, generic.UpdateView):
    # model = Topic
    # fields = '__all__'
    form_class = TopicUpdateForm

    template_name = 'topic/topic_update.html'
    template_name_54 = 'form54.html'

    def get_form_kwargs(self):
        kwargs = super(TopicUpdate, self).get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        # Verifica se já existe um tópico com o mesmo topic_text
        topic_text = form.cleaned_data['topic_text']
        discipline_initials = form.cleaned_data['discipline'][0].discipline_code
        topic_count = Topic.objects.filter(topic_text__startswith=f"{discipline_initials}_").count()
        topic_text0 = form.initial['topic_text']

        if Topic.objects.filter(topic_text=topic_text).exists() and topic_text != topic_text0:
            # Sugere um nome com prefixo e contador
            suggested_topic_text = f"{discipline_initials}_{topic_count + 1:02d}_{topic_text}"
            return self._err(form, 'topic_text',
                _("A topic with the same text already exists. Please consider using a unique name. Suggested name: {}").format(
                    suggested_topic_text))

        d = form.cleaned_data['discipline']
        d_obj = get_object_or_404(Discipline, pk=d[0].pk)
        if not self.request.user in d_obj.discipline_coords.all():
            return self._err(form, 'discipline', _("TopicCreate: the user isn't the coordinator of the discipline"))

        return super(TopicUpdate, self).form_valid(form)

    def get_queryset(self):
        if len(Topic.objects.filter(discipline__discipline_coords=self.request.user)):
            return Topic.objects.filter(discipline__discipline_coords=self.request.user).distinct()
        if len(Topic.objects.filter(discipline__discipline_profs=self.request.user)):
            return Topic.objects.filter(discipline__discipline_profs=self.request.user).distinct()


class TopicDetailView(UI54Mixin, LoginRequiredMixin, generic.DetailView):
    model = Topic
    template_name = 'topic/topic_detail.html'
    template_name_54 = 'topic/topic_detail_54.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if not is53(self.request):
            from django.db.models import Count
            t, u = self.object, self.request.user
            ds = list(t.discipline.all())
            ctx['disciplines'] = ds
            ctx['is_coord'] = _can_coord_topic(u, t)
            ctx['is_member'] = u.is_superuser or any(u in d.discipline_profs.all() or u in d.discipline_coords.all() for d in ds)
            qs = list(t.questions2.all().select_related('question_who_created').annotate(n_a=Count('answers2', distinct=True))
                      .order_by('question_group', 'question_short_description'))
            for q in qs:
                q.can_edit = ctx['is_coord'] or q.question_who_created_id == u.pk
            ctx['questions'] = qs
        return ctx

    def get_queryset(self):
        return Topic.objects.all().distinct()


class TopicCreate(UI54Mixin, _TopicForm54, LoginRequiredMixin, generic.CreateView):
    form_class = TopicCreateForm
    # model = Topic
    # fields = '__all__'

    template_name = 'topic/topic_create.html'
    template_name_54 = 'form54.html'
    success_url = '/topic/topics'

    def get_initial(self):
        initial = super().get_initial()
        if self.request.GET.get('discipline', '').isdigit():
            initial['discipline'] = [int(self.request.GET['discipline'])]
        return initial

    def get_form_kwargs(self):
        kwargs = super(TopicCreate, self).get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        # Verifica se já existe um tópico com o mesmo topic_text
        topic_text = form.cleaned_data['topic_text']
        discipline_initials = form.cleaned_data['discipline'][0].discipline_code
        topic_count = Topic.objects.filter(topic_text__startswith=f"{discipline_initials}_").count()

        if Topic.objects.filter(topic_text=topic_text).exists():
            # Sugere um nome com prefixo e contador
            suggested_topic_text = f"{discipline_initials}_{topic_count + 1:02d}_{topic_text}"
            return self._err(form, 'topic_text',
                _("A topic with the same text already exists. Please consider using a unique name. Suggested name: {}").format(
                    suggested_topic_text))

        d = form.cleaned_data['discipline']
        d_obj = get_object_or_404(Discipline, pk=d[0].pk)
        if not self.request.user in d_obj.discipline_coords.all():
            return self._err(form, 'discipline', _("TopicCreate: the user isn't the coordinator of the discipline"))

        return super(TopicCreate, self).form_valid(form)

    def get_queryset(self):
        if len(Topic.objects.filter(discipline__discipline_coords=self.request.user)):
            return Topic.objects.filter(discipline__discipline_coords=self.request.user).distinct()
        if len(Topic.objects.filter(discipline__discipline_profs=self.request.user)):
            return Topic.objects.filter(discipline__discipline_profs=self.request.user).distinct()


class TopicDelete(UI54Mixin, LoginRequiredMixin, generic.DeleteView):
    model = Topic
    template_name = 'topic/topic_confirm_delete.html'
    template_name_54 = 'delete54.html'
    success_url = '/topic/topics'

    def get_queryset(self):
        # só o coordenador da disciplina apaga o tópico (antes um professor também conseguia: o template só escondia o botão)
        if self.request.user.is_superuser:
            return Topic.objects.all()
        return Topic.objects.filter(discipline__discipline_coords=self.request.user).distinct()

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        t = self.object
        nq = t.questions2.count()
        ctx['d54'] = {'icon': '🏷️', 'title': _('Delete topic'), 'name': t.topic_text,
                      'sub': ', '.join(d.discipline_code for d in t.discipline.all()),
                      'back': '/topic/topic/%d' % t.pk, 'confirm': t.topic_text,
                      'stats': [(nq, _('questions'), True)],
                      'notes': ([(_('ALL questions of this topic are deleted together, including those of other professors, and they leave the exams that use them.'), True)] if nq else
                                [(_('The topic has no questions.'), False)])}
        return ctx


@login_required
def see_topic_PDF_aux(request, new_order, questions_id, allQuestionsStr, countQuestions):
    for qid in new_order:
        q = get_object_or_404(Question, pk=questions_id[qid])
        print('#######################', q.id, q.question_short_description)

        countQuestions += 1
        str1 = "\\noindent\\rule{\\textwidth}{0.8pt}\\\\\n"
        str1 += "\\noindent\\textbf{Count:} %d\\\\\n" % countQuestions
        str1 += "\\noindent\\textbf{Short Description:} %s\\\\\n" % q.question_short_description
        str1 += "\\noindent\\textbf{Group:} %s\\\\\n" % q.question_group
        str1 += "\\noindent\\textbf{Type:} %s\\\\\n" % q.question_type
        str1 += "\\noindent\\textbf{Difficulty:} %s\\\\\n" % q.question_difficulty
        str1 += "\\noindent\\textbf{Bloom taxonomy:} %s\\\\\n" % q.question_bloom_taxonomy
        str1 += "\\noindent\\textbf{Last update:} %s\\\\\n" % q.question_last_update
        str1 += "\\noindent\\textbf{Who created:} %s\\\\\n" % q.question_who_created
        str1 += "\\noindent\\textbf{URL:} \\url{%stopic/question/%s/update/}\\\\\n" % (
            os.getenv('IP_HOST2'), q.id)
        str1 += "\\noindent\\textbf{Parametric:} %s\\\\\n" % q.question_parametric.upper()
        if q.question_type == "QM" and q.question_correction_count:
            Accuracy = (q.question_correct_count / q.question_correction_count) * 100
            str1 +="\\noindent\\textbf{Correct:} %s\\\\\n" % q.question_correct_count
            str1 +="\\noindent\\textbf{Correction:} %s\\\\\n" % q.question_correction_count
            str1 +="\\noindent\\textbf{Accuracy:} %.1f\\\\\n" % Accuracy

        st = q.question_text
        a, b = st.find('begin{comment}'), st.find('end{comment}')
        if a < b:
            str1 += "\\noindent\\textbf{Integration:} %s\\\\\n" % 'Moodle+VPL'

        ss1 = "\n\\hspace{-15mm}{\\small {\\color{green}\\#%s}} \\hspace{-1mm}"
        ss = ss1 % str(q.id).zfill(4)

        str1 += "%s %s." % (ss, 1)

        if q.question_parametric == 'no':
            quest = q.question_text + '\n'
            ans = []
            if q.question_type == "QM":
                for a in q.answers():
                    ans.append(a.answer_text + '\n')
        else:  # QUESTOES PARAMETRICAS
            try:
                if q.question_type == "QM":
                    [quest, ans, feedback_ans] = PCHK.exam_question(q.question_text, q.answers(), [])
                else:  # se for dissertativa, não colocar alternativas
                    [quest, ans, feedback_ans] = PCHK.exam_question(q.question_text, [], [])
            except:
                str1 += "ERRO NA PARTE PARAMÉTRICA!!!\\\\\n"
                messages.error(request, _('ERROR IN THE PARAMETRIC PART!!!'))
                messages.error(request, 'Question: %d' % q.id)
                # Levanta em vez de "return render(...)": esta função devolve
                # uma tupla (countQuestions, allQuestionsStr) no caso normal, e
                # os dois pontos que a chamam (see_topic_PDF) fazem
                # "countQuestions, allQuestionsStr = see_topic_PDF_aux(...)" --
                # devolver um HttpResponse aqui quebraria esse unpacking em vez
                # de mostrar a página de erro (ver ParametricQuestionError).
                raise ParametricQuestionError(q.id)

            if quest == "":
                messages.error(request,
                               _('UtilsMC.questionParametric: do not use some words in the code, '
                                 'for ex. exec, cmd, open, import os, remove, mkdir, sys, gnureadline, '
                                 'subprocess, getopt, shlex, wget, commands, system, exec, eval'))
                messages.error(request, 'Question: %d' % q.id)
                raise ParametricQuestionError(q.id)

            # questionParametric devolve uma string começando com "ERROR"
            # (código com erro ou timeout por loop infinito) em vez de
            # levantar uma exceção -- sem esta checagem o texto de erro
            # cru seguia direto para o PDF (ver mesma correção em
            # see_question_PDF).
            if isinstance(quest, str) and quest.startswith('ERROR'):
                question_url = request.build_absolute_uri(f'/topic/question/{q.id}/update/')
                messages.error(request, _(
                    'This parametric question (#%(id)s) could not be generated '
                    'automatically -- its code has an error or took too long to '
                    'run (possible infinite loop). Fix the question here: '
                    '<a href="%(url)s" target="_blank" rel="noopener noreferrer">%(url)s</a>'
                ) % {'id': q.id, 'url': question_url})
                raise ParametricQuestionError(q.id)
                # continue

        str1 += r' %s\n\n' % ''.join(quest)
        str1 += "\n\n\\vspace{2mm}\\begin{oneparchoices}\\hspace{-3mm}\n"
        for a in random.sample(ans, len(ans)):
            if ans.index(a) == 0:
                str1 += "\\choice \\hspace{-2.0mm}{\\tiny{\\color{blue}\#%s}}%s" % (str(ans.index(a)), a)
            else:
                str1 += "\\choice \\hspace{-2.0mm}{\\tiny{\\color{red}*%s}}%s" % (str(ans.index(a)), a)

            try:
                if feedback_ans[ans.index(a)] != '\n':
                    str1 += '[' + feedback_ans[ans.index(a)] + ']'  ############# NOVO
            except:  # quando cria alternativas automáticas, não tem feedback
                pass

        str1 += "\\end{oneparchoices}\\vspace{0mm}\\\\\n"

        allQuestionsStr.append(str1)

    return countQuestions, allQuestionsStr


@login_required
@csrf_exempt
@login_required
@csrf_exempt
def see_topic_PDF(request, pk):
    if request.user.get_group_permissions():
        perm = [p for p in request.user.get_group_permissions()]
        if 'exam.change_exam' not in perm:
            return HttpResponseRedirect("/")
    else:
        return HttpResponseRedirect("/")

    topic = get_object_or_404(Topic, pk=pk)

    # Verifica se o professor tem acesso à disciplina deste tópico
    # Otimizado para .exists()
    if not Topic.objects.filter(pk=pk, discipline__discipline_profs=request.user).exists():
        messages.error(request, _('The professor does not have permission!'))
        return render(request, 'exam/exam_errors.html', {})

    if request.method == 'POST':
        # --- CONSTRUÇÃO DO CONTEÚDO LATEX ---
        latex_content = ""
        latex_content += Utils.getBegin()
        latex_content += "\\noindent\\Huge{MCTest}\\normalsize\\vspace{5mm}\\\\\n"
        latex_content += "\\noindent\\textbf{Topic:} %s\\\\\n" % topic.topic_text

        allQuestionsStr = []
        countQuestions = 0

        try:
            # 1. Questões de Múltipla Escolha (QM)
            # Filtra direto no banco para evitar loops desnecessários
            qs_qm = topic.questions2.filter(question_type='QM').order_by('question_text')
            if qs_qm.exists():
                questions_id = [q.id for q in qs_qm]
                questions_text = [q.question_text for q in qs_qm]

                new_order = UtilsMC.sortedBySimilarity2(questions_text)

                # Chama a função auxiliar existente (que retorna strings prontas na lista)
                countQuestions, allQuestionsStr = see_topic_PDF_aux(
                    request, new_order, questions_id, allQuestionsStr, countQuestions
                )

            if countQuestions > 0:
                allQuestionsStr.append("\\newpage\\\\\n")

            # 2. Questões de Texto (QT)
            qs_qt = topic.questions2.filter(question_type='QT').order_by('question_text')
            if qs_qt.exists():
                questions_id = [q.id for q in qs_qt]
                questions_text = [q.question_text for q in qs_qt]

                new_order = UtilsMC.sortedBySimilarity2(questions_text)

                countQuestions, allQuestionsStr = see_topic_PDF_aux(
                    request, new_order, questions_id, allQuestionsStr, countQuestions
                )
        except ParametricQuestionError:
            # A mensagem de erro (com o link direto para a questão) já foi
            # enfileirada dentro de see_topic_PDF_aux antes de levantar.
            return render(request, 'exam/exam_errors.html', {'title': _('Error generating question')})

        # Junta todas as partes
        for st in allQuestionsStr:
            latex_content += st

        latex_content += "\\end{document}"

        # --- GERAÇÃO DO PDF ---
        generator = PDFGenerator()

        final_path = generator.generate(
            latex_content=latex_content,
            filename_base=request.user.username,
            destination_folder_name='pdfTopic'
        )

        if final_path and os.path.exists(final_path):
            return serve(request, os.path.basename(final_path), os.path.dirname(final_path))
        else:
            messages.error(request, "Error generating PDF Topic file.")
            return render(request, 'exam/exam_errors.html', {})

    # Se não for POST, provavelmente deveria renderizar algo ou redirecionar
    # Assumindo um retorno padrão caso não seja POST
    return HttpResponseRedirect("/")


###################################################################
# views.py

class QuestionListView(UI54Mixin, LoginRequiredMixin, generic.ListView):
    model = Question
    template_name = 'question/question_list.html'
    template_name_54 = 'question/question_list_54.html'

    # Sem paginação (paginate_by removido)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # 1. Carrega disciplinas onde o usuário é Prof ou Coord para o filtro
        context['filter_disciplines'] = Discipline.objects.filter(
            Q(discipline_profs=self.request.user) |
            Q(discipline_coords=self.request.user)
        ).distinct().order_by('discipline_name')

        # Mantém a seleção
        if self.request.GET.get('discipline'):
            try:
                context['selected_discipline'] = int(self.request.GET.get('discipline'))
            except ValueError:
                pass

        return context

    def get_queryset(self):
        # Base: Questões de disciplinas onde o usuário é prof ou coord
        # (Lógica original: q1 | q2)
        qs = Question.objects.filter(
            Q(topic__discipline__discipline_profs=self.request.user) |
            Q(topic__discipline__discipline_coords=self.request.user)
        )

        disc_id = self.request.GET.get('discipline')

        # LÓGICA DO FILTRO
        if disc_id:
            qs = qs.filter(topic__discipline__id=disc_id)

            # Otimização de Performance
            return qs.select_related('topic', 'question_who_created') \
                .prefetch_related(
                'topic__discipline',
                'topic__discipline__discipline_coords',
                'topic__discipline__discipline_profs'
            ) \
                .annotate(num_answers=Count('answers2')) \
                .order_by('question_short_description').distinct()
        else:
            # Retorna vazio se não selecionar disciplina (Carga rápida)
            return Question.objects.none()

# class QuestionListView(LoginRequiredMixin, generic.ListView):
#     model = Question
#     template_name = 'question/question_list.html'
#
#     # paginate_by = 100
#
#     def get_queryset(self):
#         q1 = Question.objects.filter(topic__discipline__discipline_profs=self.request.user)
#         q2 = Question.objects.filter(topic__discipline__discipline_coords=self.request.user)
#         return (q1 | q2).order_by('question_short_description').distinct()


class LoanedQuestionByUserListView(LoginRequiredMixin, generic.ListView):
    model = Question
    template_name = 'question/question_list_who_created_user.html'

    # Sem paginação, conforme solicitado

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # árvore instituto › curso › disciplina › tópico com as contagens (topic/views_myquestions.py);
        # as questões de cada disciplina vêm por JSON quando ela é aberta
        from topic.views_myquestions import tree_data
        from main.ui_version import is53
        if not is53(self.request):
            context['my_tree'] = tree_data(self.request.user)

        # 2. ALTERAÇÃO AQUI:
        # Carrega apenas disciplinas onde o usuário é Professor OU Coordenador
        context['filter_disciplines'] = Discipline.objects.filter(
            Q(discipline_profs=self.request.user) |
            Q(discipline_coords=self.request.user)
        ).distinct().order_by('discipline_name')

        # Se o usuário já selecionou uma disciplina, carrega os Tópicos dela
        selected_discipline = self.request.GET.get('discipline')
        if selected_discipline:
            try:
                disc_id = int(selected_discipline)
                context['selected_discipline'] = disc_id

                # Carrega tópicos apenas da disciplina selecionada
                # E apenas tópicos que tenham questões criadas pelo professor (opcional, mas recomendado para não mostrar tópicos vazios)
                context['filter_topics'] = Topic.objects.filter(
                    discipline__id=disc_id,
                    questions2__question_who_created=self.request.user
                ).distinct().order_by('topic_text')

            except ValueError:
                pass

        if self.request.GET.get('topic'):
            try:
                context['selected_topic'] = int(self.request.GET.get('topic'))
            except ValueError:
                pass

        return context

    def get_template_names(self):
        from main.ui_version import is53
        return ['question/question_list_who_created_user_53.html' if is53(self.request) else self.template_name]

    def get_queryset(self):
        from main.ui_version import is53
        if is53(self.request):   # tela antiga: lista filtrada por disciplina/tópico
            return self._old_get_queryset()
        # a tela nova (árvore) não usa esta lista: as questões de cada disciplina vêm por JSON
        # (topic/views_myquestions.py) só quando o professor abre a disciplina
        return Question.objects.none()

    def _old_get_queryset(self):
        # Base: Questões criadas pelo professor
        qs = Question.objects.filter(question_who_created=self.request.user)

        disc_id = self.request.GET.get('discipline')
        topic_id = self.request.GET.get('topic')

        # LÓGICA DO FILTRO OBRIGATÓRIO
        if disc_id:
            # Filtra pela disciplina
            qs = qs.filter(topic__discipline__id=disc_id)

            if topic_id:
                qs = qs.filter(topic__id=topic_id)

            # Otimização de Banco de Dados
            return qs.select_related('topic') \
                .prefetch_related(
                'topic__discipline',
                'topic__discipline__discipline_coords',
                'topic__discipline__discipline_profs'
            ) \
                .annotate(num_answers=Count('answers2')) \
                .order_by('question_short_description').distinct()

        else:
            # Se não escolheu disciplina, retorna lista VAZIA (carregamento instantâneo)
            return Question.objects.none()

# class LoanedQuestionByUserListView(LoginRequiredMixin, generic.ListView):
#     model = Question
#     template_name = 'question/question_list_who_created_user.html'
#
#     # paginate_by = 100
#
#     def get_queryset(self):
#         # Otimização: annotate adiciona o campo 'num_answers' em cada objeto
#         lista = Question.objects.filter(question_who_created=self.request.user) \
#             .annotate(num_answers=Count('answers2'))
#         return lista.order_by('question_text').distinct()


class QuestionDetailView(UI54Mixin, LoginRequiredMixin, generic.DetailView):
    model = Question
    template_name = 'question/question_detail.html'
    template_name_54 = 'question/question_detail_54.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if not is53(self.request):
            from course.views import _crumb
            q = self.object
            ctx['crumb'] = _crumb(q.topic.discipline.order_by('discipline_name').first() if q.topic_id else None)
            ctx['answers'] = list(q.answers2.all().order_by('id'))
            ctx['exams'] = list(q.exams2.all().order_by('-id')[:50])
            ctx['can_delete'] = _can_delete_question(self.request.user, q)
        return ctx

    def get_queryset(self):
        q1 = Question.objects.filter(topic__discipline__discipline_profs=self.request.user)
        q2 = Question.objects.filter(topic__discipline__discipline_coords=self.request.user)
        return (q1 | q2).order_by('question_short_description').distinct()


####################################################################
# answers = Answer.objects.filter(question=question_inst)
# answers_data = [{'answer_text': q.answer_text} for q in answers]
from django.core import serializers


@login_required
def UpdateQuestion(request, pk):
    if request.user.get_group_permissions():
        perm = [p for p in request.user.get_group_permissions()]
        if not 'topic.change_question' in perm:
            return HttpResponseRedirect("/")
    else:
        return HttpResponseRedirect("/")

    # Lógica de Versão (mesmo padrão de UpdateExam): ?version=5.4 usa o novo layout
    from main.ui_version import get_ui_version
    current_version = get_ui_version(request)   # botão v5.3/v5.4 do menu; ?version= tem prioridade
    if current_version == '5.4':
        template_name = 'question/question_update5.4.html'
    else:
        template_name = 'question/question_update5.3.html'

    question_inst = get_object_or_404(Question, pk=pk)
    AnswerInlineFormSet = inlineformset_factory(
        Question, Answer, fk_name='question', fields=('answer_text', 'answer_feedback',),
        widgets={'answer_text': Textarea(attrs={'cols': 80, 'rows': 1}),
                 'answer_feedback': Textarea(attrs={'cols': 40, 'rows': 1}), },
        extra=1)  # quantidade de alternativas na tela

    Utils.validateProfByQuestion(question_inst, request.user)

    '''
    JSONSerializer = serializers.get_serializer("json")
    json_serializer = JSONSerializer()
    with open("file_json.json","w") as out:
        all_objects = Question.objects.filter(id=pk) 
        #all_objects.append(Answer.objects.filter(question__pk=pk))
        print (all_objects)
        json_serializer.serialize(all_objects, stream=out)
    #print (serializers.serialize("json",Question.objects.filter(id=pk)))
    '''

    if request.method == 'POST':

        form = UpdateQuestionForm(request.POST)
        if form.is_valid():  # Check if the forms are valid:

            profs = []  # pega todos os profs da disciplina
            for d in question_inst.topic.discipline.all():
                for p in d.discipline_coords.all():
                    profs.append(p)
            if not (request.user == question_inst.question_who_created or request.user in profs):
                messages.error(request, _(
                    'ERROR: You did not create this question or you are not the course coordinator. Please get in touch with them.'));
                return render(request, 'exam/exam_errors.html', {})

            '''
            # para aceitar símbolos na descrição, codificiar antes de salvar no BD
            # > echo 'símbolos especiais' | xxd -ps
            user = '_'+str(request.user) + '.txt'
            filetxt = open('.description' + user, 'w')
            filetxt.write(form.cleaned_data["question_text"])
            filetxt.close()
            #os.system('cat .description' + user + ' | xxd -ps >> .description_encode' + user)
            os.system('xxd -ps .description' + user + ' > .description_encode' + user)
            filetxt = open('.description_encode' + user, 'r')
            s = filetxt.read()

            # para decodificar:
            # > echo 'símbolos especiais' | xxd -ps | xxd -ps -r
            user = '_' + str(request.user) + '.txt'
            os.system('cat .description_encode' + user + ' | xxd -ps | xxd -ps -r >> .description_decode' + user)
            filetxt = open('.description_decode' + user, 'r')
            ss = filetxt.read()
            
            não funciona, pois ao visualizar o form mostra o codificado...
            '''

            question_inst.topic = form.cleaned_data['topic']
            question_inst.question_short_description = form.cleaned_data['question_short_description']
            question_inst.question_group = form.cleaned_data['question_group']
            question_inst.question_text = form.cleaned_data['question_text']
            question_inst.question_type = form.cleaned_data['question_type']
            question_inst.question_difficulty = form.cleaned_data['question_difficulty']
            question_inst.question_bloom_taxonomy = form.cleaned_data['question_bloom_taxonomy']
            question_inst.question_parametric = form.cleaned_data['question_parametric']
            question_inst.question_who_created = form.cleaned_data['question_who_created']
            question_inst.question_last_update = form.cleaned_data['question_last_update']

            question_inst.question_correction_count = form.cleaned_data['question_correction_count']
            question_inst.question_correct_count = form.cleaned_data['question_correct_count']
            question_inst.question_IRT_a_discrimination = form.cleaned_data['question_IRT_a_discrimination']
            question_inst.question_IRT_b_ability = form.cleaned_data['question_IRT_b_ability']
            question_inst.question_IRT_c_guessing = form.cleaned_data['question_IRT_c_guessing']

            #  Método criado por Gabriel Tavares Frota de Azevedo para o TCC do BCC/UFABC.
            # validation = UtilsMC.generateCode(request, question_inst.question_text, pk)
            # if validation is not None:
            #    return validation

            question_inst.save()

        formset = AnswerInlineFormSet(request.POST, request.FILES,
                                      instance=question_inst)
        if formset.is_valid():
            formset.save()
            url = '/topic/question/' + str(pk) + '/update/'
            if current_version == '5.4':
                url += '?version=5.4'
            return HttpResponseRedirect(url)

    else:  # If this is a GET (or any other method) create the default form.
        formset = AnswerInlineFormSet(instance=question_inst)

        st = Utils.validateProfByQuestion(question_inst, request.user)
        if st is not None:
            return HttpResponse(st)

        profs = []  # pega todos os profs da disciplina
        for d in question_inst.topic.discipline.all():
            for p in d.discipline_profs.all():
                profs.append(p)
            for p in d.discipline_coords.all():
                profs.append(p)
        if not request.user in profs:
            messages.error(request, _(
                'ERROR: The teacher is not registered in the Discipline (of the topic)'));
            return render(request, 'exam/exam_errors.html', {})

        # raise Http404(profs)

        proposed_update_date = datetime.date.today()  # + datetime.timedelta(weeks=3)
        form = UpdateQuestionForm(initial={
            'topic': question_inst.topic,
            'question_short_description': question_inst.question_short_description,
            'question_group': question_inst.question_group,
            'question_text': question_inst.question_text,
            'question_type': question_inst.question_type,
            'question_difficulty': question_inst.question_difficulty,
            'question_bloom_taxonomy': question_inst.question_bloom_taxonomy,
            'question_parametric': question_inst.question_parametric,
            'question_who_created': question_inst.question_who_created,
            'question_last_update': question_inst.question_last_update,

            'question_correction_count': question_inst.question_correction_count,
            'question_correct_count': question_inst.question_correct_count,
            'question_IRT_a_discrimination': question_inst.question_IRT_a_discrimination,
            'question_IRT_b_ability': question_inst.question_IRT_b_ability,
            'question_IRT_c_guessing': question_inst.question_IRT_c_guessing,
        })

    return render(request, template_name, {
        'form': form,
        'formset': formset,
        'questioninst': question_inst,
        'ai_enabled': AIQ.enabled(),
        'ai_defaults': {m: AIQ.default_instructions(
            m, question_inst.question_type, question_inst.answers2.count(),
            str(question_inst.topic), question_inst.get_question_difficulty_display(),
            question_inst.get_question_bloom_taxonomy_display()) for m in AIQ.MODES},
    })


#########################################################
# Assistente de IA para criar/melhorar a questão (página 5.4).
# A IA só propõe; nada é gravado aqui. Ver topic/ai_question.py.
from topic import ai_question as AIQ
from django.views.decorators.http import require_http_methods


def _ai_can_edit(request, question_inst):
    perms = request.user.get_group_permissions()
    if not perms or 'topic.change_question' not in perms:
        return False
    return Utils.validateProfByQuestion(question_inst, request.user) is None


@login_required
@require_http_methods(['POST'])
def question_ai(request, pk):
    """POST JSON: action = prompt | start | parse.

    prompt: devolve o prompt completo (para copiar em qualquer chat);
    start:  inicia a geração no servidor de IA e devolve o id da tarefa;
    parse:  lê uma resposta colada de outro chat (mesmo formato <<<...>>>).
    O conteúdo vem do formulário ATUAL (não salvo), não do banco.
    """
    question_inst = get_object_or_404(Question, pk=pk)
    if not _ai_can_edit(request, question_inst):
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    try:
        data = json.loads(request.body.decode('utf-8') or '{}')
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'JSON inválido'}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({'ok': False, 'error': 'JSON inválido'}, status=400)

    qtype = 'QT' if data.get('question_type') == 'QT' else 'QM'
    action = data.get('action')
    if action == 'status':
        return JsonResponse({'ok': True, 'nodes': AIQ.nodes_status()})

    parser = after = None
    if data.get('mode') == 'fixcode':
        # "Corrigir código": a IA recebe o [[def:]] inteiro e o erro que o MCTest encontrou ao rodá-lo
        statement = str(data.get('statement') or '')
        if not AIQ.def_block(statement):
            return JsonResponse({'ok': False, 'error': str(_('This question has no [[def:]] code to fix.'))})
        answers = [{'text': str((a or {}).get('text') or '')} for a in (data.get('answers') or [])]
        error = line = None
        issues = []
        if action in ('prompt', 'start'):
            found = PCHK.find_error(statement, answers, qtype)
            error, line, issues = found.get('error'), found.get('line'), found.get('issues') or []
        similar = _similar_working_question(question_inst, request.user) if action in ('prompt', 'start') else None
        system, user_prompt = AIQ.build_fix_prompt(data, error, line, similar, issues)
        masker = AIQ.Masker()
        parser = lambda content: AIQ.parse_fix_response(content, statement)   # noqa: E731
        uid = request.user.pk

        def after(result):   # testa o código proposto (10 sorteios) antes de mostrar ao professor
            result['check'] = PCHK.check_proposal(uid, result['statement'], answers, qtype)
            if not result['check']['errors']:
                return None
            # devolve à IA o código que ela propôs e o novo erro (2a tentativa, uma só)
            blk = AIQ.def_block(result['statement'])
            err = next((it['msg'] for it in result['check']['items'] if it['level'] == 'error'), '')
            return ('ATENÇÃO: sua proposta anterior FALHOU ao rodar no MCTest:\n' + err[:900] +
                    '\n\nCódigo que você propôs:\n<<<CODIGO\n' + (blk[2].strip('\n') if blk else '') +
                    '\nCODIGO>>>\n\nCorrija esse erro (confira parênteses, colchetes, indentação e nomes) '
                    'e responda de novo no mesmo formato, com o código COMPLETO.')
    elif data.get('mode') == 'model':
        # "Seguir modelo": a IA reescreve a questão inteira na estrutura de um modelo do menu Modelos
        statement = str(data.get('statement') or '')
        answers = [{'text': str((a or {}).get('text') or '')} for a in (data.get('answers') or [])]
        system, user_prompt = AIQ.build_model_prompt(data, str(data.get('model_key') or ''), str(data.get('model_text') or ''))
        masker = AIQ.Masker()
        parser = AIQ.parse_model_response
        uid = request.user.pk

        def after(result):   # testa a proposta (10 sorteios) antes de mostrar; 1 nova tentativa se falhar
            if not AIQ.def_block(result['statement']):
                return None
            result['check'] = PCHK.check_proposal(uid, result['statement'], answers, qtype)
            if not result['check']['errors']:
                return None
            err = next((it['msg'] for it in result['check']['items'] if it['level'] == 'error'), '')
            return ('ATENÇÃO: sua proposta anterior FALHOU ao rodar no MCTest:\n' + err[:900] +
                    '\n\nQuestão que você propôs:\n<<<PROPOSTA\n' + result['statement'][:8000] +
                    '\nPROPOSTA>>>\n\nCorrija esse erro e responda de novo no mesmo formato, com a questão COMPLETA.')
    else:
        system, user_prompt, masker = AIQ.build_prompt(data)

    if action == 'prompt':
        return JsonResponse({'ok': True, 'prompt': AIQ.full_prompt_text(system, user_prompt)})
    if action == 'parse':
        pasted = str(data.get('pasted') or '')[:40000]
        result = parser(pasted) if parser else AIQ.parse_response(pasted, masker, qtype)
        if after and result.get('ok'):
            after(result)
        return JsonResponse({'ok': True, 'result': result})
    if action == 'start':
        if not AIQ.enabled():
            return JsonResponse({'ok': False, 'error': str(_('The AI server is not configured on this MCTest.'))})
        job = AIQ.start_job(request.user.pk, pk, system, user_prompt, masker, qtype,
                            str(data.get('node') or ''), str(data.get('model') or ''), parser=parser, after=after)
        if job is None:
            return JsonResponse({'ok': False, 'error': str(_('You already have a request in progress. Please wait.'))})
        return JsonResponse({'ok': True, 'job': job})
    return JsonResponse({'ok': False, 'error': 'ação desconhecida'}, status=400)


def _similar_working_question(question_inst, user, max_chars=3500):
    """Uma questão paramétrica do mesmo tópico que funciona, para servir de exemplo à IA
    ("Corrigir código"): sem erro nos avisos, sem falha no último teste e curta (cabe no prompt)."""
    failed = PCHK.status_get(user.pk)
    qs = (Question.objects.filter(topic=question_inst.topic, question_parametric='yes',
                                  question_text__contains='[[def:')
          .exclude(pk=question_inst.pk).annotate(num_answers=Count('answers2'))
          .order_by('-question_last_update', '-pk')[:40])
    best = None
    for q in qs:
        text = (q.question_text or '').replace('\r', '')
        if len(text) > max_chars or str(q.pk) in failed:
            continue
        if any(lv == 'error' for lv, _m in PCHK.static_warnings(text, q.question_parametric, q.question_type, q.num_answers)):
            continue
        if best is None or len(text) < len(best[1]):   # a mais curta das recentes
            best = (q, text)
    if not best:
        return None
    q, text = best
    answers = [a.answer_text for a in q.answers2.all()]
    out = text
    if q.question_type != 'QT' and answers:
        out += '\n\nAlternativas (a 1a é a correta):\n' + '\n'.join('%d. %s' % (k + 1, a) for k, a in enumerate(answers))
    return out


@login_required
def question_ai_job(request, pk, job):
    out = AIQ.get_job(job, request.user.pk)
    if out is None:
        return JsonResponse({'ok': False, 'error': 'not found'}, status=404)
    out['ok'] = True
    return JsonResponse(out)


# Sorteio de exemplo e "Testar código" (página 5.4). Roda o [[def:]] do texto
# do formulário (ainda não salvo) com o mesmo motor do Criar-Variações do exame; só para quem
# pode editar a questão (os mesmos que podem salvar e gerar o PDF).
from topic import param_check as PCHK
from django.core.cache import cache
from django.utils import translation
from django.db import transaction


@login_required
@require_http_methods(['POST'])
def question_param(request, pk):
    question_inst = get_object_or_404(Question, pk=pk)
    if not _ai_can_edit(request, question_inst):
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    try:
        data = json.loads(request.body.decode('utf-8') or '{}')
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'bad json'}, status=400)
    text = str(data.get('statement') or '')[:200000]
    answers = data.get('answers') if isinstance(data.get('answers'), list) else []
    answers = [a for a in answers[:30] if isinstance(a, dict)]
    qtype = 'QT' if data.get('question_type') == 'QT' else 'QM'
    action = data.get('action')
    if action == 'test_saved':   # a versão salva (página "Questões com avisos")
        saved = [{'text': a.answer_text, 'feedback': a.answer_feedback} for a in question_inst.answers2.all()]
        r = PCHK.test(request.user.pk, question_inst.question_text, saved, question_inst.question_type,
                      draws=data.get('draws') or PCHK.TEST_DRAWS, batch=bool(data.get('batch')))
        PCHK.status_record(request.user.pk, pk, r)
        return JsonResponse(r)
    if action == 'sample':
        return JsonResponse(PCHK.sample(text, answers, qtype))
    if action == 'test':
        r = PCHK.test(request.user.pk, text, answers, qtype, draws=data.get('draws') or PCHK.TEST_DRAWS)
        if text.replace('\r', '') == (question_inst.question_text or '').replace('\r', ''):
            PCHK.status_record(request.user.pk, pk, r)   # só vale para o texto salvo
        return JsonResponse(r)
    if action == 'stats':        # escolhas dos estudantes por alternativa e exames em que a questão foi corrigida
        return JsonResponse(PCHK.answer_stats(question_inst))
    return JsonResponse({'ok': False, 'error': 'unknown action'}, status=400)


@login_required
@require_http_methods(['POST'])
def question_save_as_new(request, pk):
    """"Salvar como nova questão" (página 5.4): cria uma questão NOVA com o que está no
    formulário (enunciado, campos e alternativas, mesmo sem salvar), no mesmo tópico.
    A questão original não muda. Contadores e TRI começam zerados (questão nunca aplicada)."""
    original = get_object_or_404(Question, pk=pk)
    if not _ai_can_edit(request, original):
        return JsonResponse({'ok': False, 'error': _('You cannot create questions in this topic.')}, status=403)
    form = UpdateQuestionForm(request.POST)
    if not form.is_valid():
        errs = '; '.join('%s: %s' % (form.fields[f].label if f in form.fields else f, ' '.join(e))
                         for f, e in form.errors.items())
        return JsonResponse({'ok': False, 'error': errs})
    cd = form.cleaned_data
    short = (cd['question_short_description'] or '').strip()
    if short == (original.question_short_description or '').strip():
        short = (short[:47] + '-cp') if len(short) > 47 else short + '-cp'
    prefix = 'answers2'
    try:
        total = min(int(request.POST.get(prefix + '-TOTAL_FORMS', 0)), 30)
    except ValueError:
        total = 0
    answers = []
    for i in range(total):
        txt = (request.POST.get('%s-%d-answer_text' % (prefix, i)) or '').strip()
        if not txt or request.POST.get('%s-%d-DELETE' % (prefix, i)):
            continue
        answers.append((txt, (request.POST.get('%s-%d-answer_feedback' % (prefix, i)) or '').strip()))
    with transaction.atomic():
        new = Question.objects.create(
            topic=original.topic,                  # mesmo tópico da questão original
            question_short_description=short[:50],
            question_group=cd.get('question_group') or '',
            question_text=cd['question_text'],
            question_type=cd['question_type'],
            question_difficulty=cd['question_difficulty'],
            question_bloom_taxonomy=cd['question_bloom_taxonomy'],
            question_parametric=cd['question_parametric'],
            question_who_created=request.user,
            question_last_update=datetime.date.today(),
        )
        for txt, fb in answers:
            Answer.objects.create(question=new, answer_text=txt, answer_feedback=fb)
    return JsonResponse({'ok': True, 'id': new.pk,
                         'url': '/topic/question/%d/update/?version=5.4' % new.pk, 'answers': len(answers)})


@login_required
def question_warnings(request):
    """Minhas questões com avisos: verificações rápidas (sem executar código)
    em todas as questões criadas pelo professor; o "Testar" de cada linha (ou
    "Testar todas as paramétricas") roda o código pela view question_param."""
    perms = request.user.get_group_permissions()
    if not perms or 'topic.change_question' not in perms:
        return HttpResponse(_('You do not have permission to edit questions.'), status=403)
    fmt = request.GET.get('format')
    as_json = fmt in ('json', 'count')   # count: só o número de questões com erro (botão da barra do topo)
    cache_key = 'q54fix:%d:%s' % (request.user.pk, translation.get_language())

    def _reply(d):
        if fmt == 'count':
            return JsonResponse({'ok': True, 'errors': sum(1 for x in d['items'] if x['errors'] > 0),
                                 'items': len(d['items'])})   # items: com erro ou só aviso
        return JsonResponse(d)
    if as_json and request.GET.get('fresh') != '1':
        hit = cache.get(cache_key)   # a lista do topo da página 5.4 é pedida a cada abertura
        if hit is not None:
            return _reply(hit)
    qs = (Question.objects.filter(question_who_created=request.user)
          .select_related('topic').annotate(num_answers=Count('answers2')).order_by('topic__topic_text', 'id'))
    rows, total, n_param = [], 0, 0
    for q in qs:
        total += 1
        if '[[def:' in (q.question_text or ''):
            n_param += 1
        w = PCHK.static_warnings(q.question_text, q.question_parametric, q.question_type, q.num_answers)
        rows.append({'q': q, 'warnings': w, 'errors': sum(1 for lv, _m in w if lv == 'error'),
                     'vpl': PCHK.is_vpl(q.question_text, q.question_type),
                     'parametric': '[[def:' in (q.question_text or '')})
    failed = PCHK.status_get(request.user.pk)   # falhas guardadas dos últimos testes de código
    for r in rows:
        f = failed.get(str(r['q'].id))
        r['failed'] = f
        if f:
            r['errors'] += 1
    if as_json:    # lista "Questões para corrigir" do topo da página 5.4
        out = []
        for r in rows:
            if not (r['warnings'] or r['failed']):
                continue
            msgs = ([{'level': 'error', 'msg': r['failed']['msg'], 'when': r['failed'].get('when', '')}] if r['failed'] else []) + \
                   [{'level': lv, 'msg': str(m)} for lv, m in r['warnings']]
            out.append({'id': r['q'].id, 'short': r['q'].question_short_description or '', 'topic': str(r['q'].topic),
                        'type': r['q'].question_type, 'vpl': r['vpl'], 'errors': r['errors'], 'msgs': msgs})
        out.sort(key=lambda x: (-min(x['errors'], 1), x['id']))   # erros primeiro
        data = {'ok': True, 'total': total, 'items': out}
        cache.set(cache_key, data, 60)
        return _reply(data)
    only = request.GET.get('all') != '1'
    shown = [r for r in rows if r['warnings'] or r['failed']] if only else rows
    return render(request, 'question/question_warnings.html', {
        'rows': shown, 'total': total, 'n_param': n_param, 'n_warn': sum(1 for r in rows if r['warnings']),
        'n_failed': sum(1 for r in rows if r['failed']),
        'only_warnings': only,
        'param_ids': [r['q'].id for r in rows if r['parametric']],
    })


#########################################################

class QuestionCreate(LoginRequiredMixin, generic.CreateView):
    form_class = QuestionCreateForm

    template_name = 'question/question_create.html'
    success_url = reverse_lazy('topic:question-create')

    def get_form_kwargs(self):
        kwargs = super(QuestionCreate, self).get_form_kwargs()
        kwargs['user'] = self.request.user
        kwargs['simple'] = not self._is53()   # tela nova: só o essencial é obrigatório
        return kwargs

    def form_valid(self, form):
        flag_ok = True
        t = form.cleaned_data['topic']
        t_obj = get_object_or_404(Topic, pk=t.pk)
        for d in t_obj.discipline.all():
            if self.request.user in d.discipline_profs.all() or self.request.user in d.discipline_coords.all():
                flag_ok = False
                break
        if flag_ok:
            messages.error(self.request, _("QuestionCreate: the teacher is not registered in discipline"))
            return render(self.request, 'exam/exam_errors.html', {})

        form.instance.question_who_created = self.request.user
        t = datetime.date.today()
        form.instance.question_last_update = str(t.year) + "-" + str(t.month) + "-" + str(t.day)

        if form.is_valid():
            #  Método criado por Gabriel Tavares Frota de Azevedo para o TCC do BCC/UFABC.
            # code_validation = UtilsMC.generateCode(self.request, form.instance.question_text, form.instance.pk)
            # if code_validation is not None:
            #     return code_validation
            form.save()

        return super(QuestionCreate, self).form_valid(form)

    def get_queryset(self):
        q1 = Question.objects.filter(topic__discipline__discipline_profs=self.request.user)
        q2 = Question.objects.filter(topic__discipline__discipline_coords=self.request.user)
        return (q1 | q2).order_by('question_short_description').distinct()

    def get_initial(self):   # ?topic=<id> (botão ➕ ❓ de Tópicos): já vem escolhido
        initial = super().get_initial()
        if self.request.GET.get('topic', '').isdigit():
            initial['topic'] = int(self.request.GET['topic'])
        return initial

    def _is53(self):
        # o POST da tela nova traz ui=5.4 (o professor pode ter trocado de versão em outra aba)
        if self.request.method == 'POST' and self.request.POST.get('ui') == '5.4':
            return False
        from main.ui_version import is53
        return is53(self.request)

    def get_success_url(self):
        if self._is53():
            return super().get_success_url()
        # direto para a tela de atualizar (5.4), onde se escreve a questão: enunciado, alternativas, prévia e IA
        start = self.request.POST.get('start')
        start = start if start in ('ai', 'text') else ''
        return '/topic/question/%d/update/?version=5.4&created=1%s' % (self.object.pk, '&start=' + start if start else '')

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if not self._is53():
            from topic.views_myquestions import create_tree
            ctx['create_tree'] = create_tree(self.request.user)
        return ctx

    def get_template_names(self):
        # ?version=5.3: a tela antiga, com todos os campos
        return ['question/question_create.html' if self._is53() else 'question/question_create54.html']


class QuestionUpdate(UpdateView):
    model = Question
    template_name = 'question/question_update5.3.html'
    fields = '__all__'
    success_url = reverse_lazy('topic:question-detail')

    def get_queryset(self):
        q1 = Question.objects.filter(topic__discipline__discipline_profs=self.request.user)
        q2 = Question.objects.filter(topic__discipline__discipline_coords=self.request.user)
        return (q1 | q2).order_by('question_short_description').distinct()


def _can_delete_question(user, q):
    """apaga a questão: quem a criou, o coordenador da disciplina ou o superusuário"""
    return bool(user.is_superuser or q.question_who_created_id == user.pk or
                (q.topic_id and q.topic.discipline.filter(discipline_coords=user).exists()))


class QuestionDelete(UI54Mixin, LoginRequiredMixin, DeleteView):
    model = Question
    template_name = 'question/question_confirm_delete.html'
    template_name_54 = 'delete54.html'
    success_url = reverse_lazy('topic:myquestions-list')

    def get_queryset(self):
        # antes: qualquer professor da disciplina apagava a questão de outro professor
        u = self.request.user
        qs = Question.objects.all() if u.is_superuser else Question.objects.filter(
            Q(question_who_created=u) | Q(topic__discipline__discipline_coords=u))
        return qs.order_by('question_short_description').distinct()

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from exam.models import StudentExamQuestion
        q = self.object
        ne = q.exams2.count()
        ns = StudentExamQuestion.objects.filter(question=q).count()
        ctx['d54'] = {'icon': '🧩', 'title': _('Delete question'), 'name': q.question_short_description, 'sub': '#%d' % q.pk,
                      'back': '/topic/question/%d' % q.pk, 'confirm': q.question_short_description if (ne or ns) else '',
                      'stats': [(q.answers2.count(), _('answers'), False), (ne, _('exams'), True), (ns, _('corrected answers'), True)],
                      'notes': ([(_('The question leaves the exams that use it.'), True)] if ne else []) +
                               ([(_('The answers of the students to this question in corrected exams are deleted too.'), True)] if ns else []) +
                               [(_('To keep a copy, use Save JSON in the question page before.'), False)]}
        return ctx