# MCP Virtual Controller

A virtual gamepad for Linux that exposes an **MCP server**, so AI agents can
control videogames: press buttons, hold them, move analog sticks, pull
triggers and use the d-pad.

The pad is created through the kernel's `uinput` subsystem and presents
itself as an **Xbox 360 controller** (USB vendor `045e`, product `028e`),
which SDL2, Steam Input and most games recognise as a standard gamepad —
no drivers, no X11/Wayland focus needed, it works with fullscreen games.

```
┌─────────────┐   MCP (stdio)   ┌──────────────────┐   uinput   ┌───────────────┐
│ AI agent    │ ───────────────▶│ mcp-virtual-     │ ──────────▶│ virtual       │
│ ( Goose,    │  gamepad_press, │ controller       │  /dev/     │ "gamepad"     │
│  Claude,…)  │  gamepad_stick… │ (server.py)      │  uinput    │ (evdev joystick│
└─────────────┘                 └──────────────────┘            │  seen by game)│
                                                                └───────────────┘
```

## Requirements

- Linux with `/dev/uinput` (standard on any distro)
- Your user must be able to write to `/dev/uinput` — usually by being in
  the `input` group (`groups` to check; `sudo usermod -aG input $USER` to fix,
  then re-login)
- Python 3.10+

## Install

```bash
cd ~/Agents/mcp-virtual-controller
python3 -m venv .venv          # already done
.venv/bin/pip install -r requirements.txt
```

The only dependency is the official `mcp` Python SDK. The virtual pad
itself (`pad.py`) has **zero dependencies** — it talks to `/dev/uinput`
with `ioctl`/`write` directly, and handles both the old (pointer) and
new (register) uinput ioctl ABIs.

## Usage

### 1. Test the pad without any agent

```bash
python3 pad.py            # demo: taps buttons, circles the sticks, ramps triggers
```

In another terminal, verify with `evtest` (or `jstest-gtk`):

```bash
evtest /dev/input/eventN  # pick "MCP Virtual Gamepad"
```

### 2. Run the MCP server

```bash
.venv/bin/python server.py
```

It creates the virtual pad at startup and speaks MCP over stdio.
The pad exists while the server runs and disappears when it exits.

### 3. Configure your MCP client

Generic MCP client config (Claude Desktop, goose, etc.):

```json
{
  "mcpServers": {
    "virtual-gamepad": {
      "command": "/home/alberto/Agents/mcp-virtual-controller/.venv/bin/python",
      "args": ["/home/alberto/Agents/mcp-virtual-controller/server.py"]
    }
  }
}
```

Each client connection spawns its own server → its own virtual pad.
Run several instances if you need several pads (one per game/agent).

### 4. Let the agent play

The agent discovers the tools and drives the game, e.g.:

```
gamepad_hold(button="rb")          # aim down sights
gamepad_stick(stick="left", x=0, y=-1)   # walk forward
gamepad_press(button="a", hold_ms=80)    # interact
gamepad_trigger(trigger="rt", value=100) # shoot
gamepad_state()                    # check what's currently pressed
gamepad_reset()                    # release everything
```

## Tools

| Tool | What it does |
|------|--------------|
| `gamepad_press(button, hold_ms=120)` | momentary tap (a, b, x, y, lb, rb, back, start, guide, l3, r3 + aliases) |
| `gamepad_hold(button)` / `gamepad_release(button)` | press-and-hold for sustained input / combos |
| `gamepad_trigger(trigger, value)` | analog trigger `lt`/`rt`, 0–100 |
| `gamepad_stick(stick, x, y)` | analog stick `left`/`right`, x/y in −1..1 (y negative = up); stays where you leave it |
| `gamepad_center_sticks()` | both sticks back to neutral |
| `gamepad_dpad(direction)` | `up`/`down`/`left`/`right`/`center` |
| `gamepad_state()` | current state (held buttons, triggers, sticks, d-pad) |
| `gamepad_reset()` | release everything |
| `gamepad_help()` | control reference |

Button aliases are accepted (`cross`/`circle`/`square`/`triangle`, `l1`/`r1`,
`select`/`options`, `xbox`/`home`, …) — see `BUTTON_ALIASES` in `pad.py`.

## Files

- `pad.py` — the virtual gamepad (uinput, zero dependencies) + CLI demo
- `server.py` — the MCP server (stdio) exposing the pad as tools
- `test_mcp.py` — smoke test: starts the server, calls every kind of tool

## Troubleshooting

- **`cannot open /dev/uinput: Permission denied`** — add yourself to the
  `input` group and re-login, or run the server as root.
- **Game doesn't see the pad** — most games read controllers at startup;
  restart the game with the server already running. With Steam, enable
  "Steam Input" for the game (it maps the pad automatically).
- **Verify what the kernel sees** — `cat /proc/bus/input/devices` should
  show `MCP Virtual Gamepad` with `Bus=0003 Vendor=045e Product=028e`.
## License

GPL-3.0-or-later — see [LICENSE](LICENSE).
