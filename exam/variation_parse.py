"""
Leitura das variações gravadas (VariationExam.variation).

O Criar-Variações (exam/views.py) grava o dict da variação como texto (str(dict)):
só strings, números, listas e dicts. Antes isso era lido de volta com eval(), que
executaria qualquer código que estivesse no texto. ast.literal_eval só aceita
literais: o mesmo resultado para o que o MCTest grava, sem executar nada.

Copyright (C) 2026 Francisco de Assis Zampirolli (UFABC) - AGPL-3.0-or-later
"""
import ast


class VariationParseError(ValueError):
    pass


def load_variation(text):
    """dict da variação a partir do texto gravado no banco (ou o próprio dict)."""
    if isinstance(text, dict):
        return text
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError) as e:
        raise VariationParseError('variação gravada inválida (não é um literal Python): %s' % e) from e
