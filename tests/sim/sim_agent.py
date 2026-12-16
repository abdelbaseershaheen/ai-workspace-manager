"""Simulated Claude Code process for tests.

Reads a JSON list of hook payloads from argv[1]; for each, spawns the REAL collector as a
child (so the collector's os.getppid() is this process, like claude.exe), then stays alive
until killed (or exits if argv[2] == 'exit').
"""
import json, os, subprocess, sys, time

payloads = json.load(open(sys.argv[1], encoding="utf-8"))
entry = sys.argv[3]
for p in payloads:
    subprocess.run([sys.executable, "-I", entry], input=json.dumps(p).encode(), check=False)
open(sys.argv[1] + ".done", "w").close()
if sys.argv[2] == "exit":
    sys.exit(0)
while True:
    time.sleep(1)
