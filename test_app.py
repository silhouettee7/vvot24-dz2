import base64
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from app import main as m


class Tests(unittest.TestCase):
    def setUp(self):
        self.jobs = {}
        self.cloud = Mock()
        for name, replacement in {
            "client": lambda _: self.cloud,
            "save": lambda job: self.jobs.update({job["id"]: job.copy()}),
            "load": lambda uid: self.jobs[uid].copy(),
            "jobs": lambda: list(self.jobs.values()),
            "cleanup": Mock(),
        }.items():
            p = patch.object(m, name, replacement)
            p.start()
            self.addCleanup(p.stop)

    def post(self, title="Лекция № 1", link="invalid-url"):
        data = urlencode(dict(title=title, link=link)).encode()
        return m.web(dict(path="/", httpMethod="POST", isBase64Encoded=True,
                          body=base64.b64encode(data)), None)

    def run_job(self):
        uid = self.cloud.send_message.call_args.kwargs["MessageBody"]
        m.worker({"messages": [{"details": {"message": {"body": uid}}}]},
                 SimpleNamespace(token={"access_token": "test"}))
        return self.jobs[uid]

    def test_required(self):
        for title, link in [(" ", "url"), ("Лекция", "")]:
            self.assertEqual(self.post(title, link)["statusCode"], 400)
        self.assertFalse(self.jobs)

    def test_invalid(self):
        self.assertEqual(self.post()["headers"]["Location"], "/jobs")
        self.assertEqual(next(iter(self.jobs.values()))["status"], m.WAIT)
        self.assertIn("некорректна", self.run_job()["error"])
        self.assertNotIn("Скачать PDF", m.web({"path": "/jobs"}, None)["body"])

    @patch.object(m, "request")
    def test_disk(self, request):
        request.return_value.json.return_value = dict(type="file", mime_type="text/plain")
        with self.assertRaisesRegex(m.JobError, "MP4"):
            m.source("https://disk.yandex.ru/i/test")
        request.side_effect = m.requests.HTTPError(response=Mock(status_code=404))
        self.post(link="https://disk.yandex.ru/i/test")
        self.assertIn("недоступен", self.run_job()["error"])

    @patch.object(m, "download", side_effect=lambda url, path: path.touch())
    @patch.object(m, "source", return_value="url")
    @patch.object(m, "extract", return_value=[])
    @patch.object(m, "recognize", return_value="Текст")
    @patch.object(m, "summarize", return_value="Определения и выводы. " * 500)
    def test_success(self, *_):
        self.post("Первая")
        self.post("Вторая <тема>")
        job = self.run_job()
        self.assertEqual(job["status"], m.DONE)
        self.assertTrue(self.cloud.put_object.call_args.kwargs["Body"].startswith(b"%PDF"))
        html = m.web({"path": "/jobs"}, None)["body"]
        self.assertLess(html.index("Вторая &lt;тема&gt;"), html.index("Первая"))
        self.assertEqual(html.count("Скачать PDF"), 1)
        self.assertEqual(m.web({"path": "/pdf/" + job["id"]}, None)["statusCode"], 302)
        self.run_job()
        self.cloud.put_object.assert_called_once()

    def test_gateway_pdf(self):
        self.post()
        uid = next(iter(self.jobs))
        event = {"path": "/pdf/{id}", "params": {"id": uid}}
        self.assertEqual(m.web(event, None)["statusCode"], 409)
        self.jobs[uid]["status"] = m.DONE
        self.cloud.generate_presigned_url.return_value = "https://storage.example/test"
        result = m.web(event, None)
        self.assertEqual(result["statusCode"], 302)
        self.assertEqual(result["headers"]["Location"], "https://storage.example/test")
        self.assertEqual(m.web({"path": "/pdf/bad"}, None)["statusCode"], 400)

    def test_timeout(self):
        self.post()
        job = next(iter(self.jobs.values()))
        job["created"] = 0
        self.cloud.get_paginator.return_value.paginate.return_value = []
        m.watchdog({}, None)
        self.assertEqual(self.jobs[job["id"]]["status"], m.FAIL)

    @patch.object(m, "request")
    def test_download_ranges(self, request):
        from contextlib import nullcontext
        responses = []
        for start, data in [(0, b"abc"), (3, b"def")]:
            response = Mock(status_code=206, headers={"Content-Range": f"bytes {start}-{start+2}/6"})
            response.iter_content.return_value = [data]
            responses.append(nullcontext(response))
        request.side_effect = responses
        with tempfile.TemporaryDirectory() as temp:
            video = Path(temp) / "lecture.mp4"
            m.download("url", video)
            self.assertEqual(video.read_bytes(), b"abcdef")
            self.assertTrue(request.call_args.kwargs["headers"]["Range"].startswith("bytes=3-"))

    def test_ffmpeg(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(subprocess.CalledProcessError):
                m.extract("missing.mp4", Path(temp))
            info = subprocess.check_output([temp + "/ffmpeg", "-encoders"], stderr=subprocess.DEVNULL)
            self.assertIn(b"libopus", info)


class SummaryTests(unittest.TestCase):
    @patch.object(m, "request")
    def test_single_chunk(self, request):
        request.return_value.json.return_value = {
            "result": {"alternatives": [{"message": {"text": "Конспект"}}]}}
        self.assertEqual(m.summarize("а" * 12000, {}), "Конспект")
        request.assert_called_once()
        self.assertEqual(request.call_args.kwargs["json"]["messages"][0]["text"], m.MAP_PROMPT)

    @patch.object(m, "complete", side_effect=["Начало", "Конец", "Общий текст"])
    def test_reduce(self, complete):
        self.assertEqual(m.summarize("а" * 11999 + " конец", {}), "Общий текст")
        self.assertEqual(complete.call_count, 3)
        complete.assert_called_with(m.REDUCE_PROMPT, "Начало\n\nКонец", {}, 3000)

    @patch.object(m, "complete", side_effect=["а"*5000, "б"*5000, "в"*5000, "АБ", "АБВ"])
    def test_multiple_rounds(self, complete):
        self.assertEqual(m.summarize("т" * 36000, {}), "АБВ")
        complete.assert_called_with(m.REDUCE_PROMPT, "АБ\n\n" + "в"*5000, {}, 3000)
