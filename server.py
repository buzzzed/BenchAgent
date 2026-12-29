"""Web UI: serves the page and streams agent events (live or replayed) as Server-Sent Events.

Security: /run makes the Pi execute LLM-written code, so it must not be triggerable by other
websites open in the same browser. Two checks guard every request:
  - Host header must be a local name (blocks DNS-rebinding attacks), and any Origin header must
    be this server's own origin (blocks cross-site requests).
  - /run and /replay need a per-process random token, which is only written into the page this
    server serves. Other sites can't read that page, so they can't learn the token.
"""
import asyncio
import json
import os
import secrets
import threading
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

from bench import load_bench

load_dotenv(Path(__file__).resolve().parent / ".env")

if os.getenv("USE_FAKE_AGENT") == "1":
    from fake_agent import run as agent_run
else:
    from agent import run as agent_run

HERE = Path(__file__).parent
RUNS = HERE / "runs"
MAX_GOAL_CHARS = 2000
TOKEN = secrets.token_urlsafe(24)
# Extra host names to accept, comma-separated (e.g. if you serve it on your LAN on purpose).
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"} | {h.strip() for h in os.getenv("ALLOWED_HOSTS", "").split(",") if h.strip()}

app = FastAPI()
pi_lock = threading.Lock()  # one physical Pi, so one live run at a time
DONE = object()  # marks the end of the agent's events


def _hostname(netloc: str) -> str:
    return (urlsplit("//" + netloc).hostname or "").lower()


@app.middleware("http")
async def local_only(request: Request, call_next):
    host = _hostname(request.headers.get("host", ""))
    if host not in ALLOWED_HOSTS:
        return JSONResponse({"detail": "Host not allowed"}, status_code=403)
    origin = request.headers.get("origin")
    if origin and _hostname(urlsplit(origin).netloc) != host:
        return JSONResponse({"detail": "Cross-origin request blocked"}, status_code=403)
    return await call_next(request)


def check_token(token: str):
    if not secrets.compare_digest(token, TOKEN):
        raise HTTPException(403, "Bad or missing token. Reload the page.")


def sse(event: dict) -> str:
    # default=str so non-JSON values in "data" (bytes, exceptions...) don't kill the stream.
    return f"data: {json.dumps(event, default=str)}\n\n"


def sse_response(events):
    return StreamingResponse(events, media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.get("/")
def index():
    html = (HERE / "static" / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(html.replace("__RUN_TOKEN__", TOKEN), headers={"Cache-Control": "no-store"})


@app.get("/bench")
def bench():
    """Parts and example goals, for the UI."""
    b = load_bench()
    return {"board": b.get("board", ""), "parts": b["parts"], "examples": b.get("examples", [])}


@app.get("/run")
def run(goal: str, token: str = ""):
    check_token(token)
    goal = goal.strip()
    if not goal:
        raise HTTPException(400, "Goal is empty")
    if len(goal) > MAX_GOAL_CHARS:
        raise HTTPException(400, f"Goal is longer than {MAX_GOAL_CHARS} characters")
    if pi_lock.locked():
        raise HTTPException(409, "A run is already in progress")

    async def events():
        # Take the lock inside the generator: its finally only runs once streaming has started,
        # so a lock taken earlier would leak if the client disconnected before the first event.
        if not pi_lock.acquire(blocking=False):
            yield sse({"type": "error", "data": "A run is already in progress"})
            return
        agent = agent_run(goal)
        try:
            # Each agent step runs in a thread so it doesn't block the server. If the viewer
            # disconnects, the cancel lands after the current step finishes, then finally runs.
            while (event := await run_in_threadpool(next, agent, DONE)) is not DONE:
                yield sse(event)
            yield sse({"type": "end"})  # the UI closes the stream on this, after any notebook update
        except Exception as e:
            yield sse({"type": "error", "data": f"{type(e).__name__}: {e}"})
        finally:
            try:
                agent.close()  # stop the agent rather than leave it half-run
            finally:
                pi_lock.release()

    return sse_response(events())


def replay_names():
    return sorted(p.name for p in RUNS.glob("demo_*.json"))


@app.get("/replays")
def replays():
    return replay_names()


@app.get("/replay")
def replay(name: str, token: str = ""):
    check_token(token)
    # Only accept names from the listing, so "../.env" and similar can't be read.
    if name not in replay_names():
        raise HTTPException(404, f"No replay named {name!r}")
    events = json.loads((RUNS / name).read_text())  # a JSON list of agent events

    async def stream():
        for i, event in enumerate(events):
            if i:
                await asyncio.sleep(0.8)
            yield sse(event)

    return sse_response(stream())
