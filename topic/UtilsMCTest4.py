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
# coding=UTF-8

import datetime
import random
import subprocess
import threading
import types
import os
import json

import matplotlib

# import matplotlib.pyplot as plt
# import numpy as np

# do not delete - for parametric questions

matplotlib.use('Agg')


from django.utils.translation import gettext as _

from django.contrib import messages
from django.utils.translation import gettext_lazy as _
from django.shortcuts import render

try:
    from topic.Utils import *
except:
    pass


# Tempo máximo (segundos) para rodar o código [[def: ...]] de uma questão
# paramétrica. Existem 1139+ questões paramétricas na base, cada uma com
# código Python arbitrário escrito por diferentes professores -- não dá para
# revisar/consertar loop infinito questão por questão, então o limite é
# aplicado aqui, na chamada (ver questionParametric), para qualquer código.
PARAMETRIC_CODE_TIMEOUT_SECONDS = 30


def createWrongAnswers(a):
    global correctAnswer, a0, a1, a2

    respostas = ""
    # print "======len:", len(a)
    if len(a) == 2:
        a0 = int(a[0])
        a1 = int(a[1])

        rand = random.sample(range(correctAnswer - a1, correctAnswer + int(a1 / 2)), a0)
        for i in rand:
            respostas += "" + str(i) + "\n"

        if correctAnswer in rand:
            respostas = createWrongAnswers(a)

    elif len(a) == 1:
        a0 = int(a[0])
        count = 0
        for i in a2:
            if i != correctAnswer and count < a0:
                count += 1
                respostas += str(i) + "\n"

    return respostas


