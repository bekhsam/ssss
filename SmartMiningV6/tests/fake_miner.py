"""Faux mineur pour les tests d'integration : vrai processus, vraie API HTTP, vraie sortie console.

Usage : fake_miner.py --api-port N --mode normal|stall|crash|silent [--wallet X]
 normal : une share acceptee toutes les 0,3 s, hashrate 25 MH/s, VRAM 70 °C
 stall  : processus vivant, API repond, hashrate 0, aucune share
 crash  : quitte avec le code 7 apres 1 s
 silent : vivant, aucune sortie, aucune API (mineur fige)
"""
import os
import time as _t
_t.sleep(float(os.environ.get("FAKE_MINER_STARTUP_DELAY", "0")))   # emule un demarrage lent (bac a sable, antivirus)
import argparse
import http.server
import json
import sys
import threading
import time

ap = argparse.ArgumentParser()
ap.add_argument("--api-port", type=int, default=0)
ap.add_argument("--mode", default="normal")
ap.add_argument("--wallet", default="")
ap.add_argument("rest", nargs="*")
a, _ = ap.parse_known_args()
state = {"acc": 0, "rej": 0}


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *x):
        pass

    def do_GET(self):
        hr = 25_000_000.0 if a.mode == "normal" else 0.0
        body = json.dumps({"algorithm": "kawpow", "hashrate": {"kawpow": hr},
                           "solution_stat": {"kawpow": {"accepted": state["acc"], "rejected": state["rej"]}},
                           "devices": [{"monitoring_info": {"core_temperature": 60, "memory_temperature": 70, "power_usage": 250}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)


if a.mode != "silent" and a.api_port:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", a.api_port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
print(f"fake miner start mode={a.mode} wallet={a.wallet}", flush=True)
if a.mode == "crash":
    time.sleep(1)
    sys.exit(7)
while True:
    if a.mode == "normal":
        state["acc"] += 1
        print(f"GPU0: share accepted ({state['acc']})", flush=True)
    time.sleep(0.3)
