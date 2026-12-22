"""How a ``/v1/messages`` stream ends, and what it leaves behind.

Every way out must close the upstream stream, write the cost row and free
the key's open-call place (review r0 #8, r1 #4 and #9): a client that leaves
mid-stream (a real cancellation, driven through ASGI), an upstream that closes
early, and a response Starlette never starts iterating.
"""

import asyncio
import gc
import json

import pytest

from apis.app_api.v1 import stream_cap

from .conftest import API_KEY, KEY, SONNET, fixture_frames, make_app, wait_for_rows

BODY = json.dumps(
    {"model": SONNET, "max_tokens": 64, "stream": True, "messages": [{"role": "user", "content": "hi"}]}
).encode()
SCOPE = {
    "type": "http",
    "asgi": {"version": "3.0"},  # spec_version 2.0: Starlette watches for http.disconnect
    "http_version": "1.1",
    "method": "POST",
    "scheme": "http",
    "path": "/v1/messages",
    "raw_path": b"/v1/messages",
    "query_string": b"",
    "root_path": "",
    "headers": [(b"x-api-key", API_KEY.encode()), (b"content-type", b"application/json")],
    "client": ("127.0.0.1", 5000),
    "server": ("test", 80),
}


@pytest.mark.asyncio
async def test_client_disconnect_mid_stream_closes_upstream_and_writes_an_estimated_row(gw):
    # Upstream sends message_start and three content frames, then goes silent
    # forever: only the client leaving can end this stream.
    gw.upstream.chunks = fixture_frames()
    gw.upstream.hang_after = 4
    sent: list = []
    got_content = asyncio.Event()
    request_sent = False

    async def receive():
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": BODY, "more_body": False}
        await got_content.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if message["type"] == "http.response.body" and b"content_block_delta" in message.get("body", b""):
            got_content.set()

    await asyncio.wait_for(make_app()(dict(SCOPE), receive, send), timeout=5)

    assert sent[0]["status"] == 200
    [row] = await wait_for_rows(gw)
    assert gw.upstream.closed == [True]
    # No message_delta arrived, so the output count is an estimate, and the
    # row says so; the input it already cost is real.
    assert row.model_extra["usageEstimated"] == {"outputTokens": "streamed_delta_count"}
    assert row.token_usage.input_tokens == 657
    assert row.token_usage.output_tokens == 2  # two content_block_delta frames streamed
    assert stream_cap.get_stream_cap().open_for(KEY.key_id) == 0


@pytest.mark.asyncio
async def test_upstream_closing_early_still_closes_costs_and_frees(gw):
    frames = fixture_frames()
    gw.upstream.chunks = frames[:6]  # message_start + some content, no message_delta
    body = bytearray()
    done = asyncio.Event()

    async def receive():
        await done.wait()
        return {"type": "http.disconnect"}

    first = True

    async def receive_first():
        nonlocal first
        if first:
            first = False
            return {"type": "http.request", "body": BODY, "more_body": False}
        return await receive()

    async def send(message):
        if message["type"] == "http.response.body":
            body.extend(message.get("body", b""))
            if not message.get("more_body", False):
                done.set()

    await asyncio.wait_for(make_app()(dict(SCOPE), receive_first, send), timeout=5)
    assert bytes(body) == b"".join(frames[:6])
    [row] = await wait_for_rows(gw)
    assert "usageEstimated" in row.model_extra
    assert gw.upstream.closed == [True]
    assert stream_cap.get_stream_cap().open_for(KEY.key_id) == 0


@pytest.mark.asyncio
async def test_a_response_never_iterated_still_frees_its_place_and_costs(gw):
    gw.upstream.chunks = fixture_frames()
    first = True

    async def receive():
        nonlocal first
        if first:
            first = False
            return {"type": "http.request", "body": BODY, "more_body": False}
        await asyncio.sleep(3600)

    async def send(message):
        # The client is gone before the response starts.
        if message["type"] == "http.response.start":
            raise OSError("client went away")

    with pytest.raises(Exception):
        await asyncio.wait_for(make_app()(dict(SCOPE), receive, send), timeout=5)
    gc.collect()
    [row] = await wait_for_rows(gw)  # the pump started eagerly and finished the read
    assert gw.upstream.closed == [True]
    assert row.token_usage.output_tokens == 111
    for _ in range(50):
        gc.collect()
        if stream_cap.get_stream_cap().open_for(KEY.key_id) == 0:
            break
        await asyncio.sleep(0.01)
    assert stream_cap.get_stream_cap().open_for(KEY.key_id) == 0


def test_a_dropped_body_iterator_releases_its_place():
    """``bind`` alone: a generator collected without ever running gives its place back."""
    cap = stream_cap.StreamCap(limit=1)
    release = cap.acquire("k")

    async def body():
        yield b""

    gen = body()
    stream_cap.bind(gen, release)
    assert cap.open_for("k") == 1
    del gen
    gc.collect()
    assert cap.open_for("k") == 0
