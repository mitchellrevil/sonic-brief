import asyncio
from types import SimpleNamespace

import pytest

from app.core.database_cost import (
    DatabaseCostMiddleware, collect_database_cost, cost_diagnostics_enabled,
)


@pytest.mark.asyncio
async def test_charges_accumulate_across_parallel_queries_and_isolate_requests():
    async def app(scope, receive, send):
        async def query(charge):
            await asyncio.sleep(0)
            collect_database_cost(SimpleNamespace(http_response=SimpleNamespace(headers={'x-ms-request-charge':charge})))
        await asyncio.gather(query(str(scope['charge'])), query('2.5'))
        await send({'type':'http.response.start','status':200,'headers':[]})
    middleware = DatabaseCostMiddleware(app)
    async def request(charge):
        messages = []
        async def send(message):
            messages.append(message)
        await middleware({'type':'http','charge':charge},None,send)
        return dict(messages[0]['headers'])
    first, second = await asyncio.gather(request(1),request(5))
    assert first[b'x-sonic-cosmos-ru'] == b'3.5'
    assert second[b'x-sonic-cosmos-ru'] == b'7.5'
    assert first[b'x-sonic-cosmos-charged-responses'] == b'2'


@pytest.mark.asyncio
async def test_missing_or_invalid_charges_are_not_reported_as_zero():
    async def app(scope, receive, send):
        for value in [None,'NaN','invalid','-1']:
            headers = {} if value is None else {'x-ms-request-charge':value}
            collect_database_cost(SimpleNamespace(http_response=SimpleNamespace(headers=headers)))
        await send({'type':'http.response.start','status':200,'headers':[]})
    messages = []
    async def send(message):
        messages.append(message)
    await DatabaseCostMiddleware(app)({'type':'http'},None,send)
    assert not messages[0]['headers']


def test_cost_headers_require_explicit_staging_opt_in(monkeypatch):
    monkeypatch.setenv('SONIC_BASELINE_COST_ENABLED','true')
    monkeypatch.setenv('ENVIRONMENT','production')
    assert not cost_diagnostics_enabled()
    monkeypatch.setenv('ENVIRONMENT','staging')
    assert cost_diagnostics_enabled()
