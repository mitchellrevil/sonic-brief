"""Opt-in staging measurements of Cosmos response charges before API headers.

No identifiers, queries or document bodies are recorded. Missing response
charges remain unmeasured; they are never converted into zero-cost operations.
"""

from contextvars import ContextVar
from dataclasses import dataclass
import math
import os


@dataclass
class RequestDatabaseCost:
    ru: float = 0
    charged_responses: int = 0


_request_cost: ContextVar[RequestDatabaseCost | None] = ContextVar('request_database_cost', default=None)


def cost_diagnostics_enabled():
    return (os.getenv('ENVIRONMENT', '').lower() == 'staging'
            and os.getenv('SONIC_BASELINE_COST_ENABLED', '').lower() == 'true')


def collect_database_cost(response):
    cost = _request_cost.get()
    if cost is None:
        return
    value = response.http_response.headers.get('x-ms-request-charge')
    if value is None:
        return
    try:
        ru = float(value)
    except (ValueError, TypeError):
        return
    if math.isfinite(ru) and ru >= 0:
        cost.ru += ru
        cost.charged_responses += 1


class DatabaseCostMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        cost = RequestDatabaseCost()
        token = _request_cost.set(cost)
        async def send_with_cost(message):
            if message['type'] == 'http.response.start' and cost.charged_responses:
                headers = list(message.get('headers', []))
                streaming = any(k.lower() == b'content-type' and b'text/event-stream' in v for k,v in headers)
                if not streaming:
                    headers.extend([(b'x-sonic-cosmos-ru', str(round(cost.ru, 6)).encode()),
                                    (b'x-sonic-cosmos-charged-responses', str(cost.charged_responses).encode())])
                    message = {**message, 'headers': headers}
            await send(message)
        try:
            await self.app(scope, receive, send_with_cost)
        finally:
            _request_cost.reset(token)
