"""The bench config: what hardware is wired to the Pi.

Everything bench-specific (the prompt's hardware section, which pins get switched off after a
run, and the UI's example goals) comes from one JSON file, so moving BenchAgent to other hardware
means editing that file, not the code. BENCH_FILE picks the file; the default is bench.json here.

Part kinds:
  output  a GPIO pin the agent drives (LED, relay, buzzer...). Needs "gpio". Driven low after every run.
  input   a GPIO pin the agent reads (button, PIR, reed switch...). Needs "gpio".
  i2c     an I2C device. Needs "bus" and "address". Optional "reset": register writes run after every
          run, so settings a script changed (chips keep them while powered) can't leak into the next run:
          "reset": [{"reg": "0x03", "data": [0, 0]}]   (data = the raw bytes, in the chip's bus order)
  spi     an SPI device. Needs "bus" and "device" (chip select).
  uart    a serial device. Needs "port" (e.g. /dev/serial0) and optionally "baud".
  other   anything else; describe it in "notes".
"""
import json
import os
from pathlib import Path

HERE = Path(__file__).parent
KINDS = {"output", "input", "i2c", "spi", "uart", "other"}
REQUIRED = {"output": ["gpio"], "input": ["gpio"], "i2c": ["bus", "address"], "spi": ["bus", "device"], "uart": ["port"]}


class BenchError(ValueError):
    pass


def bench_path() -> Path:
    return Path(os.getenv("BENCH_FILE") or HERE / "bench.json")


def load_bench(path: Path | None = None) -> dict:
    path = path or bench_path()
    try:
        bench = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise BenchError(f"Can't read bench file {path}: {e}") from e
    validate(bench)
    return bench


def validate(bench: dict) -> None:
    if not isinstance(bench.get("parts"), list) or not bench["parts"]:
        raise BenchError("bench needs a non-empty 'parts' list")
    gpios = {}
    for i, part in enumerate(bench["parts"]):
        name = part.get("name") or f"part #{i + 1}"
        kind = part.get("kind")
        if kind not in KINDS:
            raise BenchError(f"{name}: kind must be one of {sorted(KINDS)}, got {kind!r}")
        for field in REQUIRED.get(kind, []):
            if field not in part:
                raise BenchError(f"{name}: kind {kind!r} needs a {field!r} field")
        if "gpio" in part:
            pin = part["gpio"]
            if not isinstance(pin, int) or not 0 <= pin <= 27:
                raise BenchError(f"{name}: gpio must be a BCM number 0-27, got {pin!r}")
            if pin in gpios:
                raise BenchError(f"{name}: GPIO{pin} is already used by {gpios[pin]}")
            gpios[pin] = name
        _validate_reset(name, part)


def _int(value) -> int:
    return int(value, 0) if isinstance(value, str) else int(value)


def _validate_reset(name: str, part: dict):
    resets = part.get("reset")
    if resets is None:
        return
    if part["kind"] != "i2c":
        raise BenchError(f"{name}: 'reset' is only supported for i2c parts")
    if not isinstance(resets, list):
        raise BenchError(f"{name}: 'reset' must be a list of {{'reg': ..., 'data': [...]}}")
    for r in resets:
        try:
            reg = _int(r["reg"])
            data = [_int(b) for b in r["data"]]
        except (KeyError, TypeError, ValueError) as e:
            raise BenchError(f"{name}: bad reset entry {r!r} ({e})") from e
        if not 0 <= reg <= 0xFF or not data or not all(0 <= b <= 0xFF for b in data):
            raise BenchError(f"{name}: reset entry {r!r} needs reg 0-255 and 1+ data bytes 0-255")


def output_pins(bench: dict) -> list[int]:
    return [p["gpio"] for p in bench["parts"] if p["kind"] == "output"]


def describe_part(part: dict) -> str:
    kind = part["kind"]
    where = {
        "output": lambda: f"output on GPIO{part['gpio']}",
        "input": lambda: f"input on GPIO{part['gpio']}",
        "i2c": lambda: f"I2C bus {part['bus']} (`SMBus({part['bus']})`), address {part['address']}",
        "spi": lambda: f"SPI bus {part['bus']}, chip select {part['device']}",
        "uart": lambda: f"serial port {part['port']}" + (f" at {part['baud']} baud" if "baud" in part else ""),
        "other": lambda: "see notes",
    }[kind]()
    line = f"- **{part.get('name', kind)}**: {where}"
    if part.get("notes"):
        line += f". {part['notes']}"
    if part.get("reset"):
        regs = ", ".join(str(r["reg"]) for r in part["reset"])
        line += f". Registers {regs} are reset to defaults after every run, so configure what you need at the start"
    return line


def bench_prompt(bench: dict) -> str:
    """The '## The bench' section of the system prompt."""
    lines = [f"- Board: {bench.get('board', 'Raspberry Pi')}"]
    if bench.get("python_libs"):
        lines.append("- Installed Python libraries: " + ", ".join(f"`{lib}`" for lib in bench["python_libs"]))
    lines += [f"- {note}" for note in bench.get("notes", [])]
    lines.append("- Connected parts:")
    lines += ["  " + describe_part(p) for p in bench["parts"]]
    lines.append("- Nothing else is connected. Never drive a pin that isn't listed as an output.")
    pins = output_pins(bench)
    if pins:
        lines.append(f"- After every run, output pins {', '.join(f'GPIO{p}' for p in pins)} are switched off automatically.")
    return "\n".join(lines)


def safe_state_script(bench: dict) -> str | None:
    """Python run on the Pi after every script to put the hardware back in a known, safe state:
    output pins driven low, and I2C registers listed under "reset" restored."""
    pins = output_pins(bench)
    writes = [(p["bus"], _int(p["address"]), _int(r["reg"]), [_int(b) for b in r["data"]])
              for p in bench["parts"] if p["kind"] == "i2c" for r in p.get("reset", [])]
    if not pins and not writes:
        return None
    lines = []
    if pins:
        lines += ["from gpiozero import OutputDevice",
                  f"for pin in {pins!r}:",
                  "    OutputDevice(pin, initial_value=False).off()"]
    if writes:
        # Each write is separate, so one missing/unpowered chip doesn't stop the others from resetting.
        lines += ["from smbus2 import SMBus",
                  "import sys",
                  f"for bus, addr, reg, data in {writes!r}:",
                  "    try:",
                  "        with SMBus(bus) as b:",
                  "            b.write_i2c_block_data(addr, reg, data)",
                  "    except OSError as e:",
                  "        print(f'reset of 0x{addr:02x} reg 0x{reg:02x} failed: {e}', file=sys.stderr)"]
    return "\n".join(lines) + "\n"
