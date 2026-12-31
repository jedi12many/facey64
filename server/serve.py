#!/usr/bin/env python3
"""1b: send speech to the C64 over the LAN.

usage: serve.py [port]

The C64 (shard/face.prg) connects here. At the prompt, type either the path of an
audio file, or a sentence to speak (needs PIPER_MODEL=/path/to/voice.onnx).
Start the line with a mood to set the face, e.g. "/sad i lost the signal".

Press space on the C64 to talk into the mic, and again to stop (see ears.py).

With an API key (see brain.py), a plain line is a question for Claude. Lines that
start with a mood, and audio files, are still performed exactly as typed.

Message: see protocol.md. Trusted LAN only: there is no authentication.
"""
import concurrent.futures
import os
import re
import select
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

import config  # first: the modules below read settings as they load
import characters
import finder
import music
import runner
from brain import MODEL, Brain, load_key
from ears import Ears
from launch import launch
from screen import Screens

RATE = 8000
MAX_BYTES = RATE * 60
FRAME = RATE // 20                      # one mouth position per 50 ms
MOODS = ["neutral", "happy", "sad", "annoyed", "surprised", "thinking"]
EFFECTS = ["", "fireworks", "hearts", "sparkle", "glitch"]     # 0 is none
# silence sent ahead of each line, for outputs that swallow the start
LEAD = bytes(RATE * int(os.environ.get("LEAD_MS", "0")) // 1000)


# A robot voice: every frequency of the voice is given the same phase, which leaves a
# monotone buzz at the rate the windows repeat (window, how much louder to make what is left)
ROBOT = {1: (512, 4.5), 2: (1024, 3.2), 3: (256, 5.0)}


def to_pcm(path: str, pitch: float = 1, robot: int = 0, crush: bool = False) -> bytes:
    # raise the pitch, then restore the speed
    chain = [] if pitch == 1 else [
        f"aresample=22050,asetrate={round(22050 * pitch)},atempo={1 / pitch}"]
    if robot in ROBOT:
        size, gain = ROBOT[robot]
        chain += [f"afftfilt=real='hypot(re,im)*sin(0)':imag='hypot(re,im)*cos(0)'"
                  f":win_size={size}:overlap=0.75", f"volume={gain}", "alimiter=limit=0.95"]
    if crush:       # a narrow band and 7 bits, with every other sample held: the sound of an early sound chip
        chain += ["highpass=f=140", "lowpass=f=3600", "acrusher=bits=7:mode=lin:samples=2:aa=0:mix=1",
                  "volume=2.2", "alimiter=limit=0.95"]
    shift = ["-af", ",".join(chain)] if chain else []
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, *shift, "-ac", "1",
         "-ar", str(RATE), "-f", "s8", "-"],
        check=True, capture_output=True).stdout


_voices = {}


def load_voice(persona: str = ""):
    """Load each Piper voice once; loading it per line is slow."""
    if characters.synth(persona or "tenant")[0] == "amiga":
        return None                     # espeak-ng makes that one, line by line
    model = characters.voice(persona or "tenant")
    if not model:
        raise RuntimeError("PIPER_MODEL is not set")
    if not Path(model).is_file():
        raise RuntimeError(f"no voice at {model}; fetch it with `bot voice NAME`")
    if model not in _voices:
        from piper import PiperVoice
        _voices[model] = PiperVoice.load(model)
    return _voices[model]


def speak(text: str, persona: str = "") -> bytes:
    voice = load_voice(persona)
    # above 1 is brighter, below 1 is deeper
    pitch = characters.pitch(persona or "tenant")
    kind, variant = characters.synth(persona or "tenant")
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "say.wav")
        if kind == "amiga":
            try:
                subprocess.run(["espeak-ng", "-v", f"en-us+{variant}", "-s", "148", "-p", "28", "-a", "150",
                                "-g", "1", "-w", path, "--stdin"], input=text.encode("utf-8"),
                               check=True, capture_output=True)
            except FileNotFoundError:
                raise RuntimeError("espeak-ng is not installed: sudo apt install espeak-ng") from None
        else:
            with wave.open(path, "wb") as wav:
                voice.synthesize_wav(text, wav)
        return to_pcm(path, pitch, characters.robot(persona or "tenant"), kind == "amiga")


