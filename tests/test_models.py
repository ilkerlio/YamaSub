"""Model indirici, yarıda kesilen gerçek bir yerel HTTP sunucusuyla denenir."""
import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from altyazi import models
from altyazi.subs import Cancelled

BLOB = bytes(range(256)) * 12000  # yaklaşık 3 MB
FILES = {"config.json": b"{}", "tokenizer.json": b"{}", "vocabulary.json": b"[]", "model.bin": BLOB, "README.md": b"x"}


class Hub(BaseHTTPRequestHandler):
    cut = 0  # bu kadar istekte bağlantıyı yarıda kes
    ranges: list = []
    oid = hashlib.sha256(BLOB).hexdigest()

    def do_GET(self):
        if "/api/" in self.path:
            data = json.dumps([{"path": k, "size": len(v), **({"lfs": {"oid": Hub.oid}} if k == "model.bin" else {})}
                               for k, v in FILES.items()]).encode()
            self.send_response(200)
        else:
            name = self.path.rsplit("/", 1)[1]
            start = int((re.match(r"bytes=(\d+)-", self.headers.get("Range", "")) or [0, 0])[1])
            Hub.ranges.append((name, start))
            data = FILES[name][start:]
            self.send_response(206 if start else 200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if Hub.cut and data.startswith(BLOB[:4]) and len(data) > 1_000_000:
            Hub.cut -= 1
            data = data[:1024 * 1024]  # 256'nın katı: devam edince yine aynı baytlarla başlar
            self.close_connection = True
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def hub(tmp_path, monkeypatch):
    Hub.cut, Hub.ranges, Hub.oid = 0, [], hashlib.sha256(BLOB).hexdigest()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Hub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(models, "HUB", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(models, "_already_downloaded", lambda name: None)
    yield
    server.shutdown()
    server.server_close()


def test_download_shows_progress_and_is_reused(hub):
    notes = []
    folder = models.ensure_model("a/b", lambda p, m: notes.append((p, m)), lambda: False)
    assert open(f"{folder}/model.bin", "rb").read() == BLOB
    assert any("/3 MB" in m for _, m in notes)
    count = len(Hub.ranges)
    assert models.ensure_model("a/b", lambda *_: None, lambda: False) == folder and len(Hub.ranges) == count
    assert "README.md" not in dict(Hub.ranges)


def test_resumes_after_dropped_connections(hub):
    Hub.cut = 2
    folder = models.ensure_model("a/b", lambda *_: None, lambda: False, sleep=lambda s: None)
    assert open(f"{folder}/model.bin", "rb").read() == BLOB
    starts = [s for n, s in Hub.ranges if n == "model.bin"]
    assert starts[0] == 0 and starts == sorted(set(starts)) and len(starts) == 3  # hiçbir parça iki kez inmedi


def test_cancel_keeps_the_finished_part(hub):
    seen = []

    def progress(p, m):
        seen.append(p)
    with pytest.raises(Cancelled):
        models.ensure_model("a/b", progress, lambda: ("model.bin", 0) in Hub.ranges)
    models.ensure_model("a/b", progress, lambda: False)


def test_corrupt_file_is_rejected(hub):
    Hub.oid = "0" * 64
    with pytest.raises(ValueError, match="bozuk"):
        models.ensure_model("a/b", lambda *_: None, lambda: False)


def test_unknown_model_and_offline(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    with pytest.raises(ValueError, match="yok"):
        models.ensure_model("buyuk", lambda *_: None, lambda: False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(models, "HUB", "http://127.0.0.1:1")
    with pytest.raises(ValueError, match="internet"):
        models.ensure_model("tiny", lambda *_: None, lambda: False)
