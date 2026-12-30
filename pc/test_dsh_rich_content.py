from __future__ import annotations

import json
import queue
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from pc.codex_client import _item_content, _utf16_length
from pc.starly_bridge import BridgeConfig, BridgeServer


class RichContentMetadataTests(unittest.TestCase):
    def test_web_reference_links_are_clickable_without_showing_their_definition(self):
        from pc.codex_client import _extract_inline_content

        text, images, resources = _extract_inline_content(
            "🧭 [打开报告][ report ] 和 [主页][]\n\n"
            '[Report]: <https://example.invalid/report?x=1> "报告"\n'
            "[主页]: https://example.invalid\n\n"
            "```md\n[原样][report]\n[report]: https://example.invalid/fenced\n```")
        self.assertIn("🧭 打开报告 和 主页", text)
        self.assertIn("[原样][report]", text)
        self.assertNotIn("[Report]:", text)
        self.assertEqual(images, [])
        self.assertEqual([r["url"] for r in resources],
                         ["https://example.invalid/report?x=1", "https://example.invalid"])
        self.assertEqual(resources[0]["inlineRanges"][0]["start"], 3)  # UTF-16, including emoji

    def test_balanced_link_and_bare_url_keep_inline_ranges(self) -> None:
        _, text, _, resources = _item_content({"type": "agentMessage",
            "text": "[文档](https://example.com/page_(test)) 和 https://example.com/plain。"})
        self.assertEqual(text, "文档 和 https://example.com/plain。")
        self.assertEqual([resource["url"] for resource in resources],
                         ["https://example.com/page_(test)", "https://example.com/plain"])
        self.assertTrue(all(resource["inlineRanges"] for resource in resources))

    def test_removed_image_and_large_file_get_safe_reason_cards(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.png"
            large = Path(directory) / "large.bin"
            with large.open("wb") as handle:
                handle.truncate(6 * 1024 * 1024 + 1)
            _, text, images, resources = _item_content({"type": "agentMessage",
                "text": f"![截图](<{missing}>) [文件](<{large}>)"})
            server = BridgeServer(BridgeConfig(token="synthetic-test-token"), queue.Queue())
            phone = server._phone_thread_detail({"id": "synthetic", "messages": [{
                "id": "message", "text": text, "images": images, "resources": resources,
            }]})
            cards = phone["messages"][0]["resources"]
            self.assertEqual([card["unavailableReason"] for card in cards], ["missing", "tooLarge"])
            self.assertTrue(all(not card["downloadable"] for card in cards))
            self.assertNotIn(str(directory), json.dumps(phone, ensure_ascii=False))

    def test_inline_positions_keep_legacy_text_and_use_utf16_offsets(self) -> None:
        role, text, images, resources = _item_content({
            "type": "agentMessage",
            "text": "🧪 开头 [查看](https://example.com/a) 后 ![预览](https://example.com/p.png) 结束",
        })
        self.assertEqual((role, text), ("assistant", "🧪 开头 查看 后 预览 结束"))
        self.assertEqual(images, ["https://example.com/p.png"])
        link = next(resource for resource in resources if resource.get("url", "").endswith("/a"))
        image = next(resource for resource in resources if resource.get("url", "").endswith("/p.png"))
        self.assertEqual(link["inlineRanges"], [{"start": _utf16_length("🧪 开头 "),
                                                  "length": 2, "kind": "link"}])
        self.assertEqual(image["inlineRanges"], [{"start": _utf16_length("🧪 开头 查看 后 "),
                                                   "length": 2, "kind": "image", "imageIndex": 0}])

    def test_repeated_links_keep_both_positions_without_extra_cards(self) -> None:
        _, text, _, resources = _item_content({"type": "agentMessage",
            "text": "[第一](https://example.com/a) 然后 [第二](https://example.com/a)"})
        self.assertEqual(text, "第一 然后 第二")
        self.assertEqual(len(resources), 1)
        self.assertEqual([item["start"] for item in resources[0]["inlineRanges"]], [0, 6])

    def test_combined_assistant_content_offsets_resources_after_emoji(self) -> None:
        _, text, images, resources = _item_content({
            "type": "agentMessage", "text": "前文 🧪",
            "content": [{"type": "text", "text":
                         "[链接](https://example.com/next) ![图](https://example.com/a.png)"}],
        })
        self.assertEqual(text, "前文 🧪\n链接 图")
        self.assertEqual(images, ["https://example.com/a.png"])
        link = next(resource for resource in resources if resource["url"].endswith("/next"))
        image = next(resource for resource in resources if resource["url"].endswith("/a.png"))
        self.assertEqual(link["inlineRanges"][0]["start"], _utf16_length("前文 🧪\n"))
        self.assertEqual(image["inlineRanges"][0]["start"], _utf16_length("前文 🧪\n链接 "))
        self.assertEqual(image["inlineRanges"][0]["imageIndex"], 0)

    def test_inline_local_image_does_not_disclose_its_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "sample.png"
            Image.new("RGB", (8, 8), "#336699").save(image)
            _, text, images, resources = _item_content({"type": "agentMessage",
                "text": f"前文 ![截图](<{image}>) 后文"})
            server = BridgeServer(BridgeConfig(token="synthetic-test-token"), queue.Queue())
            phone = server._phone_thread_detail({"id": "synthetic", "messages": [{
                "id": "message", "role": "assistant", "text": text,
                "images": images, "resources": resources,
            }]})
            message = phone["messages"][0]
            resource = message["resources"][0]
            self.assertNotIn(str(image), json.dumps(phone, ensure_ascii=False))
            self.assertNotIn("localPath", resource)
            self.assertTrue(resource["resourceId"])
            self.assertEqual(resource["inlineRanges"][0]["imageIndex"], 0)

    def test_existing_direct_image_is_not_mistaken_for_inline_image(self) -> None:
        _, text, images, resources = _item_content({"type": "userMessage", "content": [
            {"type": "image", "url": "https://example.com/direct.png"},
            {"type": "text", "text": "![内嵌](https://example.com/inline.png)"},
        ]})
        self.assertEqual(text, "内嵌")
        self.assertEqual(images, ["https://example.com/direct.png", "https://example.com/inline.png"])
        self.assertEqual(resources[0]["inlineRanges"][0]["imageIndex"], 1)

    def test_repeated_direct_and_inline_image_keeps_the_inline_occurrence(self) -> None:
        url = "https://example.com/image.png"
        _, _, images, resources = _item_content({"type": "userMessage", "content": [
            {"type": "image", "url": url},
            {"type": "text", "text": f"![内嵌]({url})"},
        ]})
        self.assertEqual(images, [url, url])
        self.assertEqual(resources[0]["inlineRanges"][0]["imageIndex"], 1)

    def test_invalid_inline_range_is_discarded(self) -> None:
        server = BridgeServer(BridgeConfig(token="synthetic-test-token"), queue.Queue())
        phone = server._phone_thread_detail({"id": "synthetic", "messages": [{
            "id": "message", "role": "assistant", "text": "短文", "images": [],
            "resources": [{"kind": "web", "url": "https://example.com/",
                           "inlineRanges": [{"start": 9, "length": 1, "kind": "link"}]}],
        }]})
        self.assertNotIn("inlineRanges", phone["messages"][0]["resources"][0])


if __name__ == "__main__":
    unittest.main()
