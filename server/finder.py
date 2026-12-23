#!/usr/bin/env python3
"""Find games, programs and music by a name that was only half heard.

usage: finder.py scan      list the games and programs on the Ultimate (bot games)

search() scores every name against what was asked for, and for a spoken game title also
by how it sounds. Only a name that is the same
(ignoring case, spaces, punctuation and [tags]) counts as exact; anything else that is
close is shown to the speaker to confirm (serve.py, the "AP" message in protocol.md).

Settings: GAMES_ROOT (folder on the Ultimate to look in, such as /SD/GAMES; default /).
"""
import collections
import difflib
import ftplib
import itertools
import os
import re
import sys
import time

import config  # noqa: F401  (loads settings)
import music
from config import HOME

INDEX = HOME / "games.txt"              # one path a line
KINDS = {".prg": "program", ".d64": "disk", ".g64": "disk", ".d71": "disk", ".g71": "disk",
         ".d81": "disk", ".crt": "cartridge"}
CLOSE = 0.65                            # less alike than this is not worth showing
CHOICES = 4
BY_EAR = 0.62                           # sounding this alike is worth showing too
EARS = 3                                # at most this many of the ones that only sound right

NUMBERS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
           "seven": "7", "eight": "8", "nine": "9", "ten": "10", "ii": "2", "iii": "3", "iv": "4"}
FILLER = {"the", "a", "an", "game", "program", "demo"}
TAGS = re.compile(r"\[[^\]]*\]|\([^)]*\)")
# which disk of a game a name ends with: "(Disk 2)", "_Side_1", "2 of 3", "-b"
DISK = re.compile(r"(?:[\s_-]*[(\[]?(?<![a-z])(?:disk|disc|side)[\s_-]*(?:\d|[a-d])(?:\s*of\s*\d)?[)\]]?"
                  r"|[\s_-]+\d\s*of\s*\d|-[a-d])\s*$", re.IGNORECASE)
# folders that say nothing about what a file in them is called
PLAIN = {"", "sd", "usb0", "usb1", "stuff", "games", "game", "demos", "demo", "music", "disks", "prg",
         "test", "ntsc pal", "pal", "ntsc", "exclusive", "misc"}


def stem(path: str) -> str:
    return os.path.splitext(path.rsplit("/", 1)[-1])[0]


def words(name: str) -> list[str]:
    """A name as the words worth comparing: no case, punctuation, [tags] or "the"."""
    name = TAGS.sub(" ", name)
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)        # BoulderDash
    out = re.sub(r"[^a-z0-9]+", " ", name.lower().replace("'", "")).split()
    out = [NUMBERS.get(w, w) for w in out]
    return [w for w in out if w not in FILLER] or out


def likeness(query: list[str], name: list[str]) -> float:
    """0 (nothing alike) to 1 (the same)."""
    if not query or not name:
        return 0.0
    a, b = "".join(query), "".join(name)
    if a == b:
        return 1.0

    def best(word: str) -> float:
        score = 0.0
        for other in name:
            if word == other:
                return 1.0
            if word.isdigit() or other.isdigit():
                continue
            if len(word) >= 4 and (other.startswith(word) or word.startswith(other) and len(other) >= 4):
                score = max(score, 0.85)
            ratio = difflib.SequenceMatcher(None, word, other).ratio()
            if ratio >= 0.78:           # "bubble" for "bobble", not "comaland" for "commando"
                score = max(score, ratio)
        return score

    found = sum(best(w) for w in query) / len(query)
    token = 0.82 * found + 0.13 * min(1.0, len(query) / len(name))
    whole = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
    inside = 0.7 + 0.2 * len(a) / len(b) if len(a) >= 4 and a in b else 0.0
    score = min(0.97, max(token, whole, inside))
    wanted = {w for w in query if w.isdigit()}
    if wanted and not wanted <= set(name):          # "ninja 2" is not "ninja 3"
        score *= 0.8
    return score


