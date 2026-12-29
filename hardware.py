"""Run a Python script on the Raspberry Pi over SSH and capture what happened.

Safety notes (this is not a sandbox: LLM-written code runs as PI_USER on the Pi):
  - The Pi's host key must already be in ~/.ssh/known_hosts (connect once with `ssh` first),
    so a different machine answering at PI_HOST is refused instead of trusted.
  - Each script gets a wall-clock timeout plus CPU-time and memory limits (ulimit), so a runaway
    loop or memory hog can't take the Pi down.
  - BLOCKED rejects obvious foot-guns only; it is trivially bypassed. Use a dedicated Pi.
  - After every run, the bench's output pins are driven low (see bench.safe_state_script).
"""
import os
from pathlib import Path
import re
import shlex
import sys
import time
import uuid

import paramiko
from dotenv import load_dotenv

from bench import load_bench, safe_state_script

load_dotenv(Path(__file__).resolve().parent / ".env")

MAX_OUTPUT = 4000
CONNECT_ATTEMPTS = 2  # one retry: a direct Ethernet link can drop for a second
MEMORY_LIMIT_KB = 256 * 1024
# Matched against the code with comments removed. Patterns target the *commands*, so sensor code that
# merely mentions a "shutdown bit" or "reboot time" in a variable name or comment isn't rejected.
BLOCKED = [
    r"\brm\s+-[a-zA-Z]*[rf]",                                # rm -rf / rm -fr ...
    r"\bsudo\s",
    r"\bshutdown\s+(-\w+|now\b|\+\d)",                       # shutdown -h / now / +5
    r"""(["'`]|\b(system|call|run|Popen|check_output)\s*\(\s*\[?\s*["'])\s*(reboot|poweroff|halt|shutdown)\b""",
    r"\bsystemctl\s+(reboot|poweroff|halt)",
    r"\bmkfs\b",
    r"\bdd\s+if=",
]
COMMENT = re.compile(r"#.*$", re.M)


def run_on_pi(code: str, timeout_s: int = 15) -> dict:
    if not isinstance(code, str) or not code.strip():
        return _result("", "Rejected: no code given", -1)
    code_only = COMMENT.sub("", code)
    for pattern in BLOCKED:
        if re.search(pattern, code_only):
            return _result("", f"Rejected: code matches blocked pattern {pattern!r}", -1)

    last_error = None
    for attempt in range(CONNECT_ATTEMPTS):
        client = _client()
        try:
            client.connect(
                os.environ["PI_HOST"],
                username=os.environ["PI_USER"],
                key_filename=os.path.expanduser(os.environ["PI_KEY"]),
                timeout=10,
            )
        except paramiko.SSHException as e:
            client.close()
            if "not found in known_hosts" in str(e) or isinstance(e, paramiko.BadHostKeyException):
                return _result("", f"SSH refused: {e}. Run `ssh {os.environ['PI_USER']}@{os.environ['PI_HOST']}` once "
                                   "and check the fingerprint, so the Pi's host key is in ~/.ssh/known_hosts.", -2)
            last_error = e
        except OSError as e:  # network unreachable, connection refused, timeout
            client.close()
            last_error = e
        else:
            try:
                return _run(client, code, timeout_s)
            finally:
                client.close()
        if attempt + 1 < CONNECT_ATTEMPTS:
            time.sleep(2)
    return _result("", f"SSH error: {type(last_error).__name__}: {last_error}", -2)


def _client() -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.load_system_host_keys()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    return client


def _run(client, code, timeout_s):
    path = f"/tmp/agent_run_{uuid.uuid4().hex[:8]}.py"
    sftp = client.open_sftp()
    try:
        with sftp.file(path, "w") as f:
            f.write(code)
        # -u = unbuffered, so prints made before a crash or timeout still reach us.
        # stdin from /dev/null, so a script that calls input() fails fast instead of hanging.
        limits = f"ulimit -t {timeout_s + 5} -v {MEMORY_LIMIT_KB}"
        cmd = f"{limits}; timeout {timeout_s} python3 -u {shlex.quote(path)} < /dev/null"
        exit_code, out, err = _exec(client, f"bash -c {shlex.quote(cmd)}")
        return _result(out, err, exit_code)
    finally:
        _restore_safe_state(client)
        try:
            sftp.remove(path)
        except Exception:
            pass
        sftp.close()


def _restore_safe_state(client):
    try:
        script = safe_state_script(load_bench())
    except Exception as e:
        print(f"warning: can't build safe-state script: {e}", file=sys.stderr)
        return
    if not script:
        return
    try:
        code, _, err = _exec(client, f"python3 -c {shlex.quote(script)}")
        if code != 0:
            print(f"warning: safe-state reset failed on the Pi: {err.strip()[-300:]}", file=sys.stderr)
    except Exception as e:
        print(f"warning: could not reset outputs: {e}", file=sys.stderr)


def _exec(client, command):
    """Run a command, return (exit_code, stdout, stderr). Keeps only the first MAX_OUTPUT*2 bytes of each stream."""
    chan = client.get_transport().open_session()
    chan.exec_command(command)
    out, err = bytearray(), bytearray()
    cap = MAX_OUTPUT * 2
    while True:
        # Drain both streams as we go; reading one to the end first can stall if the other fills up.
        while chan.recv_ready():
            chunk = chan.recv(4096)
            if len(out) < cap:
                out += chunk
        while chan.recv_stderr_ready():
            chunk = chan.recv_stderr(4096)
            if len(err) < cap:
                err += chunk
        if chan.exit_status_ready() and not chan.recv_ready() and not chan.recv_stderr_ready():
            break
        time.sleep(0.05)
    return chan.recv_exit_status(), out.decode(errors="replace"), err.decode(errors="replace")


def _truncate(text: str) -> str:
    if len(text) <= MAX_OUTPUT:
        return text
    half = MAX_OUTPUT // 2
    return text[:half] + f"\n...[{len(text) - MAX_OUTPUT} characters cut]...\n" + text[-half:]


def _result(stdout, stderr, exit_code):
    return {
        "stdout": _truncate(stdout),
        "stderr": _truncate(stderr),  # keep the end too: tracebacks put the real error last
        "exit_code": exit_code,
        "timed_out": exit_code == 124,  # `timeout` exits 124 when it had to kill the script
    }
