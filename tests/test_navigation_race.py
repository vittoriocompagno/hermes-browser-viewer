import asyncio
import unittest
from unittest import mock

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

import bv_server


class NavigationRace(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hub = bv_server.Hub('test', 'http://127.0.0.1:1')
        for tid in ('A', 'B'):
            self.hub._add_tab(tid, 'https://example.com', tid)
            st = bv_server.Stream(self.hub, tid)
            st.sid, st.level = 'sid-' + tid, 'med'
            self.hub.streams[tid] = st
        self.hub.active = 'A'
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0
        self.token = 'secret'
        self.fired = []
        async def call(method, sid=None, **kwargs):
            if method == 'Page.navigateToHistoryEntry':
                self.fired.append((method, sid, kwargs))
                return {}
            self.calls += 1
            self.started.set()
            await self.release.wait()
            return {'currentIndex': 1, 'entries': [{'id': 10}, {'id': 11}]}
        async def fire(method, sid=None, **kwargs):
            self.fired.append((method, sid, kwargs))
        self.hub.call, self.hub.fire = call, fire
        app = web.Application()
        app['token_fn'] = lambda: self.token
        app['cookie_name'] = 'test'
        app['seen'] = 0
        app.router.add_get('/ws', bv_server.ws_handler)
        self.server = TestServer(app)
        await self.server.start_server()
        self.session = aiohttp.ClientSession()
        self.patches = [mock.patch.object(bv_server, 'get_hub', return_value=self.hub),
                        mock.patch.object(bv_server.bv_core, 'load_instances', return_value={'test': {}})]
        for patch in self.patches:
            patch.start()
        self.ws = await self.session.ws_connect(self.server.make_url('/ws?i=test'), headers={'X-BV-Token': 'secret'})
        await self.ws.receive_json()
        await self.ws.receive_json()

    async def asyncTearDown(self):
        self.release.set()
        await self.ws.close()
        await self.session.close()
        await self.server.close()
        for patch in self.patches:
            patch.stop()
        if self.hub._close_timer:
            self.hub._close_timer.cancel()
        await self.hub.http.close()

    async def test_pending_navigation_does_not_block_view_or_input(self):
        await self.ws.send_json({'t': 'back', 'tab': 'A'})
        await asyncio.wait_for(self.started.wait(), 1)
        await self.ws.send_json({'t': 'view', 'mode': 'single', 'tab': 'B'})
        await self.ws.send_json({'t': 'text', 'tab': 'B', 'text': 'hello'})
        async def wait_input():
            while not self.fired:
                await asyncio.sleep(.01)
        await asyncio.wait_for(wait_input(), .5)
        self.assertEqual(self.fired, [('Input.insertText', 'sid-B', {'text': 'hello'})])
        self.release.set()
        await asyncio.sleep(.1)
        self.assertEqual(len(self.fired), 1)

    async def test_tab_change_cancels_queued_commands(self):
        await self.ws.send_json({'t': 'back', 'tab': 'A'})
        await asyncio.wait_for(self.started.wait(), 1)
        await self.ws.send_json({'t': 'back', 'tab': 'A'})
        await self.ws.send_json({'t': 'view', 'mode': 'single', 'tab': 'B'})
        await self.ws.send_json({'t': 'text', 'tab': 'B', 'text': 'marker'})
        for _ in range(100):
            if self.fired:
                break
            await asyncio.sleep(.01)
        self.release.set()
        await asyncio.sleep(.1)
        self.assertEqual(self.fired, [('Input.insertText', 'sid-B', {'text': 'marker'})])
        self.assertEqual(self.calls, 1)

    async def test_same_tab_pin_update_does_not_cancel_navigation(self):
        await self.ws.send_json({'t': 'back', 'tab': 'A'})
        await asyncio.wait_for(self.started.wait(), 1)
        await self.ws.send_json({'t': 'view', 'mode': 'single', 'tab': 'A'})
        self.release.set()
        for _ in range(100):
            if len(self.fired) == 2:
                break
            await asyncio.sleep(.01)
        self.assertIn(('Page.navigateToHistoryEntry', 'sid-A', {'entryId': 10}), self.fired)

    async def test_consecutive_navigation_commands_are_processed_in_order(self):
        index = 2
        entries = [{'id': 10}, {'id': 11}, {'id': 12}]
        async def call(method, sid=None, **kwargs):
            nonlocal index
            if method == 'Page.getNavigationHistory':
                return {'currentIndex': index, 'entries': entries}
            if method == 'Page.navigateToHistoryEntry':
                await asyncio.sleep(.05)
                index = next(i for i, e in enumerate(entries) if e['id'] == kwargs['entryId'])
                self.fired.append(kwargs['entryId'])
                return {}
            raise AssertionError(method)
        self.hub.call = call
        await self.ws.send_json({'t': 'back', 'tab': 'A'})
        await self.ws.send_json({'t': 'back', 'tab': 'A'})
        for _ in range(100):
            if len(self.fired) == 2:
                break
            await asyncio.sleep(.01)
        self.assertEqual(self.fired, [11, 10])

    async def test_involuntary_tab_round_trip_cancels_old_navigation(self):
        await self.ws.send_json({'t': 'back', 'tab': 'A'})
        await asyncio.wait_for(self.started.wait(), 1)
        self.hub.active = 'B'
        for c in self.hub.clients:
            c.note_main()
        self.hub.active = 'A'
        for c in self.hub.clients:
            c.note_main()
        self.release.set()
        await asyncio.sleep(.1)
        self.assertEqual(self.fired, [])

    async def test_actions_wait_for_pending_navigation(self):
        await self.ws.send_json({'t': 'back', 'tab': 'A'})
        await asyncio.wait_for(self.started.wait(), 1)
        await self.ws.send_json({'t': 'reload', 'tab': 'A'})
        await self.ws.send_json({'t': 'text', 'tab': 'A', 'text': 'after'})
        await asyncio.sleep(.05)
        self.assertEqual(self.fired, [])
        self.release.set()
        for _ in range(100):
            if len(self.fired) == 3:
                break
            await asyncio.sleep(.01)
        self.assertEqual([x[0] for x in self.fired],
                         ['Page.navigateToHistoryEntry', 'Page.reload', 'Input.insertText'])

    async def test_queue_overflow_reports_rejection(self):
        await self.ws.send_json({'t': 'back', 'tab': 'A'})
        await asyncio.wait_for(self.started.wait(), 1)
        for _ in range(33):
            await self.ws.send_json({'t': 'back', 'tab': 'A'})
        message = await asyncio.wait_for(self.ws.receive_json(), 1)
        self.assertEqual(message['t'], 'err')
        self.assertIn('queue full', message['u'])

    async def test_poll_flood_is_bounded_and_input_remains_responsive(self):
        await self.ws.send_json({'t': 'history', 'tab': 'A'})
        await asyncio.wait_for(self.started.wait(), 1)
        for _ in range(100):
            await self.ws.send_json({'t': 'history', 'tab': 'A'})
        await self.ws.send_json({'t': 'text', 'tab': 'A', 'text': 'ok'})
        for _ in range(100):
            if self.fired:
                break
            await asyncio.sleep(.01)
        self.assertEqual(self.calls, 1)
        self.assertEqual(self.fired, [('Input.insertText', 'sid-A', {'text': 'ok'})])

    async def test_revoked_token_prevents_delayed_navigation(self):
        await self.ws.send_json({'t': 'back', 'tab': 'A'})
        await asyncio.wait_for(self.started.wait(), 1)
        self.token = 'revoked'
        self.release.set()
        await asyncio.sleep(.1)
        self.assertEqual(self.fired, [])

    async def test_timeout_frees_poll_slot(self):
        await self.ws.send_json({'t': 'history', 'tab': 'A'})
        await asyncio.wait_for(self.started.wait(), 1)
        await asyncio.sleep(2.2)
        await self.ws.send_json({'t': 'history', 'tab': 'A'})
        for _ in range(100):
            if self.calls == 2:
                break
            await asyncio.sleep(.01)
        self.assertEqual(self.calls, 2)
