"""Como citar o MCTest: a citação preferida (a mesma do CITATION.cff), num só lugar.

Usada nos e-mails ao professor, no rodapé das provas e no PDF de retorno ao estudante.
Ao trocar a citação preferida, atualize também CITATION.cff e main/templates/cite_mctest.html.
"""

DOI = '10.1002/cae.70132'
DOI_URL = 'https://doi.org/' + DOI
SCHOLAR_URL = 'https://scholar.google.com/citations?user=9jboxEoAAAAJ'
GITHUB_URL = 'https://github.com/fzampirolli/mctest'

# ABNT (NBR 6023)
REF_ABNT = ('ZAMPIROLLI, F. A.; TEUBL, F.; PISANI, P. H.; PAIARES E SILVA, T. A. '
            'Intelligent Feedback for Individualized Introductory Programming Exercises. '
            'Computer Applications in Engineering Education, v. 34, n. 1, e70132, 2026. '
            'DOI: ' + DOI + '.')

# APA, para os textos em inglês
REF_APA = ('Zampirolli, F. A., Teubl, F., Pisani, P. H., & Paiares e Silva, T. A. (2026). '
           'Intelligent Feedback for Individualized Introductory Programming Exercises. '
           'Computer Applications in Engineering Education, 34(1), e70132. ' + DOI_URL)


def email_footer(is_en=False):
    """Parágrafo final dos e-mails ao professor."""
    if is_en:
        return ('\n--\nUsing MCTest in research or teaching reports? Please cite:\n' + REF_APA +
                '\nOther publications: ' + SCHOLAR_URL + '\n')
    return ('\n--\nUsa o MCTest em pesquisa ou em relatos de ensino? Por favor, cite:\n' + REF_ABNT +
            '\nOutras publicações: ' + SCHOLAR_URL + '\n')


def latex_short():
    """Trecho curto para o rodapé da prova: precisa caber na MESMA linha (sem caracteres especiais do LaTeX)."""
    return 'para citar: doi:' + DOI


def latex_long():
    """Referência completa para o fim do PDF de retorno ao estudante (sem caracteres especiais do LaTeX)."""
    return 'para citar: ' + REF_ABNT