def mouth_levels(pcm: bytes) -> bytes:
    """Loudness of each frame as a mouth position, 0 (shut) to 3."""
    loud = []
    for i in range(0, len(pcm), FRAME):
        chunk = pcm[i:i + FRAME]
        loud.append(sum(abs(b - 256 if b > 127 else b) for b in chunk) / len(chunk))
    peak = max(loud, default=0) or 1
    return bytes((v > peak * 0.08) + (v > peak * 0.3) + (v > peak * 0.6)
                 for v in loud)


def message(pcm: bytes, mood: int, more: bool = False, fx: int = 0) -> bytes:
    pcm = pcm[:MAX_BYTES]
    levels = mouth_levels(pcm)
    header = struct.pack("<HIBH", round(6_250_000 / RATE), len(pcm),
                         mood | (fx << 3) | (0x80 if more else 0), len(levels))
    return b"AF" + header + levels + pcm


def is_audio_file(line: str) -> bool:
    try:
        return Path(line).is_file()
    except OSError:                     # e.g. a sentence too long for a name
        return False


def split_tags(line: str) -> tuple[int | None, int, str]:
    """Take leading /mood and /effect tags off a line."""
    mood, fx = None, 0
    while line.startswith("/"):
        head, _, rest = line.partition(" ")
        if head[1:] in MOODS:
            mood = MOODS.index(head[1:])
        elif head[1:] and head[1:] in EFFECTS:
            fx = EFFECTS.index(head[1:])
        else:
            break
        line = rest.strip()
    return mood, fx, line


TALK, DONE, NEXT, ANOTHER, ENDED = b"T", b"S", b"P", b"N", b"E"      # sent by the C64
CHOICES, CANCEL, HELLO = (b"1", b"2", b"3", b"4"), b"X", b"V"        # answers; V: it can show pop-ups
ASK_SECONDS, NOTE_SECONDS = 45, 6      # how long a question, and a plain notice, stay up


def popup_message(title: str = "", lines: list = (), choose: bool = False) -> bytes:
    """"AP", flags (1: the lines are numbered choices), how many lines, then the title and
    each line as a length and ASCII. No title and no lines takes the pop-up away."""
    def field(text: str, most: int) -> bytes:
        data = "".join(c if " " <= c < "\x7f" else "?" for c in text)[:most].encode("ascii")
        return bytes([len(data)]) + data
    lines = list(lines)[:finder.CHOICES]
    return (b"AP" + bytes([1 if choose else 0, len(lines)]) + field(title, 36)
            + b"".join(field(line, 36) for line in lines))


def make_ears():
    try:
        return Ears()
    except Exception as e:              # missing package or model download
        print(f"mic disabled: {e}")
        return None


def perform(line: str, brain, heard: bool = False):
    """Turn a typed or spoken line into (mood, effect, audio), one a sentence."""
    verbatim = not heard and (line.startswith("/") or is_audio_file(line))
    mood, fx = 0, 0
    if not heard:
        tag, fx, line = split_tags(line)
        mood = tag or 0
    if not heard and is_audio_file(line):
        yield mood, fx, to_pcm(line)
        return
    persona = os.environ.get("PERSONA") or "tenant"
    if brain and not verbatim:
        # a reply is always spoken, never opened as a file
        name = persona = brain.name
        sentences = brain.stream(line)
    else:
        name = None
        sentences = [line]
    for sentence in sentences:
        tag, effect, sentence = split_tags(sentence)
        if tag is not None:
            mood = tag
        fx = effect or fx
        if not sentence:
            continue
        if name:
            print(f"{name} ({MOODS[mood]})> {sentence}")
        yield mood, fx, speak(sentence, persona)
        fx = 0                          # an effect plays once


