import logging
import time
import traceback

logger = logging.getLogger('api.errors')


class RequestErrorLoggerMiddleware:
    """
    Logs every API request that returns 4xx or 5xx, including
    the full request body and response details. Paste the output
    to Claude for debugging.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        start = time.time()

        # Read body before the view consumes it
        try:
            body = request.body.decode('utf-8')[:2000]
        except Exception:
            body = '<unreadable>'

        response = self.get_response(request)

        duration_ms = int((time.time() - start) * 1000)
        status = response.status_code

        if status >= 400:
            try:
                resp_body = response.content.decode('utf-8')[:2000]
            except Exception:
                resp_body = '<unreadable>'

            logger.error(
                '\n'
                '=== API ERROR ===\n'
                f'  {request.method} {request.get_full_path()} → {status} ({duration_ms}ms)\n'
                f'  User      : {getattr(request, "user", "anonymous")}\n'
                f'  Auth      : {request.META.get("HTTP_AUTHORIZATION", "none")[:40]}\n'
                f'  Body      : {body}\n'
                f'  Response  : {resp_body}\n'
                '================='
            )

        return response

    def process_exception(self, request, exception):
        """Catch unhandled exceptions (500s that haven't been turned into responses yet)."""
        try:
            body = request.body.decode('utf-8')[:2000]
        except Exception:
            body = '<unreadable>'

        logger.error(
            '\n'
            '=== UNHANDLED EXCEPTION ===\n'
            f'  {request.method} {request.get_full_path()}\n'
            f'  User : {getattr(request, "user", "anonymous")}\n'
            f'  Body : {body}\n'
            f'  Error: {exception}\n'
            f'{traceback.format_exc()}'
            '==========================='
        )
        return None  # Let Django's default 500 handler take over
