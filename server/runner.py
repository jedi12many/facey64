"""Start a game or program on the Ultimate, through its REST API.

A .prg or .crt is handed to the Ultimate's runners. A disk image is put in drive A,
the machine is reset, and LOAD"*",8,1 and RUN are typed for you by writing the C64's
keyboard buffer. Disks go in "unlinked": the program can write to them, but the image
file is never changed (so saved games are lost when the disk is taken out).
"""
import json
import os
import time
import urllib.parse
import urllib.request

import launch

DRIVE_MODE = {".d64": "1541", ".g64": "1541", ".d71": "1571", ".g71": "1571", ".d81": "1581"}
KEYBUF, KEYCOUNT = 0x0277, 0x00C6
READY = bytes([18, 5, 1, 4, 25, 46])            # "READY." in screen codes
BOOT_SECONDS = 2.0                              # before the screen is worth reading


def api(path: str, method: str = "PUT", raw: bool = False):
    """One call to the Ultimate. Raises RuntimeError when it fails or is refused."""
    c64 = os.environ.get("C64U_IP")
    if not c64:
        raise RuntimeError("C64U_IP is not set")
    secret = launch.password()
    request = urllib.request.Request(f"http://{c64}/v1/{path}", method=method,
                                     headers={"X-Password": secret} if secret else {})
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:
            body = reply.read()
    except OSError as e:
        raise RuntimeError(f"the ultimate at {c64}: {e}") from e
    if raw:
        return body
    try:                                        # a 200 can still carry errors
        errors = json.loads(body).get("errors") or []
    except (ValueError, AttributeError):
        errors = []
    if errors:
        raise RuntimeError(f"the ultimate refused: {'; '.join(map(str, errors))}")
    return body


def quoted(path: str) -> str:
    return urllib.parse.quote(path, safe="/")


def peek(address: int, length: int) -> bytes:
    return api(f"machine:readmem?address={address:04X}&length={length}", "GET", raw=True)


def poke(address: int, data: bytes) -> None:
    api(f"machine:writemem?address={address:04X}&data={data.hex().upper()}")


def wait(check, seconds: float, what: str) -> None:
    end = time.monotonic() + seconds
    while not check():
        if time.monotonic() > end:
            raise RuntimeError(f"the c64 never {what}")
        time.sleep(0.25)


def type_keys(text: str) -> None:
    """As if typed: the keyboard buffer holds ten, so a line goes in pieces."""
    data = text.upper().encode("ascii")         # these are the C64's unshifted letters
    for i in range(0, len(data), 10):
        wait(lambda: peek(KEYCOUNT, 1) == b"\0", 10, "took the keys")
        piece = data[i:i + 10]
        poke(KEYBUF, piece)
        poke(KEYCOUNT, bytes([len(piece)]))
    wait(lambda: peek(KEYCOUNT, 1) == b"\0", 10, "took the keys")


def mount(path: str) -> None:
    """Put a disk image in drive A, with the drive set to the kind that reads it."""
    api(f"drives/a:set_mode?mode={DRIVE_MODE[os.path.splitext(path)[1].lower()]}")
    api(f"drives/a:mount?image={quoted(path)}&mode=unlinked")


def run(path: str) -> None:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".prg":
        api(f"runners:run_prg?file={quoted(path)}")
    elif ext == ".crt":
        api(f"runners:run_crt?file={quoted(path)}")
    elif ext in DRIVE_MODE:
        mount(path)
        api("machine:reset")
        time.sleep(BOOT_SECONDS)
        wait(lambda: READY in peek(0x0400, 1000), 20, "came to READY")
        type_keys('load"*",8,1\r')
        time.sleep(0.5)
        type_keys_later("run\r")
    else:
        raise RuntimeError(f"no way to start a {ext} file")


def type_keys_later(text: str) -> None:
    """Leave keys in the buffer while a load is under way: BASIC reads them when it is
    done, so nothing has to watch the C64 (and disturb the load) meanwhile."""
    data = text.upper().encode("ascii")
    poke(KEYBUF, data)
    poke(KEYCOUNT, bytes([len(data)]))


def stop() -> None:
    """Reset the machine, empty drive A and set it back to a 1541."""
    api("machine:reset")
    for call in ("drives/a:remove", "drives/a:set_mode?mode=1541"):
        try:
            api(call)
        except RuntimeError as e:
            print(e)
