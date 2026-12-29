# BenchAgent

An LLM agent that drives real hardware on a Raspberry Pi. You type a goal ("read the light level from the VEML7700"). The agent:
- looks up the part's datasheet, and asks it specific questions;
- writes Python and runs it on the Pi over SSH;
- reads the output and fixes the code until it works;
- reports what it verified, and what it couldn't.

You watch all of this live in a web UI.

```
browser ──SSE── server.py ── agent.py ──┬── datasheets.py  (Tavily search → summary + Q&A over the full pages)
   (token + local-only)                 ├── hardware.py    (SSH → python3 on the Pi → outputs driven low)
                                        └── bench.py       (bench.json: what's wired to the Pi)
```

## Using it with your own hardware

Everything hardware-specific lives in **`bench.json`**: the prompt's description of the bench, which pins get switched off after each run, and the UI's example goals. To move BenchAgent to different parts, edit that file (or point `BENCH_FILE` at another one). No code changes needed.

```json
{
  "board": "Raspberry Pi 4 Model B, Raspberry Pi OS, Python 3",
  "python_libs": ["gpiozero", "smbus2"],
  "notes": ["The Pi has no internet access: don't pip/apt install anything."],
  "parts": [
    {"name": "Buzzer",  "kind": "output", "gpio": 18, "notes": "active buzzer, high = on"},
    {"name": "Button",  "kind": "input",  "gpio": 23, "notes": "to GND, use the internal pull-up"},
    {"name": "BME280",  "kind": "i2c", "bus": 1, "address": "0x76"},
    {"name": "MCP3008", "kind": "spi", "bus": 0, "device": 0},
    {"name": "GPS",     "kind": "uart", "port": "/dev/serial0", "baud": 9600}
  ],
  "examples": ["Beep twice when the button is pressed", "Print the temperature in °C"]
}
```

| Part `kind` | Required fields | After every run |
|---|---|---|
| `output` | `gpio` (BCM 0–27) | driven low |
| `input` | `gpio` | |
| `i2c` | `bus`, `address` | registers listed in optional `reset` are rewritten |
| `spi` | `bus`, `device` | |
| `uart` | `port` (optionally `baud`) | |
| `other` | describe it in `notes` | |

Chips keep their settings while powered, so a register one run changed can sabotage the next. List the registers to restore under `reset` for an I2C part. They're written after every run, with `data` as the raw bytes in the chip's bus order:

```json
{"name": "VEML7700", "kind": "i2c", "bus": 1, "address": "0x10",
 "reset": [{"reg": "0x00", "data": [1, 0]}, {"reg": "0x03", "data": [0, 0]}]}
```

The file is checked when it loads: an unknown `kind`, a missing field, or the same GPIO used twice gives a clear error. Remember to enable I2C/SPI/serial on the Pi (`sudo raspi-config` → Interface Options) for the parts you add.

## The reference bench (as built)

| Part | Pi GPIO (BCM) | Physical pin |
|---|---|---|
| Green LED (via 330 Ω) | GPIO17 | 11 |
| Red LED (via 330 Ω) | GPIO27 | 13 |
| Yellow LED (via 330 Ω) | GPIO24 | 18 |
| LED grounds | GND | 9, 14, 20 |
| VEML7700 VIN | 3.3 V | 1 |
| VEML7700 SDA | GPIO2 / SDA1 | 3 |
| VEML7700 SCL | GPIO3 / SCL1 | 5 |
| VEML7700 GND | GND | 25 |

- **LEDs:** GPIO → resistor → LED long leg. LED short leg → GND.
- **VEML7700:** I2C bus 1, fixed address `0x10`. Solder the header pins: pushed-in pins give flaky I2C.

### Pi setup
1. In `sudo raspi-config` → Interface Options, enable **SSH** and **I2C**, then reboot.
2. Raspberry Pi OS already ships with `gpiozero` and `smbus2`.
3. Set up key-based SSH from your laptop with `ssh-copy-id <user>@<host>`. Then connect once with `ssh <user>@<host>` and check the fingerprint. BenchAgent **refuses** hosts that aren't already in `~/.ssh/known_hosts`.

No helper files need copying to the Pi: the safe-state reset is generated from `bench.json`.

