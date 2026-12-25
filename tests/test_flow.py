"""All transport and notebook calls are synthetic. No login or billing."""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/ispace-notebooklm/scripts"))
import lectures as lec
import import_notebook as nb


def lesson(i):
    return dict(id=i, title="测试课: 第%d节" % i, course_id=7, type="lesson",
                data={"lesson_start": f"2025-01-{i:02d}", "lesson_resource_id": i})


def reply(data):
    return SimpleNamespace(status_code=200, json=lambda: data)


class Flow(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def test_har(self):
        path = self.dir / "fixture.har"
        entries = [{"request": {"url": url + "/api/course/7/coursewares?page=1"}}
                   for url in ("https://example.org", lec.LMS)]
        path.write_text(json.dumps({"log": {"entries": entries}}))
        self.assertEqual(lec.discover(path), "7")
        with self.assertRaises(ValueError):
            lec.discover(path, "8")
        for host in ("example.org", "http://v-ispace.xjtu.edu.cn", "https://v-ispace.xjtu.edu.cn.evil.invalid"):
            with self.assertRaises(ValueError):
                lec.checked(host, "v-ispace.xjtu.edu.cn")

    def test_pages(self):
        s = Mock()
        s.get.side_effect = [reply(dict(activities=[lesson(i)], total=2, pages=2)) for i in (2, 1)]
        self.assertEqual([x["id"] for x in lec.catalog(s, "7")], [1, 2])
        s.get.side_effect = [reply(dict(activities=[lesson(1)], total=2, pages=2)) for _ in range(2)]
        with self.assertRaises(ValueError):
            lec.catalog(s, "7")

    def test_submit_resume_and_render(self):
        path = self.dir / ".1.task"
        args = (None, lesson(1), "INSTRUCTOR", "https://example.invalid", {}, path)
        link = "https://test.oss-cn-beijing.aliyuncs.com/result"
        final = {"output": {"task_status": "SUCCEEDED", "results": [{"transcription_url": link}]}}
        text = {"transcripts": [{"sentences": [{"begin_time": 0, "text": "A"},
                                                {"begin_time": 60200, "text": "B"}]}]}
        with patch.object(lec, "media", return_value="https://example.invalid/lecture"), \
             patch.object(lec.requests, "post", return_value=reply({"output": {"task_id": "abc"}})) as post, \
             patch.object(lec, "get_json", side_effect=[TimeoutError, final, text]):
            with self.assertRaises(TimeoutError):
                lec.transcribe(*args)
            self.assertEqual(lec.transcribe(*args), "[00:00] A\n\n[01:00] B")
            self.assertEqual(post.call_count, 1)
            path.write_text("PENDING")
            with self.assertRaises(ValueError):
                lec.transcribe(*args)
            self.assertEqual(post.call_count, 1)

    def test_file_selection(self):
        for f in ["01 数学.txt", "002 A [7].txt", "links.txt", "cookie.txt", "03.wav"]:
            (self.dir / f).write_text("demo", encoding="utf-8")
        self.assertEqual(len(nb.select(self.dir, "txt")), 2)
        self.assertEqual(len(nb.select(self.dir, "audio")), 1)
        (self.dir / "04 extra.txt").write_text("Cookie: demo")
        with self.assertRaises(ValueError):
            nb.select(self.dir, "txt")
        (self.dir / "04 extra.txt").write_text("_ga=foo; _analytics=bar; sess=demo")
        with self.assertRaises(ValueError):
            nb.select(self.dir, "txt")
        uid = "00000000-0000-4000-8000-000000000001"
        for domain in ("notebook.google.com", "notebooklm.google.com"):
            self.assertEqual(nb.notebook_id(f"https://{domain}/notebook/{uid}?x=1"), uid)

    def test_existing_file(self):
        x = lesson(1)
        dest = lec.target(self.dir / "7", 1, x)
        dest.parent.mkdir()
        dest.write_text("title\n\nalready transcribed")
        with patch.object(lec, "catalog", return_value=[x]), patch.object(lec, "config", return_value=("", {})), \
             patch.object(lec, "discover", return_value="7"), patch.object(lec, "school"), \
             patch.object(lec, "transcribe") as trans, \
             patch.object(sys, "argv", ["test", "run", "--har", "x", "--cookie", "y", "--out", str(self.dir)]):
            lec.main()
            dest.write_text("only a long header")
            with self.assertRaises(ValueError):
                lec.main()
            trans.assert_not_called()

    def test_upload(self):
        class Sources:
            def __init__(self):
                self.items = []

            async def list(self, book, strict):
                return self.items.copy()

            async def add_file(self, book, p, **kw):
                source = SimpleNamespace(title=kw["title"], is_ready=True)
                self.items.append(source)
                return source

        client = SimpleNamespace(sources=Sources())
        for _ in range(2):
            asyncio.run(nb.sync(client, "test", [Path("01 A.txt")]))
        self.assertEqual(len(client.sources.items), 1)
        client.sources.items[0].is_ready = False
        with self.assertRaises(ValueError):
            asyncio.run(nb.sync(client, "test", [Path("01 A.txt")]))


if __name__ == "__main__":
    unittest.main()
