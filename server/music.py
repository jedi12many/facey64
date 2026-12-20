#!/usr/bin/env python3
"""SID music: find tunes on the Ultimate, play them, keep favourites.

usage: music.py scan      list the .sid files on the Ultimate (once, or after adding more)

Two ways to play a tune (MUSIC_MODE):

  facey      the default. The tune is run here, in an emulator, and facey is sent
             the SID registers frame by frame; facey keeps its face and plays them
             from the REU. Nothing of the tune ever runs on the C64.
  ultimate   the Ultimate's own SID player, which replaces facey while the music
             plays; facey is started again after MUSIC_MINUTES (default 5).

Other settings: SID_ROOT (folder to scan, such as /USB0/HVSC; the smaller, the
faster), MUSIC_SECONDS (how much of a tune to play, default 180).
"""
import concurrent.futures
import hashlib
import io
import json
import ftplib
import os
import random
import re
import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import compose
import config
from pathlib import Path

from config import HOME

INDEX = HOME / "sids.txt"               # one path a line
FAVOURITES = HOME / "favourites.txt"    # one path a line
DISLIKES = HOME / "dislikes.txt"        # one path a line: never offered or picked again
PLAYS = HOME / "plays.json"             # path -> [times played, when last (seconds since 1970)]
MAX_FILES, MAX_DEPTH, MAX_SECONDS = 40000, 8, 600
NOW = ""                                # what is playing, as a path
BEFORE = (0, 0)                         # how many times NOW had played before this time, and when last
RECENT: list = []                       # what has played lately, oldest first
PROBLEM = ""                            # why the last tune could not be played
UNPLAYABLE = HOME / "unplayable.txt"    # path, a tab, why: tunes that cannot be played this way
CHECKED = HOME / "checked.txt"          # tunes known to render
CACHE = HOME / "rendered"
_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)

UNIX = re.compile(r"^([dl-])\S+\s+\d+\s+\S+\s+\S+\s+\d+\s+\S+\s+\d+\s+\S+\s+(.+)$")
DOS = re.compile(r"^\S+\s+\S+\s+(<DIR>|\d+)\s+(.+)$")


def _entries(ftp: ftplib.FTP, path: str) -> list[tuple[str, bool]]:
    """(name, is_folder) for everything in a folder."""
    try:
        return [(name, facts.get("type") == "dir")
                for name, facts in ftp.mlsd(path, facts=["type"])
                if facts.get("type") in ("dir", "file")]
    except (ftplib.error_perm, AttributeError):
        pass                            # the server has no MLSD: parse LIST
    lines: list[str] = []
    ftp.retrlines(f"LIST {path}", lines.append)
    found = []
    for line in lines:
        if match := UNIX.match(line):
            found.append((match[2], match[1] == "d"))
        elif match := DOS.match(line):
            found.append((match[2], match[1] == "<DIR>"))
    return [(n, d) for n, d in found if n not in (".", "..")]


# ---- songs on this machine, played by the page on the mini PC's screen (screen.py)
# They sit in the list beside the tunes, as LOCAL/folder/file.mp3.
LOCAL = "LOCAL/"
AUDIO = {".mp3", ".flac", ".ogg", ".opus", ".wav", ".m4a", ".aac"}
screen_open = lambda: 0             # serve.py: how many pages are open to play them
_lib: dict = {"at": 0.0, "files": []}


def local_root() -> Path:
    return Path(os.environ.get("MUSIC_DIR") or Path.home() / "Music").expanduser()


def library() -> list[str]:
    """The songs in MUSIC_DIR (~/Music), as paths from there, sorted; looked at again every two minutes."""
    if time.monotonic() - _lib["at"] < 120 and _lib["files"] is not None and _lib["at"]:
        return _lib["files"]
    root, found = local_root(), []
    try:
        for dirpath, dirs, names in os.walk(root, followlinks=True):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for n in names:
                if Path(n).suffix.lower() in AUDIO and not n.startswith("."):
                    found.append(Path(dirpath, n).relative_to(root).as_posix())
            if len(found) >= 60000:
                break
    except OSError:
        pass
    _lib["files"], _lib["at"] = sorted(found)[:60000], time.monotonic()
    return _lib["files"]


def is_local(path: str) -> bool:
    return path.startswith(LOCAL)


def local_set() -> set:
    """The songs he may choose from: none unless a page is open to play them."""
    return {LOCAL + r for r in library()} - set(dislikes()) if screen_open() else set()