class UtilsMC(object):

    @staticmethod
    def getQuestion(i, AllLines):
        tam = len(AllLines)
        while i < tam and AllLines[i][:3] not in ['QT:', 'QE:', 'QM:', 'QH:']:  # acha uma questão
            i += 1
        # if i == tam: return(i,' ') # não achou questão

        tp = AllLines[i][:3]
        q = [AllLines[i] + '\n']
        i += 1
        # return HttpResponse(q)
        while i < tam and AllLines[i][:AllLines[i].find(':')] not in ['QT', 'QE', 'QM', 'QH', 'A']:  # ,'[[def']:
            q.append(AllLines[i] + '\n')
            i += 1
        if i <= tam and tp == 'QT:':  # questao do tipo texto
            return (i, ''.join([x for x in q]))
        if i < tam and tp in ['QE:', 'QM:', 'QH:'] and AllLines[i][:2] in ['QT', 'QE:', 'QM:', 'QH:']:
            print('ERRO: questão sem alternativas')

        return (i, ''.join([x for x in q]))

    @staticmethod
    def getAnswer(i, AllLines):
        tam = len(AllLines)
        while i < tam and AllLines[i][:2] not in ['A:']:  # acha uma questão
            i += 1
        # if i == tam: return(i,' ') # não achou questão
        q = [AllLines[i]]
        i += 1
        while i < tam and AllLines[i][:AllLines[i].find(':')] not in ['QT', 'QE', 'QM', 'QH', 'A']:  # ,'[[def']:
            q.append(AllLines[i] + '\n')
            i += 1
        return (i, ''.join([x for x in q]))

    @staticmethod
    def get_Equations(s):
        # s = "um exemplo $*$ x, y = symbols('x,y') :: sin(x+y).expand(trig=True) $*$, outro exemplo $*$ :: b = y - x $*$ fim!"
        # cada equacao tem ter duas partes, uma para definir as variáveis, que vai ser mostrado no enunciado da questao
        # a segunda parte é a equação propriamente dita
        eq_str = '$*$'
        s1 = s.partition(eq_str)
        eq = []
        while len(s1) == 3 and s1[2] != '':
            s2 = s1[2].partition(eq_str)
            if s2[1] != '':
                eq.append(s2[0])
                s1 = s2[2].partition(eq_str)
        return eq

    def generateCode(request, question, pk):
        '''
        Método criado por Gabriel Tavares Frota de Azevedo para o TCC do BCC/UFABC.

        Descrição:
        Este método processa o código-fonte contido na string `question`, executa uma validação
        enviando o código a uma API externa e retorna um template de erro, caso haja algum problema
        na validação.

        Para rodar esse método é necessário instalar https://go.dev/dl/ e executar:

        git clone https://github.com/leirbagseravat/mctest-validator-api.git
        cd mctest-validator-api
        go mod tidy # baixar e instalar as dependências
        go run main.go # executar a aplicação

        A porta 8080 tem que estar liberada.
        Se estiver utilizando outro servidor, alterar localhost na variável url:
        url = f'http://localhost:8080/mctest/validator/question/{pk}'
        Se estiver utilizando outra porta, mudar em
        mctest-validator-api/internal/http/app.go
        r.Run(":8080")

        Parâmetros:
        - request: Objeto `HttpRequest` do Django que contém dados da requisição.
        - question: String contendo o código-fonte que será processado e validado.
        - pk: Identificador único (ID) da questão no banco de dados.

        Funcionamento:
        1. O código-fonte em `question` é dividido em linhas e cada linha é normalizada, mantendo
           quebras de linha e removendo linhas em branco.
        2. O código processado é então passado para a função `UtilsMC.get_code`, que extrai instruções
           definidas `[[def:` e `]]`.
        3. Caso a extração de instruções seja bem-sucedida (`myDef` não é `None`), o código extraído é
           enviado para validação via uma API REST localizada em `http://localhost:8080/mctest/validator/question/<ID>`.
        4. O retorno da API (`res`) é verificado para o campo `'status'`.
           - Em caso de erro (`status` é `'ERROR'`), o método formata a resposta JSON como string,
             e renderiza a página `exam_errors.html` com o JSON de erro, sem adicionar o erro nos `messages` do Django.

        Retorno:
        - Retorna um render para `exam/exam_errors.html` contendo detalhes de erro no caso de falha de validação.
        - Caso não haja erro, o retorno padrão é `None`.

        Exemplo de uso:
        generateCode(request, 'def example():\n    pass', 123)

        Observação:
        Este método depende de `UtilsMC.get_code` para a extração de funções e da API externa para
        validação da questão.
        '''

        AllLines = question.splitlines()
        for i in range(len(AllLines)):
            if AllLines[i].replace(" ", "") == "":
                AllLines[i] = AllLines[i][1:] + '\n'
            else:
                AllLines[i] = AllLines[i] + '\n'

        # Concatena as linhas em uma única string sem caracteres de retorno de carro (\r)
        mystr = ''.join(AllLines).replace("\r", "")
        myDef = UtilsMC.get_code(mystr, 'def')

        if myDef is not None:
            import requests
            url = f'http://localhost:8080/mctest/validator/question/{pk}'
            url = f'http://mctest.ufabc.edu.br:8001/mctest/validator/question/{pk}'
            files = {'file': '\n'.join(myDef)}
            r = requests.post(url, files=files)
            res = r.json()
            print(res)

            # Em caso de erro, formata e exibe a resposta JSON na página de erro
            if 'ERROR' == res['result']['status']:
                error_message = json.dumps(res, indent=4, sort_keys=True)
                return render(request, 'exam/exam_errors.html',
                              {'error_json': error_message})

            # if 'ERROR' == res['result']['status']:
            #     messages.error(request, _('ERROR: Question validator failed \n' + str(res['result'])));
            #     return render(request, 'exam/exam_errors.html', {})

    @staticmethod
    def get_code(s, str):
        # https://automatetheboringstuff.com/chapter7/
        import re
        code = []
        start = '\[\[' + str + ':'
        end = '\]\]'
        # (\S+|\w+|.*)  ->  (\w+|.*)
        reg = re.compile(start + '(\S+|\w+|.*)' + end, re.IGNORECASE | re.DOTALL | re.MULTILINE)
        for groups in reg.findall(s):

            for i in ['cmd', 'mkdir',
                      'gnureadline', 'getopt',
                      'shlex', 'commands']:
                if i in groups:
                    return None  # HttpResponse('ERROR: do not use that word in the code: '+i)

            if str == 'code':
                groups = groups.replace(" ", "")

            code.append(groups)

        return code

    @staticmethod
    def questionParametric(question, answers, exam, namespace_out=None, timeout=None):
        # namespace_out (dict, opcional): recebe as variáveis do [[def:]] depois de
        # executado (usado pelo "Testar código" da página Atualizar Questão 5.4).
        # timeout (s, opcional): limite menor que o padrão para esses testes.
        dt0 = datetime.datetime.now()
        print("questionParametric-00-" + str(dt0))

        ############ question + def #####

        AllLines = question.splitlines()
        for i in range(0, len(AllLines)):
            if AllLines[i].replace(" ", "") == "":
                AllLines[i] = AllLines[i][1:] + '\n'
            else:
                AllLines[i] = AllLines[i] + '\n'
        mystr = ''.join(AllLines).replace("\r", "")

        myDef = UtilsMC.get_code(mystr, 'def')

        if myDef is not None:  # spend more time
            # O código de "[[def: ... ]]" é escrito livremente por cada professor
            # (mais de 1139 questões paramétricas hoje) e pode conter loops que,
            # a depender dos parâmetros escolhidos, nunca terminam (ex.: um
            # while que só para ao sortear por acaso uma combinação exata --
            # ver gerar_QM_itens em topic/Utils.py). Não dá para revisar questão
            # por questão, então o limite de tempo é aplicado aqui, na chamada,
            # para qualquer código.
            #
            # Roda numa thread separada com .join(timeout=...) em vez de
            # signal.alarm: o Django runserver atende cada requisição numa
            # thread própria (não a principal), e signal.alarm só funciona na
            # thread principal do processo -- com sinal, o timeout nunca
            # disparava de verdade numa requisição HTTP real (só funcionava em
            # scripts de thread única, tipo "manage.py shell"). Limitação
            # aceita: se o código realmente nunca terminar, a requisição
            # desiste de esperar e devolve erro na hora, mas a thread de
            # execução continua rodando (gastando CPU) em segundo plano --
            # não existe forma segura de "matar" uma thread Python de fora.
            # Mesmo assim resolve o problema real: a página não trava mais
            # esperando um código que nunca termina.
            exec_namespace = dict(globals())
            # createWrongAnswers lê `correctAnswer`/`a2` via `global`, que
            # resolve nos globals do *módulo*; mas o `global correctAnswer`
            # do [[def:]] agora grava em exec_namespace (cópia). Recria a
            # função ligada a exec_namespace para que ela enxergue as
            # variáveis definidas pela questão (e a recursão também).
            exec_namespace['createWrongAnswers'] = types.FunctionType(
                createWrongAnswers.__code__, exec_namespace, 'createWrongAnswers',
                createWrongAnswers.__defaults__, createWrongAnswers.__closure__)
            exec_error = {}

            def _run_def_code():
                try:
                    exec('\n'.join(myDef), exec_namespace)  # run the algorithm and variables
                except Exception as run_exc:
                    exec_error['exc'] = run_exc

            def_thread = threading.Thread(target=_run_def_code, daemon=True)
            def_thread.start()
            def_thread.join(timeout or PARAMETRIC_CODE_TIMEOUT_SECONDS)

            if def_thread.is_alive():
                e = (f"Tempo limite de {timeout or PARAMETRIC_CODE_TIMEOUT_SECONDS}s excedido ao executar o "
                     f"código [[def: ...]] da questão (possível loop infinito).")
                e += '\n\n\n\\begin{verbatim}' + '\n'.join(myDef) + '\n\\end{verbatim}'
                return [f"ERROR in [[def: ... ]]: {e}", "", ""]

            if 'exc' in exec_error:
                if namespace_out is not None:   # página 5.4: linha do erro
                    namespace_out['__exc__'] = exec_error['exc']
                e = str(exec_error['exc']).replace('<', '$<$').replace('>', '$>$')
                e += '\n\n\n\\begin{verbatim}' + '\n'.join(myDef) + '\n\\end{verbatim}'
                return [f"ERROR in [[def: ... ]]: {e}", "", ""]
            if namespace_out is not None:
                namespace_out['__ns__'] = exec_namespace
        else:
            return ["ERROR", "ERROR", "ERROR"]

        arg = UtilsMC.get_code(question, 'code')  # get the args in text

        i = 0
        tam = len(AllLines)
        while i < tam:
            for j in arg:
                try:
                    AllLines[i] = AllLines[i].replace("[[code:" + j + "]]", str(eval(j, exec_namespace)))
                except Exception as e:
                    e = str(e).replace('<', '$<$').replace('>', '$>$')
                    e += '\n\n\n\\begin{verbatim}' + '\n'.join(myDef) + '\n\\end{verbatim}'
                    return [f"ERROR in [[code: ... ]]: {e} {j}", "", ""]
            if i >= len(AllLines) or AllLines[i].find("[[def:") > -1:
                tam = i
                break
            i = i + 1

        q_param = ""
        for j in range(0, tam):
            q_param += AllLines[j].replace('\r', '')

        ############ answers #####
        AllLines = []
        for a in answers:
            if not exam:
                AllLines.append(a.answer_text + '\n')
            elif len(AllLines) < int(exam.exam_number_of_anwsers_question):
                AllLines.append(a.answer_text + '\n')
        i = 0
        tam = len(AllLines)

        for a in UtilsMC.get_code(''.join(AllLines), 'code'):  # get the args in answers
            if a not in arg:
                arg.append(a)

        while i < tam:
            for j in arg:
                if AllLines[i].find('[[code:createWrongAnswers(') > -1 and j.find('createWrongAnswers(') > -1:
                    del (AllLines[i])
                    tam -= 1
                    m = 0
                    for k in j.split('\n'):
                        if len(str(k)) > 0:
                            for z in str(eval(k, exec_namespace)).split('\n'):
                                if z:
                                    if exam: # limita pelo n. respostas do exame
                                        if len(AllLines) < int(exam.exam_number_of_anwsers_question):
                                            AllLines.insert(i, z.replace('\n\n', '\n'))
                                            i += 1
                                            m += 1
                                    else:
                                        AllLines.insert(i, z.replace('\n\n', '\n'))
                                        i += 1
                                        m += 1

                    i -= 1
                    tam = tam + m
                AllLines[i] = AllLines[i].replace("[[code:" + j + "]]", str(eval(j, exec_namespace)))

            if i >= len(AllLines) or AllLines[i].find("[[def:") > -1:
                tam = i
                break

            i = i + 1


        ############ Feedback #####
        AllLinesFeedback = []
        for a in answers:
            if not exam:
                AllLinesFeedback.append(a.answer_feedback + '\n')
            elif len(AllLinesFeedback) < int(exam.exam_number_of_anwsers_question):
                AllLinesFeedback.append(a.answer_feedback + '\n')
        i = 0
        tam = len(AllLinesFeedback)

        for a in UtilsMC.get_code(''.join(AllLinesFeedback), 'code'):  # get the args in answers
            if a not in arg:
                arg.append(a)

        while i < tam:
            for j in arg:
                AllLinesFeedback[i] = AllLinesFeedback[i].replace("[[code:" + j + "]]", str(eval(j, exec_namespace)))

            if i >= len(AllLinesFeedback) or AllLinesFeedback[i].find("[[def:") > -1:
                tam = i
                break

            i = i + 1

        return [q_param, AllLines, AllLinesFeedback]

    @staticmethod
    def questionsReadFiles(request, file):
        """
        Lê arquivo de questões no formato MCTest.
        Suporta texto da questão na mesma linha do cabeçalho ou nas linhas seguintes.
        """

        # 1. Leitura Segura (Encoding)
        try:
            fstr = file.read().decode('utf-8')
        except UnicodeDecodeError:
            file.seek(0)
            fstr = file.read().decode('latin-1')
        except Exception as e:
            messages.error(request, _('Error reading file: ') + str(e))
            return ''

        all_lines = fstr.splitlines()
        total_lines = len(all_lines)

        listao = []
        questnum = 0
        i = 0

        while i < total_lines:
            line = all_lines[i].strip()

            # Pula linhas vazias entre questões
            if not line:
                i += 1
                continue

            # --- 1. IDENTIFICAÇÃO DO CABEÇALHO (LINHA COM ::) ---
            if '::' in line:
                d = dict()
                parts = [p.strip() for p in line.split('::')]

                # Valores padrão
                d["t"] = 'QM'  # Tipo
                d["c"] = ''    # Tópico
                d["st"] = ''   # Grupo/Subtipo
                d["q"] = ''    # Texto da Questão
                d["n"] = questnum
                d["arq"] = 0

                # Mapeamento do Cabeçalho
                # Formatos esperados:
                # TIPO :: TEXTO
                # TIPO :: TOPICO :: TEXTO
                # TIPO :: TOPICO :: GRUPO :: TEXTO (ou Comentário)

                if len(parts) >= 1: d["t"] = parts[0]
                if len(parts) >= 2:
                    # Se tem 2 partes, a segunda pode ser Texto ou Tópico dependendo da lógica desejada.
                    # No padrão MCTest4 costuma ser: T :: TEXTO.
                    # Mas se tiver mais linhas abaixo, assumimos que parts[1] pode ser TOPICO se não for texto longo.
                    # Para segurança, vamos seguir a lógica de slots:
                    if len(parts) == 2:
                        d["q"] = parts[1] # Assume que é a questão
                    else:
                        d["c"] = parts[1] # É o tópico

                if len(parts) >= 3:
                    if len(parts) == 3:
                        d["q"] = parts[2]
                    else:
                        d["st"] = parts[2] # Grupo
                        # A parte 3 em diante seria o texto, mas verificamos se é comentário
                        if len(parts) >= 4:
                            potential_text = parts[3]
                            if not potential_text.startswith('%'):
                                d["q"] = potential_text

                # Limpa o texto da questão se ele for apenas um comentário (começa com %)
                if d["q"].strip().startswith('%'):
                    d["q"] = ""

                i += 1 # Avança para a próxima linha após o cabeçalho

                # --- 2. LEITURA DO CORPO DA QUESTÃO (LINHAS SEGUINTES) ---
                # Continua lendo linhas e adicionando ao texto da questão
                # até encontrar uma resposta (A:) ou o fim do arquivo.
                question_body_lines = []
                if d["q"]:
                    question_body_lines.append(d["q"]) # Adiciona o que pegou no cabeçalho, se houver

                while i < total_lines:
                    next_line = all_lines[i] # Não faz strip total para preservar identação de código se houver
                    stripped = next_line.strip()

                    # Se encontrou resposta, para de ler o enunciado
                    if stripped.startswith('A:'):
                        break

                    # Se encontrou um novo cabeçalho (segurança), para
                    if '::' in stripped:
                        break

                    # Se linha vazia, adiciona apenas se já tivermos algum texto (pular vazias iniciais)
                    if not stripped and not question_body_lines:
                        i += 1
                        continue

                    question_body_lines.append(next_line)
                    i += 1

                d["q"] = "\n".join(question_body_lines).strip()

                # --- 3. LEITURA DAS RESPOSTAS ---
                respostas = []
                while i < total_lines:
                    line = all_lines[i].strip()

                    if line.startswith('A:'):
                        # Remove o "A:" e limpa espaços e comentários inline (ex: % correta)
                        ans = line[2:].strip()
                        # Opcional: Remover comentários da resposta também (ex: "44 % correta")
                        # if '%' in ans: ans = ans.split('%')[0].strip()
                        respostas.append(ans)
                        i += 1
                    elif not line:
                        # Linha vazia entre respostas, ignora
                        i += 1
                    else:
                        # Encontrou algo que não é resposta nem vazio (provavelmente nova questão)
                        break

                d["a"] = respostas

                # Validação
                if d["t"] != 'QT' and not respostas:
                    messages.error(request, _('ImportQuestions: Question without answers: ') + (d['q'][:30] + '...'))
                else:
                    listao.append(d)
                    questnum += 1
            else:
                # Linha solta que não é cabeçalho nem resposta (lixo ou formatação errada)
                i += 1

        # --- Estatísticas ---
        # Helpers para contagem
        def count_q(t, group):
            return len([x for x in listao if x['t'] == t and (x['st'] != '') == group])

        messages.info(request, _("Questions")+": " + str(len(listao)))
        messages.info(request,"\n")
        messages.info(request, _("Total of questions without groups:"))
        messages.info(request,
                      _("Easy questions QE: ") + str(len([y for y in listao if y['t'] == 'QE' and y['st'] == ''])))
        messages.info(request,
                      _("Mean questions QM: ") + str(len([y for y in listao if y['t'] == 'QM' and y['st'] == ''])))
        messages.info(request,
                      _("Hard questions QH: ") + str(len([y for y in listao if y['t'] == 'QH' and y['st'] == ''])))
        messages.info(request,
                      _("Text questions QT: ") + str(len([y for y in listao if y['t'] == 'QT' and y['st'] == ''])))

        messages.info(request,"\n")
        messages.info(request, _("Total of questions with groups:"))
        messages.info(request,
                      _("Easy questions QE: ") + str(len([y for y in listao if y['t'] == 'QE' and y['st'] != ''])))
        messages.info(request,
                      _("Mean questions QM: ") + str(len([y for y in listao if y['t'] == 'QM' and y['st'] != ''])))
        messages.info(request,
                      _("Hard questions QH: ") + str(len([y for y in listao if y['t'] == 'QH' and y['st'] != ''])))
        messages.info(request,
                      _("Text questions QT: ") + str(len([y for y in listao if y['t'] == 'QT' and y['st'] != ''])))

        return listao

    # def questionsReadFiles(request, file):
    #     # estados possiveis: fora de alguma questao
    #     #                    dentro de uma questao - 'QT','QE','QM','QH' - pergunta
    #     #                    dentro de uma questao - A - respostas
    #     # as questões são dos tipos QT (somente texto), QE (fácil), QM (média) ou QH (difícil)
    #     # podendo ter subtipos, por exemplo, se tiver 5 questões, QE:a:, será escolhido de forma
    #     # aleatória, somente uma questão do subtipo "a".
    #     # As questões QT, contendo apenas textos, serão inseridas no final do tex.
    #
    #     # global correctAnswer
    #
    #     listao = []
    #     respostas = []
    #     d = dict()
    #     arqnum = 0
    #     questnum = 0
    #     questtotal = 0
    #     questions_file = 0
    #
    #     latexAccents = [
    #         [u"à", "\\`a"],  # Grave accent
    #         [u"è", "\\`e"],
    #         [u"ì", "\\`\\i"],
    #         [u"ò", "\\`o"],
    #         [u"ù", "\\`u"],
    #         [u"ỳ", "\\`y"],
    #         [u"À", "\\`A"],
    #         [u"È", "\\`E"],
    #         [u"Ì", "\\`\\I"],
    #         [u"Ò", "\\`O"],
    #         [u"Ù", "\\`U"],
    #         [u"Ỳ", "\\`Y"],
    #         [u"á", "\\'a"],  # Acute accent
    #         [u"é", "\\'e"],
    #         [u"í", "\\'\\i"],
    #         [u"ó", "\\'o"],
    #         [u"ú", "\\'u"],
    #         [u"ý", "\\'y"],
    #         [u"Á", "\\'A"],
    #         [u"É", "\\'E"],
    #         [u"Í", "\\'\\I"],
    #         [u"Ó", "\\'O"],
    #         [u"Ú", "\\'U"],
    #         [u"Ý", "\\'Y"],
    #         [u"â", "\\^a"],  # Circumflex
    #         [u"ê", "\\^e"],
    #         [u"î", "\\^\\i"],
    #         [u"ô", "\\^o"],
    #         [u"û", "\\^u"],
    #         [u"ŷ", "\\^y"],
    #         [u"Â", "\\^A"],
    #         [u"Ê", "\\^E"],
    #         [u"Î", "\\^\\I"],
    #         [u"Ô", "\\^O"],
    #         [u"Û", "\\^U"],
    #         [u"Ŷ", "\\^Y"],
    #         [u"ä", "\\\"a"],  # Umlaut or dieresis
    #         [u"ë", "\\\"e"],
    #         [u"ï", "\\\"\\i"],
    #         [u"ö", "\\\"o"],
    #         [u"ü", "\\\"u"],
    #         [u"ÿ", "\\\"y"],
    #         [u"Ä", "\\\"A"],
    #         [u"Ë", "\\\"E"],
    #         [u"Ï", "\\\"\\I"],
    #         [u"Ö", "\\\"O"],
    #         [u"Ü", "\\\"U"],
    #         [u"Ÿ", "\\\"Y"],
    #         [u"ç", "\\c{c}"],  # Cedilla
    #         [u"Ç", "\\c{C}"],
    #         [u"œ", "{\\oe}"],  # Ligatures
    #         [u"Œ", "{\\OE}"],
    #         [u"æ", "{\\ae}"],
    #         [u"Æ", "{\\AE}"],
    #         [u"å", "{\\aa}"],
    #         [u"Å", "{\\AA}"],
    #         [u"–", "--"],  # Dashes
    #         [u"—", "---"],
    #         [u"ø", "{\\o}"],  # Misc latin-1 letters
    #         [u"Ø", "{\\O}"],
    #         [u"ß", "{\\ss}"],
    #         [u"¡", "{!`}"],
    #         [u"¿", "{?`}"],
    #         [u"\\", "\\\\"],  # Characters that should be quoted
    #         [u"~", "\\~"],
    #         [u"&", "\\&"],
    #         [u"$", "\\$"],
    #         [u"{", "\\{"],
    #         [u"}", "\\}"],
    #         [u"%", "\\%"],
    #         [u"#", "\\#"],
    #         [u"_", "\\_"],
    #         [u"≥", "$\\ge$"],  # Math operators
    #         [u"≤", "$\\le$"],
    #         [u"≠", "$\\neq$"],
    #         [u"©", "\copyright"],  # Misc
    #         [u"ı", "{\\i}"],
    #         [u"µ", "$\\mu$"],
    #         [u"°", "$\\deg$"],
    #         [u"‘", "`"],  # Quotes
    #         [u"’", "'"],
    #         [u"“", "``"],
    #         [u"”", "''"],
    #         [u"‚", ","],
    #         [u"„", ",,"],
    #     ]
    #
    #     # raise Http404("oi1")
    #
    #     # for a in arquivos: # para cada arquivo de questões
    #     fstr = file.read().decode('utf-8')
    #     # for i in latexAccents:
    #     #    fstr = fstr.replace(i[0],i[1])
    #
    #     # raise Http404("oi1")
    #
    #     # return HttpResponse(fstr)
    #
    #     AllLines = fstr.splitlines()
    #     tam = len(AllLines)
    #     # return HttpResponse(AllLines)
    #
    #     i = 0
    #     while i < tam:
    #         i, q = UtilsMC.getQuestion(i, AllLines)
    #         print("#>#>#>#===", i, q)
    #         d = dict()
    #
    #         # return HttpResponse(q)
    #
    #         d["t"] = ''
    #         vet = q.split('::')
    #         if len(vet) == 2:  # somente tipo
    #             d["t"] = vet[0]  # tipo QT, QE, QM ou QH
    #             # d["q"] = r'\hspace{-12mm}{\color{white}\#'+str(questnum).zfill(3)+r'} \ \ \hspace{2mm} \ ' + vet[1].strip()
    #             d["q"] = vet[1].strip()
    #             d["c"] = ''
    #             d["st"] = ''
    #         elif len(vet) == 3:  # com conteúdo abordado da questão
    #             d["t"] = vet[0]
    #             s = vet[1]  # normalize('NFKD', vet[1].decode('utf-8')).encode('ASCII', 'ignore') # retirar acentos
    #             d["c"] = s
    #             # d["q"] = r'\hspace{-12mm}{\color{white}\#'+str(questnum).zfill(3) + r'} \ \ \hspace{2mm} \ ' + vet[2].strip()
    #             d["q"] = vet[2].strip()
    #             d["st"] = ''
    #         elif len(vet) == 4:  # subtipo da questão, um caracter qualquer
    #             d["t"] = vet[0]  # tipo QT, QE, QM ou QH
    #             s = vet[1]  # normalize('NFKD', vet[1].decode('utf-8')).encode('ASCII', 'ignore') # retirar acentos
    #             d["c"] = s
    #             d["st"] = vet[2]
    #             # d["q"] =  r'\hspace{-12mm}{\color{white}\#'+str(questnum).zfill(3)+ r'} \ \ \hspace{2mm} \ ' + vet[3].strip()
    #             d["q"] = vet[3].strip()
    #
    #         d["n"] = questnum
    #         d["arq"] = arqnum
    #
    #         respostas = []
    #         contRespostas = 0
    #         if d["t"] != "QT":
    #             linha_i = AllLines[i]
    #             while i < tam and AllLines[i][:AllLines[i].find(':')] in ['A']:
    #                 i, r = UtilsMC.getAnswer(i, AllLines)
    #                 # print (i,r)
    #                 # if i == tam: break # não achou questão
    #                 if (not contRespostas):
    #                     # respostas.append(r[2:].strip())   # cyan alternativa correta
    #                     # respostas.append("{\color{cyan} "+r[2:].strip()+"}")   # cyan alternativa correta
    #                     # respostas.append(r"\hspace{-1.2mm}{\color{white}\#}"+str(r[2:].strip()))
    #                     respostas.append(str(r[2:].strip()))
    #
    #                 else:
    #                     # respostas.append(r[2:].strip())   # gray alternativa errada
    #                     # respostas.append("{\color{gray} "+r[2:].strip()+"}")
    #                     respostas.append(str(r[2:].strip()))
    #                 contRespostas += 1
    #
    #             if contRespostas == 0:
    #                 messages.error(request, _('ImportQuestions: ERROR question without answers: ' + str(d['q'])))
    #                 return ''
    #
    #         d["a"] = respostas
    #
    #         listao.append(d)
    #         questnum += 1
    #
    #     arqnum += 1
    #     messages.info(request, _("read question(s): ") + str(len(listao) - questions_file))
    #
    #     messages.info(request, _("Total of questions without groups:"))
    #     messages.info(request,
    #                   _("Easy questions QE: ") + str(len([y for y in listao if y['t'] == 'QE' and y['st'] == ''])))
    #     messages.info(request,
    #                   _("Mean questions QM: ") + str(len([y for y in listao if y['t'] == 'QM' and y['st'] == ''])))
    #     messages.info(request,
    #                   _("Hard questions QH: ") + str(len([y for y in listao if y['t'] == 'QH' and y['st'] == ''])))
    #     messages.info(request,
    #                   _("Text questions QT: ") + str(len([y for y in listao if y['t'] == 'QT' and y['st'] == ''])))
    #
    #     messages.info(request, _("Total of questions with groups:"))
    #     messages.info(request,
    #                   _("Easy questions QE: ") + str(len([y for y in listao if y['t'] == 'QE' and y['st'] != ''])))
    #     messages.info(request,
    #                   _("Mean questions QM: ") + str(len([y for y in listao if y['t'] == 'QM' and y['st'] != ''])))
    #     messages.info(request,
    #                   _("Hard questions QH: ") + str(len([y for y in listao if y['t'] == 'QH' and y['st'] != ''])))
    #     messages.info(request,
    #                   _("Text questions QT: ") + str(len([y for y in listao if y['t'] == 'QT' and y['st'] != ''])))
    #
    #     return listao

    @staticmethod
    def createListTypes(listao, tipo, numQ):
        global RA

        random.seed(int(RA))  # semente pelo RA

        questTipo = [y for y in listao if y['t'] == tipo and y['st'] == '']  # pega todas as questões SEM subtipo

        st = [(y['st'], y['n']) for y in listao if y['t'] == tipo and y['st'] != '']  # pega COM subtipos
        if st:
            stSet = list(set([i[0] for i in st]))  # retira elementos repetidos
            for i in stSet:  # para cada subtipo, pego apenas UMA questão aleatoriamente
                li = [(y['st'], y['n']) for y in listao if y['t'] == tipo and y['st'] == i]
                escolhoUM = random.sample(li, 1)
                ques = [y for y in listao if y['n'] == escolhoUM[0][1]]
                questTipo.append(ques[0])

        if numQ > len(questTipo):
            print("number of available questions %s: \t %-5d" % (tipo, len(questTipo)))
            print("\nERRO: number of solicitous questions is incompatible with the number of available questions\n")
            # sys.exit(-1)
            return []

        return questTipo

    @staticmethod
    def sortedBySimilarity(questions, limiar=0.7):
        '''
        Esta função (1) cria uma matriz nxn de similaridades de n questões.
        (2) Retira primeiro a questão com maior SOMA das similaridade entre
        as outras questões (max(sum(m)). (3) Retira também essas outras
        questões com similaridade >= limiar. Retorna para o passo (2),
        desconsiderando as questões já retiradas.
        :param questions: list of questions
        :param limiar: limiar
        :return: sort by similarity of text
        '''
        from difflib import SequenceMatcher

        n = len(questions)
        m = np.zeros((n, n))  # matriz de similaridades
        for i in range(n):
            for j in range(n):
                m[i, j] = round(SequenceMatcher(None, questions[i], questions[j]).ratio(), 2)

        np.fill_diagonal(m, 0)  # preenche a diagonal com zero

        questions_new = []
        id_del = []
        while m.max() > 0:
            v = m.sum(axis=1)  # soma cada linha
            vL = np.argsort(v)[::-1][:n]  # índice ordem reversa
            questions_new.append(questions[vL[0]])
            vC = np.argsort(m[vL[0]])[::-1][:n]
            id_aux = [vL[0]]
            for i in vC:
                if i != vL[0] and m[vL[0]][i] >= limiar:
                    questions_new.append(questions[i])
                    id_aux.append(i)

            for i in id_aux:
                m[:, i] = 0  # zera a coluna da questão
                m[i] = 0  # zera a linha da questão
            id_del += id_aux

        questions_aux = questions.copy()
        for i in sorted(id_del, reverse=True):
            del questions[i]

        new_order = id_del
        for v in questions:
            new_order.append(questions_aux.index(v))

        return (new_order)

    @staticmethod
    def sortedBySimilarity2(questions, limiar=0.8):
        '''
        Esta função (1) cria uma matriz nxn de similaridades de n questões.
        (2) Retira primeiro a questão com maior similaridade entre as outras
        questões (max(m)). (3) Retira também essas outras questões com
        similaridade >= limiar. Retorna para o passo (2), desconsiderando
        as questões já retiradas.
        :param questions: list of questions
        :param limiar: limiar
        :return: sort by similarity of text
        '''
        from difflib import SequenceMatcher

        n = len(questions)
        m = np.zeros((n, n))  # matriz de similaridades
        for i in range(n):
            for j in range(n):
                m[i, j] = round(SequenceMatcher(None, questions[i], questions[j]).ratio(), 2)

        np.fill_diagonal(m, 0)  # preenche a diagonal com zero

        questions_new, id_del = [], []
        while len(m) and m.max() > 0:
            idLMax = np.where(m == np.amax(m))[0][0] # linha com maior similaridade

            questions_new.append(questions[idLMax])
            id_aux = [idLMax]

            vC = np.argsort(m[idLMax])[::-1][:n] # maiores similaridades da linha
            for i in vC:
                if i != idLMax and m[idLMax][i] >= limiar:
                    # print(i, m[idLMax][i], questions[idLMax], "~=", questions[i])
                    questions_new.append(questions[i])
                    id_aux.append(i)

            for i in id_aux:
                m[:, i] = 0  # zera a coluna da questão
                m[i] = 0  # zera a linha da questão
            id_del += id_aux

        questions_aux = questions.copy()
        for i in sorted(id_del, reverse=True):
            del questions[i]

        new_order = id_del
        for v in questions:
            new_order.append(questions_aux.index(v))

        return (new_order)
