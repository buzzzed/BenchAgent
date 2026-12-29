import paramiko
import pytest

import hardware


class FakeClient:
    """Stands in for paramiko.SSHClient; connect() raises whatever the test queues up."""
    def __init__(self, errors):
        self.errors = errors

    def connect(self, *args, **kwargs):
        raise self.errors.pop(0)

    def close(self):
        pass


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(hardware.time, "sleep", lambda s: None)


@pytest.mark.parametrize("code", [
    "import os; os.system('sudo reboot')",
    "import os; os.system('reboot')",
    "import subprocess; subprocess.run(['poweroff'])",
    "import os; os.system('rm -rf /home')",
    "import os; os.system('shutdown now')",
    "import os; os.system('shutdown -h 0')",
    "x = 1\nimport os; os.system('dd if=/dev/zero of=/dev/sda')",
    "import os; os.system('systemctl reboot')",
])
def test_blocked_code_never_connects(code, monkeypatch):
    monkeypatch.setattr(hardware, "_client", lambda: pytest.fail("should not connect"))
    result = hardware.run_on_pi(code)
    assert result["exit_code"] == -1 and "blocked" in result["stderr"]


@pytest.mark.parametrize("code", [
    "# ALS_SD bit 0: 0 = power on, 1 = shutdown\nconf = 0x0000",
    "SHUTDOWN_BIT = 1 << 0\nconf &= ~SHUTDOWN_BIT",
    "def shutdown_sensor(bus):\n    bus.write_word_data(0x10, 0, 1)",
    "reboot_delay_ms = 5  # time after power-on reset",
])
def test_sensor_code_mentioning_shutdown_is_allowed(code, monkeypatch):
    monkeypatch.setattr(hardware, "_client", lambda: pytest.fail("reached SSH"))
    with pytest.raises(BaseException, match="reached SSH"):
        hardware.run_on_pi(code)  # gets past the filter and tries to connect


@pytest.mark.parametrize("code", ["", "   ", None])
def test_empty_code_rejected(code, monkeypatch):
    monkeypatch.setattr(hardware, "_client", lambda: pytest.fail("should not connect"))
    assert hardware.run_on_pi(code)["exit_code"] == -1


def test_network_blip_is_retried_then_reported(monkeypatch, no_sleep):
    errors = [OSError("no route"), OSError("no route")]
    attempts = []
    monkeypatch.setattr(hardware, "_client", lambda: attempts.append(1) or FakeClient(errors))
    result = hardware.run_on_pi("print(1)")
    assert len(attempts) == hardware.CONNECT_ATTEMPTS == 2
    assert result["exit_code"] == -2 and "SSH error" in result["stderr"]


def test_retry_succeeds_after_one_failure(monkeypatch, no_sleep):
    class Connected:
        def connect(self, *a, **k): pass
        def close(self): pass

    clients = iter([FakeClient([OSError("blip")]), Connected()])
    monkeypatch.setattr(hardware, "_client", lambda: next(clients))
    monkeypatch.setattr(hardware, "_run", lambda client, code, t: {"stdout": "ok", "stderr": "", "exit_code": 0, "timed_out": False})
    assert hardware.run_on_pi("print(1)")["stdout"] == "ok"


def test_unknown_host_key_is_refused_with_advice(monkeypatch, no_sleep):
    errors = [paramiko.SSHException("Server 'pi.invalid' not found in known_hosts")]
    monkeypatch.setattr(hardware, "_client", lambda: FakeClient(errors))
    result = hardware.run_on_pi("print(1)")
    assert result["exit_code"] == -2 and "known_hosts" in result["stderr"] and "ssh tester@pi.invalid" in result["stderr"]


def test_client_rejects_unknown_hosts():
    client = hardware._client()
    assert isinstance(client._policy, paramiko.RejectPolicy)


def test_truncate_keeps_both_ends():
    text = "START" + "x" * 10000 + "Traceback: the real error"
    out = hardware._truncate(text)
    assert out.startswith("START") and out.endswith("the real error") and "characters cut" in out
    assert hardware._truncate("short") == "short"


def test_timeout_flag():
    assert hardware._result("", "", 124)["timed_out"] is True
    assert hardware._result("", "", 0)["timed_out"] is False
