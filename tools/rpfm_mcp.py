#!/usr/bin/env python3
"""Drive rpfm_server's MCP endpoint (Streamable-HTTP) from the CLI.

usage:
  rpfm_mcp.py <tool> ['{"json":"params"}']   # tools/call (params default {})
  rpfm_mcp.py wait <job_id> [timeout_secs]   # poll wait_for_job until finished
  rpfm_mcp.py raw <method> ['{"json":"params"}']  # raw JSON-RPC method

Session id persists in ~/.cache/rpfm_mcp_session; auto re-initializes if the
server restarted (stale session). Handles both JSON and SSE responses.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:45127/mcp"
SID_FILE = os.path.expanduser("~/.cache/rpfm_mcp_session")
os.makedirs(os.path.dirname(SID_FILE), exist_ok=True)


def post(body, sid=None, timeout=900):
    req = urllib.request.Request(
        BASE, data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json",
                 "Accept": "application/json, text/event-stream"})
    if sid:
        req.add_header("mcp-session-id", sid)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        new_sid = r.headers.get("mcp-session-id")
        ct = r.headers.get("content-type", "")
        raw = r.read().decode()
    if new_sid:
        open(SID_FILE, "w").write(new_sid)
    if "event-stream" in ct:
        out = None
        for line in raw.splitlines():
            if line.startswith("data:"):
                try:
                    out = json.loads(line[5:].strip())
                except Exception:
                    pass
        return out
    return json.loads(raw) if raw.strip() else None


def load_sid():
    return open(SID_FILE).read().strip() if os.path.exists(SID_FILE) else None


def initialize():
    post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2024-11-05", "capabilities": {},
        "clientInfo": {"name": "glm-driver", "version": "0.1"}}})
    sid = load_sid()
    post({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid=sid)
    return sid


# 11-13: the RPFM server opens disk files itself, relative to ITS cwd. The watchdog restarted it from out/glm_stage at 17:30 and every
# relative path broke (0.8a: haidong add_files_from_disk "may not be readable"). Disk-path arguments are made absolute against the
# caller's cwd here, which is what every caller meant. Pack-internal paths (edit_table path, extract_files paths) are left alone.
_DISK_ARGS = {'open_pack': ('paths',), 'add_files_from_disk': ('paths',), 'save_pack': ('path',), 'extract_files': ('destination',)}
def _abs_disk(tool, params):
    keys = _DISK_ARGS.get(tool)
    if not keys or not isinstance(params, dict): return params
    params = dict(params)
    for k in keys:
        v = params.get(k)
        if isinstance(v, str) and v and not os.path.isabs(v): params[k] = os.path.abspath(v)
        elif isinstance(v, list): params[k] = [os.path.abspath(x) if isinstance(x, str) and x and not os.path.isabs(x) else x for x in v]
    return params

def call(tool, params, _retry=True):
    params = _abs_disk(tool, params)
    sid = load_sid() or initialize()
    try:
        return post({"jsonrpc": "2.0", "id": int(time.time() * 1000) % (1 << 30),
                     "method": "tools/call",
                     "params": {"name": tool, "arguments": params}}, sid=sid)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        if _retry and (e.code in (400, 404, 410) or "session" in body.lower()):
            if os.path.exists(SID_FILE):
                os.remove(SID_FILE)
            initialize()
            return call(tool, params, _retry=False)
        raise


def result_text(resp):
    if not resp:
        return "(no response)"
    if "error" in resp:
        return "ERROR: " + json.dumps(resp["error"], ensure_ascii=False)
    content = resp.get("result", {}).get("content", [])
    parts = [c.get("text", "") for c in content if c.get("type") == "text"]
    return "\n".join(parts) if parts else json.dumps(resp.get("result"), ensure_ascii=False)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd = sys.argv[1]
    if cmd == "wait":
        job_id = sys.argv[2]
        deadline = time.time() + int(sys.argv[3] if len(sys.argv) > 3 else 1800)
        while time.time() < deadline:
            out = result_text(call("wait_for_job", {"job": int(job_id), "timeout_secs": 45}))
            print(out, flush=True)
            if out.startswith("ERROR:") or "internal" in out[:60]:
                print("JOB FAILED")
                return 1
            if '"Finished"' in out or "finished" in out.lower() or "None" == out.strip():
                try:
                    st = result_text(call("job_status", {"job": int(job_id)}))
                    print(st)
                except Exception:
                    pass
                return 0
            time.sleep(2)
        print("TIMEOUT")
        return 1
    if cmd == "raw":
        method = sys.argv[2]
        params = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
        sid = load_sid() or initialize()
        print(json.dumps(post({"jsonrpc": "2.0", "id": 2, "method": method,
                               "params": params}, sid=sid), ensure_ascii=False, indent=1))
        return 0
    tool = cmd
    params = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    print(result_text(call(tool, params)))
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
