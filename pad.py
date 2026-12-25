"""Virtual gamepad for Linux via uinput.

Creates an Xbox 360-style controller (USB vendor 0x045e / product 0x028e)
that the kernel exposes as a real evdev joystick device, so SDL2, Steam
Input and most games see it as a standard gamepad.

Zero dependencies: talks to /dev/uinput with ioctl/write directly.
The user running this must be able to write to /dev/uinput (be in the
"input" group, or run as root).

Usage as a library:

    from pad import VirtualGamepad
    pad = VirtualGamepad()
    pad.tap("a")
    pad.stick("left", 0.8, 0.0)
    pad.trigger("rt", 100)
    pad.dpad("up")
    pad.close()

Usage as a demo (presses buttons, moves sticks, etc.):

    python3 pad.py
"""

import fcntl
import math
import os
import struct
import threading
import time

# ---------------------------------------------------------------------------
# Kernel event codes (linux/input-event-codes.h)
# ---------------------------------------------------------------------------

EV_SYN = 0x00
EV_KEY = 0x01
EV_ABS = 0x03
SYN_REPORT = 0x00

BUS_USB = 0x03

# Xbox 360 controller identity — this is what SDL's gamecontroller
# database recognises as a standard pad.
VENDOR_ID = 0x045e    # Microsoft
PRODUCT_ID = 0x028e   # Xbox Controller
DEVICE_VERSION = 0x0112
DEVICE_NAME = "MCP Virtual Gamepad"

BTN_SOUTH, BTN_EAST, BTN_C, BTN_NORTH = 0x130, 0x131, 0x132, 0x133
BTN_TL, BTN_TR = 0x136, 0x137
BTN_SELECT, BTN_START, BTN_MODE = 0x13A, 0x13B, 0x13C
BTN_THUMBL, BTN_THUMBR = 0x13D, 0x13E

ABS_X, ABS_Y, ABS_RX, ABS_RY = 0, 1, 2, 3
ABS_Z, ABS_RZ = 0x19, 0x1A          # left / right trigger (analog)
ABS_HAT0X, ABS_HAT0Y = 0x10, 0x11   # d-pad

STICK_MAX = 32767
TRIGGER_MAX = 1023

# Canonical button names -> kernel key codes
BUTTON_CODES = {
    "a": BTN_SOUTH,
    "b": BTN_EAST,
    "x": BTN_C,
    "y": BTN_NORTH,
    "lb": BTN_TL,
    "rb": BTN_TR,
    "back": BTN_SELECT,
    "start": BTN_START,
    "guide": BTN_MODE,
    "l3": BTN_THUMBL,   # left stick click
    "r3": BTN_THUMBR,   # right stick click
}

BUTTON_ALIASES = {
    "a": "a", "south": "a", "cross": "a", "button_a": "a",
    "b": "b", "east": "b", "circle": "b", "button_b": "b",
    "x": "x", "west": "x", "square": "x", "button_x": "x",
    "y": "y", "north": "y", "triangle": "y", "button_y": "y",
    "lb": "lb", "l1": "lb", "left_bumper": "lb", "left_shoulder": "lb",
    "rb": "rb", "r1": "rb", "right_bumper": "rb", "right_shoulder": "rb",
    "back": "back", "select": "back", "share": "back",
    "start": "start", "options": "start", "menu": "start",
    "guide": "guide", "xbox": "guide", "home": "guide",
    "ps": "guide", "ps_button": "guide",
    "l3": "l3", "left_stick_click": "l3", "left_stick_press": "l3", "thumbl": "l3",
    "r3": "r3", "right_stick_click": "r3", "right_stick_press": "r3", "thumbr": "r3",
}

TRIGGER_CODES = {"lt": ABS_Z, "rt": ABS_RZ}
TRIGGER_ALIASES = {
    "lt": "lt", "l2": "lt", "left_trigger": "lt", "lefttrigger": "lt",
    "rt": "rt", "r2": "rt", "right_trigger": "rt", "righttrigger": "rt",
}

STICK_AXES = {"left": (ABS_X, ABS_Y), "right": (ABS_RX, ABS_RY)}
STICK_ALIASES = {
    "left": "left", "l": "left", "left_stick": "left", "leftstick": "left",
    "right": "right", "r": "right", "right_stick": "right", "rightstick": "right",
}

