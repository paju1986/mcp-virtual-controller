#!/usr/bin/env python3
"""MCP server that exposes a virtual gamepad.

Starts a virtual Xbox-360-style gamepad (via Linux uinput) and exposes it
over MCP (stdio) so an AI agent can drive a videogame: press/hold buttons,
move sticks, pull triggers, use the d-pad.

Run it with:  python3 server.py
(it speaks MCP on stdin/stdout; configure it in your MCP client)
"""

import sys

try:
    from mcp.server.mcpserver import MCPServer  # mcp 2.x
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # mcp 1.x

from pad import (
    BUTTON_CODES,
    DPAD_VALUES,
    STICK_AXES,
    TRIGGER_CODES,
    VirtualGamepad,
    resolve_button,
    resolve_dpad,
    resolve_stick,
    resolve_trigger,
)

mcp = MCPServer("virtual-gamepad")

try:
    pad = VirtualGamepad()
except OSError as e:
    print(f"virtual-gamepad: {e}", file=sys.stderr)
    sys.exit(1)


def _err(e: Exception) -> str:
    return f"ERROR: {e}"


@mcp.tool()
def gamepad_press(button: str, hold_ms: int = 120) -> str:
    """Press a gamepad button for a short moment (a tap).

    Use this for one-shot actions: A = confirm/jump, B = cancel, X/Y,
    Start, etc. hold_ms is how long the button stays down (default 120 ms,
    which is enough for any game to register it). For combos or sustained
    input (running, aiming), use gamepad_hold / gamepad_release instead.

    Args:
        button: Button name: a, b, x, y, lb, rb, back, start, guide, l3, r3
            (aliases accepted: cross/circle/square/triangle, l1/r1, select,
            options, xbox/home, left_stick/right_stick click, ...)
        hold_ms: How long to keep the button pressed, in milliseconds.
    """
    try:
        pad.tap(button, hold_s=max(0, hold_ms) / 1000.0)
        return f"OK: pressed '{resolve_button(button)}' for {hold_ms} ms"
    except (ValueError, OSError) as e:
        return _err(e)


@mcp.tool()
def gamepad_hold(button: str) -> str:
    """Press a button and keep it held down until gamepad_release.

    Use for sustained input: holding A to accelerate, RB to aim, etc.
    Combine with gamepad_press on other buttons for combos.

    Args:
        button: Button name: a, b, x, y, lb, rb, back, start, guide, l3, r3
    """
    try:
        pad.press(button)
        return f"OK: '{resolve_button(button)}' is now held"
    except (ValueError, OSError) as e:
        return _err(e)


@mcp.tool()
def gamepad_release(button: str) -> str:
    """Release a button previously held with gamepad_hold.

    Args:
        button: Button name: a, b, x, y, lb, rb, back, start, guide, l3, r3
    """
    try:
        pad.release(button)
        return f"OK: '{resolve_button(button)}' released"
    except (ValueError, OSError) as e:
        return _err(e)


@mcp.tool()
def gamepad_trigger(trigger: str, value: float) -> str:
    """Set an analog trigger to a position between 0 (released) and 100 (fully pulled).

    Args:
        trigger: "lt" (left trigger / L2) or "rt" (right trigger / R2).
        value: Trigger position, 0..100 (clamped).
    """
    try:
        pad.trigger(trigger, value)
        return f"OK: {resolve_trigger(trigger)} at {value:g}"
    except (ValueError, OSError) as e:
        return _err(e)


@mcp.tool()
def gamepad_stick(stick: str, x: float, y: float) -> str:
    """Move an analog stick to a position.

    x,y are in -1..1 (clamped). x positive = right; y positive = DOWN,
    y negative = UP (screen convention: up is -1). Example: walk forward
    with the left stick = gamepad_stick("left", 0, -1). Diagonals like
    (0.7, -0.7) work. Call again with new values to steer; the stick stays
    where you put it until you move or center it.

    Args:
        stick: "left" or "right".
        x: Horizontal position, -1 (full left) .. 1 (full right).
        y: Vertical position, -1 (full up) .. 1 (full down).
    """
    try:
        pad.stick(stick, x, y)
        return f"OK: {resolve_stick(stick)} stick at x={x:g}, y={y:g}"
    except (ValueError, OSError) as e:
        return _err(e)


@mcp.tool()
def gamepad_center_sticks() -> str:
    """Return both analog sticks to the neutral (centered) position."""
    try:
        pad.center_sticks()
        return "OK: both sticks centered"
    except OSError as e:
        return _err(e)


@mcp.tool()
def gamepad_dpad(direction: str) -> str:
    """Point the d-pad in a direction, or release it with "center".

    Useful for menu navigation and for games that use the d-pad.

    Args:
        direction: "up", "down", "left", "right", or "center" to release.
    """
    try:
        pad.dpad(direction)
        return f"OK: d-pad {resolve_dpad(direction)}"
    except (ValueError, OSError) as e:
        return _err(e)


@mcp.tool()
def gamepad_state() -> dict:
    """Get the current state of the virtual gamepad.

    Returns which buttons are held, trigger positions (0-100), stick
    positions (-1..1) and the d-pad direction.
    """
    return pad.state()


@mcp.tool()
def gamepad_reset() -> str:
    """Release everything: all buttons up, triggers at 0, sticks centered,
    d-pad released. Use after finishing a sequence or when stuck."""
    try:
        pad.reset()
        return "OK: gamepad reset"
    except OSError as e:
        return _err(e)


@mcp.tool()
def gamepad_help() -> str:
    """List every control this virtual gamepad supports.

    The pad appears to games as an Xbox 360 controller over USB.
    """
    return (
        "Virtual Xbox-360-style gamepad controls:\n"
        f"- Buttons (gamepad_press/hold/release): {', '.join(sorted(BUTTON_CODES))}\n"
        f"- Triggers (gamepad_trigger, 0-100): {', '.join(sorted(TRIGGER_CODES))}\n"
        f"- Sticks (gamepad_stick, x/y in -1..1, y negative = up): {', '.join(sorted(STICK_AXES))}\n"
        f"- D-pad (gamepad_dpad): {', '.join(sorted(set(DPAD_VALUES)))}\n"
        "- gamepad_state: read current state; gamepad_reset: release all.\n"
        "Tips: use gamepad_hold + gamepad_press for combos; analog sticks stay "
        "where you leave them; most games read this as a standard Xbox controller."
    )


if __name__ == "__main__":
    mcp.run()  # stdio transport