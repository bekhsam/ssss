"""Campagne de tests repetes : reproduction sur l'ancien code puis >= 10 executions du nouveau code.

Usage : python3 campaign.py <dossier_tests_nouveau> <dossier_tests_ancien> <sortie.json> <dossier_logs>
"""
import json
import multiprocessing
import os
import pathlib
import re
import subprocess
import sys
import time

NEW, OLD, OUT, LOGS = map(pathlib.Path, sys.argv[1:5])
LOGS.mkdir(parents=True, exist_ok=True)


def burn(stop_at):
    x = 0
    while time.time() < stop_at:
        x = (x * 31 + 7) % 1000003


def run(label, tests_dir, delay, stress, idx):
    env = dict(os.environ, FAKE_MINER_STARTUP_DELAY=str(delay), PYTHONDONTWRITEBYTECODE="1")
    procs = []
    if stress:
        stop_at = time.time() + 900
        procs = [multiprocessing.Process(target=burn, args=(stop_at,), daemon=True) for _ in range(stress)]
        for p in procs:
            p.start()
    t0 = time.time()
    r = subprocess.run([sys.executable, "-W", "ignore", "-m", "unittest", "discover", "-v", "-s", ".", "-t", "."],
                       cwd=tests_dir, env=env, capture_output=True, text=True, timeout=1800)
    dt = time.time() - t0
    for p in procs:
        p.terminate()
        p.join()
    log = r.stderr + r.stdout
    name = f"{idx:02d}_{label}.log"
    (LOGS / name).write_text(log)
    ran = re.search(r"^Ran (\d+) tests in ([\d.]+)s", log, re.M)
    summary = re.search(r"^(OK.*|FAILED.*)$", log, re.M)
    fails = sorted(set(re.findall(r"^(test_\w+) \(([\w.]+)\)[^\n]*\.\.\. (?:FAIL|ERROR)$", log, re.M)))
    fails += sorted(set(re.findall(r"^(?:FAIL|ERROR): (test_\w+) \(([\w.]+)\)", log, re.M)) - set(fails))
    skipped = len(re.findall(r"\.\.\. skipped", log))
    res = {"idx": idx, "label": label, "code": "ancien (V6.0.0)" if tests_dir == OLD else "nouveau (V6.0.1)",
           "delay_s": delay, "cpu_stress_procs": stress, "duration_s": round(dt, 1),
           "ran": int(ran.group(1)) if ran else None, "summary": summary.group(1) if summary else "?",
           "skipped": skipped, "failures": sorted({f"{c}.{t}" for t, c in fails}), "log": name, "rc": r.returncode}
    print(json.dumps(res, ensure_ascii=False), flush=True)
    return res


plan = [("repro_ancien_delai1", OLD, 1.0, 0), ("repro_ancien_delai2", OLD, 2.0, 0)]
plan += [(f"normal_{i}", NEW, 0, 0) for i in range(1, 13)]
plan += [(f"delai1_{i}", NEW, 1.0, 0) for i in range(1, 4)]
plan += [(f"delai2_{i}", NEW, 2.0, 0) for i in range(1, 4)]
plan += [(f"delai5_{i}", NEW, 5.0, 0) for i in range(1, 3)]
plan += [(f"charge_cpu_{i}", NEW, 0, 2 * os.cpu_count()) for i in range(1, 4)]
plan += [(f"charge_cpu_delai2_{i}", NEW, 2.0, 2 * os.cpu_count()) for i in range(1, 3)]
results = []
started = time.time()
for i, (label, d, delay, stress) in enumerate(plan, 1):
    results.append(run(label, d, delay, stress, i))
    OUT.write_text(json.dumps({"started": started, "python": sys.version.split()[0], "cpus": os.cpu_count(),
                               "platform": sys.platform, "results": results}, indent=1, ensure_ascii=False))
print("FIN", round(time.time() - started), "s")