DPAD_VALUES = {  # canonical direction -> (ABS_HAT0X, ABS_HAT0Y)
    "up": (0, -1),
    "down": (0, 1),
    "left": (-1, 0),
    "right": (1, 0),
    "center": (0, 0),
    "neutral": (0, 0),
    "release": (0, 0),
    "none": (0, 0),
}
DPAD_ALIASES = {
    "up": "up", "north": "up", "dpad_up": "up", "d_up": "up",
    "down": "down", "south": "down", "dpad_down": "down", "d_down": "down",
    "left": "left", "west": "left", "dpad_left": "left", "d_left": "left",
    "right": "right", "east": "right", "dpad_right": "right", "d_right": "right",
    "center": "center", "neutral": "center", "release": "center",
    "none": "center", "dpad_center": "center", "dpad_release": "center",
    "dpad_neutral": "center",
}

# ---------------------------------------------------------------------------
# uinput ioctl plumbing
# ---------------------------------------------------------------------------

_IOC_WRITE = 1  # direction bit for _ioc(); shifted by 30 inside _ioc()


def _ioc(direction, nr, size, typ=ord("U")):
    return ((direction & 3) << 30) | (size << 16) | (typ << 8) | nr


UI_DEV_CREATE = _ioc(0, 1, 0)
UI_DEV_DESTROY = _ioc(0, 2, 0)
UI_DEV_SETUP = _ioc(_IOC_WRITE, 3, 92)     # struct uinput_setup: HHHH + char[80] + I
UI_SET_EVBIT = _ioc(_IOC_WRITE, 100, 4)
UI_SET_KEYBIT = _ioc(_IOC_WRITE, 101, 4)
UI_SET_ABSBIT = _ioc(_IOC_WRITE, 103, 4)
UI_ABS_SETUP = _ioc(_IOC_WRITE, 4, 28)     # struct uinput_abs_setup: H + pad + 6 x i

# struct input_event { struct timeval time; __u16 type; __u16 code; __s32 value; }
_EVENT_FMT = "@llHHi"
assert struct.calcsize(_EVENT_FMT) in (16, 24), "unexpected input_event size"


def resolve_button(name: str) -> str:
    """Map a user-supplied button name to its canonical name."""
    key = str(name).strip().lower().replace("-", "_").replace(" ", "_")
    if key in BUTTON_ALIASES:
        return BUTTON_ALIASES[key]
    raise ValueError(
        f"unknown button {name!r}. Valid buttons: "
        + ", ".join(sorted(BUTTON_CODES))
    )


def resolve_trigger(name: str) -> str:
    key = str(name).strip().lower().replace("-", "_").replace(" ", "_")
    if key in TRIGGER_ALIASES:
        return TRIGGER_ALIASES[key]
    raise ValueError(f"unknown trigger {name!r}. Valid triggers: lt, rt")


def resolve_stick(name: str) -> str:
    key = str(name).strip().lower().replace("-", "_").replace(" ", "_")
    if key in STICK_ALIASES:
        return STICK_ALIASES[key]
    raise ValueError(f"unknown stick {name!r}. Valid sticks: left, right")


def resolve_dpad(name: str) -> str:
    key = str(name).strip().lower().replace("-", "_").replace(" ", "_")
    if key in DPAD_ALIASES:
        return DPAD_ALIASES[key]
    raise ValueError(
        f"unknown d-pad direction {name!r}. Valid: "
        + ", ".join(sorted(set(DPAD_VALUES)))
    )


def _clamp(value, lo, hi):
    return max(lo, min(hi, float(value)))


def _set_bit(fd, cmd, code):
    """Enable an EV_KEY/EV_ABS/EV_SYN bit.

    Older kernels take a pointer to int; kernel 7.x takes the code directly
    in the ioctl argument. Try the documented pointer form first, then the
    register form.
    """
    try:
        fcntl.ioctl(fd, cmd, struct.pack("i", code))
    except OSError:
        fcntl.ioctl(fd, cmd, code)


