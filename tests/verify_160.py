"""Exercise the shipped Writer entry point against a fictional loopback service."""
import argparse
import csv
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from test_pilot import WRITER


def samples(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def verify(evidence):
    scenario = "pass"
    hits = []
    secrets = [f"fictional-160-{i}" for i in range(6)]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            index = secrets.index(self.headers["Cookie"].split("=")[1])
            hits.append((index, self.path))
            if self.path == "/first" and index % 3 == 2:
                time.sleep(17 if scenario == "failure" else 0.6)
            if self.path == "/next":
                self.send_response(302)
                self.send_header("Location", "/final")
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            failed = scenario == "failure" and self.path == "/first" and index == 1
            try:
                self.wfile.write(b'{"success":false}' if failed else b'{"success":true}')
            except OSError:
                pass

    with tempfile.TemporaryDirectory() as td, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        root = Path(td)
        url = f"http://127.0.0.1:{server.server_port}"
        (root/"input").write_text(f"curl {url}/first\ncurl -L {url}/next")
        for scenario, offset in [("pass",0), ("replay",3), ("failure",0)]:
            account_file = root/f"accounts-{offset}.tsv"
            account_file.write_text("cookie\n" + "\n".join("sid="+s for s in secrets[offset:offset+3]))
            out = root/scenario
            source = ["--requests",root/"input"] if scenario=="pass" else ["--plan",root/"pass/plan.jmx"]
            hits.clear()
            result = subprocess.run([sys.executable, WRITER,*source,"--accounts",account_file,"--out",out,"--html"])
            assert result.returncode == int(scenario=="failure"), (out/"summary.md").read_text(encoding="utf8")
            pilot, full = [samples(out/name) for name in ["pilot.jtl","full.jtl"]]
            assert len(pilot)==2 and len(full)==6
            assert sorted((r["account_no"],r["label"]) for r in full)==[(str(i),t) for i in range(1,4) for t in ["T01","T02"]]
            end=max(int(r["timeStamp"])+int(r["elapsed"]) for r in full if r["label"]=="T01")
            start=min(int(r["timeStamp"]) for r in full if r["label"]=="T02")
            assert start>=end
            for r in full:
                if r["label"]=="T02":
                    assert r["redirect_codes"]=="302" and r["success"]=="true"
            assert len(hits)==12 and set(i for i,_ in hits)==set(range(offset,offset+3))
            if scenario=="failure":
                assert sum(r["success"]=="false" for r in full)==2
                assert sum(r["timeout_state"]=="server-outcome-unknown" for r in full)==1
            assert (out/"plan.jmx").read_bytes()==(root/"pass/plan.jmx").read_bytes()
            for f in out.iterdir():
                if f.suffix==".log":
                    continue
                assert not any(s.encode() in f.read_bytes() for s in secrets)
                if evidence:
                    dest=evidence/scenario/f.name
                    dest.parent.mkdir(exist_ok=True,parents=True)
                    shutil.copyfile(f,dest)
            print(f"{scenario} pilot=2 full=6 exact-pairs=6 barrier-gap-ms={start-end} secret-matches=0",flush=True)
        server.shutdown()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--evidence",type=Path)
    verify(parser.parse_args().evidence)