def score(query: list[str], path: str, few: bool = True) -> float:
    """few: the folder holds only a file or so, so its name is likely the game's."""
    name = stem(path)
    value = likeness(query, words(DISK.sub("", name)))
    folders = path.split("/")[:-1]
    if few and folders and " ".join(words(folders[-1])) not in PLAIN:
        value = max(value, 0.9 * likeness(query, words(folders[-1])))
    return value


def sound(text: str) -> str:
    """Roughly how a name is heard: letters that sound alike made one, vowels made one."""
    out = "".join(words(re.sub(r"(?i)\bc64", "", text)))
    for letters, heard in (("ph", "f"), ("ck", "k"), ("c", "k"), ("q", "k"), ("z", "s")):
        out = out.replace(letters, heard)
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[aeiouy]+", "a", out))


def by_sound(query: str, path: str) -> float:
    """For a title the speech recognition turned into other words ("any bolt" for
    "anabalt"): half how alike they sound, half how alike they are spelled."""
    said = name(path)
    a, b = sound(query), sound(said)
    if len(a) < 4:
        return 0.0
    ratio = lambda x, y: difflib.SequenceMatcher(None, x, y, autojunk=False).ratio()
    return (ratio(a, b) + ratio("".join(words(query)), "".join(words(said)))) / 2


def search(query: str, paths, by_ear: bool = False) -> tuple[bool, list[str]]:
    """(exact, paths): the one file that is just what was asked for, or else the closest
    few, best first. A game on several disks is listed once, by its first.
    by_ear: the name was spoken, so also offer what sounds like it (never as exact)."""
    wanted = words(query)
    paths = list(paths)
    folder = collections.Counter(p.rsplit("/", 1)[0] for p in paths)
    scored = sorted(((score(wanted, p, folder[p.rsplit("/", 1)[0]] <= 3), p) for p in paths),
                    key=lambda x: (-x[0], x[1].lower()))
    def game(path: str):                        # the disks of one game share this
        return (path.rsplit("/", 1)[0].lower(), DISK.sub("", stem(path)).lower(), os.path.splitext(path)[1].lower())

    seen, ranked = set(), []
    for value, path in scored:
        if value < CLOSE or (ranked and value < ranked[0][0] - 0.2):
            break
        if game(path) not in seen:
            seen.add(game(path))
            ranked.append((value, path))
    exact = [p for v, p in ranked if v == 1.0]
    if len(exact) == 1:
        return True, exact
    if by_ear:
        heard, seen = [], set()
        for value, path in sorted(((by_sound(query, p), p) for p in paths), key=lambda x: (-x[0], x[1].lower())):
            if value < BY_EAR or len(heard) == EARS:
                break
            if game(path) not in seen:
                seen.add(game(path))
                heard.append((value, path))
        # take from each list in turn, so neither crowds the other out; the surer leads
        first, second = sorted((ranked, heard), key=lambda found: -found[0][0] if found else 0)
        turns = [x for pair in itertools.zip_longest(first, second) for x in pair if x]
        ranked, seen = [], set()
        for value, path in turns:
            if game(path) not in seen:
                seen.add(game(path))
                ranked.append((value, path))
    return False, [p for _, p in ranked[:CHOICES]]


def disks(path: str, paths) -> list[str]:
    """Every disk of the game this file is one of, in order (just itself if it is alone)."""
    def key(p: str):
        return (p.rsplit("/", 1)[0], DISK.sub("", stem(p)).lower(), os.path.splitext(p)[1].lower())
    mine = key(path)
    return sorted((p for p in paths if key(p) == mine), key=str.lower) or [path]


def name(path: str) -> str:
    """What a file is called when he says it."""
    if path.lower().endswith(".sid") or music.is_local(path) or path.startswith("COMPOSED/"):
        return music.title(path)
    return " ".join(DISK.sub("", stem(path)).replace("_", " ").split())


def labels(paths: list[str]) -> list[str]:
    """One short line each for the pop-up: the name and what it is, told apart by folder
    where two would read the same."""
    out = []
    for path in paths:
        kind = KINDS.get(os.path.splitext(path)[1].lower())
        if music.is_local(path):
            kind = "song"
        elif not kind or path.startswith("COMPOSED/"):
            kind = "tune"
        out.append(f"{name(path)} ({kind})")
    for i, line in enumerate(out):
        if out.count(line) > 1 or sum(x == line for x in out[:i]):
            folder = paths[i].split("/")[-2] if "/" in paths[i] else ""
            out[i] = f"{line[:line.rfind(' (')]} ({folder})"
    return out


