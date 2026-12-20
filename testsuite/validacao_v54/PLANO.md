# Plano de validação da v5.4 — janeiro de 2027

Objetivo: validar todas as funcionalidades nas telas 5.4 antes de colocar em produção.
A v5.3 é temporária e no futuro fica só a v5.4.

Início: **domingo, 10/01/2027**. Deploy previsto: **sexta, 29/01/2027**.

## Regras durante a validação

- Usar só os dados fictícios: Instituto Exemplo, disciplina **DEMO-101** (pk 59), turma **DEMO-A1** (pk 999)
  e exames 859/860. E-mails só `@exemplo.edu.br`.
- **Nunca** ligar "Feedback do estudante = yes" num exame com e-mails reais: ele envia e-mail para os estudantes.
- Testar cada tela na **v5.4** e conferir que a **v5.3** continua abrindo (botão v5.3 | v5.4 no topo).
- Anotar cada defeito em `RESULTADOS.md` (tela, passo, o que aconteceu, o que era esperado).

## Semana 1 — cadastros (10 a 15/01)

| Dia | O que validar | Como |
|---|---|---|
| Dom 10/01 | Preparação: servidor local no ar, `validate54.py` rodando | Corrigir as 3 falhas de 20/12/2026: CSV de professores na disciplina não incluiu; Criar questão simples exigiu dificuldade; Criar instituto exigiu logotipo |
| Seg 11/01 | Instituto, Curso, Disciplina | Criar, editar, apagar; Professores e Coordenadores (busca e CSV); Turmas por CSV; tópicos antes das turmas nos detalhes |
| Ter 12/01 | Turma e Aluno | Criar (abre a aba Estudantes); CSV com `;`, com `,` e em Latin-1; linha com erro na prévia; incluir e remover um aluno; validade (ex.: 2026.3 → 2031); editar e apagar; Meus alunos |
| Qua 13/01 | Tópico e Questão | Tópicos (árvore, nome repetido); Criar questão simples; Editar questão 5.4 (paramétrica, IA, VPL, PDF); Detalhes; Apagar (só autor/coordenador); Questões das minhas disciplinas; Para corrigir |
| Qui 14/01 | Entrada e navegação | Entrar, sair, cadastro, troca de senha (e-mail real só para a própria conta); topo e rodapé; PT/EN; tema escuro; celular (☰) |
| Sex 15/01 | Folga para correções | Corrigir o que apareceu e repetir `validate54.py` |

## Semana 2 — exame de ponta a ponta (17 a 22/01)

| Dia | O que validar | Como |
|---|---|---|
| Dom 17/01 | Novo exame | Os 3 fluxos (só folha, questões + folha, só questões); Reaplicar; sumário; editar o exame 5.4; detalhes; apagar (com notas pede o nome) |
| Seg 18/01 | Criar-Variações e Criar-PDF | PDF de cada estudante, QR code, ID #V; tempo de geração; e-mail com os arquivos |
| Ter 19/01 | Correção | Imprimir, preencher e escanear folhas da DEMO-A1 (incluindo digitalização clara); Upload-PDF; notas em CSV e estatísticas |
| Qua 20/01 | Retorno ao estudante | Feedback por e-mail só com e-mails `@exemplo.edu.br` ou a própria conta |
| Qui 21/01 | Moodle | Exame VPL: .mbz e restauração no Moodle de demonstração (Docker); formulário de questionário (Quiz) |
| Sex 22/01 | Página inicial e tours | Como funciona (cada passo abre o slide certo); tour completo; Exame no Moodle; links dos tours para a DEMO |

## Semana 3 — ensaio e produção (24 a 29/01)

| Dia | O que fazer |
|---|---|
| Dom 24/01 | Ensaio no servidor de desenvolvimento (vision) com cópia do banco: repetir o roteiro rápido |
| Seg 25/01 | Revisão de permissões com 3 perfis: professor, coordenador e de fora da disciplina |
| Ter 26/01 | Correções finais e `validate54.py` sem falhas |
| Qua 27/01 | Texto de aviso aos professores (o que mudou e o botão v5.3 \| v5.4) |
| Qui 28/01 | Backup do banco e dos arquivos de produção |
| Sex 29/01 | Deploy: `git pull`, traduções (`django.mo`), reiniciar, conferir as telas principais |

## Critério para ir para produção

- `validate54.py` sem falhas.
- O fluxo completo da semana 2 funcionou: Novo exame → Variações → PDF → correção → notas → retorno.
- Nenhum defeito grave aberto em `RESULTADOS.md`.

## Ferramentas

- `testsuite/validacao_v54/validate54.py`: testa criar, editar e apagar nas telas 5.4 dentro de uma
  transação desfeita no fim (não altera o banco). Resultado em 20/12/2026: 17 OK e 3 falhas (ver 10/01).
