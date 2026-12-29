import json

import pytest

from bench import BenchError, bench_prompt, load_bench, output_pins, safe_state_script, validate


def test_default_bench_is_valid():
    bench = load_bench()
    assert output_pins(bench) == [17, 27, 24]
    assert bench["examples"]


def test_prompt_lists_every_part_and_the_reset_pins():
    text = bench_prompt(load_bench())
    for needle in ("GPIO17", "GPIO27", "GPIO24", "VEML7700", "SMBus(1)", "0x10", "switched off automatically"):
        assert needle in text


def test_safe_state_script_drives_outputs_low_and_compiles():
    script = safe_state_script(load_bench())
    assert "[17, 27, 24]" in script
    compile(script, "<safe_state>", "exec")


def test_no_outputs_means_no_reset():
    assert safe_state_script({"parts": [{"name": "s", "kind": "i2c", "bus": 1, "address": "0x76"}]}) is None


@pytest.mark.parametrize("parts, message", [
    ([], "non-empty"),
    ([{"name": "x", "kind": "laser"}], "kind must be"),
    ([{"name": "x", "kind": "output"}], "needs a 'gpio'"),
    ([{"name": "x", "kind": "i2c", "bus": 1}], "needs a 'address'"),
    ([{"name": "x", "kind": "output", "gpio": 40}], "BCM number"),
    ([{"name": "a", "kind": "output", "gpio": 5}, {"name": "b", "kind": "input", "gpio": 5}], "already used"),
])
def test_validation_errors(parts, message):
    with pytest.raises(BenchError, match=message):
        validate({"parts": parts})


def test_bench_file_env_var(tmp_path, monkeypatch):
    other = tmp_path / "bench.json"
    other.write_text(json.dumps({"board": "Pi 5", "parts": [
        {"name": "Buzzer", "kind": "output", "gpio": 18},
        {"name": "Button", "kind": "input", "gpio": 23, "notes": "pull-up, pressed = low"},
        {"name": "BME280", "kind": "i2c", "bus": 1, "address": "0x76"},
    ]}))
    monkeypatch.setenv("BENCH_FILE", str(other))
    bench = load_bench()
    assert output_pins(bench) == [18]
    text = bench_prompt(bench)
    assert "Pi 5" in text and "input on GPIO23" in text and "pressed = low" in text


def test_unreadable_bench_file(tmp_path):
    bad = tmp_path / "bench.json"
    bad.write_text("{not json")
    with pytest.raises(BenchError, match="Can't read"):
        load_bench(bad)


def test_i2c_reset_writes_are_in_safe_state_script():
    script = safe_state_script(load_bench())
    compile(script, "<safe_state>", "exec")
    assert "(1, 16, 3, [0, 0])" in script  # bus 1, addr 0x10, reg 0x03 <- 0x0000
    assert "OutputDevice" in script  # LEDs still switched off


def test_reset_is_mentioned_in_prompt():
    assert "reset to defaults after every run" in bench_prompt(load_bench())


@pytest.mark.parametrize("reset, message", [
    ({"reg": 3, "data": [0]}, "list"),
    ([{"reg": "zz", "data": [0]}], "bad reset entry"),
    ([{"reg": 3}], "bad reset entry"),
    ([{"reg": 3, "data": []}], "1\\+ data bytes"),
    ([{"reg": 3, "data": [300]}], "0-255"),
])
def test_bad_reset_entries(reset, message):
    with pytest.raises(BenchError, match=message):
        validate({"parts": [{"name": "s", "kind": "i2c", "bus": 1, "address": "0x10", "reset": reset}]})


def test_reset_only_for_i2c():
    with pytest.raises(BenchError, match="only supported for i2c"):
        validate({"parts": [{"name": "x", "kind": "output", "gpio": 4, "reset": []}]})