class VirtualGamepad:
    """A virtual Xbox-360-style gamepad backed by /dev/uinput.

    All methods are thread-safe. Triggers take values 0..100, sticks take
    x/y in -1..1 (y negative = up, matching screen/game conventions).
    """

    def __init__(self, device_path="/dev/uinput", name=DEVICE_NAME):
        self._lock = threading.Lock()
        try:
            self._fd = os.open(device_path, os.O_WRONLY | os.O_NONBLOCK)
        except OSError as e:
            raise OSError(
                f"cannot open {device_path}: {e}. "
                "Add your user to the 'input' group or run as root."
            ) from e
        try:
            self._setup(name)
        except BaseException:
            os.close(self._fd)
            raise

        # Mirrors of the current state (for state() / reset())
        self._buttons = {b: False for b in BUTTON_CODES}
        self._triggers = {"lt": 0.0, "rt": 0.0}
        self._sticks = {"left": (0.0, 0.0), "right": (0.0, 0.0)}
        self._dpad = "center"

    # -- low level ----------------------------------------------------------

    def _setup(self, name: str):
        setup = struct.pack(
            "HHHH80sI",
            BUS_USB, VENDOR_ID, PRODUCT_ID, DEVICE_VERSION,
            name.encode("utf-8")[:80].ljust(80, b"\0"),
            0,  # ff_effects_max
        )
        fcntl.ioctl(self._fd, UI_DEV_SETUP, setup)

        for evbit in (EV_SYN, EV_KEY, EV_ABS):
            _set_bit(self._fd, UI_SET_EVBIT, evbit)
        for code in BUTTON_CODES.values():
            _set_bit(self._fd, UI_SET_KEYBIT, code)
        for code in (ABS_X, ABS_Y, ABS_RX, ABS_RY,
                     ABS_Z, ABS_RZ, ABS_HAT0X, ABS_HAT0Y):
            _set_bit(self._fd, UI_SET_ABSBIT, code)

        # (code, minimum, maximum, fuzz)
        axes = (
            (ABS_X, -STICK_MAX, STICK_MAX, 16),
            (ABS_Y, -STICK_MAX, STICK_MAX, 16),
            (ABS_RX, -STICK_MAX, STICK_MAX, 16),
            (ABS_RY, -STICK_MAX, STICK_MAX, 16),
            (ABS_Z, 0, TRIGGER_MAX, 2),
            (ABS_RZ, 0, TRIGGER_MAX, 2),
            (ABS_HAT0X, -1, 1, 0),
            (ABS_HAT0Y, -1, 1, 0),
        )
        for code, lo, hi, fuzz in axes:
            # struct uinput_abs_setup: u16 code, 2 pad, input_absinfo(6 x i32)
            abs_setup = struct.pack("@HH6i", code, 0, 0, lo, hi, fuzz, 0, 0)
            fcntl.ioctl(self._fd, UI_ABS_SETUP, abs_setup)

        fcntl.ioctl(self._fd, UI_DEV_CREATE)

    def _emit(self, events):
        """Write (type, code, value) triples followed by one SYN_REPORT."""
        now = time.time()
        sec = int(now)
        usec = int((now - sec) * 1_000_000)
        buf = b"".join(
            struct.pack(_EVENT_FMT, sec, usec, t, c, v) for (t, c, v) in events
        )
        buf += struct.pack(_EVENT_FMT, sec, usec, EV_SYN, SYN_REPORT, 0)
        os.write(self._fd, buf)

    # -- buttons --------------------------------------------------------------

    def press(self, button: str):
        """Press a button and keep it held until release()."""
        canon = resolve_button(button)
        with self._lock:
            self._buttons[canon] = True
            self._emit([(EV_KEY, BUTTON_CODES[canon], 1)])

    def release(self, button: str):
        """Release a held button (no-op if it was not pressed)."""
        canon = resolve_button(button)
        with self._lock:
            if self._buttons[canon]:
                self._buttons[canon] = False
                self._emit([(EV_KEY, BUTTON_CODES[canon], 0)])

    def tap(self, button: str, hold_s: float = 0.12):
        """Press and release a button (blocks for hold_s seconds)."""
        self.press(button)
        try:
            time.sleep(max(0.0, hold_s))
        finally:
            self.release(button)

    # -- analog triggers ------------------------------------------------------

    def trigger(self, trigger: str, value: float):
        """Set an analog trigger (lt/rt) to a value in 0..100."""
        canon = resolve_trigger(trigger)
        value = _clamp(value, 0.0, 100.0)
        with self._lock:
            self._triggers[canon] = value
            self._emit([(EV_ABS, TRIGGER_CODES[canon], int(round(value / 100.0 * TRIGGER_MAX)))])

    # -- analog sticks --------------------------------------------------------

    def stick(self, stick: str, x: float, y: float):
        """Move an analog stick (left/right) to x,y in -1..1 (y negative = up)."""
        canon = resolve_stick(stick)
        x = _clamp(x, -1.0, 1.0)
        y = _clamp(y, -1.0, 1.0)
        ax, ay = STICK_AXES[canon]
        with self._lock:
            self._sticks[canon] = (x, y)
            self._emit([
                (EV_ABS, ax, int(round(x * STICK_MAX))),
                (EV_ABS, ay, int(round(y * STICK_MAX))),
            ])

    def center_sticks(self):
        """Return both sticks to the neutral position."""
        with self._lock:
            for canon, (ax, ay) in STICK_AXES.items():
                if self._sticks[canon] != (0.0, 0.0):
                    self._sticks[canon] = (0.0, 0.0)
                    self._emit([
                        (EV_ABS, ax, 0),
                        (EV_ABS, ay, 0),
                    ])

    # -- d-pad ------------------------------------------------------------------

    def dpad(self, direction: str):
        """Point the d-pad: up/down/left/right, or center to release."""
        canon = resolve_dpad(direction)
        hx, hy = DPAD_VALUES[canon]
        with self._lock:
            if self._dpad != canon:
                self._dpad = canon
                self._emit([(EV_ABS, ABS_HAT0X, hx), (EV_ABS, ABS_HAT0Y, hy)])

    # -- state --------------------------------------------------------------------

    def state(self) -> dict:
        """Current state of the pad (for introspection)."""
        with self._lock:
            return {
                "buttons": {b: held for b, held in self._buttons.items() if held},
                "triggers": dict(self._triggers),
                "sticks": {s: {"x": xy[0], "y": xy[1]} for s, xy in self._sticks.items()},
                "dpad": self._dpad,
            }

    def reset(self):
        """Release everything: all buttons up, triggers 0, sticks centered."""
        with self._lock:
            events = []
            for canon, held in self._buttons.items():
                if held:
                    self._buttons[canon] = False
                    events.append((EV_KEY, BUTTON_CODES[canon], 0))
            for canon in self._triggers:
                if self._triggers[canon] != 0.0:
                    self._triggers[canon] = 0.0
                    events.append((EV_ABS, TRIGGER_CODES[canon], 0))
            for canon, (ax, ay) in STICK_AXES.items():
                if self._sticks[canon] != (0.0, 0.0):
                    self._sticks[canon] = (0.0, 0.0)
                    events.append((EV_ABS, ax, 0))
                    events.append((EV_ABS, ay, 0))
            if self._dpad != "center":
                self._dpad = "center"
                events.append((EV_ABS, ABS_HAT0X, 0))
                events.append((EV_ABS, ABS_HAT0Y, 0))
            if events:
                self._emit(events)

    # -- lifecycle -----------------------------------------------------------------

    def close(self):
        """Destroy the virtual device."""
        try:
            fcntl.ioctl(self._fd, UI_DEV_DESTROY)
        finally:
            os.close(self._fd)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


