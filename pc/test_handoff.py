import asyncio
import unittest
from unittest import mock

from pc.codex_client import CodexAppServerClient
from pc.codex_client import _item_content, _rollout_user_message
from pc.codex_queue import CodexQueueItem
from pc.starly_bridge import BridgeServer, configure_codex_composer, CODEX_COMPOSER_SETTINGS_SCRIPT


class WriterHandoffTests(unittest.IsolatedAsyncioTestCase):
    async def test_nested_picker_and_localized_permission_triggers(self):
        self.assertIn("$kind -in @('model','effort','speed')", CODEX_COMPOSER_SETTINGS_SCRIPT)
        self.assertIn('$depth -lt 3', CODEX_COMPOSER_SETTINGS_SCRIPT)
        self.assertIn('Matches $element.Current.Name $triggers $true', CODEX_COMPOSER_SETTINGS_SCRIPT)
        self.assertIn("'完全访问','默认权限','自动审批','只读'", CODEX_COMPOSER_SETTINGS_SCRIPT)

    async def test_unavailable_read_only_never_becomes_full_access(self):
        response = mock.Mock(returncode=4, stdout='SETTING_FAILED|option:permission', stderr='')
        with mock.patch('pc.starly_bridge.subprocess.run', return_value=response):
            ok, reason = configure_codex_composer('', '', 'readOnly', '')
        self.assertFalse(ok)
        self.assertIn('未发送指令，也未提高权限', reason)

    async def test_process_shutdown_serializes_with_restart(self):
        client = CodexAppServerClient()
        closing, finish = asyncio.Event(), asyncio.Event()
        class Process:
            returncode = None
            stdin = mock.Mock()
            async def wait(self):
                closing.set()
                await finish.wait()
                self.returncode = 0
        client.process = Process()
        task = asyncio.create_task(client.stop())
        await closing.wait()
        self.assertTrue(client.start_lock.locked())
        finish.set()
        await task
        self.assertFalse(client.start_lock.locked())

    async def test_internal_page_context_is_not_a_visible_user_message(self):
        marker = '<external_codex_apps_open_page>{"page_id":null}</external_codex_apps_open_page>'
        self.assertEqual(_rollout_user_message({'content': [{'type': 'input_text', 'text': marker}]}),
                         ('', [], []))
        self.assertEqual(_item_content({'type': 'userMessage',
                         'content': [{'type': 'text', 'text': marker}]})[1], '')
        self.assertEqual(_item_content({'type': 'userMessage',
                         'content': [{'type': 'text', 'text': 'explain ' + marker}]})[1],
                         'explain ' + marker)

    def client(self):
        client = CodexAppServerClient()
        client.owned_threads = {'phone-thread'}
        client.subscribed_threads = {'phone-thread'}
        client.thread_status['phone-thread'] = 'idle'
        client.request = mock.AsyncMock(return_value={
            'thread': {'id': 'phone-thread', 'status': {'type': 'idle'}}})
        client.stop = mock.AsyncMock()
        return client

    async def test_completed_writer_unsubscribes_then_releases_process(self):
        client = self.client()
        with mock.patch('pc.codex_client.read_thread_goal', return_value={}):
            self.assertTrue(await client.release_idle_writers())
        self.assertEqual([call.args[0] for call in client.request.await_args_list],
                         ['thread/read', 'thread/unsubscribe'])
        client.stop.assert_awaited_once()

    async def test_other_running_owned_turn_is_never_stopped(self):
        client = self.client()
        client.owned_threads.add('busy')
        client.thread_status['busy'] = 'active'
        with mock.patch('pc.codex_client.read_thread_goal', return_value={}):
            self.assertFalse(await client.release_idle_writers())
        client.stop.assert_not_awaited()

    async def test_active_goal_prevents_idle_recycle(self):
        client = self.client()
        with mock.patch('pc.codex_client.read_thread_goal', return_value={'status': 'active'}):
            self.assertFalse(await client.release_idle_writers())
        client.stop.assert_not_awaited()

    async def test_native_active_status_prevents_recycle(self):
        client = self.client()
        client.request.return_value = {'thread': {'status': {'type': 'active'}}}
        with mock.patch('pc.codex_client.read_thread_goal', return_value={}):
            self.assertFalse(await client.release_idle_writers())
        client.stop.assert_not_awaited()

    async def test_pending_request_and_approval_prevent_recycle(self):
        client = self.client()
        for field in ('pending', 'approval_requests'):
            setattr(client, field, {1: object()})
            self.assertFalse(await client.release_idle_writers())
            setattr(client, field, {})
        client.stop.assert_not_awaited()

    async def test_writer_operation_serializes_handoff_with_send(self):
        client = self.client()
        async with client.writer_operation_lock:
            task = asyncio.create_task(client.release_idle_writers())
            await asyncio.sleep(0)
            client.stop.assert_not_awaited()
        with mock.patch('pc.codex_client.read_thread_goal', return_value={}):
            await task
        client.stop.assert_awaited_once()

    async def test_matching_settings_do_not_reopen_model_or_permission_menus(self):
        server = BridgeServer.__new__(BridgeServer)
        server.codex = object()
        server._send_to_codex_desktop = mock.Mock(return_value=(True, 'sent'))
        item = CodexQueueItem(queue_id='test', thread_id='thread', text='test',
                             model='gpt-6.1-sol', effort='medium',
                             permission_mode='fullAccess', delivery_mode='desktop')
        before = {'title': 'Test', 'model': item.model, 'effort': item.effort,
                  'permissionMode': item.permission_mode, 'serviceTier': ''}
        self.assertTrue((await server._send_codex_queue_item_to_desktop(item, before))[0])
        self.assertEqual(server._send_to_codex_desktop.call_args.args[-4:], ('', '', '', ''))
        with mock.patch('pc.starly_bridge.subprocess.run') as run:
            self.assertTrue(configure_codex_composer('', '', '', '')[0])
        run.assert_not_called()

    async def test_explicit_setting_changes_are_not_ignored(self):
        server = BridgeServer.__new__(BridgeServer)
        server.codex = object()
        server._send_to_codex_desktop = mock.Mock(return_value=(False, 'not configured'))
        item = CodexQueueItem(queue_id='test', thread_id='thread', text='test',
                             model='gpt-6-astra', effort='high', permission_mode='readOnly')
        self.assertFalse((await server._send_codex_queue_item_to_desktop(item, {
            'title': 'Test', 'model': 'gpt-6.1-sol', 'effort': 'medium',
            'permissionMode': 'fullAccess'}))[0])
        self.assertEqual(server._send_to_codex_desktop.call_args.args[-4:],
                         ('gpt-6-astra', 'high', 'readOnly', ''))


if __name__ == '__main__':
    unittest.main()
