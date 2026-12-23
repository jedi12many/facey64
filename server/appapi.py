"""What the config app (screen/app.html, at /app on port 6465) asks for.

Everything is JSON. handle() gets the method, the path and the body, and returns (status, data).
The app lives on this machine only unless APP_LAN=1 (screen.py checks that). Nothing here shows the
API key or the Ultimate's password; only whether they are set.

Settings are read from and written to ~/.facey64/config, keeping every comment and line it does
not know about. Most settings need a restart to take effect; the face, the character and music
are changed live, through the server's own loop (screens.control).
"""
import json
import os
import re
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import characters
import config
import music
from brain import FACTS, SITES

HOME = config.HOME
LOG = HOME / "server.log"
NAME = re.compile(r"^[a-z0-9_-]{1,32}$")
KEY = re.compile(r"^[A-Z][A-Z0-9_]*$")

# group, setting, label, kind, default, help. kind: text, number, bool (1/0), choice:a|b
SETTINGS = [
    ("Machines", "C64U_IP", "C64 Ultimate address", "text", "", "Where the Ultimate is on your network."),
    ("Machines", "AUTOLAUNCH", "Start the C64 program when it gets the face", "bool", "1", "When you give the face to the C64 (and it is not connected), run face.prg on the Ultimate. 0 means you start it yourself (bot launch). It is never started at boot."),
    ("Machines", "PORT", "C64 port", "number", "6464", "The port the C64 program connects to."),
    ("Machines", "SCREEN", "Face on this machine's screen", "bool", "1", "0 turns the screen page and this app off."),
    ("Machines", "SCREEN_PORT", "Screen and app port", "number", "6465", ""),
    ("Machines", "SCREEN_HOST", "Screen page listens on", "text", "127.0.0.1", "0.0.0.0 lets other devices on your network open the screen page. There is no login."),
    ("Machines", "APP_LAN", "Open this app from other devices", "bool", "0", "Only with SCREEN_HOST=0.0.0.0. Anyone on your network could then change these settings."),
    ("Character", "PERSONA", "Character at start", "text", "tenant", "monty, tenant, juno, bit, or one of yours."),
    ("Character", "STYLE", "Makeover", "choice:|facey77", "", "facey77 gives everything the 1977 look."),
    ("Character", "LOCATION", "Where you live", "text", "", "Town or ZIP, for weather questions."),
    ("Voice", "PIPER_MODEL", "Default voice", "text", "", "A Piper voice name in ~/.facey64/voices, or a path to a .onnx file."),
    ("Voice", "PITCH", "Default pitch", "number", "1", "Above 1 is brighter, below 1 is deeper."),
    ("Voice", "SYNTH", "Default digital voice", "text", "", "amiga, or amiga m3 and so on; blank is Piper."),
    ("Voice", "LEAD_MS", "Silence before speech (ms)", "number", "0", "For outputs that swallow the start of a sound."),
    ("Listening", "MIC", "Microphone", "text", "plughw:CARD=SoloCast", "ALSA device name."),
    ("Listening", "WHISPER_MODEL", "Speech recognition model", "text", "base.en", "A bigger one is slower and more accurate."),
    ("Listening", "WAKE", "Wake word (hey facey)", "bool", "1", ""),
    ("Listening", "WAKE_MUSIC", "Listen for it while music plays", "bool", "0", "The mic may hear the music."),
    ("Brain", "TENANT_MODEL", "Model for conversation", "text", "claude-haiku-5-5", "Any Claude model name."),
    ("Brain", "WEB", "Web search", "bool", "1", ""),
    ("Games", "GAMES_ROOT", "Games and programs on the Ultimate", "text", "/", "Where to look for .prg, disk images and cartridges (then: bot games)."),
    ("Music", "MUSIC_DIR", "Your music folder", "text", "~/Music", "Songs here play on the screen page."),
    ("Music", "MUSIC_AUTOPLAY", "Carry on with the next song", "bool", "1", ""),
    ("Music", "MUSIC_MODE", "SID player", "choice:facey|ultimate", "facey", "facey plays tunes inside his face; ultimate uses the Ultimate's own player."),
    ("Music", "MUSIC_SECONDS", "Seconds of each SID tune", "number", "180", ""),
    ("Music", "MUSIC_PRG", "Include .prg music programs", "bool", "1", ""),
    ("Music", "SID_ROOT", "SID collection on the Ultimate", "text", "/", "Where your .sid files are (then: bot sids)."),
    ("Music", "COMPOSE_MODEL", "Model that writes original music", "text", "claude-sonnet-5-5", ""),
    ("Music", "MUSIC_MINUTES", "Minutes before facey returns", "number", "5", "Only with the Ultimate's player."),
    ("Music", "MUSIC_DELAY", "Seconds before a tune starts", "number", "3", "Only with the Ultimate's player."),
]
KNOWN = {s[1] for s in SETTINGS}
HEADERS = ("voice", "pitch", "hello", "face", "synth", "robot")


