"""A session file truncated after the pilot must not strand the other threads."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

from test_pilot import WRITER


with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    accounts = root/"accounts"
    accounts.write_text("cookie\nsid=one\nsid=two")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/second":
                accounts.write_text("cookie\nsid=one")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"success":true}')

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        requests = root/"requests"
        requests.write_text(f"curl {base}/first\ncurl {base}/second")
        try:
            result = subprocess.run([sys.executable, WRITER, "--requests", requests, "--accounts", accounts,
                                     "--out", root/"out"], timeout=75)
            assert result.returncode == 1
            report = (root/"out/summary.md").read_text(encoding="utf8")
            assert "缺失" in report and (root/"out/full.jtl").exists()
            assert not (root/"out/rerun.md").exists()
        finally:
            server.shutdown()
