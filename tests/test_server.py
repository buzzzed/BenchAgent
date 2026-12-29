import json

import pytest
from fastapi.testclient import TestClient

import server

LOCAL = {"host": "localhost:8100"}


@pytest.fixture
def client(monkeypatch):
    def quick_agent(goal):
        yield {"type": "thought", "data": f"goal was {goal}"}
        yield {"type": "done", "data": "ok"}
    monkeypatch.setattr(server, "agent_run", quick_agent)
    return TestClient(server.app)


def events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def test_index_embeds_token(client):
    html = client.get("/", headers=LOCAL).text
    assert server.TOKEN in html and "__RUN_TOKEN__" not in html


def test_run_requires_token(client):
    assert client.get("/run", params={"goal": "blink"}, headers=LOCAL).status_code == 403
    assert client.get("/run", params={"goal": "blink", "token": "wrong"}, headers=LOCAL).status_code == 403


def test_run_with_token_streams_events(client):
    r = client.get("/run", params={"goal": "blink", "token": server.TOKEN}, headers=LOCAL)
    assert r.status_code == 200
    assert [e["type"] for e in events(r)] == ["thought", "done", "end"]
    assert not server.pi_lock.locked()  # lock released after the run


def test_dns_rebinding_host_is_blocked(client):
    r = client.get("/run", params={"goal": "blink", "token": server.TOKEN}, headers={"host": "evil.example:8100"})
    assert r.status_code == 403


def test_cross_origin_request_is_blocked(client):
    r = client.get("/run", params={"goal": "blink", "token": server.TOKEN},
                   headers={**LOCAL, "origin": "https://evil.example"})
    assert r.status_code == 403


def test_same_origin_request_is_allowed(client):
    r = client.get("/bench", headers={**LOCAL, "origin": "http://localhost:8100"})
    assert r.status_code == 200


@pytest.mark.parametrize("goal, status", [("", 400), ("   ", 400), ("x" * (server.MAX_GOAL_CHARS + 1), 400)])
def test_goal_validation(client, goal, status):
    assert client.get("/run", params={"goal": goal, "token": server.TOKEN}, headers=LOCAL).status_code == status


def test_busy_pi_returns_409(client):
    server.pi_lock.acquire()
    try:
        assert client.get("/run", params={"goal": "blink", "token": server.TOKEN}, headers=LOCAL).status_code == 409
    finally:
        server.pi_lock.release()


def test_bench_endpoint(client):
    data = client.get("/bench", headers=LOCAL).json()
    assert {p["name"] for p in data["parts"]} >= {"Green LED", "VEML7700 ambient light sensor"}
    assert data["examples"]


def test_replay_needs_token_and_rejects_traversal(client):
    assert client.get("/replay", params={"name": "../.env"}, headers=LOCAL).status_code == 403
    assert client.get("/replay", params={"name": "../.env", "token": server.TOKEN}, headers=LOCAL).status_code == 404