def main() -> None:
    port = int(sys.argv[1] if len(sys.argv) > 1
               else os.environ.get("PORT", 6464))
    key = load_key()
    brain = Brain(key) if key else None
    print(f"brain: {MODEL}" if brain else
          "no api key: lines are spoken as typed")
    ears = make_ears()
    if ears:
        ears.extra_names = lambda: [os.environ.get("PERSONA") or "tenant"]
    persona = os.environ.get("PERSONA") or "tenant"
    try:
        load_voice(persona)             # so the first reply is not slow
    except (RuntimeError, OSError) as e:
        print(f"voice: {e}")
    prompt = "you> " if brain else "say> "

    with socket.create_server(("0.0.0.0", port)) as server:
        print(f"listening on port {port}")
        client = None
        interactive = sys.stdin.isatty()
        watch_stdin = True
        screens = Screens()             # pages on the mini PC's own screen (screen.py)
        if os.environ.get("SCREEN", "1") != "0":
            screens.serve()
        music.screen_open = screens.count       # songs from this machine are offered while a page is open
        screens.resolve = music.local_by_id

        # Only one face is active at a time: the C64's or the mini PC's screen. The other still
        # does what it is told with music (SID tunes on the C64, songs on the page).
        # It always starts on this machine's screen; the C64 only loads the face when it is given it.
        active = "screen"
        screens.set_active(True)

        asking: list = []               # the files a question on the screen is about
        popup_until = 0.0               # when the pop-up goes by itself (0: there is none)
        c64_popups = False              # the C64 program connected now can draw them
        running = ""                    # the program facey started on the C64
        was_on_c64 = False              # the face was there when it started, and goes back

        def faces() -> bool:
            return bool(client) if active == "c64" else bool(screens.count())

        def emit(data: bytes) -> None:
            """Speech, character, listening: to the active face only. Only a failure
            of the C64 raises, so that its caller can let it go."""
            if active == "screen":
                screens.broadcast(data)
            elif client:
                client.sendall(data)

        def emit_all(data: bytes) -> None:
            """Stopping music reaches both machines."""
            screens.broadcast(data)
            if client:
                client.sendall(data)

        def start_c64() -> None:
            try:
                launch()
            except Exception as e:      # the c64 may simply be off
                print(f"could not start the c64: {e}")

        timers: list = []
        music_mode = os.environ.get("MUSIC_MODE", "facey")
        if music_mode != "ultimate" and music.known():
            # weed out tunes that cannot be played before he offers them
            threading.Thread(target=music.probe_all, daemon=True).start()

        def cancel_timers() -> None:
            for t in timers:
                t.cancel()
            timers.clear()

        def music_later(path: str, wait: float) -> None:
            """Play a tune once he has finished speaking, then bring him back."""
            def go() -> None:
                try:
                    music.play(path)
                    print(f"playing {music.title(path)}")
                except RuntimeError as e:
                    print(f"error: {e}")
                    return
                back = threading.Timer(
                    float(os.environ.get("MUSIC_MINUTES", "5")) * 60,
                    lambda: start_c64() if active == "c64" else None)
                back.daemon = True
                timers.append(back)
                back.start()
            cancel_timers()
            t = threading.Timer(wait, go)
            t.daemon = True
            timers.append(t)
            t.start()

        last_now = None
        autoplay = os.environ.get("MUSIC_AUTOPLAY", "1") != "0" and music_mode != "ultimate"
        following = False               # a tune was asked for, and not stopped
        ahead = None                    # (path, job) of what plays when this one runs out

        def show_who() -> None:
            """Tell facey which character is active, for its screen."""
            name = "".join(c if " " <= c < "\x7f" else "?"
                           for c in (os.environ.get("PERSONA") or "tenant"))[:20]
            try:
                face = 2 if characters.face(os.environ.get("PERSONA") or "tenant") == "robot" else 1
                emit(b"AC" + bytes([len(name)]) + name.encode("ascii") + bytes([face]))
            except OSError:
                pass

        def show_now(force: bool = False) -> None:
            """Have facey show what is playing and whether it is a favourite, when
            that is news to it."""
            nonlocal last_now
            path = music.NOW
            if not client or not path or music_mode == "ultimate" or music.is_local(path):
                return
            state = (path, path in music.favourites())
            if state == last_now and not force:
                return
            try:
                client.sendall(music.now_message(path))
                last_now = state
            except OSError:
                pass

        def send_local(path: str) -> None:
            """A song from this machine: the page on the screen plays it."""
            nonlocal following, ahead
            if not screens.count():
                print("no screen page open to play it on")
                return
            if ahead:
                ahead[1].cancel()
                ahead = None
            try:
                if client:
                    client.sendall(b"AX")           # a tune on the C64 gives way
                screens.broadcast(music.track_message(path))
            except (OSError, ValueError) as e:
                print(f"error: {e}")
                return
            music.NOW = path
            music.remember(path)
            following = True
            if ears:                                # the mic would hear it from the speakers
                ears.music(music.local_seconds(path))
            print(f"playing {music.title(path)} on the screen")

        def send_tune(path: str, job=None) -> None:
            """Prepare a tune and send it; facey starts it once he has finished
            speaking, and keeps running while it plays."""
            if music.is_local(path):
                return send_local(path)
            screens.broadcast(b"AX")                # a song on the screen gives way
            started = time.monotonic()
            nonlocal ahead
            if ahead and ahead[1] is not job:
                ahead[1].cancel()       # a tune asked for now comes before the next
            tried: list = []
            while True:
                try:
                    data = (job or music.message_later(path)).result(timeout=300)
                    break
                except Exception as e:  # whatever went wrong, the face carries on
                    print(f"error: {e}")
                    tried.append(path)
                    job = None
                    # a tune that cannot be played: try another rather than none
                    path = music.alternative(tried) if (
                        len(tried) < 4 and tried[-1] in music.bad()) else ""
                    if not path:
                        music.PROBLEM = str(e)
                        return
                    print(f"trying {music.title(path)} instead")
            if not client:
                print("no c64 connected")
                return
            try:
                client.sendall(data)
            except OSError:
                print("c64 went away")
                drop()
                return
            music.NOW = path
            music.remember(path)
            if ears:                    # the mic would hear the tune from the speakers
                ears.music(music.seconds(data))
            show_now(True)
            nonlocal following
            following = True
            ahead = None
            if autoplay:                # get the next one ready while this plays
                if nxt := music.pick_next(path):
                    ahead = (nxt, music.message_later(nxt))
            print(f"sent {music.title(path)}: {len(data) // 1024} kb, "
                  f"ready in {time.monotonic() - started:.1f}s")

        def drop():
            nonlocal client
            if client:
                client.close()
                client = None
            if ears:
                ears.cancel()

        def send(mood: int, pcm: bytes, more: bool = False, fx: int = 0) -> None:
            if not faces():
                print("no face connected")
                return
            try:
                emit(message(pcm, mood, more, fx))
                print(f"sent {len(pcm[:MAX_BYTES])} bytes")
            except OSError:
                print("c64 went away")
                drop()

        def popup(title: str = "", lines: list = (), choose: bool = False, seconds: float = 0) -> None:
            nonlocal popup_until
            popup_until = time.monotonic() + seconds if title or lines else 0.0
            if active == "c64" and not c64_popups:
                return
            try:
                emit(popup_message(title, lines, choose))
            except OSError:
                drop()

        def end_question() -> None:
            """Take the pop-up away and stop waiting for an answer."""
            asking.clear()
            if ears:
                ears.expect(0)
            if popup_until:
                popup()

        def tell(text: str, mood: str = "neutral", after: bool = False) -> float:
            """A line from the machine itself, in his voice; after: it follows what he is
            already saying. Returns how long it takes to say."""
            print(f"facey> {text}")
            waiting = 0.0
            if ears:
                waiting = max(0.0, ears.muted_until - time.monotonic() - 1.5) if after else 0.0
                ears.mute(30)
            seconds = 0.0
            try:
                for m, fx, pcm in perform(f"/{mood} {text}", None):
                    seconds += min(len(pcm), MAX_BYTES) / RATE
                    send(m, pcm, after, fx)
            except (RuntimeError, OSError, subprocess.CalledProcessError) as e:
                print(f"error: {e}")
            if ears:
                ears.mute(waiting + seconds + 1.0)
            return waiting + seconds

        def confirm(paths: list, question: str, after: bool = False) -> None:
            """Show what was found and ask. A key, or a word, picks."""
            lines = finder.labels(paths)
            shown = active != "c64" or c64_popups
            if not shown and len(paths) > 1:        # nothing to read them from: say them all
                question += " " + " ".join(f"{i}: {finder.name(p)}." for i, p in enumerate(paths, 1))
            popup(question if len(question) <= 36 else "did you mean?", lines, True, ASK_SECONDS)
            asking[:] = paths
            tell(question, "thinking", after)
            if ears and ears.wake:
                ears.expect(ASK_SECONDS - 5)

        def find(kind: str, query: str, after: bool = False) -> None:
            """What LOAD: or FIND: asked for: do it if the name is just right, else ask."""
            end_question()
            pool = finder.known() if kind == "LOAD" else sorted(music.known() | music.local_set())
            exact, paths = finder.search(query, pool, by_ear=kind == "LOAD")
            if not paths:
                popup("nothing found", [query], False, NOTE_SECONDS)
                if kind == "LOAD" and not pool:
                    tell("I have no list of games yet. Run bot games on the mini PC.", "sad", after)
                else:
                    tell(f"I could not find anything like {query}.", "sad", after)
            elif exact and not (kind == "LOAD" and running):
                start(paths[0], after)
            elif exact:
                confirm(paths, f"That stops {finder.name(running)}. Load it?", after)
            elif len(paths) == 1:
                confirm(paths, f"Did you mean {finder.name(paths[0])}?", after)
            else:
                confirm(paths, "Which one did you mean?", after)

        def quiet_music() -> None:
            nonlocal following, ahead, last_now
            cancel_timers()
            following, last_now = False, None
            if ahead:
                ahead[1].cancel()
                ahead = None
            music.NOW = ""
            if ears:
                ears.music(0)

        def start(path: str, after: bool = False) -> None:
            """Play a tune or a song, or start a program on the C64."""
            nonlocal running, was_on_c64
            end_question()
            if os.path.splitext(path)[1].lower() not in finder.KINDS or path not in finder.known():
                if not music.is_local(path) and not client:
                    tell("That plays on the C sixty four. Give it the face first.", "sad", after)
                    return
                tell(f"Here is {finder.name(path)}.", "happy", after)
                if music.native(path):
                    music_later(path, 3)
                else:
                    send_tune(path)
                return
            here = active == "c64" or (bool(running) and was_on_c64)
            moved = active == "c64" and bool(screens.count())
            if moved:
                set_face("screen")              # the C64 is about to be needed
            popup("loading", [finder.name(path)], False, NOTE_SECONDS)
            seconds = tell(f"Loading {finder.name(path)}.", "happy", after)
            if active == "c64" and client:
                time.sleep(seconds + 0.5)       # let him say it before he is replaced
            screens.broadcast(b"AX")
            quiet_music()
            try:
                runner.run(path)
            except RuntimeError as e:
                print(f"error: {e}")
                if moved:
                    set_face("c64")
                popup("could not load", [finder.name(path)], False, NOTE_SECONDS)
                tell("Sorry, I could not load that.", "sad")
                return
            running, was_on_c64 = path, here
            print(f"started {path}")
            drop()                              # facey's program on the C64 is gone now

        def next_disk() -> None:
            nonlocal running
            found = finder.disks(running, finder.known())
            if len(found) < 2 or os.path.splitext(running)[1].lower() not in runner.DRIVE_MODE:
                tell("There is no other disk for this one.")
                return
            path = found[(found.index(running) + 1) % len(found)] if running in found else found[0]
            try:
                runner.mount(path)
            except RuntimeError as e:
                print(f"error: {e}")
                tell("Sorry, I could not change the disk.", "sad")
                return
            running = path
            popup("disk changed", [finder.stem(path)], False, NOTE_SECONDS)
            tell("The next disk is in.", "happy")

        def stop_program() -> None:
            """Reset the C64, and bring facey back to it if that is where he was."""
            nonlocal running
            try:
                runner.stop()
            except RuntimeError as e:
                print(f"error: {e}")
                tell("Sorry, I could not stop it.", "sad")
                return
            running = ""
            if was_on_c64:
                if active == "c64":
                    threading.Thread(target=start_c64, daemon=True).start()
                else:
                    set_face("c64")             # which starts facey's program again
            else:
                tell("Stopped.")

        def hear(text: str, unprompted: bool = False, typed: bool = False) -> None:
            """Something said or typed: an answer, a word about the running program, or else
            a line for him. unprompted: said without the wake word, so only an answer counts."""
            if asking:
                pick = finder.answer(text, len(asking))
                if pick is not None:
                    choose(pick)
                    return
            if unprompted:
                if asking:
                    print(f"not an answer: {text}")
                return
            end_question()
            if running and (what := finder.command(text)):
                next_disk() if what == "next" else stop_program()
                return
            respond(text, heard=not typed)

        def choose(pick: int) -> None:
            if not asking:
                return
            if pick < 0:
                end_question()
                tell("All right, never mind.")
            elif pick < len(asking):
                start(asking[pick])

        def respond(line: str, heard: bool = False) -> None:
            nonlocal last_now, following, ahead
            start = time.monotonic()
            if brain:
                brain.searches = []     # a line spoken as typed must not repeat the last search
            if ears:
                ears.mute(60)           # he must not hear himself
            try:
                more = False
                seconds = 0.0
                job = None
                for mood, fx, pcm in perform(line, brain, heard):
                    seconds += min(len(pcm), MAX_BYTES) / RATE
                    # a key from the c64 means the listener is cutting in
                    if select.select([client] if (active == "c64" and client) else [screens.keys_r],
                                     [], [], 0)[0]:
                        break
                    send(mood, pcm if more else LEAD + pcm, more, fx)
                    if (brain and brain.plays and brain.plays[-1] != "STOP" and not job
                            and not music.native(brain.plays[-1]) and not music.is_local(brain.plays[-1])
                            and music_mode != "ultimate"):
                        job = music.message_later(brain.plays[-1])  # while he talks
                    if not more:
                        print(f"first audio after {time.monotonic() - start:.1f}s")
                    more = True
                if ears:
                    ears.mute(seconds + 1.5)
                if brain and brain.plays and brain.plays[-1] == "STOP":
                    if music_mode != "ultimate":
                        emit_all(b"AX")
                    else:
                        screens.broadcast(b"AX")
                    cancel_timers()
                    last_now = None
                    following, ahead = False, None
                    if ears:
                        ears.music(0)
                elif brain and brain.plays and (music_mode == "ultimate"
                                                or music.native(brain.plays[-1])):
                    # the c64 takes a little longer over speech than the sums say, so pad it
                    music_later(brain.plays[-1], seconds * 1.15 + float(
                        os.environ.get("MUSIC_DELAY", "3")))
                elif brain and brain.plays:
                    send_tune(brain.plays[-1], job)
                else:
                    show_now()          # perhaps it was just made a favourite
                if brain and brain.searches:
                    find(*brain.searches[-1], after=True)
            except (RuntimeError, OSError, subprocess.CalledProcessError) as e:
                print(f"error: {e}")
                if ears:
                    ears.mute(1.5)
                if heard:
                    send(0, b"")        # take the face out of "thinking"

        def switch(name: str = "") -> None:
            """Change character: the one named, or the next in the list."""
            names = characters.names()
            if not name:
                now = os.environ.get("PERSONA") or "tenant"
                at = names.index(now) if now in names else -1
                name = names[(at + 1) % len(names)]
            if name not in names:
                print(f"characters: {', '.join(names)}")
                return
            if brain:
                brain.use(name)
            os.environ["PERSONA"] = name      # so its own voice settings apply
            print(f"now talking to {name}")
            show_who()
            try:                        # a typed-style line, spoken as is
                hello = f"/happy /sparkle {characters.hello(name)}"
                for mood, fx, pcm in perform(hello, None):
                    send(mood, pcm, False, fx)
            except (RuntimeError, OSError, subprocess.CalledProcessError) as e:
                print(f"error: {e}")

        def command(line: str) -> bool:
            word, _, rest = line.partition(" ")
            if word == "/persona":
                switch(rest.strip())
            elif word in ("/load", "/find") and rest.strip():
                find(word[1:].upper(), rest.strip())    # search without asking the model
            elif word in ("/launch", "/stop"):
                cancel_timers()         # bring facey back now
                start_c64()
            else:
                return False
            return True

        def do_keys(keys: bytes, source: str) -> None:
            """What the C64 or a screen page asked for, one letter at a time. The face that is
            not active may only ask about music."""
            nonlocal ahead, c64_popups
            for k in (keys[i:i + 1] for i in range(len(keys))):
                if k == HELLO and source == "c64":
                    c64_popups = True
                    continue
                if source != active and k not in (ANOTHER, ENDED):
                    continue
                try:
                    if k == NEXT:
                        switch()
                    elif k == ANOTHER:      # the button for a different tune
                        respond("Play something else.", heard=True)
                    elif k == ENDED:        # the tune ran out: on to the next
                        if music.is_local(music.NOW):
                            if following and autoplay and (nxt := music.pick_next_local(music.NOW)):
                                print("the song ended; on to the next")
                                send_local(nxt)
                        elif following and ahead:
                            path, job = ahead
                            ahead = None
                            print("the tune ended; on to the next")
                            send_tune(path, job)
                    elif k in CHOICES:
                        choose(int(k) - 1)
                    elif k == CANCEL:
                        choose(-1)
                    elif not ears:
                        if k == DONE:
                            send(0, b"")
                    elif k == TALK:
                        ears.start()
                        print("\nlistening...")
                    elif k == DONE and ears.hands_free:
                        ears.finish()       # the wake word began it; the answer follows
                    elif k == DONE:
                        began = time.monotonic()
                        heard = ears.stop()
                        print(f"transcribed in {time.monotonic() - began:.1f}s")
                        print(f"heard> {heard}")
                        if heard:
                            hear(heard)
                        else:
                            send(0, b"")
                except Exception as e:
                    print(f"mic error: {e}")
                    send(0, b"")

        def set_face(name: str) -> None:
            """Hand the face to the C64 or to the screen."""
            nonlocal active
            if name not in ("c64", "screen") or name == active:
                return
            if ears:
                ears.cancel()
            end_question()              # it was on the other one's screen
            active = name
            screens.set_active(name == "screen")
            if name == "c64" and not client and os.environ.get("C64U_IP") and os.environ.get("AUTOLAUNCH", "1") != "0":
                threading.Thread(target=start_c64, daemon=True).start()      # it is asked for, so start it
            print(f"the face is now on the {'mini PC screen' if name == 'screen' else 'C64'}")
            show_who()

        def status() -> dict:
            now = music.NOW
            return {
                "face": active,
                "c64": {"connected": bool(client), "ip": os.environ.get("C64U_IP", "")},
                "screens": screens.count(),
                "persona": os.environ.get("PERSONA") or "tenant",
                "characters": characters.names(),
                "brain": MODEL if brain else "",
                "mic": bool(ears), "wake": bool(ears and ears.wake),
                "now": music.title(now) if now else "", "now_path": now,
                "standing": music.standing(now) if now else None,
                "now_where": ("screen" if now and music.is_local(now) else "c64") if now else "",
                "music_mode": music_mode, "autoplay": autoplay,
                "songs": len(music.library()),
                "pid": os.getpid(), "systemd": bool(os.environ.get("INVOCATION_ID")),
            }
        screens.status = status

        def control(kind: str, arg: str = "") -> None:
            """A request from the app, run here where the connections are."""
            nonlocal following, ahead, last_now
            try:
                if kind == "face":
                    set_face(arg)
                elif kind == "persona":
                    switch(arg)
                elif kind == "say" and arg.strip():
                    for mood, fx, pcm in perform("/happy " + arg.strip(), None):
                        send(mood, pcm, False, fx)
                elif kind == "next":
                    respond("Play something else.", heard=True)
                elif kind == "stop":
                    emit_all(b"AX")
                    cancel_timers()
                    last_now, following = None, False
                    if ahead:
                        ahead[1].cancel()
                    ahead = None
                    music.NOW = ""
                    if ears:
                        ears.music(0)
                elif kind == "play" and music.is_local(arg):
                    send_local(arg)
                elif kind == "rate":            # a thumb, "up" or "down", then a tab and the tune
                    word, _, path = arg.partition("\t")
                    path = path or music.NOW
                    if not path or word not in ("up", "down"):
                        return
                    result = music.rate(path, word == "up")
                    print(f"{music.title(path)}: {result}")
                    if path == music.NOW and not music.is_local(path):
                        show_now(True)          # the star on the C64's screen
                    if result == "disliked" and path == music.NOW and not music.native(path):
                        if music.is_local(path):
                            nxt = music.pick_next_local(path)
                        else:
                            nxt = music.pick_next(path) if music_mode != "ultimate" else ""
                        if nxt and nxt != path:
                            following = True
                            send_tune(nxt)      # on to something else
                        else:
                            control("stop")
            except Exception as e:
                print(f"app: {kind}: {e}")

        print("the face is on this machine's screen; give it to the C64 in the app (bot app) or with: bot face c64")

        show_who()                      # so that a page that opens knows who is here
        print(prompt, end="", flush=True)
        while True:
            watch = [server, screens.keys_r, screens.ctl_r] + ([client] if client else [])
            if ears and ears.wake:
                watch.append(ears)
            if watch_stdin:
                watch.append(sys.stdin)
            try:
                ready = select.select(watch, [], [], max(0.0, popup_until - time.monotonic())
                                      if popup_until else None)[0]
            except KeyboardInterrupt:
                break

            if popup_until and time.monotonic() >= popup_until:     # it has been up long enough
                end_question()

            if ears in ready:           # the wake word was heard
                for kind, text in ears.events():
                    if not faces() and not running:     # a game has the C64: still listen
                        continue
                    if kind == "answer":
                        hear(text, unprompted=True)
                        continue
                    if faces():
                        try:
                            emit(b"AL" + (b"\x01" if kind == "listening" else b"\x00"))
                        except OSError:
                            drop()
                            continue
                    if kind == "heard":
                        if text:
                            hear(text)
                        else:
                            send(0, b"")
                print(prompt, end="", flush=True)

            if screens.ctl_r in ready:      # the app on the mini PC asked for something
                for cmd in screens.commands():
                    control(*cmd)
                print(prompt, end="", flush=True)

            if screens.keys_r in ready:     # a page on the mini PC's screen
                do_keys(screens.keys(), "screen")
                print(prompt, end="", flush=True)

            if server in ready:         # new or restarted c64
                drop()
                client, addr = server.accept()
                c64_popups = False          # until it says it can
                running = ""                # facey is running again, so nothing else is
                print(f"\nc64 connected from {addr[0]}\n{prompt}", end="",
                      flush=True)
                show_who()
                continue

            if client and client in ready:
                try:
                    keys = client.recv(64)
                except OSError:
                    keys = b""
                if not keys:
                    print("\nc64 disconnected")
                    drop()
                do_keys(keys, "c64")
                print(prompt, end="", flush=True)

            if sys.stdin in ready:
                line = sys.stdin.readline()
                if not line:
                    if interactive:
                        break
                    watch_stdin = False         # running as a service
                elif line.strip() and not command(line.strip()):
                    if ears:
                        ears.cancel()
                    hear(line.strip(), typed=True)
                print(prompt, end="", flush=True)

        drop()
        print()


if __name__ == "__main__":
    main()