# ---------------------------------------------------------------------------
# CLI demo
# ---------------------------------------------------------------------------

def _demo(pad: VirtualGamepad):
    print("Demo: pressing face buttons...")
    for b in ("a", "b", "x", "y"):
        pad.tap(b)
    print("Demo: start/back/guide...")
    for b in ("start", "back", "guide"):
        pad.tap(b)
    print("Demo: left stick circle...")
    steps = 60
    for i in range(steps):
        ang = i / steps * 2 * math.pi
        pad.stick("left", math.cos(ang), math.sin(ang))
        time.sleep(0.03)
    pad.center_sticks()
    print("Demo: right stick drift...")
    pad.stick("right", 0.7, -0.7)
    time.sleep(0.5)
    pad.center_sticks()
    print("Demo: right trigger ramp...")
    for v in range(0, 101, 10):
        pad.trigger("rt", v)
        time.sleep(0.06)
    pad.trigger("rt", 0)
    print("Demo: d-pad...")
    for d in ("up", "right", "down", "left"):
        pad.dpad(d)
        time.sleep(0.2)
    pad.dpad("center")
    print("Demo: hold LB for 1s...")
    pad.press("lb")
    time.sleep(1.0)
    pad.release("lb")
    print("Demo done.")


if __name__ == "__main__":
    with VirtualGamepad() as pad:
        print(f"Virtual gamepad created: {DEVICE_NAME}")
        print("It should appear as a joystick (Xbox 360 style).")
        print("Verify in another terminal with:  evtest   (or jstest-gtk)")
        try:
            _demo(pad)
        except KeyboardInterrupt:
            pass