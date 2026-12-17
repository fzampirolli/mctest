"""Como citar o MCTest: a citação preferida (a mesma do CITATION.cff), num só lugar.

Usada nos e-mails ao professor, no rodapé das provas e no PDF de retorno ao estudante.
Ao trocar a citação preferida, atualize também CITATION.cff e main/templates/cite_mctest.html.
"""

DOI = '10.1002/cae.70132'
DOI_URL = 'https://doi.org/' + DOI
SCHOLAR_URL = 'https://scholar.google.com/citations?user=9jboxEoAAAAJ'
GITHUB_URL = 'https://github.com/fzampirolli/mctest'

ISBN = '978-65-00-79086-3'
BOOK_URL = 'https://fzampirolli.github.io/publications/2023-mctest-livro/'

# O livro vem primeiro; depois o artigo mais recente.
BOOK_ABNT = ('ZAMPIROLLI, F. A. MCTest: como criar e corrigir exames parametrizados automaticamente. '
             '1. ed. Santo André, SP: Edição do Autor, 2023. ISBN ' + ISBN + '.')
BOOK_APA = ('Zampirolli, F. A. (2023). MCTest: Como criar e corrigir exames parametrizados automaticamente '
            '(1st ed.). Edição do Autor. ISBN ' + ISBN + '. ' + BOOK_URL)

# O artigo (periódico internacional) é citado só em APA, também nos textos em português
REF_APA = ('Zampirolli, F. A., Teubl, F., Pisani, P. H., & Paiares e Silva, T. A. (2026). '
           'Intelligent Feedback for Individualized Introductory Programming Exercises. '
           'Computer Applications in Engineering Education, 34(1), e70132. ' + DOI_URL)


def email_footer(is_en=False):
    """Parágrafo final dos e-mails ao professor."""
    if is_en:
        return ('\n--\nUsed MCTest in research, a thesis or a teaching report? We would appreciate it if you cited:\n' + BOOK_APA + '\n' + REF_APA +
                '\nOther publications: ' + SCHOLAR_URL + '\n')
    return ('\n--\nUsou o MCTest em pesquisa, numa dissertação ou num relato de ensino? Agradecemos se citar:\n' + BOOK_ABNT + '\n' + REF_APA +
            '\nOutras publicações: ' + SCHOLAR_URL + '\n')


def latex_short():
    """Trecho curto para o rodapé da prova (só o livro): precisa caber na MESMA linha (sem caracteres especiais do LaTeX)."""
    return 'para citar: ISBN ' + ISBN


def latex_long():
    """Referência completa para o fim do PDF de retorno ao estudante (sem caracteres especiais do LaTeX)."""
    return 'para citar: ' + BOOK_ABNT + ' ' + REF_APA.replace('&', 'e')
