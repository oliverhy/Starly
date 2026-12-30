import asyncio
import json
import unittest
from unittest import mock

from pc.codex_client import CodexAppServerClient
from pc.starly_bridge import BridgeServer

THREAD = '01900000-1111-7222-8333-123456789abc'


class GoalTests(unittest.IsolatedAsyncioTestCase):
    def client(self, status='active'):
        client = CodexAppServerClient()
        current = {'threadId': THREAD, 'objective': 'existing', 'status': status,
                   'tokensUsed': 42, 'tokenBudget': 100, 'updatedAt': 100}
        client.request = mock.AsyncMock(side_effect=[{'goal': current}, {'goal': current}])
        return client

    async def test_pause_preserves_objective_budget_and_usage(self):
        client = self.client()
        with mock.patch('pc.codex_client.read_thread_goal', return_value={'goalId': 'goal'}):
            await client.change_goal(THREAD, 'pause', expected_goal_id='goal', expected_objective='existing')
        self.assertEqual(client.request.await_args_list[1].args, ('thread/goal/set', {
            'threadId': THREAD, 'origin': 'user', 'status': 'paused'}))
        self.assertEqual([call.args[0] for call in client.request.await_args_list],
                         ['thread/goal/get', 'thread/goal/set'])

    async def test_resume_without_starting_or_resuming_a_thread(self):
        client = self.client('paused')
        with mock.patch('pc.codex_client.read_thread_goal', return_value={'goalId': 'goal'}):
            await client.change_goal(THREAD, 'resume', expected_goal_id='goal', expected_objective='existing')
        self.assertEqual(client.request.await_args_list[1].args[1]['status'], 'active')

    async def test_edit_replaces_objective_and_can_remove_budget(self):
        client = self.client('paused')
        with mock.patch('pc.codex_client.read_thread_goal', return_value={'goalId': 'goal'}):
            await client.change_goal(THREAD, 'edit', expected_goal_id='goal', expected_objective='existing',
                                     objective=' new ', token_budget=None)
        self.assertEqual(client.request.await_args_list[1].args[1], {
            'threadId': THREAD, 'origin': 'user', 'objective': 'new', 'tokenBudget': None, 'status': 'paused'})

    async def test_completed_goal_cannot_resume_but_edit_starts_paused(self):
        client = self.client('complete')
        with mock.patch('pc.codex_client.read_thread_goal', return_value={'goalId': 'goal'}):
            with self.assertRaises(ValueError):
                await client.change_goal(THREAD, 'resume', expected_goal_id='goal', expected_objective='existing')
            client = self.client('complete')
            await client.change_goal(THREAD, 'edit', expected_goal_id='goal', expected_objective='existing',
                                     objective='new', token_budget=1000)
        self.assertEqual(client.request.await_args_list[1].args[1]['status'], 'paused')

    async def test_changed_or_cleared_goal_rejected_without_write(self):
        for current in (None, {'objective': 'changed', 'status': 'active'}):
            client = self.client()
            client.request = mock.AsyncMock(return_value={'goal': current})
            with mock.patch('pc.codex_client.read_thread_goal', return_value={'goalId': 'goal'}):
                with self.assertRaises(ValueError):
                    await client.change_goal(THREAD, 'pause', expected_goal_id='goal', expected_objective='existing')
            self.assertEqual(client.request.await_count, 1)

    async def test_invalid_input_never_calls_rpc(self):
        cases = [{'objective': ''}, {'objective': 'x'*4001}, {'objective': 'ok', 'token_budget': True},
                 {'objective': 'ok', 'token_budget': 0}, {'objective': 'ok', 'token_budget': 1.5}]
        for values in cases:
            client = self.client()
            with self.assertRaises(ValueError):
                await client.change_goal(THREAD, 'edit', expected_goal_id='goal', expected_objective='existing', **values)
            client.request.assert_not_awaited()

    async def test_replayed_pause_is_idempotent(self):
        client = self.client('paused')
        with mock.patch('pc.codex_client.read_thread_goal', return_value={'goalId': 'goal'}):
            await client.change_goal(THREAD, 'pause', expected_goal_id='goal', expected_objective='existing')
        self.assertEqual(client.request.await_count, 1)

    def test_goal_timestamps_and_status_match_phone_units(self):
        value = CodexAppServerClient._normalize_api_goal(
            {'status': 'budgetLimited', 'createdAt': 1700000000, 'updatedAt': 1700000001}, 'goal')
        self.assertEqual(value['status'], 'budget_limited')
        self.assertEqual(value['updatedAt'], 1700000001000)
        value = CodexAppServerClient._normalize_api_goal(
            {'objective': 'same', 'status': 'paused', 'updatedAt': 1700000001}, 'goal',
            {'objective': 'same', 'status': 'paused', 'updatedAt': 1700000001123})
        self.assertEqual(value['updatedAt'], 1700000001123)

    async def test_bridge_responds_and_broadcasts_and_deduplicates(self):
        server = BridgeServer.__new__(BridgeServer)
        server.codex = mock.Mock()
        server.codex.change_goal = mock.AsyncMock(return_value={'goalId': 'goal', 'status': 'paused'})
        server._send_json = mock.AsyncMock()
        server._broadcast = mock.AsyncMock()
        server._send_error = mock.AsyncMock()
        message = {'type': 'codex_goal_update', 'id': 'request', 'threadId': THREAD,
                   'action': 'pause', 'goalId': 'goal', 'expectedObjective': 'existing'}
        await server._codex_goal_update(None, message, 'request')
        await server._codex_goal_update(None, message, 'request')
        self.assertEqual(server.codex.change_goal.await_count, 1)
        self.assertEqual(server._send_json.await_count, 2)
        self.assertEqual(server._broadcast.await_count, 1)
        self.assertEqual(server._broadcast.await_args.args[0]['id'], '')
        server._send_error.assert_not_awaited()

    async def test_failure_is_correlated_and_does_not_broadcast(self):
        server = BridgeServer.__new__(BridgeServer)
        server.codex = mock.Mock()
        server.codex.change_goal = mock.AsyncMock(side_effect=RuntimeError('unsupported'))
        server._send_json = mock.AsyncMock()
        server._broadcast = mock.AsyncMock()
        server._send_error = mock.AsyncMock()
        await server._codex_goal_update(None, {'action': 'pause', 'threadId': THREAD}, 'request')
        self.assertEqual(server._send_error.await_args.args[-2:], ('request', 'codex_goal_update'))
        server._broadcast.assert_not_awaited()

    def test_goal_text_is_not_logged(self):
        self.assertEqual(BridgeServer._safe_log_value({'objective': 'private', 'expectedObjective': 'private'}),
                         {'objective': '[已隐藏]', 'expectedObjective': '[已隐藏]'})


if __name__ == '__main__':
    unittest.main()
