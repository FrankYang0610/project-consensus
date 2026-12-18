"""The caller resolves the object through its normal visibility-filtered queryset."""
from concurrent.futures import ThreadPoolExecutor
from collections.abc import Mapping

from django.conf import settings
from django.views.decorators.csrf import csrf_protect
from rest_framework.response import Response

from core.rich_text import clean_html
from .services import TranslationError, Translator


@csrf_protect
def translation_response(request, *, content, tags, title=None):
    data = request.data
    language = data.get("target_language") if isinstance(data, Mapping) else None
    if not language:
        return Response({"detail": "translation.targetLanguageRequired"}, status=400)
    if not isinstance(language, str) or language not in Translator.SUPPORTED_LANGUAGES:
        return Response({"detail": "translation.unsupportedLanguage"}, status=400)
    if len(content) > settings.TRANSLATION_MAX_CHARS:
        return Response({"detail": "translation.tooLong"}, status=413)

    result = {}
    try:
        source = clean_html(content, tags)
        if title is None:
            body = Translator.translate(source, language)
        else:
            # Keep the two independent requests within one upstream timeout.
            with ThreadPoolExecutor(max_workers=2) as pool:
                headline = pool.submit(Translator.translate, title, language)
                body = Translator.translate(source, language)
                result["title"] = headline.result()
    except TranslationError:
        return Response({"detail": "translation.serviceUnavailable"}, status=502)

    result["content"] = clean_html(body, tags)
    return Response(result)
