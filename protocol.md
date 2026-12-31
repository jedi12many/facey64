# Protocol

One message per sentence, server to C64. Integers are little-endian.

| Bytes | Field |
|---|---|
| 2 | `AF` |
| 2 | Ultimate Audio divider (6250000 / sample rate) |
| 4 | audio length in bytes |
| 1 | bits 0-2 mood: 0 neutral, 1 happy, 2 sad, 3 annoyed, 4 surprised, 5 thinking; bits 3-6 effect: 0 none, 1 fireworks, 2 hearts, 3 sparkle, 4 glitch; bit 7 set for a later sentence of the same reply |
| 2 | number of mouth frames (at most 1200) |
| n | mouth position per 50 ms, 0 (shut) to 3 |
| length | signed 8-bit mono PCM |

## C64 to server

Single bytes: `V` (once, on connecting) this program can show pop-ups, `1`-`4` and `X` answer one, `T` start listening, `S` stop and answer, `P` next character, `N` pick a different tune (the server asks the character to play something else), `E` the tune ran out by itself (not when stopped or replaced); the server then sends the next tune, which it prepared while the last one played, unless `MUSIC_AUTOPLAY=0` or the music was stopped.

## Music (server to C64)

Sent after the speech of a reply, to play a tune while the face keeps running.

| Bytes | Field |
|---|---|
| 2 | `AM` |
| 2 | number of frames, at most 20000 |
| 1 | the tune's rate in hz, 50 or 60 |
| frames x 25 | the SID registers `$d400`-`$d418`, one set per frame |

A tune with more than one SID chip is sent as `AS` instead:

| Bytes | Field |
|---|---|
| 2 | `AS` |
| 2 | number of frames (at most 20000, and frames x chips x 25 at most 2,000,000) |
| 1 | the tune's rate in hz |
| 1 | the number of chips, 1 to 8 |
| chips x 2 | for each chip an address code and a model: the code is the address's high bits (`$42` is `$d420`, `$e0` is `$de00`), the model 0 unknown, 1 6581, 2 8580, 3 either |
| frames x chips x 25 | for each frame, the 25 registers of chip 1, then chip 2, and so on |

The first chip is always `$d400`. The server reads the other addresses from the tune's header, which
describes at most three chips; the C64 side can play up to eight. The addresses must match how the Ultimate's
UltiSID or SID sockets are set up, or the extra chips are written to nothing.

The C64 stores the frames in the REU at `$100000` (2 MB of REU is needed), waits until
the speech has finished, then copies one frame into the SID on each interrupt. A 50 Hz
tune on a 60 Hz machine skips every sixth interrupt. Any key other than space, `+`, `-`, `n`, `v`, `l` and
`u` stops it (`v` changes the dance scene). The server makes the frames by running the tune in an emulator
(`server/sidrender.py`).

`AN` is sent right after `AM`, and again when the tune is made a favourite: `"AN"`,
a flag byte (1 for a favourite), the title's length (at most 37), then the title in
ASCII. The C64 shows it on row 22 while music plays.

`AC` tells the C64 which character is active: `"AC"`, the name's length (at most 20),
then the name in ASCII, then one byte for the face that character has: 1 the original, 2 the robot's. It is sent when the C64 connects and whenever the character
changes, and shown on row 22 ("talking to NAME") when no tune is playing.

`AX` (two bytes, no body) stops the music.

`AP` is the pop-up: `"AP"`, a flag byte (1: the lines are choices to pick from), the number of lines
(0-4), then the title and each line as a length (at most 36) and ASCII. A title of length 0 with no
lines takes it away. The C64 only gets it after it has sent `V`, so an older `face.prg` is not sent
a message it does not know. It answers a question with `1`-`4`, or `X` for no.

## The screen page

The page on the mini PC's screen (`server/screen.py`, `screen/index.html`) is sent the same `AF`, `AC` and
`AL` messages, as one stream (`GET /stream` on port 6465; a zero byte between messages is a keepalive), and
plays the speech itself. SID tunes are not sent to it, but songs from `MUSIC_DIR` are: `AT`, a song number
(u16) and a title (length u8, UTF-8) tell it to fetch `GET /music/<number>` (with `Range` support; only files
inside `MUSIC_DIR`) and play it. `AX` (two bytes) stops it and goes to pages as well as the C64. It sends its
keys back with `POST /key` (`T`, `S`, `P`, `N` for another song, `E` when the song ended, `1`-`4` and `X`
for the pop-up, and the header `X-Facey: 1`). The C64 and any number of pages can be connected at once.

Only the active face is sent `AF`, `AC` and `AL` (see the README: one face at a time); `AX` goes to both.
The page is also sent `AA` and one byte: 1 when the screen has the face, 0 when the C64 does (it then shows
its standby board, and its `T`, `S` and `P` keys are ignored by the server, as are the C64's when the screen
has the face; both may still send `N` and `E`).

The config app uses `/app` and `/api/...` on the same port (see `server/appapi.py`): JSON, this machine only
unless `APP_LAN=1`, and every call other than GET needs the header `X-Facey: 1`.

## Listening started by the wake word

`AL` and one byte, from the server: 1 means the wake word was heard and the server is
listening (the C64 shows the listening face, as if space had been pressed, but sends
nothing back); 0 means it has what was said and is working on it (the waiting face).
The reply then arrives as usual. Pressing space while the server listens for the
question sends `S`, which ends it there.
