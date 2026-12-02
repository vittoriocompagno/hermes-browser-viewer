import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import bv_server


class ContextSecurityTests(unittest.IsolatedAsyncioTestCase):
    async def test_open_does_not_wait_for_stalled_create_target(self):
        hub = object.__new__(bv_server.Hub)
        hub.streams = {'tab': SimpleNamespace(sid='sid', mode='cast')}
        async def call(method, sid=None, **kwargs):
            if method == 'Page.getFrameTree':
                return {'frameTree': {'frame': {'id': 'frame'}}}
            if method == 'Page.createIsolatedWorld':
                return {'executionContextId': 1}
            if method == 'Runtime.evaluate':
                return {'result': {'value': 'https://example.com/'}}
            await asyncio.sleep(10)
        hub.call = call
        c = SimpleNamespace(view='single', main_tid=lambda: 'tab', _main_at=0)
        await asyncio.wait_for(hub.handle_input(c, {'t': 'context_open', 'tab': 'tab', 'url': 'https://example.com/'}), 1.5)

    async def test_queued_view_change_invalidates_pending_open(self):
        hub = object.__new__(bv_server.Hub)
        st = SimpleNamespace(sid='sid', mode='cast')
        hub.streams = {'tab': st}
        hub.tabs = {'tab': {}}
        hub.active = 'tab'
        hub.clients = set()
        hub.closed = False
        hub._close_timer = None
        hub.dirty = asyncio.Event()
        hub.tabs_msg = lambda: {'t': 'tabs'}
        hub.replay = lambda c: None
        entered, release = asyncio.Event(), asyncio.Event()
        actions = []
        async def call(method, sid=None, **kwargs):
            if method == 'Page.getFrameTree':
                entered.set()
                await release.wait()
                return {'frameTree': {'frame': {'id': 'frame'}}}
            if method == 'Page.createIsolatedWorld':
                return {'executionContextId': 1}
            if method == 'Runtime.evaluate':
                return {'result': {'value': 'https://example.com/'}}
            if method == 'Target.createTarget':
                actions.append(kwargs['url'])
        hub.call = call
        app = web.Application()
        app['token_fn'] = lambda: 'secret'
        app['cookie_name'] = 'cookie'
        app['seen'] = 0
        app.router.add_get('/ws', bv_server.ws_handler)
        with mock.patch.object(bv_server.bv_core, 'load_instances', return_value={'test': {}}), \
             mock.patch.object(bv_server, 'get_hub', new=mock.AsyncMock(return_value=hub)):
            async with TestClient(TestServer(app)) as client:
                ws = await client.ws_connect('/ws?i=test', headers={'X-BV-Token': 'secret'})
                await ws.receive_json()
                await ws.receive_json()
                await ws.send_json({'t': 'context_open', 'tab': 'tab', 'x': 1, 'y': 1, 'url': 'https://example.com/'})
                await asyncio.wait_for(entered.wait(), 1)
                await ws.send_json({'t': 'view', 'mode': 'mosaic'})
                await asyncio.sleep(.05)
                release.set()
                await asyncio.sleep(.1)
                self.assertEqual(actions, [])
                self.assertEqual(next(iter(hub.clients)).view, 'mosaic')
                await ws.close()
                if hub._close_timer:
                    hub._close_timer.cancel()
