"""Per-container CPU and memory for the Glance "Containers" widget.

Reads the cgroup v2 files nerdctl's containers run in (host /sys/fs/cgroup,
mounted read-only at CGROUP_ROOT) and maps container IDs to names from
nerdctl's name store (mounted read-only at NERDCTL_ROOT). Stdlib only.

A background thread samples every SAMPLE_SECONDS so CPU% is a short rolling
figure instead of "since the last time Glance asked".

GET /containers -> {"containers": [...], "count": N, "host_memory": bytes}
GET /healthz    -> ok
"""

import glob
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CGROUP_ROOT = os.environ.get("CGROUP_ROOT", "/host/cgroup")
NERDCTL_ROOT = os.environ.get("NERDCTL_ROOT", "/nerdctl")
SAMPLE_SECONDS = float(os.environ.get("SAMPLE_SECONDS", "5"))
PORT = int(os.environ.get("PORT", "8080"))

# Rootless (systemd user manager) and rootful (system.slice) layouts.
SCOPE_GLOBS = [
    "user.slice/user-*.slice/user@*.service/user.slice/nerdctl-*.scope",
    "system.slice/nerdctl-*.scope",
]


def read(path):
    with open(path) as f:
        return f.read()


def kv_file(path):
    out = {}
    for line in read(path).splitlines():
        key, _, value = line.partition(" ")
        if value.isdigit():
            out[key] = int(value)
    return out


def human_bytes(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") or n >= 100 else f"{n:.1f} {unit}"
        n /= 1000
    return ""


def container_names():
    """container ID -> name, from <nerdctl data root>/<hash>/names/<namespace>/<name>."""
    names = {}
    for path in glob.glob(os.path.join(NERDCTL_ROOT, "*", "names", "*", "*")):
        try:
            names[read(path).strip()] = os.path.basename(path)
        except OSError:
            pass
    return names


def host_memory_total():
    for line in read("/proc/meminfo").splitlines():
        if line.startswith("MemTotal:"):
            return int(line.split()[1]) * 1024
    return 0


def scan():
    """container ID -> (cpu usage µs, memory bytes, memory limit or None)."""
    out = {}
    for pattern in SCOPE_GLOBS:
        for scope in glob.glob(os.path.join(CGROUP_ROOT, pattern)):
            cid = os.path.basename(scope)[len("nerdctl-"):-len(".scope")]
            try:
                cpu = kv_file(os.path.join(scope, "cpu.stat"))["usage_usec"]
                mem = int(read(os.path.join(scope, "memory.current")))
                # Same as `docker stats`: page cache that can be dropped
                # isn't really "used".
                mem -= kv_file(os.path.join(scope, "memory.stat")).get("inactive_file", 0)
                limit = read(os.path.join(scope, "memory.max")).strip()
            except (OSError, KeyError, ValueError):
                continue  # container went away mid-read
            out[cid] = (cpu, max(mem, 0), None if limit == "max" else int(limit))
    return out


class Sampler:
    def __init__(self):
        self.lock = threading.Lock()
        self.snapshot = {"containers": [], "count": 0, "host_memory": 0}
        self.ncpu = os.cpu_count() or 1
        self.host_mem = host_memory_total()

    def run(self):
        prev, prev_t = scan(), time.monotonic()
        while True:
            time.sleep(SAMPLE_SECONDS)
            cur, now = scan(), time.monotonic()
            elapsed_us = (now - prev_t) * 1_000_000
            names = container_names()
            rows = []
            for cid, (cpu, mem, limit) in cur.items():
                before = prev.get(cid)
                # docker-stats convention: 100% = one full core.
                cpu_pct = (cpu - before[0]) / elapsed_us * 100 if before else 0.0
                rows.append({
                    "name": names.get(cid, cid[:12]),
                    "cpu_percent": round(max(cpu_pct, 0.0), 1),
                    "memory": mem,
                    "memory_text": human_bytes(mem),
                    "memory_limit": limit,
                })
            rows.sort(key=lambda r: r["memory"], reverse=True)
            with self.lock:
                self.snapshot = {
                    "containers": rows,
                    "count": len(rows),
                    "host_memory": self.host_mem,
                    "total_memory_text": human_bytes(sum(r["memory"] for r in rows)),
                    "total_cpu_percent": round(sum(r["cpu_percent"] for r in rows), 1),
                    "cpus": self.ncpu,
                }
            prev, prev_t = cur, now

    def get(self):
        with self.lock:
            return self.snapshot


sampler = Sampler()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/containers":
            body, ctype = json.dumps(sampler.get()).encode(), "application/json"
        elif self.path == "/healthz":
            body, ctype = b"ok", "text/plain"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=sampler.run, daemon=True).start()
    print(f"container-stats on :{PORT}, cgroups at {CGROUP_ROOT}, names at {NERDCTL_ROOT}")
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