# ---- the config file
def read_config() -> tuple[str, dict]:
    try:
        text = config.FILE.read_text(encoding="utf-8-sig")
    except OSError:
        text = ""
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            name, value = line.split("=", 1)
            values[name.strip()] = value.strip().strip("\"'")
    return text, values


def write_text(path: Path, text: str, mode: int = 0o600) -> None:
    HOME.mkdir(mode=0o700, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, mode)
    tmp.replace(path)


def save_settings(changes: dict) -> None:
    """Set each NAME to its value (blank removes the line), keeping everything else as it is."""
    text, _ = read_config()
    lines = text.splitlines()
    for name, value in changes.items():
        if not KEY.match(name) or "\n" in str(value) or "\r" in str(value):
            raise ValueError(f"not a setting: {name}")
        value = str(value).strip()
        live = [i for i, l in enumerate(lines)
                if re.match(rf"\s*{re.escape(name)}\s*=", l)]
        if not value:
            for i in reversed(live):
                del lines[i]
        elif live:
            lines[live[-1]] = f"{name}={value}"
            for i in reversed(live[:-1]):
                del lines[i]
        else:
            lines.append(f"{name}={value}")
    write_text(config.FILE, "\n".join(lines).rstrip("\n") + "\n")


# ---- characters
def character(name: str) -> dict:
    settings, text = characters.load(name)
    mine = (characters.MINE / f"{name}.txt").is_file()
    bundled = name == "tenant" or (characters.BUNDLED / f"persona-{name}.txt").is_file()
    return {"name": name, "settings": {k: settings.get(k, "") for k in HEADERS},
            "text": text, "custom": mine, "bundled": bundled}


def save_character(name: str, settings: dict, text: str) -> None:
    head = [f"# {k}: {str(settings[k]).strip()}" for k in HEADERS
            if str(settings.get(k, "")).strip() and "\n" not in str(settings[k])]
    characters.MINE.mkdir(parents=True, exist_ok=True)
    write_text(characters.MINE / f"{name}.txt", "\n".join(head + ["", text.strip(), ""]), 0o644)


def voices() -> list:
    found = sorted(p.name.removesuffix(".onnx") for p in (HOME / "voices").glob("*.onnx"))
    return found


# ---- the library
def library() -> dict:
    files = music.library()
    cut = len(music.LOCAL)
    return {"root": str(music.local_root()), "count": len(files), "files": files[:6000],
            "fav": [p[cut:] for p in music.favourites() if music.is_local(p)],
            "dis": [p[cut:] for p in music.dislikes() if music.is_local(p)]}


# ---- the log
def tail(path: Path, lines: int) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 60000))
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return "\n".join(data.splitlines()[-lines:])


