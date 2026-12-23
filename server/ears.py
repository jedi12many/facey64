"""Record from the mic and turn it into text, all on this machine.

MIC picks the ALSA device (see `arecord -L`), WHISPER_MODEL the model.

With WAKE=1 (the default) the mic stays open and a short phrase wakes facey up:
"hey facey", or "hey" and the name of the character you are talking to. Nothing
leaves this machine: sound is kept in memory, only stretches of speech are
transcribed here, and anything that is not the wake phrase is thrown away. WAKE=0
turns it off, and then the mic is opened only while space is held on the C64.
"""
import difflib
import os
import queue
import re
import signal
import subprocess
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

MIC = os.environ.get("MIC", "plughw:CARD=SoloCast")
MODEL = os.environ.get("WHISPER_MODEL", "base.en")
MAX_SECONDS = 30

RATE = 16000
FRAME = RATE // 50                      # 20 ms of sound
GREETINGS = {"hey", "hay", "hi", "hello", "ok", "okay", "yo", "hei", "he"}
# how the wake word tends to be heard
SOUNDS_LIKE = {"facey", "fasey", "fazey", "fazy", "facie", "faci", "facy", "fasi", "fizzy",
               "pacey", "pacy", "vacey", "fancy", "phasey", "phacey", "fatsy", "faces"}
SEGMENT_MAX = 6.0                       # the wake phrase is short
WAKE_SILENCE = 0.7                      # seconds of quiet that end it
COMMAND_WAIT = 6.0                      # how long to wait for a question after the wake word
COMMAND_SILENCE = 1.2
COMMAND_MAX = 20.0


def wake_remainder(text: str, names: list):
    """What follows "hey <name>" at the start of text; None if it is not there."""
    words = re.sub(r"[^a-z0-9' ]", " ", text.lower()).split()

    def is_name(word: str) -> bool:
        if word in SOUNDS_LIKE:
            return True
        return any(difflib.SequenceMatcher(None, word, n).ratio() >= 0.75
                   for n in names if n)

    for i, word in enumerate(words[:4]):
        if word in GREETINGS and i + 1 < len(words) and is_name(words[i + 1]):
            return " ".join(words[i + 2:])
        for greeting in GREETINGS:      # "heyfacey", run together
            if len(word) > len(greeting) + 3 and word.startswith(greeting) \
                    and is_name(word[len(greeting):]):
                return " ".join(words[i + 1:])
    return None