## Laptop setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then fill in the values
```

| Variable | What it is |
|---|---|
| `PI_HOST`, `PI_USER`, `PI_KEY` | SSH target and private key for the Pi |
| `NEBIUS_API_KEY` | Nebius Token Factory key (the LLM) |
| `TAVILY_API_KEY` | Tavily key (datasheet web search) |
| `MODEL` | Model id with tool calling. Run `python check_model.py` to list Nemotron models, then `python check_model.py <id>` to test one. |
| `BENCH_FILE` | Optional: path to a bench config other than `bench.json` |
| `NOTEBOOK_FILE` | Optional: path to a lab notebook other than `notebook/notes.json` (e.g. one per bench) |
| `ALLOWED_HOSTS` | Optional: extra host names the web UI accepts (comma-separated), if you serve it beyond localhost on purpose |
| `USE_FAKE_AGENT` | `1` replays a scripted run, so you can work on the UI without the Pi or API keys |

## Running

```bash
python pi_smoke_test.py                              # SSH check on the real Pi: hello, blink, error, timeout
python datasheets.py VEML7700                        # datasheet summary
python datasheets.py --ask VEML7700 "lux per count at gain x1, 100 ms?"   # one specific question
uvicorn server:app --port 8100                       # web UI at http://localhost:8100
pytest                                               # offline test suite (needs requirements-dev.txt)
```

Successful runs are saved to `runs/demo_*.json`. The UI's **Play** button replays them with no hardware attached, which is handy for demos. Every run is also logged to `runs/log.jsonl`.

## How the agent stays on track

- **Tools:** `lookup_datasheet` (summary with register map and bit fields), `ask_datasheet` (one precise question, answered from the full pages with a quote), and `run_on_pi`.
- **Datasheet answers cross-check formulas against characterisation tables**, and the table wins. That's how the VEML7700's lux factor ended up right.
- **No repeats:** an identical script is refused, and every tool result carries `steps_left`. Near the end of the budget (20 steps), the model is told to write its report.
- **Lab notebook** (`notebook/notes.json`): after each run, up to five measured lessons per part are saved (shown in the UI as "Saved to lab notebook"). They're fed into the next run's prompt under that part. Hedged guesses ("may", "suggests", "probably"…) and lines naming unknown parts are dropped. Notes are hints, and the prompt tells the model to trust fresh measurements over them. It's a plain JSON file: review it now and then, and delete anything wrong. A confused failed run can still write a confident-sounding wrong note.
- **Stops on lost connection:** two "can't reach the Pi" results in a row end the run with a clear message, and no notes are saved.
- **Out of steps:** the final report must start with whether the goal was met, so the UI shows Success or Failed correctly, and a failed run still explains what it learned and what would fix it.
- **Honest reports:** the final answer has to list what was verified (with the output that proves it) and what was *not* verified.
- **Bad tool calls** (invalid JSON, missing arguments, unknown tool) are fed back to the model as errors instead of ending the run.

## Security

`/run` makes the Pi execute LLM-written code, so:
- **Web UI:** requests must come from a local host name (this blocks DNS rebinding) and from the same origin (this blocks other websites). `/run` and `/replay` also need a random per-process token that's only embedded in the served page.
- **SSH:** unknown or changed host keys are rejected, not trusted.
- **On the Pi:** each script gets a 15 s timeout, a CPU-time limit, a 256 MB memory cap, and no stdin, so `input()` fails fast. Output is capped, keeping the start and the end of the traceback. Output pins are driven low afterwards.
- **Prompt injection:** datasheet text comes from the web. It's labelled as data, not instructions, and the prompt tells the model to ignore instructions inside it.
- **Command filter:** obvious foot-guns (`sudo`, `rm -rf`, `reboot`/`poweroff`/`shutdown` commands, `mkfs`, `dd`) are rejected. Comments and names like "shutdown bit" are allowed.

**This is not a sandbox.** The filter is easy to get around, and the code runs as your Pi user. Use a dedicated Pi you don't mind reflashing, and keep secrets off it. Don't commit `.env`, and rotate any key that has been committed.

## Files

| File | Role |
|---|---|
| `agent.py` | Tool-calling loop: up to 20 steps, repeat guard, step budget |
| `prompts/system.md` | System prompt template (`{{BENCH}}` is filled from `bench.json`) |
| `bench.json`, `bench.py` | What's wired to the Pi; validation, prompt section, safe-state script (outputs low, I2C resets) |
| `notebook.py`, `notebook/notes.json` | Lab notebook: lessons carried between runs |
| `datasheets.py` | `lookup_datasheet` / `ask_datasheet`: Tavily search and extract, cached in `cache/` |
| `hardware.py` | `run_on_pi`: SFTP upload, limits, retry, host-key check, safe-state reset |
| `server.py` | FastAPI app: page, `/bench`, live `/run` SSE stream, `/replays`, `/replay` |
| `static/index.html` | Web UI |
| `fake_agent.py` | Scripted VEML7700 session for UI work |
| `pi_smoke_test.py` | Manual checks of `run_on_pi` against the real Pi |
| `tests/` | Offline pytest suite (no Pi, LLM or network needed) |
| `check_model.py` | Find a Nebius model that supports tool calls |