def local_by_id(i: int):
    """The file behind a number from the library (the page asks for songs by number), or None."""
    files = library()
    if not 0 <= i < len(files):
        return None
    root = local_root().resolve()
    try:
        path = (root / files[i]).resolve()
        path.relative_to(root)              # a link that leads out of the folder is not followed
    except (OSError, ValueError):
        return None
    return path if path.is_file() else None


def local_seconds(path: str) -> float:
    """How long a song is, so that the microphone can rest while it plays."""
    file = local_by_id(library().index(path[len(LOCAL):])) if path[len(LOCAL):] in library() else None
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                              str(file)], capture_output=True, text=True, timeout=15).stdout
        return min(float(out.strip()), 3600)
    except (ValueError, OSError, subprocess.SubprocessError, TypeError):
        return 240.0


def track_message(path: str) -> bytes:
    """What the page is sent to play a song: "AT", the song's number (2 bytes), the length of
    its title (at most 120 bytes), then the title in UTF-8. The page fetches /music/NUMBER."""
    files = library()
    text = title(path).encode("utf-8")[:120].decode("utf-8", "ignore").encode("utf-8")
    return b"AT" + struct.pack("<HB", files.index(path[len(LOCAL):]), len(text)) + text


def pick_next_local(current: str) -> str:
    files = {LOCAL + r for r in library()} - set(dislikes())
    pool = files - {current} - set(RECENT[-8:]) or files - {current} or files
    return random.choice(sorted(pool)) if pool else ""


def native(path: str) -> bool:
    """A program (.prg) that plays its own music on the Ultimate, which facey cannot
    draw: it takes over the screen for a few minutes instead."""
    return path.lower().endswith(".prg")


def _music_folder(folder: str) -> bool:
    """Programs are only taken from folders that look like music, not every game."""
    return os.environ.get("MUSIC_PRG", "1") != "0" and any(
        w in folder.lower() for w in ("music", "sid"))


def scan(ftp: ftplib.FTP, root: str) -> list[str]:
    """Every .sid under root, and the .prg files in folders that look like music."""
    found: list[str] = []
    deadline = time.monotonic() + MAX_SECONDS
    todo = [(root.rstrip("/") or "", 0)]
    while todo and len(found) < MAX_FILES and time.monotonic() < deadline:
        folder, depth = todo.pop()
        try:
            entries = _entries(ftp, folder or "/")
        except (ftplib.Error, OSError):
            continue                    # unreadable folder: skip it
        for name, is_folder in sorted(entries, reverse=True):
            path = f"{folder}/{name}"
            if is_folder and depth < MAX_DEPTH:
                todo.append((path, depth + 1))
            elif not is_folder and (name.lower().endswith(".sid") or (
                    name.lower().endswith(".prg") and _music_folder(folder))):
                found.append(path)
    return sorted(found)


def build_index() -> int:
    import launch
    c64 = os.environ.get("C64U_IP")
    if not c64:
        raise RuntimeError("C64U_IP is not set (see `bot config`)")
    root = os.environ.get("SID_ROOT", "/")
    with ftplib.FTP(c64, timeout=20) as ftp:
        ftp.login("anonymous", launch.password())
        paths = scan(ftp, root)
    INDEX.parent.mkdir(mode=0o700, exist_ok=True)
    INDEX.write_text("\n".join(paths) + "\n", encoding="utf-8")
    return len(paths)


def fetch(path: str) -> bytes:
    """The .sid file, from the Ultimate over FTP."""
    import launch
    c64 = os.environ.get("C64U_IP")
    if not c64:
        raise RuntimeError("C64U_IP is not set (see `bot config`)")
    data = io.BytesIO()
    try:
        with ftplib.FTP(c64, timeout=20) as ftp:
            ftp.login("anonymous", launch.password())
            ftp.retrbinary(f"RETR {path}", data.write)
    except (ftplib.Error, OSError) as e:
        raise RuntimeError(f"could not read {path} from {c64}: {e}") from e
    return data.getvalue()