class Ears:
    def __init__(self):
        from faster_whisper import WhisperModel  # optional dependency
        self.model = WhisperModel(MODEL, device="cpu", compute_type="int8")
        self.tmp = tempfile.TemporaryDirectory()
        self.wav = str(Path(self.tmp.name) / "heard.wav")
        self.recorder = None
        self.wake = os.environ.get("WAKE", "1") != "0"
        self.extra_names = lambda: []   # the active character, set by the server
        self.muted_until = 0.0          # no wake listening until then
        self.music_until = 0.0          # a tune is playing: the mic would hear it
        self.hands_free = False         # a wake-word capture is under way
        self.answer_until = 0.0         # a question is on the screen: a reply needs no wake word
        self._lock = threading.Lock()
        self._events: queue.Queue = queue.Queue()
        self._mode = "idle"             # idle, manual (space held) or command
        self._manual: list = []
        self._finish = threading.Event()
        self._abort = threading.Event()
        self._rd, self._wr = os.pipe()
        os.set_blocking(self._rd, False)
        if self.wake:
            self._arecord = None
            threading.Thread(target=self._listen, daemon=True).start()

    # ---- the interface the server uses ----

    def fileno(self) -> int:
        """For select(): readable when events() has something."""
        return self._rd

    def events(self) -> list:
        """What the wake word brought: ("listening", "") then ("heard", text), or ("answer",
        text) for a reply to a question."""
        try:
            while os.read(self._rd, 64):
                pass
        except (BlockingIOError, OSError):
            pass
        out = []
        while True:
            try:
                out.append(self._events.get_nowait())
            except queue.Empty:
                return out

    def mute(self, seconds: float) -> None:
        """Do not listen for the wake word for a while (he is speaking)."""
        self.muted_until = time.monotonic() + seconds

    def music(self, seconds: float) -> None:
        """A tune is playing for this long (0: it has stopped)."""
        if os.environ.get("WAKE_MUSIC") == "1":
            return
        self.music_until = time.monotonic() + seconds if seconds else 0.0

    def expect(self, seconds: float) -> None:
        """He asked something: take what is said next, once he has finished, without the
        wake word (0: no longer)."""
        self.answer_until = max(self.muted_until, time.monotonic()) + seconds if seconds else 0.0

    def finish(self) -> None:
        """Space was pressed while listening for a question: that is all of it."""
        self._finish.set()

    def start(self) -> None:
        self.cancel()
        if self.wake:
            self._manual = []
            self._mode = "manual"
            return
        Path(self.wav).unlink(missing_ok=True)
        self.recorder = subprocess.Popen(
            ["arecord", "-q", "-D", MIC, "-f", "S16_LE", "-r", "16000",
             "-c", "1", "-d", str(MAX_SECONDS), self.wav])

    def cancel(self) -> None:
        if self.wake:
            if self._mode == "command":
                self._abort.set()
            self._mode = "idle"
            self._manual = []
            return
        if self.recorder:
            # SIGINT lets arecord finish the wav header
            self.recorder.send_signal(signal.SIGINT)
            self.recorder.wait(timeout=5)
            self.recorder = None

    def stop(self) -> str:
        """Stop recording and return what was said ("" if nothing)."""
        if self.wake:
            if self._mode != "manual":
                return ""
            self._mode = "idle"
            data, self._manual = b"".join(self._manual), []
            return self._transcribe(data)
        if not self.recorder:
            return ""
        self.cancel()
        if not Path(self.wav).is_file():
            raise RuntimeError(f"no recording; is MIC={MIC} right?")
        segments, _ = self.model.transcribe(self.wav, language="en",
                                            vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()

    # ---- listening for the wake word ----

    def _transcribe(self, data: bytes, prompt: str = "") -> str:
        import numpy
        if len(data) < RATE // 5 * 2:
            return ""
        audio = numpy.frombuffer(data, numpy.int16).astype(numpy.float32) / 32768
        with self._lock:
            segments, _ = self.model.transcribe(
                audio, language="en", vad_filter=True, beam_size=1,
                initial_prompt=prompt or None)
            return " ".join(s.text.strip() for s in segments).strip()

    def _emit(self, kind: str, text: str = "") -> None:
        self._events.put((kind, text))
        try:
            os.write(self._wr, b"x")
        except OSError:
            pass

    def _names(self) -> list:
        return ["facey"] + [n.lower() for n in self.extra_names() if n]

    def _listen(self) -> None:
        import numpy
        floor = 150.0
        pre: deque = deque(maxlen=15)
        segment: list = []
        loud = quiet = 0
        capture: list = []
        began = last_voice = 0.0
        heard_voice = False
        while True:
            try:
                proc = subprocess.Popen(
                    ["arecord", "-q", "-D", MIC, "-t", "raw", "-f", "S16_LE", "-r",
                     str(RATE), "-c", "1"], stdout=subprocess.PIPE)
            except OSError as e:
                print(f"wake word off: {e}")
                return
            self._arecord = proc
            while True:
                data = proc.stdout.read(FRAME * 2)
                if len(data) < FRAME * 2:
                    break                       # arecord ended; start it again
                now = time.monotonic()
                if self._mode == "manual":
                    self._manual.append(data)
                    continue
                samples = numpy.frombuffer(data, numpy.int16).astype(numpy.float32)
                level = float(numpy.sqrt(numpy.mean(samples * samples)))
                trigger = min(floor * 3 + 120, 3000)

                if self._mode == "command":
                    capture.append(data)
                    if level > trigger:
                        loud += 1
                        if loud >= 3:
                            heard_voice = True
                        quiet = 0
                        last_voice = now
                    else:
                        loud = 0
                        quiet += 1
                    ended = (
                        self._finish.is_set() or self._abort.is_set()
                        or now - began > COMMAND_MAX
                        or (heard_voice and quiet * 0.02 >= COMMAND_SILENCE)
                        or (not heard_voice and now - began > COMMAND_WAIT))
                    if ended:
                        aborted = self._abort.is_set()
                        text = "" if aborted or not heard_voice else \
                            self._transcribe(b"".join(capture))
                        self._finish.clear()
                        self._abort.clear()
                        self.hands_free = False
                        if not aborted:
                            print(f"heard> {text}")
                            self._emit("heard", text)
                        self._mode = "idle"
                        capture, segment, loud, quiet = [], [], 0, 0
                    continue

                answering = now < self.answer_until
                if now < self.muted_until or (now < self.music_until and not answering):
                    pre.clear()
                    segment, loud, quiet = [], 0, 0
                    continue

                if not segment:
                    pre.append(data)
                    if level < trigger:
                        floor = floor * 0.98 + level * 0.02
                        loud = 0
                    else:
                        loud += 1
                        if loud >= 3:
                            segment = list(pre)
                            quiet = 0
                    continue

                segment.append(data)
                quiet = quiet + 1 if level < trigger * 0.7 else 0
                if quiet * 0.02 < WAKE_SILENCE and len(segment) * 0.02 < SEGMENT_MAX:
                    continue
                spoken = len(segment) - quiet
                data_all, segment, loud, quiet = b"".join(segment), [], 0, 0
                pre.clear()
                if spoken * 0.02 < 0.4:
                    continue                    # a bump, not speech
                text = self._transcribe(data_all, prompt="Hey Facey.")
                rest = wake_remainder(text, self._names()) if text else None
                if rest is None:
                    if answering and text:
                        self._emit("answer", text)
                    continue
                print(f"\nwoken by: {text}")
                self._emit("listening")
                if len(rest.split()) >= 2 or (answering and rest):     # "hey facey, what time is it"
                    self._emit("heard", rest)
                    continue
                self.hands_free = True
                self._finish.clear()
                self._abort.clear()
                capture, heard_voice, loud, quiet = [], False, 0, 0
                began = last_voice = time.monotonic()
                self._mode = "command"
            proc.kill()
            time.sleep(2)