YES = {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "correct", "do it", "go ahead", "go for it",
       "load it", "play it", "run it", "that one", "thats it", "thats the one", "yes please", "sounds good"}
NO = {"no", "nope", "nah", "cancel", "never mind", "nevermind", "stop", "no thanks", "none of them",
      "neither", "forget it", "not that one"}
ORDER = [{"1", "one", "first", "won"}, {"2", "two", "second", "to", "too"},
         {"3", "three", "third"}, {"4", "four", "fourth", "for"}]


def answer(text: str, count: int):
    """What a short reply to the pop-up means: the choice (0 up), -1 for no, or None
    when it is not an answer at all."""
    said = re.sub(r"[^a-z0-9 ]+", "", text.lower().replace("-", " ")).split()
    if not said or len(said) > 6:
        return None
    phrase = " ".join(said)
    if phrase in NO or said[0] in ("no", "nope", "cancel"):
        return -1
    rest = [w for w in said if w not in {"yes", "yeah", "number", "the", "load", "play", "run", "one",
                                         "option", "please", "ok", "okay"}]
    if not rest and ("one" in said):                    # "number one", "the one"
        rest = ["one"]
    if len(rest) == 1:
        for i, spellings in enumerate(ORDER[:count]):
            if rest[0] in spellings:
                return i
    if phrase in YES or said[0] in ("yes", "yeah", "yep") and len(said) <= 3:
        return 0
    return None


def command(text: str) -> str:
    """Words that act on a program that is running: "next", "stop", or "" for neither."""
    said = " ".join(re.sub(r"[^a-z0-9 ]+", "", text.lower()).split())
    if re.fullmatch(r"(please )?(flip|swap|change|turn)( over)?( the)? dis[ck]( over)?( please)?|(the )?next (dis[ck]|side)", said):
        return "next"
    if re.fullmatch(r"(please )?(come back( facey)?|(stop|quit|exit|close|end)( the| this)? (game|program|demo))( please)?", said):
        return "stop"
    return ""


def known() -> list[str]:
    try:
        return INDEX.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []


def scan(ftp: ftplib.FTP, root: str) -> list[str]:
    found: list[str] = []
    deadline = time.monotonic() + music.MAX_SECONDS
    todo = [(root.rstrip("/"), 0)]
    while todo and len(found) < music.MAX_FILES and time.monotonic() < deadline:
        folder, depth = todo.pop()
        try:
            entries = music._entries(ftp, folder or "/")
        except (ftplib.Error, OSError):
            continue
        for entry, is_folder in entries:
            path = f"{folder}/{entry}"
            if is_folder:
                # the Ultimate's own folders and facey himself are not for choosing
                if depth < music.MAX_DEPTH and path.lower() not in ("/temp", "/flash", "/sd/facey64"):
                    todo.append((path, depth + 1))
            elif os.path.splitext(entry)[1].lower() in KINDS:
                found.append(path)
    return sorted(found)


def build_index() -> int:
    import launch
    c64 = os.environ.get("C64U_IP")
    if not c64:
        raise RuntimeError("C64U_IP is not set (see `bot config`)")
    with ftplib.FTP(c64, timeout=20) as ftp:
        ftp.login("anonymous", launch.password())
        paths = scan(ftp, os.environ.get("GAMES_ROOT", "/"))
    INDEX.parent.mkdir(mode=0o700, exist_ok=True)
    INDEX.write_text("".join(p + "\n" for p in paths), encoding="utf-8")
    return len(paths)


if __name__ == "__main__":
    if sys.argv[1:] != ["scan"]:
        sys.exit(__doc__)
    try:
        print(f"found {build_index()} games and programs")
    except (RuntimeError, OSError, ftplib.Error) as e:
        sys.exit(f"could not scan the c64: {e}")