def message(path: str) -> bytes:
    """What facey is sent: "AM", frames (2), the tune's rate in hz (1), then the
    25 SID registers for each frame. A tune with more than one SID chip is "AS" instead:
    frames (2), rate (1), the number of chips (1), an address code and a model for each
    chip (2 each), then each frame's registers for chip after chip."""
    import sidrender
    seconds = float(os.environ.get("MUSIC_SECONDS", "180"))
    if compose.is_composed(path):
        return compose.make(path)
    if native(path):
        raise RuntimeError(f"{title(path)} is a program that plays its own music")
    data = fetch(path)
    key = hashlib.sha1(data + str(seconds).encode()).hexdigest()
    cached = CACHE / f"{key}.bin"
    try:
        return cached.read_bytes()
    except OSError:
        pass
    try:
        rate, chips, regs = sidrender.render(data, seconds)
    except sidrender.Unsupported as e:
        mark_bad(path, str(e))
        raise RuntimeError(f"{title(path)} can't be played this way: {e}") from e
    except Exception as e:              # a tune that trips the emulator
        mark_bad(path, repr(e))
        raise RuntimeError(f"{title(path)} could not be prepared: {e!r}") from e
    mark_ok(path)
    if len(chips) == 1:
        out = b"AM" + struct.pack("<HB", len(regs) // 25, rate) + regs
    else:                               # "AS": the chips, each with its address and model
        out = (b"AS" + struct.pack("<HBB", len(regs) // (25 * len(chips)), rate, len(chips))
               + b"".join(bytes(c) for c in chips) + regs)
    try:
        CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
        cached.write_bytes(out)
        for old in sorted(CACHE.glob("*.bin"), key=os.path.getmtime)[:-60]:
            old.unlink()                # keep the newest sixty
    except OSError:
        pass                            # a cache is only a convenience
    return out


def seconds(data: bytes) -> float:
    """How long a tune message plays: "AM" has 5 bytes before the frames, "AS" 6 and 2 for each chip."""
    if data[:2] == b"AS":
        chips, rate = data[5], data[4]
        return (len(data) - 6 - 2 * chips) / (25 * chips) / rate if rate else 0
    rate = data[4]
    return (len(data) - 5) / 25 / rate if rate else 0


def message_later(path: str) -> concurrent.futures.Future:
    return _pool.submit(message, path)


def bad() -> dict:
    """Tunes that failed: path -> why."""
    try:
        lines = UNPLAYABLE.read_text(encoding="utf-8").split("\n")
    except OSError:
        return {}
    # tunes once refused for needing more than one SID can be played now
    return {a: b for a, _, b in (line.partition("\t") for line in lines)
            if a and "more than one SID" not in b}


def mark_bad(path: str, why: str) -> None:
    """Remember it, so that he is not offered it again."""
    try:
        with UNPLAYABLE.open("a", encoding="utf-8") as f:
            f.write(f"{path}\t{why.replace(chr(10), ' ')}\n")
    except OSError:
        pass


def mark_ok(path: str) -> None:
    try:
        with CHECKED.open("a", encoding="utf-8") as f:
            f.write(path + "\n")
    except OSError:
        pass


def known() -> set:
    """The tunes he may choose from: the whole index, less those that cannot be played."""
    try:
        every = set(INDEX.read_text(encoding="utf-8").split("\n")) - {""}
    except OSError:
        return set()
    return ((every - set(bad())) | set(compose.saved())) - set(dislikes())


def _plays() -> dict:
    try:
        data = json.loads(PLAYS.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def remember(path: str) -> None:
    """Note that it is playing now: lately, and in the long list of what has been played."""
    global BEFORE
    RECENT.append(path)
    del RECENT[:-12]
    plays = _plays()
    count, last = plays.get(path, [0, 0])
    BEFORE = (count, last)
    plays[path] = [count + 1, int(time.time())]
    try:
        HOME.mkdir(mode=0o700, exist_ok=True)
        PLAYS.write_text(json.dumps(plays), encoding="utf-8")
    except OSError:
        pass


def standing(path: str) -> dict:
    """What is known of a tune: liked, disliked, and how often it has played before (for the one now playing,
    before this time)."""
    count, last = BEFORE if path == NOW else (_plays().get(path) or [0, 0])
    return {"favourite": path in favourites(), "disliked": path in dislikes(), "plays": count, "last": last}


def pick_next(current: str) -> str:
    """What plays after a tune that runs out: not what played lately, mostly new to
    him, a favourite now and then; empty when there is nothing else."""
    every = {p for p in known() if not native(p)}
    every = every - {current} or every      # a collection of one plays it again
    pool = every - set(RECENT[-8:]) or every
    if not pool:
        return ""
    liked = [p for p in favourites() if p in pool]
    if liked and random.random() < 0.2:
        return random.choice(liked)
    return random.choice(sorted(pool))


def dislikes() -> list[str]:
    try:
        return [p for p in DISLIKES.read_text(encoding="utf-8").split("\n") if p]
    except OSError:
        return []


def _write(file: Path, paths: list) -> None:
    HOME.mkdir(mode=0o700, exist_ok=True)
    file.write_text("".join(p + "\n" for p in paths), encoding="utf-8")


def rate(path: str, up: bool) -> str:
    """A thumb for a tune. A thumbs-up makes it a favourite and a thumbs-down stops it being offered;
    the same thumb again takes it back. Returns what it is now: favourite, disliked or none."""
    liked, disliked = favourites(), dislikes()
    if up:
        if path in liked:
            _write(FAVOURITES, [p for p in liked if p != path])
            return "none"
        _write(FAVOURITES, liked + [path])
        _write(DISLIKES, [p for p in disliked if p != path])
        return "favourite"
    if path in disliked:
        _write(DISLIKES, [p for p in disliked if p != path])
        return "none"
    _write(DISLIKES, disliked + [path])
    _write(FAVOURITES, [p for p in liked if p != path])
    return "disliked"


def alternative(tried: list) -> str:
    """Another tune to try, at random; empty when there is none."""
    left = sorted(known() - set(tried))
    return random.choice(left) if left else ""


def probe_all(pause: float = 0.5) -> None:
    """In the background, try every tune on his list for a second, so that the ones
    that cannot be played (too fast for the screen, RSID, two SIDs...) are weeded out
    before he offers them. Remembers what it has done; a network error ends a round."""
    import sidrender
    try:
        done = set(CHECKED.read_text(encoding="utf-8").split("\n"))
    except OSError:
        done = set()
    todo = sorted(p for p in known() - done if not native(p) and not compose.is_composed(p))
    if todo:
        print(f"checking {len(todo)} tunes in the background")
    for path in todo:
        try:
            data = fetch(path)
        except Exception as e:
            print(f"tune check stopped: {e}")
            return
        try:
            sidrender.render(data, 1.0)
            mark_ok(path)
        except sidrender.Unsupported as e:
            mark_bad(path, str(e))
        except Exception as e:
            mark_bad(path, repr(e))
        time.sleep(pause)
    if todo:
        print("tune check done")


def favourites() -> list[str]:
    try:
        return [p for p in FAVOURITES.read_text(encoding="utf-8").split("\n") if p]
    except OSError:
        return []


def add_favourite(path: str) -> bool:
    if not path or path in favourites():
        return False
    with FAVOURITES.open("a", encoding="utf-8") as f:
        f.write(path + "\n")
    if path in dislikes():
        _write(DISLIKES, [p for p in dislikes() if p != path])
    return True


def title(path: str) -> str:
    """A tune's path as words: .../Hubbard_Rob/Commando.sid -> Commando (Hubbard Rob)."""
    if compose.is_composed(path):
        return compose.title(path)
    if is_local(path):                  # Artist/Album/01 Song.mp3 -> 01 Song (Artist)
        parts = path[len(LOCAL):].split("/")
        name = Path(parts[-1]).stem
        return f"{name} ({parts[-3] if len(parts) > 2 else parts[-2]})" if len(parts) > 1 else name
    parts = path.rsplit("/", 2)
    name = re.sub(r"\.(sid|prg)$", "", parts[-1], flags=re.IGNORECASE)
    by = parts[-2] if len(parts) > 2 else ""
    return f"{name} ({by})".replace("_", " ") if by else name.replace("_", " ")


def now_message(path: str) -> bytes:
    """What facey is sent to show on its screen: "AN", a flag byte (1 when the tune
    is a favourite), the length of the title, then the title in plain ASCII."""
    text = "".join(c if " " <= c < "\x7f" else "?" for c in title(path))[:37]
    return b"AN" + bytes([1 if path in favourites() else 0, len(text)]) + text.encode("ascii")


def prompt(text: str, tunes: set, earlier: list | None = None) -> str:
    """What the character is told about the music on offer. earlier: tunes he picked
    a little while ago, which stay on the list so that nothing he said looks wrong."""
    words = [w for w in re.findall(r"[a-z0-9]{3,}", text.lower())
             if w not in {"the", "play", "some", "music", "tune", "song", "can",
                          "you", "something", "put", "another", "please", "sid", "else"}]
    paths = sorted(tunes)
    matches = [p for p in paths if words and all(w in p.lower() for w in words)]
    if not matches and words:
        matches = [p for p in paths if any(w in p.lower() for w in words)]
    # his favourites are a few of the choices, not the first and most of them, unless
    # the speaker asks for them
    liked = favourites()
    if not re.search(r"\bfavou?rites?\b|\bfavs?\b", text.lower()):
        liked = random.sample(liked, min(len(liked), 3))
    chosen = (liked + random.sample(matches, min(len(matches), 25))
              + random.sample(paths, min(len(paths), 25)))
    seen: list[str] = []
    for p in chosen:
        if p in tunes and p not in seen:
            seen.append(p)
    random.shuffle(seen)                # the order must not favour anything
    for p in reversed(earlier or []):   # what he picked lately stays on the list
        if p in tunes and p not in seen:
            seen.append(p)
    if os.environ.get("MUSIC_MODE", "facey") == "ultimate":
        where = "The music takes over the screen for a few minutes."
    else:
        where = ("Your face stays on the screen and the tune starts when you have"
                 " finished speaking; a new PLAY line replaces whatever is playing.")
    out = ("\nYou can play C64 music on the machine. To play a tune, begin your reply"
           " with a line reading PLAY: followed by one path copied exactly from the"
           " list below, then speak as usual. Pick one that fits the mood or request,"
           " and say its name and composer in a few words. Never read paths aloud and"
           " only say you are playing something if you include the line. " + where +
           " To stop the music without playing another, begin with the line PLAY: STOP."
           " The speaker's favourites are marked with *: a treat now and then, about one"
           " pick in five, unless they ask for a favourite; otherwise choose freely and"
           " widely from the whole list, not the marked ones by habit. Tunes you chose"
           " earlier in the conversation are still on the list. Never apologise for an"
           " earlier choice.\n")
    if NOW:
        out += f"Playing now: {NOW}\n"
    fav = set(favourites())
    if os.environ.get("MUSIC_MODE", "facey") != "ultimate":
        out += ("You can also write an original piece for the speaker, when they ask you to"
                " compose, write or make up music: begin your reply with a line reading"
                " PLAY: COMPOSE followed, on the same line, by a short brief for the"
                " composer: the mood, the subject, the style, and the tempo if it matters."
                " For example: PLAY: COMPOSE a bouncy major-key chiptune about catching a"
                " big fish, fast. Say in a few words that you are writing it (it takes up"
                " to a minute), and never put notes in your reply. Pieces written before"
                " appear in the list below as COMPOSED/ paths: play one with PLAY: and its"
                " path, as for any tune.\n")
    if any(is_local(p) for p in seen):
        out += ("Paths starting with LOCAL/ are songs from the speaker's own music collection (folders"
                " are usually artist, then album); they play through the speakers of the screen your face"
                " is on, and your face dances to them. Pick them the same way, with PLAY: and the exact"
                " path, and say the artist and the title in a few words. The list shows only some of"
                " the collection: when the speaker asks for an artist or a song, the matching ones"
                " are in it.\n")
    if any(native(p) for p in seen):
        out += ("Paths ending in .prg are programs that play their own music: the screen"
                " is theirs for a few minutes and your face is gone while they run, so"
                " pick one only when asked for it by name or when it is clearly wanted.\n")
    out += "\n".join(("* " if p in fav else "  ") + p for p in seen) + "\n"
    return out


def play(path: str) -> None:
    import launch
    c64 = os.environ.get("C64U_IP")
    if not c64:
        raise RuntimeError("C64U_IP is not set")
    secret = launch.password()
    runner = "run_prg" if native(path) else "sidplay"
    request = urllib.request.Request(
        f"http://{c64}/v1/runners:{runner}?file={urllib.parse.quote(path, safe='/')}",
        method="PUT", headers={"X-Password": secret} if secret else {})
    try:
        with urllib.request.urlopen(request, timeout=10) as reply:
            body = reply.read().decode("utf-8", "replace")
    except OSError as e:
        raise RuntimeError(f"could not play {path} on {c64}: {e}") from e
    print(f"ultimate said: {body.strip()[:200] or 'ok'}")
    try:                                # a 200 can still carry errors
        errors = json.loads(body).get("errors") or []
    except (ValueError, AttributeError):
        errors = []
    if errors:
        raise RuntimeError(f"the ultimate refused {path}: {'; '.join(map(str, errors))}")
    global NOW
    NOW = path


if __name__ == "__main__":
    if sys.argv[1:] != ["scan"]:
        sys.exit(__doc__)
    try:
        print(f"found {build_index()} tunes")
    except (RuntimeError, OSError, ftplib.Error) as e:
        sys.exit(f"could not scan the c64: {e}")