# ---- the calls
def handle(method: str, raw: str, body: bytes, screens) -> tuple[int, object]:
    url = urlparse(raw)
    parts = [p for p in url.path.split("/") if p][1:]          # after "api"
    query = parse_qs(url.query)
    try:
        data = json.loads(body) if body else {}
    except ValueError:
        return 400, {"error": "bad JSON"}
    if not isinstance(data, dict):
        return 400, {"error": "bad JSON"}
    where, rest = (parts + [""])[0], parts[1:]

    if method == "GET" and where == "state":
        out = screens.status()
        out["key_set"] = bool(out.get("brain"))
        out["password_set"] = bool(os.environ.get("C64U_PASSWORD") or (Path.home() / "c64.pwd").is_file())
        out["music_dir"] = str(music.local_root())
        return 200, out

    if method == "POST" and where == "face" and data.get("face") in ("c64", "screen"):
        screens.control("face", data["face"])
        return 200, {"ok": True}
    if method == "POST" and where == "persona" and NAME.match(str(data.get("name", ""))):
        screens.control("persona", data["name"])
        return 200, {"ok": True}
    if method == "POST" and where == "say" and str(data.get("text", "")).strip():
        screens.control("say", str(data["text"])[:500])
        return 200, {"ok": True}
    if method == "POST" and where == "music" and data.get("action") in ("stop", "next", "play"):
        arg = str(data.get("path", ""))
        if data["action"] == "play" and (not music.is_local(arg) or arg[len(music.LOCAL):] not in music.library()):
            return 400, {"error": "not in the library"}
        screens.control(data["action"], arg)
        return 200, {"ok": True}

    if method == "POST" and where == "rate" and data.get("action") in ("up", "down"):
        path = str(data.get("path", ""))
        if "\t" in path or "\n" in path:
            return 400, {"error": "bad path"}
        screens.control("rate", f"{data['action']}\t{path}")
        return 200, {"ok": True}

    if where == "settings":
        text, values = read_config()
        if method == "GET":
            return 200, {"schema": [dict(zip(("group", "key", "label", "kind", "default", "help"), s))
                                    for s in SETTINGS],
                         "values": values, "raw": text, "path": str(config.FILE),
                         "other": sorted(k for k in values if k not in KNOWN)}
        if method == "PUT" and rest == ["raw"] and isinstance(data.get("text"), str):
            write_text(config.FILE, data["text"].rstrip("\n") + "\n")
            return 200, {"ok": True}
        if method == "PUT" and isinstance(data.get("values"), dict):
            try:
                save_settings({k: v for k, v in data["values"].items() if isinstance(v, (str, int))})
            except ValueError as e:
                return 400, {"error": str(e)}
            return 200, {"ok": True}

    if where == "characters":
        if method == "GET" and not rest:
            return 200, {"characters": [character(n) for n in characters.names()],
                         "voices": voices(), "active": screens.status().get("persona")}
        if rest and NAME.match(rest[0]):
            name = rest[0]
            if method == "PUT" and isinstance(data.get("settings"), dict) and isinstance(data.get("text"), str):
                save_character(name, data["settings"], data["text"])
                return 200, {"ok": True}
            if method == "DELETE":
                mine = characters.MINE / f"{name}.txt"
                mine.unlink(missing_ok=True)
                return 200, {"ok": True}

    if where == "library" and method == "GET":
        return 200, library()

    if where == "files" and rest and rest[0] in ("memory", "sites"):
        path = FACTS if rest[0] == "memory" else SITES
        if method == "GET":
            try:
                return 200, {"text": path.read_text(encoding="utf-8")}
            except OSError:
                return 200, {"text": ""}
        if method == "PUT" and isinstance(data.get("text"), str):
            write_text(path, data["text"].rstrip("\n") + ("\n" if data["text"].strip() else ""))
            return 200, {"ok": True}

    if where == "log" and method == "GET":
        n = min(int((query.get("n") or ["80"])[0]), 400) if (query.get("n") or ["80"])[0].isdigit() else 80
        return 200, {"text": tail(LOG, n)}

    if where == "restart" and method == "POST":
        if not os.environ.get("INVOCATION_ID"):
            return 200, {"ok": False, "error": "not running as a service here: restart it yourself (bot restart)"}
        threading.Timer(0.6, lambda: os._exit(3)).start()      # the service starts it again
        return 200, {"ok": True}

    return 404, {"error": "no such call"}
