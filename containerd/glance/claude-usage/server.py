"""Claude Code usage as JSON, for the Glance dashboard.

Reads the transcripts Claude Code writes under ~/.claude/projects (mounted
read-only at CLAUDE_PROJECTS) and sums the token counts recorded on each
assistant message. Nothing leaves the machine and no credentials are read.

GET /usage   -> JSON summary (see `summary()` for the shape)
GET /health  -> "ok"

Stdlib only, so the container is a stock python image with no build step.
"""

import json
import os
import re
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

ROOT = Path(os.environ.get("CLAUDE_PROJECTS", "/claude/projects"))
PORT = int(os.environ.get("PORT", "8080"))
# Length of a Claude subscription usage window. Blocks follow ccusage's rule:
# a block starts at the hour of its first message and lasts this long; a
# message after the block ends (or after a gap this long) opens a new one.
BLOCK = timedelta(hours=int(os.environ.get("BLOCK_HOURS", "5")))
DAYS = 7

# path -> ((mtime_ns, size), [records]); files are only re-parsed when they change.
_cache = {}
_lock = Lock()


def _project_label(cwd):
    if not cwd:
        return "unknown"
    m = re.search(r"multica_workspaces/[^/]+/([a-z]+-\d+)-[0-9a-f]+/workdir", cwd)
    if m:
        return m.group(1).upper()
    return Path(cwd).name or cwd


def _parse(path):
    records = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"usage"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") != "assistant":
                continue
            msg = d.get("message") or {}
            usage = msg.get("usage")
            model = msg.get("model") or "unknown"
            if not usage or model == "<synthetic>":
                continue
            try:
                ts = datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00"))
            except (KeyError, ValueError):
                continue
            inp = usage.get("input_tokens") or 0
            out = usage.get("output_tokens") or 0
            cw = usage.get("cache_creation_input_tokens") or 0
            cr = usage.get("cache_read_input_tokens") or 0
            records.append({
                # Claude Code writes one line per content block, each carrying
                # the same usage: dedupe on message id + request id.
                "key": f"{msg.get('id')}:{d.get('requestId')}",
                "ts": ts,
                "model": model,
                "project": _project_label(d.get("cwd")),
                "input": inp,
                "output": out,
                "cache_write": cw,
                "cache_read": cr,
                "total": inp + out + cw + cr,
            })
    return records


def _load():
    seen, out = set(), []
    live = set()
    for path in ROOT.rglob("*.jsonl"):
        try:
            st = path.stat()
        except OSError:
            continue
        sig = (st.st_mtime_ns, st.st_size)
        live.add(path)
        cached = _cache.get(path)
        if not cached or cached[0] != sig:
            try:
                cached = (sig, _parse(path))
            except OSError:
                continue
            _cache[path] = cached
        for r in cached[1]:
            if r["key"] not in seen:
                seen.add(r["key"])
                out.append(r)
    for gone in set(_cache) - live:
        del _cache[gone]
    out.sort(key=lambda r: r["ts"])
    return out


def _sum(records):
    s = {"tokens": 0, "input": 0, "output": 0, "cache_write": 0, "cache_read": 0, "messages": 0}
    for r in records:
        s["tokens"] += r["total"]
        s["input"] += r["input"]
        s["output"] += r["output"]
        s["cache_write"] += r["cache_write"]
        s["cache_read"] += r["cache_read"]
        s["messages"] += 1
    return s


def _group(records, field, limit):
    groups = {}
    for r in records:
        groups.setdefault(r[field], []).append(r)
    rows = [{"name": k, **_sum(v)} for k, v in groups.items()]
    rows.sort(key=lambda x: x["tokens"], reverse=True)
    return rows[:limit]


def _current_block(records, now):
    start = last = None
    for r in records:
        if start is None or r["ts"] >= start + BLOCK or r["ts"] - last >= BLOCK:
            start = r["ts"].replace(minute=0, second=0, microsecond=0)
        last = r["ts"]
    if start is None or now >= start + BLOCK:
        return {"active": False}
    end = start + BLOCK
    block = _sum([r for r in records if r["ts"] >= start])
    elapsed = (now - start).total_seconds()
    return {
        "active": True,
        "start": start.astimezone().isoformat(timespec="seconds"),
        "end": end.astimezone().isoformat(timespec="seconds"),
        "end_local": end.astimezone().strftime("%H:%M"),
        "minutes_left": int((end - now).total_seconds() // 60),
        "elapsed_percent": round(100 * elapsed / BLOCK.total_seconds()),
        **block,
    }


def summary():
    with _lock:
        records = _load()
    now = datetime.now(timezone.utc)
    local_now = now.astimezone()
    today0 = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    week0 = today0 - timedelta(days=DAYS - 1)
    week = [r for r in records if r["ts"] >= week0]

    daily = []
    for i in range(DAYS):
        d0 = week0 + timedelta(days=i)
        d1 = d0 + timedelta(days=1)
        daily.append({
            "date": d0.strftime("%Y-%m-%d"),
            "label": d0.strftime("%a"),
            **_sum([r for r in week if d0 <= r["ts"] < d1]),
        })
    peak = max((d["tokens"] for d in daily), default=0)
    for d in daily:
        d["percent"] = round(100 * d["tokens"] / peak) if peak else 0

    return {
        "generated_at": local_now.isoformat(timespec="seconds"),
        "block": _current_block(records, now),
        "today": _sum([r for r in records if r["ts"] >= today0]),
        "week": _sum(week),
        "all_time": _sum(records),
        "daily": daily,
        "models": _group(week, "model", 5),
        "projects": _group(week, "project", 5),
        "last_message_at": records[-1]["ts"].astimezone().isoformat(timespec="seconds") if records else None,
    }


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?")[0] == "/usage":
            body = json.dumps(summary()).encode()
            ctype = "application/json"
        elif self.path == "/health":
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
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
