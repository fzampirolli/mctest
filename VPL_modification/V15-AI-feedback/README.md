# MCTest + Moodle VPL: V15 (feedback por IA revisto)

Scripts de execução de uma atividade VPL que corrige provas individualizadas do MCTest
(uma versão por estudante). A V15 parte da
[V14-AI-feedback](../V14-AI-feedback), a versão descrita no artigo:

> Zampirolli, F. A.; Teubl, F.; Pisani, P. H.; Paiares e Silva, T. A.
> *Computer Applications in Engineering Education*, 34(1), e70132, 2026.

A V14 fica no repositório como no artigo, para reprodução. Use a V15 nas atividades novas.

Autores: Heitor Rodrigues Savegnago e Paulo Henrique Pisani (até v10), Fernando Teubl (v12),
Francisco de Assis Zampirolli.

## Como usar

O jeito mais simples: no MCTest, Criar-PDF de uma prova do Fluxo 3 com JSON marcado envia
um `*_vpl.mbz`. No curso do Moodle, Restaurar esse arquivo cria a atividade VPL completa, já
com estes scripts, o `linker.json` e o `students_variations.csv` da turma (sem "Baseado em").

Para montar à mão: crie uma atividade VPL, envie todos os arquivos desta pasta em
"Arquivos de execução" e troque `linker.json` e `students_variations.csv` pelos do MCTest.
No VPL 5, "Send user name and email to execution servers" tem de estar ligado: o e-mail do
estudante é a chave para achar a variação dele no CSV.

## O que mudou em relação à V14 (artigo CAE)

1. **Enunciado de cada versão.** Se a questão do MCTest define `cases['description']`
   (texto simples, com os parâmetros sorteados), o `linker.json` traz o enunciado da versão
   de cada estudante, e a avaliação o mostra em "Enunciado:". Sem `description`, nada muda.
2. **Feedback por IA desligado por padrão.** Para ligar, em `vpl_evaluate.sh` comente a
   linha 175 (`exit 0` → `# exit 0`) e ponha a sua chave em `GROQ_KEY` (linha 178),
   criada em https://console.groq.com/keys. Sem chave, a IA é pulada. O servidor de execução
   do VPL precisa de acesso a `api.groq.com`.
3. **A IA vê o enunciado e o teste que falhou.** O prompt da V14 dizia "Não há enunciado
   disponível" e mandava só o código; a IA não percebia, por exemplo, um código copiado de
   outra versão. Agora, para cada questão, vão o enunciado da versão do estudante e o primeiro
   teste que falhou (entrada, saída do programa e saída esperada), ou "Todos os testes
   passaram" (a IA responde só "Correta."). No erro de execução, vão também o código e o
   enunciado, além da mensagem de erro.
4. **Dicas, nunca a correção.** Os pedidos dizem o que revisar sem dar a correção e sem crases;
   o código entre crases que ainda aparecer é trocado por "esse trecho". O código vai
   ao prompt com as linhas numeradas, para a IA citar a linha certa.
5. **Feedback no topo dos comentários.** A saída dos testes vai para `vpl_tester_out` e é
   mostrada depois do feedback da IA. Com a IA desligada, a saída é a de sempre.
6. **Tempo limitado.** Cada chamada à IA tem até 20 s e o conjunto, cerca de 35 s, para a
   nota sempre sair dentro do tempo máximo da atividade.
7. **Modelos atuais (de chat) do Groq:** `llama-3.3-70b-versatile`, `llama-3.1-8b-instant`,
   `openai/gpt-oss-120b`, `openai/gpt-oss-20b` (veja https://console.groq.com/docs/models).
8. **Limpeza:** saíram `vpl_debug.sh` (vazio) e `genAI.sh`, com o
   bloco antigo `USE_LLM` do `vpl_evaluate.sh`, sempre desligado e substituído pelo bloco do Groq.

**Atenção:** com uma IA na nuvem, o código dos estudantes sai da universidade e há limites
de uso. Para muitas turmas, a melhor opção são nós internos de Edge-AI (GPUs da própria
instituição, com modelos abertos).

## Arquivos

| Arquivo | Papel |
|---|---|
| `vpl_run.sh`, `vpl_evaluate.sh` | Executar e Avaliar no VPL; o segundo monta `vpl_execution` e o feedback por IA |
| `vpl_execution.sh` | Roda cada questão (Q1.\*, Q2.\*…) com os casos da versão do estudante e mostra o enunciado |
| `linker_script.sh`, `interpreter.py`, `espalhador.py` | Leem `linker.json` e acham a variação do estudante pelo e-mail |
| `linker.json`, `students_variations.csv` | Exemplos; use os gerados pelo MCTest |
| `vpl_evaluate2019.cpp`, `vpl_evaluate.cases` | Avaliador de casos de teste do VPL |
| `verificar_arquivo.py` | Regras da disciplina (recusa recursos ainda não ensinados) |
| `vpl_main.py`, `vpl_mctest.py`, `vpl_utils.py` | Questões em `.txt` (teste de mesa) |
| `morph.py` | Morfologia matemática em Python ([fzampirolli/morph](https://github.com/fzampirolli/morph)), para questões de processamento de imagens |

Linguagens: Python, C, C++, Java, JavaScript e R (Q1.py, Q2.c…).
