"""Exercise account identity and a separate token revalidation through the normal CLI."""
import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from urllib.parse import parse_qs, urlsplit

from test_pilot import WRITER


def verify():
    hits = []
    cookies = [f"sid=fictitious-{i}; ctoken=session-{i}" for i in (1, 2)]
    tokens = ["private+1&", "private+2&"]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            account = cookies.index(self.headers["Cookie"]) + 1
            parts = urlsplit(self.path)
            query = parse_qs(parts.query)
            assert query["q"] == ["a", "b"]
            ready = query.get("ctoken") == [tokens[account - 1]]
            hits.append((parts.path, account, query.get("ctoken")))
            body = b'{"success":true}' if parts.path == "/plain" or ready else b'{"success":false,"msg":"query ctoken is required"}'
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server, tempfile.TemporaryDirectory() as d:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        p = Path(d)
        (p/"accounts").write_text("cookie\n" + "\n".join(cookies))
        (p/"tokens").write_text("ctoken\n" + "\n".join(tokens))
        base = f"http://127.0.0.1:{server.server_port}"
        for phase, path in [("plain","plain"), ("missing","needs"), ("recheck","needs")]:
            hits.clear()
            (p/"input").write_text(f"curl '{base}/{path}?q=a&ctoken=captured&q=b'")
            cmd = [sys.executable, WRITER, "--requests", p/"input", "--accounts", p/"accounts", "--pilot-account", "2", "--out", p/phase]
            if phase == "recheck":
                cmd += ["--ctokens", p/"tokens", "--ctoken-target", "T01"]
            result = subprocess.run(cmd)
            assert hits[0][1] == 2
            if phase == "missing":
                assert result.returncode == 1 and len(hits) == 1 and not (p/phase/"full.jtl").exists()
                assert "ctoken" in (p/phase/"summary.md").read_text(encoding="utf8")
            else:
                assert result.returncode == 0 and sorted(h[1] for h in hits[1:]) == [1,2]
                with (p/phase/"full.jtl").open() as f:
                    assert sorted(r["account_no"] for r in csv.DictReader(f)) == ["1","2"]
            for _, n, actual in hits:
                assert actual == ([tokens[n-1]] if phase == "recheck" else None)
            for output in (p/phase).iterdir():
                assert all(s.encode() not in output.read_bytes() for s in cookies+tokens+["captured","private%2B"])
            print(f"{phase}: pilot=1 full={len(hits)-1} binding=true token_policy=true secret_matches=0", flush=True)
        server.shutdown()


if __name__ == "__main__":
    verify()
