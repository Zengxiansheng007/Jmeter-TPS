"""Run the normal CLI against a synthetic loopback service and print sanitized observations."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import csv
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import json
from test_pilot import WRITER

cases = {"boolean": (200, '{"success":true}'), "false": (200, '{"success":false}'),
         "string": (200, '{"success":"true"}'), "missing": (200, '{}'),
         "markup": (200, '<html>login</html>'), "status": (503, '{"success":true}'),
         "escaped-expiry": (200, json.dumps({"success": True, "data": [{"msg": "请重新登录"}]})),
         "expiry": (200, '{"success":true,"msg":"登入失效"}')}
received = []
fixture = "sid=fake-156; ctoken=fake-local"
payload = '{"筛选":"测试"}'

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        key = self.path.split("?")[0][1:]
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        received.append((key, self.path == "/" + key + "?a=1&a=2", self.headers["Cookie"] == fixture,
                         raw == payload.encode(), self.headers["X-Mode"] == "test"))
        code, body = cases[key]
        self.send_response(code)
        self.send_header("Content-Type", "application/json;charset=UTF-8")
        self.end_headers()
        self.wfile.write(body.encode())


def verify(key):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        url = f"http://127.0.0.1:{server.server_port}/{key}?a=1&ctoken=remove&a=2"
        (p/"request").write_text(f"curl '{url}' -H 'Content-Type: application/json' -H 'X-Mode: test' -d '{payload}'", encoding="utf8")
        (p/"accounts").write_text("cookie\n" + fixture, encoding="utf8")
        run = subprocess.run([sys.executable, WRITER, "--requests", p/"request", "--accounts", p/"accounts", "--out", p/"out"])
        with (p/"out/pilot.jtl").open(encoding="utf-8-sig", newline="") as f:
            row, = list(csv.DictReader(f))
        ok = key == "boolean"
        assert (run.returncode == 0) == ok and (row["success"] == "true") == ok, (key,row)
        wires = [entry for entry in received if entry[0] == key]
        assert len(wires) == (2 if ok else 1) and all(all(w[1:]) for w in wires)
        assert all(b"fake-156" not in file.read_bytes() for file in (p/"out").iterdir())
        if len(sys.argv) > 1:
            destination = Path(sys.argv[1]) / key
            destination.mkdir(parents=True, exist_ok=True)
            for name in ("pilot.jtl", "summary.md"):
                (destination/name).write_bytes((p/"out"/name).read_bytes())
        return dict(case=key, status=row["responseCode"], passed=ok, requests=len(wires), wire_matches=True,
                    elapsed_ms=row["elapsed"], account=row["account_no"], login_hint=row["login_hint"])


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with ThreadPoolExecutor(2) as pool:
                matrix = json.dumps(list(pool.map(verify, cases)), indent=2)
                if len(sys.argv) > 1:
                    (Path(sys.argv[1])/"matrix.json").write_text(matrix + "\n", encoding="utf8")
                print(matrix)
        finally:
            server.shutdown()


