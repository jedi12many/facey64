"""Characters: one text file each, holding a personality and optionally a voice.

Yours live in ~/.facey64/characters/NAME.txt and win over the ones that
come with the code (server/persona*.txt). A file may start with settings:

    # voice: en_US-ryan-low     a Piper voice in ~/.facey64/voices, or a path
    # pitch: 1.1                above 1 is brighter, below 1 is deeper
    # hello: What ho!           said when you switch to this character
    # face: robot               the robot's face; the default is the original (classic)
    # synth: amiga              a 1980s speech synthesizer (needs espeak-ng); "amiga m7" picks its voice:
    #                           m1-m7 men, f1-f5 women, croak
    # robot: 1                  a robot voice: 1 buzzy, 2 deeper, 3 thin and high; 0 or none is off
"""
import os
import re
from pathlib import Path

from config import HOME

BUNDLED = Path(__file__).parent
MINE = HOME / "characters"
HEADER = re.compile(r"#?\s*(voice|pitch|hello|robot|face|synth)\s*:\s*(.*)", re.IGNORECASE)   # the # is optional


def _files() -> dict:
    found = {"tenant": BUNDLED / "persona.txt"}
    for path in sorted(BUNDLED.glob("persona-*.txt")):
        found[path.stem.removeprefix("persona-")] = path
    for path in sorted(MINE.glob("*.txt")):
        found[path.stem] = path
    return found


def names() -> list:
    return list(_files())


def load(name: str) -> tuple[dict, str]:
    """The settings and the personality of a character (empty if unknown)."""
    path = _files().get(name)
    if not path:
        return {}, ""
    settings, lines = {}, path.read_text(encoding="utf-8-sig").splitlines()
    while lines and (not lines[0].strip() or lines[0].startswith("#") or HEADER.match(lines[0])):
        if match := HEADER.match(lines.pop(0)):
            if value := match[2].strip():
                settings[match[1].lower()] = value
    return settings, "\n".join(lines).strip() + "\n"


def _pick(name: str, key: str, variable: str, default: str) -> str:
    """NAME_CHARACTER in the config, then the file, then the general NAME."""
    return (os.environ.get(f"{variable}_{name.upper()}")
            or load(name)[0].get(key)
            or os.environ.get(variable) or default)


def voice(name: str) -> str:
    value = _pick(name, "voice", "PIPER_MODEL", "")
    if value and not value.endswith(".onnx"):
        value = str(HOME / "voices" / f"{value}.onnx")
    return value


def pitch(name: str) -> float:
    return float(_pick(name, "pitch", "PITCH", "1"))


def face(name: str) -> str:
    """"robot" for the robot's face; anything else is the original one."""
    return _pick(name, "face", "FACE", "classic").lower()


def robot(name: str) -> int:
    value = _pick(name, "robot", "ROBOT", "0")
    return int(value) if value.isdigit() and int(value) in (1, 2, 3) else 0


def synth(name: str) -> tuple[str, str]:
    """("amiga", "m3") for the digital voice and its espeak variant, or ("piper", "")."""
    kind, _, variant = _pick(name, "synth", "SYNTH", "").lower().partition(" ")
    return ("amiga", variant.strip() or "m3") if kind == "amiga" else ("piper", "")


def hello(name: str) -> str:
    return load(name)[0].get("hello") or f"Hello, {name} here."
