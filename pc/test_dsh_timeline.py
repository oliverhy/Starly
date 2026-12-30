from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from pc.codex_client import CodexAppServerClient, _has_history_text, activity_details, read_rollout_thread_detail
from pc.starly_bridge import BridgeServer


class TimelineTurnMetadataTests(unittest.TestCase):
    def test_native_turn_keeps_item_order_and_public_message_phases(self) -> None:
        client = CodexAppServerClient()
        detail = client._normalize_thread_detail({
            "id": "thread", "turns": [{
                "id": "turn", "status": "completed", "startedAt": 100, "completedAt": 108,
                "items": [
                    {"type": "userMessage", "id": "user", "content": [{"type": "text", "text": "run"}]},
                    {"type": "agentMessage", "id": "comment", "text": "checking", "phase": "commentary"},
                    {"type": "commandExecution", "id": "cmd", "status": "completed", "exitCode": 0},
                    {"type": "agentMessage", "id": "final", "text": "done", "phase": "final_answer"},
                    {"type": "agentMessage", "id": "other", "text": "note", "phase": "unrecognized"},
                ],
            }],
        })
        expected = [
            ("user", "", 100), ("assistant", "commentary", 108), ("activity", "", 100),
            ("assistant", "final_answer", 108), ("assistant", "", 108),
        ]
        self.assertEqual([(item["role"], item.get("phase", ""), item["timestamp"]) for item in
                          detail["messages"]], expected)
        self.assertNotEqual(BridgeServer._message_signature(detail["messages"][1]),
                            BridgeServer._message_signature({**detail["messages"][1], "phase": "final_answer"}))

    def read_records(self, records: list[dict[str, object]], before: str = "",
                     limit: int = 100, *, text_history: bool = False) -> dict[str, object]:
        thread_id = "01900000-1111-7222-8333-00000000009a"
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            session_dir = home / "sessions" / "2026"
            session_dir.mkdir(parents=True)
            path = session_dir / f"rollout-test-{thread_id}.jsonl"
            path.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"CODEX_HOME": directory}), \
                    mock.patch("pc.codex_client.rollout_writer_active", return_value=True):
                result = read_rollout_thread_detail(thread_id, before_message_id=before, limit=limit,
                                                    text_history=text_history)
                self.assertIsNotNone(result)
                return result or {}

    @staticmethod
    def record(second: int, kind: str, **payload: object) -> dict[str, object]:
        return {"timestamp": f"2026-07-15T01:00:{second:02d}Z",
                "type": "event_msg" if kind.startswith("task_") or kind == "turn_aborted" else "response_item",
                "payload": {"type": kind, **payload}}

    def test_completed_and_active_turns_are_not_conflated(self) -> None:
        result = self.read_records([
            self.record(1, "task_started", turn_id="done-turn"),
            self.record(2, "function_call", call_id="one", name="shell", arguments="secret command"),
            self.record(3, "function_call_output", call_id="one", output="secret output"),
            self.record(4, "task_complete", turn_id="done-turn"),
            self.record(5, "task_started", turn_id="live-turn"),
            self.record(6, "function_call", call_id="two", name="shell", arguments="another secret"),
        ])
        items = [item for item in result["messages"] if item.get("role") == "activity"]
        self.assertEqual([(item["turnId"], item["turnState"]) for item in items],
                         [("done-turn", "completed"), ("live-turn", "active")])
        rendered = json.dumps(items)
        self.assertNotIn("secret command", rendered)
        self.assertNotIn("secret output", rendered)
        self.assertNotIn("another secret", rendered)

    def test_paged_reply_and_prompt_share_the_real_rollout_turn(self) -> None:
        def message(second, item_id, role, text, **kwargs):
            return self.record(second, "message", id=item_id, role=role,
                               content=[{"type": "output_text" if role == "assistant" else "input_text",
                                         "text": text}], **kwargs)
        records = [
            self.record(1, "task_started", turn_id="first-turn"),
            message(2, "u1", "user", "first prompt"),
            self.record(3, "agent_message", message="checking", turn_id="first-turn", phase="commentary"),
            message(4, "c1", "assistant", "checking"),
            self.record(5, "item_completed", turn_id="first-turn",
                        item={"type": "CommandExecution", "id": "failed-one", "exit_code": 2,
                              "duration_ms": 87, "aggregated_output": "sample-secret"}),
            message(6, "r1", "assistant", "first result", phase="final_answer"),
            self.record(7, "task_complete", turn_id="first-turn"),
            self.record(8, "task_started", turn_id="second-turn"),
            message(9, "u2", "user", "second prompt"),
            message(10, "r2", "assistant", "second progress", phase="commentary"),
        ]
        latest = self.read_records(records, limit=3)
        self.assertEqual([(m["id"], m["turnId"], m["turnState"]) for m in latest["messages"]],
                         [("r1", "first-turn", "completed"), ("u2", "second-turn", "active"),
                          ("r2", "second-turn", "active")])
        earlier = self.read_records(records, before="r1", limit=3)
        self.assertEqual([m["turnId"] for m in earlier["messages"]], ["first-turn"] * 3)
        self.assertEqual([m["id"] for m in earlier["messages"]][:2], ["u1", "c1"])
        self.assertEqual(earlier["messages"][1]["phase"], "commentary")
        activity = earlier["messages"][2]
        self.assertEqual(activity["activityDetailVersion"], 1)
        detail = activity_details.get(earlier["id"], "first-turn", activity["id"])
        self.assertEqual((detail["durationMs"], detail["exitCode"]), (87, 2))
        self.assertNotIn("sample-secret", json.dumps(detail))

    def test_older_history_counts_fifteen_bodies_across_tool_heavy_turns(self) -> None:
        records = []
        for index in range(10):
            turn = f"turn-{index}"
            records += [
                self.record(1, "task_started", turn_id=turn),
                self.record(2, "message", id=f"user-{index}", role="user",
                            content=[{"type": "input_text", "text": "问题"}]),
                self.record(3, "agent_message", message="过程说明", turn_id=turn, phase="commentary"),
                self.record(4, "message", id=f"process-{index}", role="assistant",
                            content=[{"type": "output_text", "text": "过程说明"}]),
                *(self.record(5 + action, "item_completed", turn_id=turn,
                              item={"type": "CommandExecution", "id": f"cmd-{index}-{action}",
                                    "exit_code": 2 if action == 0 else 0}) for action in range(5)),
                self.record(10, "message", id=f"attachment-{index}", role="assistant",
                            content=[{"type": "output_text", "text": "![🖼截图](https://example.invalid/test.png)"}]),
                self.record(11, "message", id=f"reply-{index}", role="assistant", phase="final_answer",
                            content=[{"type": "output_text", "text": "回复"}]),
                self.record(12, "task_complete", turn_id=turn),
            ]
        records.extend([self.record(1, "task_started", turn_id="new-turn"),
                        self.record(2, "message", id="cursor", role="user",
                                    content=[{"type": "input_text", "text": "最近消息"}])])
        current = self.read_records(records, limit=15)
        self.assertEqual(len(current["messages"]), 15, "legacy clients retain their raw-row budget")
        latest = self.read_records(records, limit=15, text_history=True)
        self.assertEqual(sum(_has_history_text(m) for m in latest["messages"]), 15)
        self.assertGreater(len(latest["messages"]), 50, "folded execution context is not part of the body quota")
        self.assertEqual(latest["historyCursor"], "rollout:user-3")
        previous = self.read_records(records, before="user-3", limit=15, text_history=True)
        self.assertEqual(sum(_has_history_text(m) for m in previous["messages"]), 6)
        self.assertEqual([m["id"] for m in previous["messages"] + latest["messages"]],
                         [m["id"] for m in self.read_records(records)["messages"]])
        raw = self.read_records(records, before="cursor")
        first = self.read_records(records, before="cursor", limit=15, text_history=True)
        self.assertEqual(sum(_has_history_text(m) for m in first["messages"]), 15)
        self.assertGreater(len(first["messages"]), 60)
        self.assertTrue(first["hasMoreBefore"])
        self.assertEqual(first["historyCursor"], "rollout:reply-2")
        older = self.read_records(records, before="reply-2", limit=15, text_history=True)
        self.assertEqual(sum(_has_history_text(m) for m in older["messages"]), 5)
        self.assertFalse(older["hasMoreBefore"])
        self.assertEqual([m["id"] for m in older["messages"] + first["messages"]],
                         [m["id"] for m in raw["messages"]])
        one = self.read_records(records, before="reply-9", limit=1, text_history=True)
        self.assertEqual(one["messages"][0]["id"], "user-9", "paired commentary cannot consume the only slot")
        self.assertEqual(one["messages"][1]["phase"], "commentary")
        self.assertEqual({m["turnId"] for m in one["messages"]}, {"turn-9"})

    def test_recent_preview_separates_leading_and_internal_omissions(self) -> None:
        for commands, body, has_older, repair in ((64, True, False, False), (65, True, False, True),
                                                  (65, False, True, False), (64, False, False, False)):
            with self.subTest(commands=commands, body=body):
                records = [self.record(1, "task_started", turn_id="task")]
                if body:
                    records.append(self.record(2, "message", id="body", role="user",
                                               content=[{"type": "input_text", "text": "正文"}]))
                records.extend(self.record(3, "item_completed", turn_id="task",
                                           item={"type": "CommandExecution", "id": f"command-{i}"})
                               for i in range(commands))
                records.append(self.record(4, "task_complete", turn_id="task"))
                result = self.read_records(records, limit=15, text_history=True)
                self.assertEqual(len(result["messages"]), 64 + int(body))
                self.assertEqual(bool(result["contextCursor"]), repair)
                self.assertEqual(result["hasMoreBefore"], has_older)
                self.assertEqual(bool(result["historyCursor"]), has_older)

    def test_recent_tool_only_tail_cannot_use_up_the_opening_window(self) -> None:
        records = [self.record(1, "task_started", turn_id="task")]
        records.extend(self.record(2, "message", id=f"body-{i}", role="user",
                                   content=[{"type": "input_text", "text": f"消息{i}"}]) for i in range(20))
        records.extend(self.record(3, "item_completed", turn_id="task",
                                   item={"type": "CommandExecution", "id": f"command-{i}"}) for i in range(260))
        # Some legacy commentary is classified only once the event is paired.
        for i in range(80):
            records.extend([
                self.record(4, "agent_message", message=f"过程{i}", turn_id="task", phase="commentary"),
                self.record(5, "message", id=f"comment-{i}", role="assistant",
                            content=[{"type": "output_text", "text": f"过程{i}"}]),
            ])
        records.append(self.record(6, "task_complete", turn_id="task"))
        latest = self.read_records(records, limit=15, text_history=True)
        ids = [m["id"] for m in latest["messages"] if _has_history_text(m)]
        self.assertEqual(ids, [f"body-{i}" for i in range(5, 20)])
        self.assertLessEqual(len(latest["messages"]), 15 + 64, "excess execution and process rows are bounded")
        self.assertEqual(latest["historyCursor"], "rollout:body-5")
        older = self.read_records(records, before="body-5", limit=15, text_history=True)
        self.assertEqual([m["id"] for m in older["messages"]], [f"body-{i}" for i in range(5)])
        self.assertFalse(older["hasMoreBefore"])
        cursor = latest["contextCursor"]
        anchor = cursor.removeprefix("rollout:")
        interval = latest["messages"][[m["id"] for m in latest["messages"]].index(anchor):]
        for _ in range(5):
            chunk = self.read_records(records, before=cursor.removeprefix("rollout:"), limit=15, text_history=True)
            interval = chunk["messages"] + interval
            if not chunk["historyCursor"] or interval[0]["id"] == "body-5":
                break
            cursor = chunk["historyCursor"]
        self.assertEqual(len({row["id"] for row in interval}), 15 + 260 + 80)
        self.assertEqual(len(interval), 355)
        self.assertEqual(interval[0]["id"], "body-5")

    def test_native_text_history_uses_an_exclusive_cursor_even_at_transport_limit(self) -> None:
        messages = [{"id": f"m{i}", "role": "activity" if i % 2 else "user", "text": "内容"}
                    for i in range(40)]
        detail = {"messages": messages + [{"id": "cursor", "role": "user", "text": "最近消息"}]}
        native = CodexAppServerClient._page_thread_detail
        page = native(detail, "cursor", 15, text_history=True)
        self.assertEqual(len(page["messages"]), 30)
        self.assertEqual(page["historyCursor"], "native:m10")
        self.assertEqual(len(native(detail, "cursor", 15)["messages"]), 15)
        recent = native(detail, "", 15, text_history=True)
        self.assertEqual(sum(_has_history_text(m) for m in recent["messages"]), 15)
        self.assertEqual(recent["historyCursor"], "native:m12")
        with mock.patch("pc.codex_client.TEXT_HISTORY_ROW_LIMIT", 4):
            first = native(detail, "cursor", 15, text_history=True)
            second = native(detail, first["historyCursor"].split(":", 1)[1], 15, text_history=True)
        self.assertEqual(first["historyCursor"], "native:m36")
        self.assertEqual(second["messages"] + first["messages"], messages[-8:])
        with mock.patch("pc.codex_client.TEXT_HISTORY_BYTE_LIMIT", 1):
            first = native(detail, "cursor", 15, text_history=True)
            self.assertEqual(first["messages"], messages[-1:], "one large row can still advance the cursor")
            self.assertEqual(first["historyCursor"], "native:m39")
        stale = native(detail, "missing", 15, text_history=True)
        self.assertTrue(stale["historyCursorStale"])
        self.assertEqual(stale["messages"], [])

    def test_recent_merge_cuts_again_and_anchors_in_the_matching_source(self) -> None:
        def body(i: int, prefix: str = "persisted") -> dict:
            return {"id": f"{prefix}-{i}", "role": "user", "text": f"消息{i}", "timestamp": i,
                    "turnId": f"turn-{i}"}

        local = {"messages": [body(i) for i in range(1, 16)],
                 "hasMoreBefore": True, "historyCursor": "rollout:persisted-1"}
        native = {"messages": [body(15), body(16, "native")]}
        merged = CodexAppServerClient._merge_native_timeline(native, local)
        page = CodexAppServerClient._page_recent_merged_thread(merged, local, 15)
        self.assertEqual([m["id"] for m in page["messages"]],
                         [f"persisted-{i}" for i in range(2, 16)] + ["native-16"])
        self.assertEqual(page["historyCursor"], "rollout:persisted-2")
        self.assertTrue(page["hasMoreBefore"])
        ahead = {"messages": [body(i, "native") for i in range(16, 31)]}
        merged = CodexAppServerClient._merge_native_timeline(ahead, local)
        page = CodexAppServerClient._page_recent_merged_thread(merged, local, 15)
        self.assertEqual(page["historyCursor"], "native:native-16")
        self.assertEqual(len(page["messages"]), 15)

    def test_turn_start_timestamp_does_not_move_new_operations_before_their_anchor(self) -> None:
        rows = [{"id": str(i), "role": "activity", "turnId": "t", "timestamp": 100 + i}
                for i in range(5)]
        local = {"messages": rows[:3]}
        # Native tools use the turn start time, not their individual wall clocks.
        native = {"messages": [dict(row, timestamp=100) for row in rows]}
        merged = CodexAppServerClient._merge_native_timeline(native, local)
        self.assertEqual([row["id"] for row in merged["messages"]], ["0", "1", "2", "3", "4"])

    def test_all_sparse_page_overlaps_preserve_turn_order_on_replay(self) -> None:
        roles = ("user", "assistant", "activity", "activity", "assistant", "activity", "activity", "assistant")
        rows = [{"id": str(i), "role": role, "turnId": "one", "timestamp": 100 + i,
                 "text": "same" if role == "activity" else f"body-{i}"} for i, role in enumerate(roles)]
        merge = CodexAppServerClient._merge_native_timeline
        for mask in range(1, 1 << len(rows), 2):
            saved = {"messages": [row for i, row in enumerate(rows) if mask & (1 << i)],
                     "hasMoreBefore": True, "historyCursor": "rollout:0"}
            live = {"messages": [dict(row, timestamp=100, id=f"live-{i}", aliases=[row["id"]])
                                 if mask & (1 << i) and i % 2 else dict(row, timestamp=100)
                                 for i, row in enumerate(rows)]}
            page = merge(live, saved)
            self.assertEqual([item["id"] for item in page["messages"]], [row["id"] for row in rows], mask)
            self.assertEqual(page["historyCursor"], "rollout:0")
            self.assertEqual(merge(live, page)["messages"], page["messages"], mask)
            self.assertFalse(any("aliases" in row for row in rows))

    def test_alias_anchors_keep_commands_before_reply_and_do_not_duplicate(self) -> None:
        local = {"messages": [{"id": "start", "timestamp": 80}, {"id": "saved", "timestamp": 100}]}
        native = {"messages": [{"id": "start"}, {"id": "cmd", "timestamp": 100},
                               {"id": "native", "aliases": ["saved", "older"], "timestamp": 100},
                               {"id": "older", "timestamp": 100}]}
        merged = CodexAppServerClient._merge_native_timeline(native, local)
        self.assertEqual([r["id"] for r in merged["messages"]], ["start", "cmd", "saved"])
        self.assertEqual(set(merged["messages"][-1]["aliases"]), {"native", "older"})
        self.assertNotIn("aliases", local["messages"][-1])

    def test_stream_snapshot_does_not_erase_a_newer_prefix_or_demote_a_completed_turn(self):
        saved = {"role": "assistant", "id": "reply", "text": "检查", "turnId": "one",
                 "turnState": "active", "timestamp": 100}
        live = {**saved, "text": "检查完成", "phase": "final_answer", "turnState": "completed"}
        for first, second in ((saved, live), (live, saved)):
            merged = CodexAppServerClient._merge_native_timeline({"messages": [first]}, {"messages": [second]})
            self.assertEqual(merged["messages"], [live])
        self.assertEqual(saved["text"], "检查")
        for change in ({"turnId": "other"}, {"text": "不相关"}, {"images": ["image"]}):
            merged = CodexAppServerClient._merge_native_timeline({"messages": [{**live, **change}]},
                                                                 {"messages": [saved]})
            self.assertEqual(merged["messages"][0]["text"], "检查")

    def test_stream_continues_in_the_same_row_after_alias_merge(self) -> None:
        client = CodexAppServerClient()
        row = {"id": "disk", "aliases": ["live"], "turnId": "turn", "role": "assistant",
               "timestamp": 100, "text": "检查", "phase": "commentary"}
        detail = {"id": "t", "activeTurnId": "turn", "messages": [row]}
        client.native_details["t"] = detail
        params = {"threadId": "t", "turnId": "turn", "itemId": "live"}
        client.consume_native_event("item/agentMessage/delta", {**params, "delta": "完成"})
        self.assertEqual([(m["id"], m["text"]) for m in detail["messages"]], [("disk", "检查完成")])
        client.consume_native_event("item/completed", {**params, "item": {
            "type": "agentMessage", "id": "live", "text": "检查完成。"}})
        self.assertEqual(len(detail["messages"]), 1)
        saved = detail["messages"][0]
        self.assertEqual((saved["id"], saved["aliases"], saved["timestamp"], saved["text"]),
                         ("disk", ["live"], 100, "检查完成。"))

    def test_recent_native_gap_survives_merge_while_the_rollout_is_behind(self) -> None:
        client = CodexAppServerClient
        messages = [{"id": "body", "role": "user", "text": "正文", "timestamp": 1}]
        messages.extend({"id": f"cmd-{i}", "role": "activity", "text": "运行", "timestamp": 2+i}
                        for i in range(100))
        native = client._page_thread_detail({"messages": messages}, "", 15, text_history=True)
        for written, expected in ((0, "native:cmd-36"), (20, "native:cmd-36"),
                                  (65, "rollout:cmd-36"), (100, "rollout:cmd-36")):
            with self.subTest(written=written):
                local = client._page_thread_detail({"messages": messages[:1+written]}, "", 15, text_history=True)
                local["contextCursor"] = local["contextCursor"].replace("native:", "rollout:")
                merged = client._merge_native_timeline(native, local)
                result = client._page_recent_merged_thread(merged, local, 15)
                self.assertEqual(result["contextCursor"], expected)
                source, _, cursor = result["contextCursor"].partition(":")
                full = messages if source == "native" else messages[:1+written]
                gap = client._page_thread_detail({"messages": full}, cursor, 15, text_history=True)
                ids = [r["id"] for r in gap["messages"] + result["messages"][1:]]
                self.assertEqual(ids, [m["id"] for m in messages])

    def test_active_nested_commands_replace_wrapper_with_real_results(self) -> None:
        metadata = {"turn_id": "active-turn"}
        records = [
            self.record(1, "task_started", turn_id="active-turn"),
            self.record(2, "agent_message", message="先检查界面", turn_id="active-turn",
                        phase="commentary"),
            self.record(3, "custom_tool_call", call_id="outer-exec", name="exec",
                        input="tools.exec_command(private-input)",
                        internal_chat_message_metadata_passthrough=metadata),
            self.record(4, "item_started", turn_id="active-turn",
                        item={"type": "CommandExecution", "id": "cmd-a", "status": "inProgress"}),
            self.record(5, "item_completed", turn_id="active-turn",
                        item={"type": "CommandExecution", "id": "cmd-a", "exit_code": 0}),
            self.record(6, "item_completed", turn_id="active-turn",
                        item={"type": "CommandExecution", "id": "cmd-b", "exit_code": 1}),
            self.record(7, "custom_tool_call_output", call_id="outer-exec", output="private-output",
                        internal_chat_message_metadata_passthrough=metadata),
            self.record(8, "agent_message", message="继续下一步", turn_id="active-turn",
                        phase="commentary"),
            self.record(9, "function_call", call_id="running", name="exec_command",
                        arguments="private-running", internal_chat_message_metadata_passthrough=metadata),
        ]
        result = self.read_records(records)
        messages = result["messages"]
        self.assertEqual(result["timelineVersion"], 4)
        self.assertEqual(result["activities"], [])
        self.assertEqual([m["text"] for m in messages],
                         ["先检查界面", "已运行命令", "命令执行失败", "继续下一步", "正在运行命令"])
        self.assertEqual([m.get("activityStatus") for m in messages if m["role"] == "activity"],
                         ["completed", "failed", "running"])
        self.assertNotIn("private-", json.dumps(messages))
        self.assertFalse(messages[1].get("aliases"))  # separate commands inside the same wrapper survive
        old_id = messages[2]["aliases"][0]
        self.assertTrue(old_id.startswith("activity-command-"))
        old_page = self.read_records(records, before=old_id)
        self.assertFalse(old_page["historyCursorStale"])
        self.assertEqual([m["text"] for m in old_page["messages"]], ["先检查界面"])

    def test_wrapper_does_not_remove_a_different_command_started_earlier(self) -> None:
        old_started_ms = int(datetime.fromisoformat("2026-07-15T01:00:02Z").timestamp() * 1000)
        result = self.read_records([
            self.record(1, "task_started", turn_id="turn"),
            self.record(3, "function_call", call_id="legacy-shell", name="shell", arguments="secret"),
            self.record(4, "item_completed", turn_id="turn", started_at_ms=old_started_ms,
                        item={"type": "CommandExecution", "id": "other-command", "status": "failed"}),
            self.record(5, "function_call_output", call_id="legacy-shell", output="secret"),
            self.record(6, "task_complete", turn_id="turn"),
        ])
        self.assertEqual([m["activityStatus"] for m in result["messages"]], ["completed", "failed"])
        self.assertTrue(result["messages"][0]["id"].startswith("activity-command-"))
        self.assertFalse(result["messages"][1].get("aliases"))

    def test_simultaneously_open_output_spans_do_not_guess_command_identity(self) -> None:
        result = self.read_records([
            self.record(1, "task_started", turn_id="turn"),
            self.record(2, "custom_tool_call", call_id="parallel-a", name="exec",
                        input="tools.exec_command(a)"),
            self.record(3, "custom_tool_call", call_id="parallel-b", name="exec",
                        input="tools.exec_command(b)"),
            self.record(4, "item_completed", turn_id="turn",
                        item={"type": "CommandExecution", "id": "structured", "status": "completed"}),
            self.record(5, "custom_tool_call_output", call_id="parallel-a"),
            self.record(6, "custom_tool_call_output", call_id="parallel-b"),
        ])
        self.assertEqual(len(result["messages"]), 3)
        self.assertTrue(all(not m.get("aliases") for m in result["messages"]))

    def test_interrupted_turn_is_not_completed(self) -> None:
        result = self.read_records([
            self.record(1, "task_started", turn_id="stopped-turn"),
            self.record(2, "function_call", call_id="one", name="shell", arguments="private"),
            self.record(3, "turn_aborted", turn_id="stopped-turn"),
        ])
        item = result["messages"][0]
        self.assertEqual((item["turnId"], item["turnState"]), ("stopped-turn", "interrupted"))
        self.assertNotEqual(item["activityStatus"], "completed")

    def test_unidentified_turn_stays_unidentified(self) -> None:
        result = self.read_records([
            self.record(1, "function_call", call_id="one", name="shell", arguments="private"),
        ])
        item = result["messages"][0]
        self.assertEqual(item["turnId"], "")
        self.assertNotIn("turnState", item)

    def test_turn_boundary_changes_are_pushed_for_text_and_activities(self) -> None:
        item = {"id": "a", "role": "activity", "text": "已运行命令", "turnId": "t", "turnState": "active"}
        changed = {**item, "turnState": "completed"}
        self.assertNotEqual(BridgeServer._message_signature(item), BridgeServer._message_signature(changed))
        text = {"id": "m", "role": "assistant", "text": "hello", "turnId": "a"}
        self.assertNotEqual(BridgeServer._message_signature(text),
                            BridgeServer._message_signature({**text, "turnId": "b"}))
        self.assertEqual(BridgeServer._message_signature(text),
                         BridgeServer._message_signature({**text, "timestamp": 100}))

    def test_structured_items_are_ordered_and_tool_secrets_are_not_included(self) -> None:
        result = self.read_records([
            self.record(1, "task_started", turn_id="turn"),
            self.record(2, "item_started", turn_id="turn",
                        item={"type": "CommandExecution", "id": "cmd", "command": "private-command"}),
            self.record(3, "item_completed", turn_id="turn",
                        item={"type": "CommandExecution", "id": "cmd", "exit_code": 2,
                              "aggregated_output": "private-output"}),
            self.record(4, "item_completed", turn_id="turn",
                        item={"type": "FileChange", "id": "file",
                              "changes": {r"C:\secret-folder\app.py": {"diff": "private-diff"}}}),
            self.record(5, "web_search_end", turn_id="turn", query="private-query"),
            self.record(6, "item_completed", turn_id="turn",
                        item={"type": "Reasoning", "id": "reason", "summary_text": ["公开摘要"],
                              "raw_content": ["private-reasoning"]}),
            self.record(7, "task_complete", turn_id="turn"),
        ])
        activities = [item for item in result["messages"] if item["role"] == "activity"]
        self.assertEqual([item["activityKind"] for item in activities], ["command", "file", "web", "reasoning"])
        self.assertEqual(activities[0]["activityStatus"], "failed")
        self.assertEqual(activities[0]["activityDetail"], "退出码：2")
        self.assertEqual(activities[1]["activityDetail"], "app.py")
        self.assertEqual(activities[3]["activityDetail"], "公开摘要")
        serialized = json.dumps(activities, ensure_ascii=False)
        self.assertNotIn("private-", serialized)
        self.assertNotIn("secret-folder", serialized)

    def test_native_public_plan_and_tool_completion_use_safe_inline_cards(self) -> None:
        client = CodexAppServerClient()
        event = {"threadId": "thread", "turnId": "turn"}
        client.consume_native_event("turn/plan/updated", {**event,
            "plan": [{"step": "检查任务", "status": "inProgress"}]})
        client.consume_native_event("item/started", {**event,
            "item": {"type": "mcpToolCall", "id": "mcp", "arguments": "private-args"}})
        client.consume_native_event("item/completed", {**event, "item": {
            "type": "mcpToolCall", "id": "mcp", "result": {"content": ["private-result"]}}})
        detail = client.cached_native_detail("thread")
        self.assertIsNotNone(detail)
        self.assertEqual([item["activityKind"] for item in detail["messages"]], ["plan", "tool"])
        self.assertIn("检查任务", detail["messages"][0]["activityDetail"])
        self.assertIn("1 项", detail["messages"][1]["activityDetail"])
        self.assertNotIn("private-", json.dumps(detail))


if __name__ == "__main__":
    unittest.main()
