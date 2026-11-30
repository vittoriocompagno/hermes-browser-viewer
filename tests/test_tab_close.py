import asyncio
import unittest

from bv_server import Hub


class CloseTabTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hub = Hub('test', 'http://127.0.0.1:1')
        self.hub._add_tab('agent', 'https://agent/', '')
        self.hub._add_tab('existing', 'https://existing/', '')

    async def asyncTearDown(self):
        await self.hub.close()

    async def test_existing_tab_closable_after_reconnect_and_last_protected(self):
        calls = []
        async def call(method, **params):
            calls.append((method, params))
            return {'success': True}
        self.hub.call = call
        self.assertTrue(all(t['closable'] for t in self.hub.tabs_msg(object())['tabs']))
        self.assertTrue(await self.hub.close_viewer_tab(object(), 'agent'))
        self.assertFalse(await self.hub.close_viewer_tab(object(), 'agent'))
        self.assertFalse(await self.hub.close_viewer_tab(object(), 'existing'))
        self.assertFalse(await self.hub.close_viewer_tab(object(), 'unknown'))
        self.assertEqual(calls, [('Target.closeTarget', {'targetId': 'agent'})])
        await self.hub._event('Target.targetDestroyed', {'targetId': 'agent'}, None)
        self.assertFalse(self.hub.tabs_msg(object())['tabs'][0]['closable'])

    async def test_simultaneous_close_requests_preserve_last(self):
        calls = []
        async def call(method, **params):
            calls.append(params['targetId'])
            await asyncio.sleep(.01)
            return {'success': True}
        self.hub.call = call
        results = await asyncio.gather(self.hub.close_viewer_tab(object(), 'agent'),
                                       self.hub.close_viewer_tab(object(), 'existing'))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(len(calls), 1)

    async def test_failed_close_releases_reservation(self):
        async def call(method, **params):
            return {'success': False}
        self.hub.call = call
        self.assertFalse(await self.hub.close_viewer_tab(object(), 'agent'))
        self.assertNotIn('agent', self.hub.closing_tabs)
        self.assertTrue(all(t['closable'] for t in self.hub.tabs_msg(object())['tabs']))
