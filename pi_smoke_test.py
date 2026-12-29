"""Manual smoke test against the real Pi (not part of pytest): python pi_smoke_test.py"""
from hardware import run_on_pi

HELLO = 'print("hello")'

BLINK = """
from gpiozero import LED
from time import sleep

led = LED(27)
for _ in range(3):
    led.on()
    sleep(0.5)
    led.off()
    sleep(0.5)
print("blinked 3 times")
"""

CRASH = 'raise ValueError("this script fails on purpose")'

LOOP = """
while True:
    pass
"""

for name, code, timeout_s in [
    ("hello", HELLO, 15),
    ("blink GPIO27", BLINK, 15),
    ("exception", CRASH, 15),
    ("infinite loop", LOOP, 5),  # short timeout so the test doesn't take 15s
]:
    print(f"--- {name} ---")
    print(run_on_pi(code, timeout_s))
