"""Stand-in for agent.run() that replays a scripted VEML7700 session, for building the UI without the Pi."""
import time

BROKEN = """from smbus2 import SMBus
import time

with SMBus(1) as bus:
    bus.write_i2c_block_data(0x48, 0x00, [0x00, 0x00])  # config: gain 1, 100 ms
    time.sleep(0.2)
    raw = bus.read_word_data(0x48, 0x04)  # ALS register
    print(f"lux={raw * 0.0576:.1f}")
"""

FIXED = BROKEN.replace("0x48", "0x10")  # the VEML7700's fixed I2C address is 0x10

ERROR = """Traceback (most recent call last):
  File "/tmp/agent_run_3f9a1c2e.py", line 5, in <module>
    bus.write_i2c_block_data(0x48, 0x00, [0x00, 0x00])  # config: gain 1, 100 ms
OSError: [Errno 121] Remote I/O error
"""

EVENTS = [
    {"type": "thought", "data": "I need to read ambient light from the VEML7700 over I2C. Checking the datasheet first."},
    {"type": "search", "data": "VEML7700"},
    {"type": "code", "data": BROKEN},
    {"type": "run", "data": {"stdout": "", "stderr": ERROR, "exit_code": 1, "timed_out": False}},
    {"type": "thought", "data": "wrong address, fixing"},
    {"type": "code", "data": FIXED},
    {"type": "run", "data": {"stdout": "lux=312.4\n", "stderr": "", "exit_code": 0, "timed_out": False}},
    {"type": "done", "data": "Read 312.4 lux"},
]


def run(goal: str):
    for i, event in enumerate(EVENTS):
        if i:
            time.sleep(1)
        yield event
