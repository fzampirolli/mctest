"""Endpoints JSON da tela de prova 5.4: prévia, semelhança entre questões e aplicar grupo."""
import json

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_http_methods

from exam import exam_tools as T
from exam.models import Exam


def _body(request):
    try:
        return json.loads(request.body.decode('utf-8') or '{}')
    except ValueError:
        return {}


@login_required
@require_http_methods(['POST'])
def exam_preview(request, pk):
    exam = get_object_or_404(Exam, pk=pk)
    if not T.can_edit_exam(request, exam):
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    return JsonResponse(T.preview(request, exam))


@login_required
@require_http_methods(['POST'])
def exam_similarity(request, pk):
    exam = get_object_or_404(Exam, pk=pk)
    if not T.can_edit_exam(request, exam):
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    engine = 'tfidf' if _body(request).get('engine') == 'tfidf' else 'auto'
    return JsonResponse(T.similarity(request, exam, engine))


@login_required
@require_http_methods(['POST'])
def exam_apply_group(request, pk):
    exam = get_object_or_404(Exam, pk=pk)
    if not T.can_edit_exam(request, exam):
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    data = _body(request)
    ids = data.get('ids') if isinstance(data.get('ids'), list) else []
    return JsonResponse(T.apply_group(request, ids, data.get('group')))


def _exam_or_403(request, pk):
    exam = get_object_or_404(Exam, pk=pk)
    if not T.can_edit_exam(request, exam):
        return exam, JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    return exam, None


@login_required
@require_http_methods(['POST'])
def exam_compose(request, pk):
    """Montar por pedido: step=retrieve (busca), judge (IA em segundo plano), status, apply."""
    exam, denied = _exam_or_403(request, pk)
    if denied:
        return denied
    body = _body(request)
    step = body.get('step')
    if step == 'retrieve':
        qtype = body.get('qtype') if body.get('qtype') in ('QM', 'QT', 'VPL') else ''
        return JsonResponse(T.compose_retrieve(request, exam, body.get('slots'), qtype))
    if step == 'judge':
        return JsonResponse(T.compose_judge_start(request, exam, body.get('slots'), body.get('choice')))
    if step == 'nodes':
        return JsonResponse(T.compose_nodes())
    if step == 'status':
        return JsonResponse(T.compose_judge_status(request, exam, body.get('job')))
    if step == 'apply':
        return JsonResponse(T.compose_apply(request, exam, body.get('slots'), bool(body.get('rebuild'))))
    return JsonResponse({'ok': False, 'error': 'bad step'}, status=400)


@login_required
@require_http_methods(['GET'])
def exam_storage(request, pk):
    exam = get_object_or_404(Exam, pk=pk)
    if not T.can_edit_exam(request, exam):
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    return JsonResponse(T.storage_info(request, exam))


@login_required
@require_http_methods(['POST'])
def exam_free_variations(request, pk):
    exam = get_object_or_404(Exam, pk=pk)
    if not T.can_edit_exam(request, exam):
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    return JsonResponse(T.free_variations(request, exam))
