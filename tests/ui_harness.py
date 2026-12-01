"""
A real Flet 0.85 Page without a window.

A fake connection stands in for the Flutter client: every update is encoded
the way the real transport encodes it (so Flet's change tracking behaves as it
does in the app), then dropped.  Used by tests/test_performance.py and
tools/bench_perf.py.  Calls that need the client to answer are stubbed.
"""
import asyncio
import concurrent.futures
import dataclasses

import msgpack

import flet as ft
from flet.controls.base_control import BaseControl
from flet.controls.context import _context_page
from flet.messaging.connection import Connection
from flet.messaging.protocol import configure_encode_object_for_msgpack
from flet.messaging.session import Session
from flet.pubsub.pubsub_hub import PubSubHub


def encode(payload):
    msgpack.packb(payload, default=configure_encode_object_for_msgpack(BaseControl))


class FakeConnection(Connection):
    def __init__(self, loop):
        super().__init__()
        self.loop = loop
        self.executor = concurrent.futures.ThreadPoolExecutor(2)
        self.pubsubhub = PubSubHub(loop=loop, executor=self.executor)
        self.page_url = "http://test"
        self.messages = 0

    def send_message(self, message):
        self.messages += 1
        encode([message.action, message.body])

    def get_upload_url(self, *args, **kwargs):
        return ""

    def oauth_authorize(self, *args, **kwargs):
        pass

    def dispose(self):
        pass


def walk(node, seen=None):
    """Yields *node* and every control below it."""
    seen = seen if seen is not None else set()
    if id(node) in seen:
        return
    seen.add(id(node))
    yield node
    if not dataclasses.is_dataclass(node):
        return
    for field in dataclasses.fields(node):
        value = getattr(node, field.name, None)
        for child in value if isinstance(value, (list, tuple)) else [value]:
            if isinstance(child, BaseControl):
                yield from walk(child, seen)


def count_controls(node) -> int:
    return sum(1 for _ in walk(node))


def run_page(scenario):
    """Runs ``async def scenario(session, page)`` against a fresh headless page."""
    async def _noop_invoke(self, *args, **kwargs):
        return None

    original = BaseControl._invoke_method
    BaseControl._invoke_method = _noop_invoke

    async def _main():
        session = Session(FakeConnection(asyncio.get_running_loop()))
        page = session.page
        _context_page.set(page)
        encode(session.get_page_patch())
        session.start_updates_scheduler()
        await scenario(session, page)

    try:
        asyncio.run(_main())
    finally:
        BaseControl._invoke_method = original
