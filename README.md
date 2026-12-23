# facey64

An AI assistant with a voice and a face, played through a Commodore 64 Ultimate.

![The face: moods, lip sync and effects](docs/demo.gif)

*Rendered on a PC from the C64 drawing code.*

## Install (mini PC)

One time, on the Ultimate (F2 menu): Command Interface **enabled**, RAM Expansion
Unit **enabled, 16 MB**, Map Ultimate Audio $DF20-DFFF **enabled**, and the FTP
and web (REST) services on.

An Anthropic API key is optional. With one, it answers you. Without one, it says
whatever you type. To add a key, put `ANTHROPIC_API_KEY=...` in `~/claude.api`
(`chmod 600` it). Then:

```sh
git clone https://github.com/jedi12many/facey64
cd facey64
./install.sh
~/.local/bin/bot start
```

It asks for the C64's address and password, then uploads the program, starts it
and connects. Nothing is typed on the C64. After this it starts when you log in
to the mini PC's desktop. If the C64 was off at the time: `bot launch`.

## Makeover: facey77

Code rains down the screen. When it speaks, the face surfaces out of the rain,
half shows while it listens, and sinks back when it is done.

![facey77: the face surfacing from falling code](docs/facey77.gif)

*Rendered on a PC from the C64 drawing code.*

Press `7` while it starts (or `4` for the classic face), press `m` any time to
swap, run `bot launch facey77`, or set `STYLE=facey77` in the settings.

## No API key: type to talk

```sh
bot run
say> /happy /fireworks we have lift off
```

Each line is spoken as typed, with the mood and effect you tag it with. If a
microphone is set up, space on the C64 records you and the character says it back.

## Hands free: "hey facey"

Say "hey facey" (or "hey" and the name of the character you are talking to, such as
"hey monty") and he wakes, shows the listening face and takes your question: say it
straight after ("hey facey, what time is it") or wait for the face. Space still works
too. The mic on the mini PC stays open, but nothing is recorded to disk or sent anywhere:
stretches of speech are transcribed on the machine by Whisper and thrown away unless
they start with the wake phrase. He does not listen while he talks, and by default not
while a tune plays, since the mic would hear the music (`WAKE_MUSIC=1` changes that).
`WAKE=0` turns it off. Whisper may hear the name a little differently each time, so
a few spellings (facey, fasey, fizzy, pacey) are accepted.

## Loading games

Run `bot games` once (and again after adding more): it lists the `.prg`, `.d64`, `.g64`, `.d71`,
`.g71`, `.d81` and `.crt` files on the Ultimate (`GAMES_ROOT` narrows it to one folder). Then ask:
"load Bomberland". This needs an API key.

A name that matches exactly is loaded at once. A name that is only close brings up a box on the face,
with up to four choices: say "yes", "number two" or "no" (no wake word needed while the box is up),
press `1`-`4` or `x`, or click a choice on the screen page. The same goes for a tune or song asked for
by name. The box goes away by itself after 45 seconds.

Speech recognition often turns a game's title into other words ("any bolt" for "anabalt"), so games
that only sound like what was heard are offered too. Those are never loaded without asking, and
now and then the box offers something unrelated for a game you don't have.

Cartridges and programs are started by the Ultimate. A disk goes in drive A (switched to 1571 or
1581 for those images), the C64 is reset, and `LOAD"*",8,1` and `RUN` are typed for you. Disks are
mounted unlinked, so your image files are never changed and **saved games are lost** when the disk
comes out. While a program runs, "hey facey, flip the disk" puts in the next one and "hey facey,
stop the game" resets the C64 (and brings the face back, if it was there). The face moves to the mini
PC's screen while the C64 is busy, if a screen page is open. Tapes (`.tap`, `.t64`) are not loaded,
and the program does not change PAL/NTSC or preload the REU.

## Make your own characters

Four come with it: the tenant, Monty, Juno (a bright, playful woman with the `en_US-amy-medium` voice, which `install.sh` downloads) and Bit, a literal-minded robot with a digital voice like an early home-computer speech synthesizer.

| Command | Does |
|---|---|
| `bot new pirate` | create a character from a template |
| `bot edit monty` | change one, including the built-in ones |
| `bot voice en_US-ryan-low` | download another Piper voice |

Each is a text file in `~/.facey64/characters/`, so updates never overwrite
it. The optional lines at the top pick its voice, pitch, greeting, face and whether it sounds like a robot (`# robot: 1`, or 2 for deeper, 3 for thin and high; the effect is made with ffmpeg, so there is nothing to install). `# synth: amiga` swaps Piper for a formant speech synthesizer (espeak-ng, which `install.sh` adds; `bot update` runs it), crushed to 7 bits for the 1980s sound, and `# synth: amiga m7` picks another of its voices (m1 to m7 men, f1 to f5 women, croak); the rest
describes who it is (used when there is an API key). `bot restart`, then press
`p` on the C64.

## The face

The face is a picture, `shard/art/face.png`: 128 x 128 pixels, which is 16 x 16 of the C64's
8 x 8 text cells, black with three more colours (head, cheeks, forehead panel). `python3
tools/mkface.py` turns it into `shard/faceart.h` (needs Pillow; the result is kept in the
repository, so building does not), and the program draws it with characters of its own kept
at `$2000` (`face.cfg`, `chars.s`). Each cell can hold black and one other colour, and the tool
says which cell does not. The code redraws a few cells as it goes, so what you draw there is
only a first look: the pupils (they slide, and circle in opposite directions while he
thinks), the forehead panel (a heart, an exclamation mark, a question mark, falling drops, a
flashing zigzag or a chequer, by mood), the corners of the mouth (curled up or flipped
down, filled in, or open wide in black as he talks) and a column of cheek under each eye
for tears. Their places are listed in `tools/mkface.py`. The original face is still there:
`x` swaps between the two, and a character picks its own with `# face: robot` (Bit does; the
default is `classic`). The colours follow the theme (`c`) and the mood.

## The mini PC's own screen

The face also runs on the mini PC itself, as a web page: a board of parts (chips, LEDs, a
screen, traces) that sits at rest, shatters when it hears you (the wake word, or space), drifts
in a swarm while it listens and works, and comes together as a face that talks, with its eyes,
mouth, forehead screen and ears moving to the mood, the effects (fireworks, hearts, sparkles,
glitch) and the character's name below. The page plays the speech through the mini PC's
speakers. It gets exactly what the C64 gets, so both can run at once.

    bot screen        # opens it full screen (Alt+F4 closes it)

or open `http://127.0.0.1:6465/` in any browser. Space (or a click, or the A or B button of a gamepad)
starts and stops talking, `p` is the next character, `f` is full screen. `?idle=SECONDS` in the
address sets how long the face stays up before it folds back into a board (90; 0 is never), `?hud=0`
hides the text at the bottom. While the face is up, the plates keep circling its centre like a slow whirlpool, with the eyes, mouth and other parts on top (`?orbit=0` makes them a still head again). The board can be a real one: `bot board photo.jpg` (or `bot board photo.jpg X Y
WIDTH HEIGHT` to choose the part, in pixels, 3 wide to 4 high) puts a photo of a motherboard at
`~/.facey64/board.jpg`, and the plates of the face are then cut from it; `bot board off` goes back
to the drawn one. The photo stays on the mini PC; it is not part of the repository. The C64 is only touched when you give it the face.
The page cannot play SID tunes, so those still go to the C64 (see below), but it plays your own music (next
section). Settings: `SCREEN=0` turns
it off, `SCREEN_PORT` (6465), and `SCREEN_HOST=0.0.0.0` to open it from another device on your LAN
(there is no authentication, as with port 6464).

## One face at a time, and the control app

The C64 and the mini PC's screen can both be connected, but only one has the face: it alone gets the
speech, the characters and the listening state, and only its keys talk to him. The other waits (the screen
page shows the idle board, "standby"), and still plays music when he picks some: SID tunes on the C64, your
own songs on the screen page. Choose with the buttons at the top of the app, or `bot face c64` / `bot face
screen`. It always starts with the face on the mini PC's screen, and nothing is loaded on the C64 until you
give it the face: then the server starts the C64 program on the Ultimate if it is not running (`AUTOLAUNCH=0`
stops that; start it yourself with `bot launch`). Giving the face back to the screen leaves the C64 program
running (it still plays SID tunes); `bot launch` can reload it.

The app is at `http://localhost:6465/app` on the mini PC (`bot app` opens it):
- **Face**: the face itself, in the app (the same page `bot screen` shows full screen). Click it to talk, or press space. It stays loaded while you use the other tabs.
- **Status**: who has the face, switch character, what is playing (👍 favourites it, 👎 means he never offers it again and plays something else; the same thumb again undoes it; badges show whether it is a favourite or disliked and how often he has played it before; stop, another), type a line for him to
  speak, system status (model, mic, whether the API key and the Ultimate password are set), the server log, restart.
- **Settings**: every setting as a form, a file editor for the rest. Comments and lines it does not know
  stay as they are. Most settings need a restart ("Save and restart" does it when the server runs as a service).
- **Characters**: edit a personality, voice, digital voice, pitch, face and greeting, or add a new one.
  Built-in characters get your own copy; "Back to the built-in one" removes it.
- **Library**: search your music folder and play a song on the screen page.
- **Memory**: what he remembers (`memory.txt`) and your sites (`sites.txt`), as plain text.

The app only opens on the mini PC itself: other machines are refused, and so is a web address that is not
localhost. `APP_LAN=1` (with `SCREEN_HOST=0.0.0.0`) lets other devices on your network use it; there is no
login, so anyone there could change the settings. The API key and the Ultimate's password are never
shown or changed in it; they stay in `~/claude.api` and `~/c64.pwd`.

## Your own music

Put songs (mp3, flac, ogg, opus, wav, m4a, aac) in `~/Music` on the mini PC, or set `MUSIC_DIR` to another
folder. While a screen page is open (`bot screen`), Monty and the others are given the collection beside the
SID tunes, as `LOCAL/artist/album/song.mp3` paths, and play one when you ask ("play something by Nina Simone",
"put on some jazz"). The page streams the file from the server and plays it itself: the volume drops while he talks and
comes back, the mouth becomes a spectrum meter, the forehead screen an equaliser, and the head sways with the bass.
Keys on the page: `n` another song, `+` and `-` for volume, `p` to change character as before; asking him to
stop (or any talk that stops music) ends it. The next song follows when one ends, as with SID tunes
(`MUSIC_AUTOPLAY=0` for one only). Songs are only offered while a page is open, since the C64 cannot play
them (the screen does not need to have the face). The folder is read in place and cached for two minutes; the page can only fetch files inside it. As with
the rest, there is no authentication: keep ports 6464 and 6465 on your LAN.

## Day to day

| Command | Does |
|---|---|
| `bot start` / `stop` / `restart` | the background server |
| `bot logs` | what it heard and said |
| `bot run` | run in this terminal, so you can type to it |
| `bot launch` | (re)start the program on the C64 |
| `bot games` | list the games on the Ultimate, for "load ..." |
| `bot screen` | open the face on the mini PC's screen |
| `bot config` | edit settings, then `bot restart` |
| `bot update` | pull the latest and restart |

## Keys on the C64

| Key | Does |
|---|---|
| space | start and stop talking |
| p | next character (the name shows under the picture: "talking to ...") |
| c | colour theme: moods, green, amber, white (facey77: rain colour) |
| m | makeover: facey64 or facey77 |
| x | face: the original or the robot's |
| f | try the effects |
| s | SID sounds on or off |
| n | ask Monty for a different tune (any time; he picks one and says what it is) |
| v | while music plays: the next scene (rainbow, SID screen, aquarium, lava lamp) |
| l, u | while music plays: the leprechaun, the unicorn |
| h | quiet hum, to keep sleepy speakers awake |
| r | replay |
| q | quit |

After three quiet minutes it dozes off.

## Settings

`~/.facey64/config`, one `NAME=value` a line: `PERSONA` (tenant,
monty), `PIPER_MODEL`, `PITCH`, `LOCATION`, `MIC`, `WHISPER_MODEL`,
`TENANT_MODEL`, `WEB=0`, `AUTOLAUNCH=0`, `C64U_IP`,
`STYLE`, `SCREEN`, `SCREEN_PORT`, `SCREEN_HOST`. Add `_NAME` to a voice setting
for one character only, such as `PITCH_MONTY=1.12`.

## SID music

Monty can pick a tune from your collection and play it while the face keeps running.
Once, tell it where your `.sid` files are (`SID_ROOT=/USB0/HVSC` in `bot config`; the
smaller the folder, the faster the scan), then `bot sids`. After that:

- "Play something spooky", "Play some Rob Hubbard": he picks one from your collection.
- "Add this to my favourites": saved; he leans towards them when choosing.
- "Stop the music": he stops it. Any key on the C64 other than space, `n`, `v`, `l`, `u` does too, except `r`, `f`, `s`, `h`, `c` and `m`, which do nothing while music plays (the key lines at the bottom show only what works).
- Space talks to him as usual. The music goes quiet while you hold the floor, so the
  microphone hears you rather than the speaker, and comes back when you finish.

While a tune plays (in facey77 the rain stops for the duration and comes back when the
tune ends) the face steps aside (it comes back while you talk to Monty, and
goes again after a few quiet seconds) and the screen dances to the music instead. Press
`v` to change scene:

- **Rainbow equaliser:** thirteen bars, one colour each, with white caps that hang and
  fall. A note lifts the bar for its pitch. If nearly every bar reaches the top together
  (rare, and never twice in four minutes) a leprechaun pops up with his pot of gold and
  runs away; once in a long while a unicorn gallops across trailing a rainbow instead.
  Press `l` or `u` to see them whenever you like.
- **Lava lamp:** blobs of wax rise and sink in a glass lamp; notes and drums give them a push, loud passages speed them up, and the colours change as the beats pile up (red, blue, purple; green in facey77).
- **SID screen:** the chip's registers, live. For each of the three voices: the nearest note and its frequency, which waveforms are on (triangle, saw, pulse, noise), gate, ring and sync, the attack/decay/sustain/release, the pulse width and a level bar; then the filter (mode, which voices pass through it, cutoff, resonance) and the volume, all in hex. A tune with several SID chips (the tune's header names up to three) gets a screen of its own in this slot: a block for each chip with its address, and for each voice the note, the waveforms and a level bar; with more than three chips the blocks go in two columns, up to eight. The chips' addresses have to match how the Ultimate's UltiSID or SID sockets are set in its own menu, or the extra chips are silent.
- **Aquarium:** fish swim, dart on the notes and speed up when it is loud; bubbles rise.

A line under the picture shows what is playing: a heart (red when the tune is one of
your favourites, grey when it is not) and the title. Say "add this to my favourites" and
the heart turns red once he has finished answering.

The border flashes on drums and bass. It is all drawn from the same register frames
that drive the SID, thirty times a second, and costs well under half a frame, so the
music never waits on it.

How it works: the server fetches the tune from the Ultimate and runs it in a small
6502 emulator, writing down the SID registers for every frame. Facey receives those
frames into the REU (about 25 bytes a frame, 220 KB for three minutes) and copies one
frame into the chip each interrupt. No tune code ever runs on the C64, so tunes cannot
clash with facey's memory, and the hook that plays the frames is only in place while
music plays. His speech uses Ultimate Audio, not the SID, so he can talk during a tune.

When the server starts it quietly tries every tune on his list for a second, in the
background (a few minutes for a big collection, once), and remembers the ones that cannot
be played in `~/.facey64/unplayable.txt` so he is never offered them. If he picks one
that fails anyway, the server plays another instead, and the title line shows which.
Delete `unplayable.txt` and `checked.txt` to have them looked at again.

Needs at least 2 MB of REU. Not every tune can be played this way: RSID files, tunes for
tunes that name more than three SID chips, tunes that run faster than the screen (multi-speed) and ones that wait on
the raster are refused, and Monty says so. (Tunes for two or three SIDs play, if the Ultimate has them set to the tune's addresses.) Tunes that play samples through the volume
register will sound wrong. **Original music:** ask him to write you a song ("compose something about fishing") and he asks a second request to Claude (`COMPOSE_MODEL`, default `claude-sonnet-5-5`) for a score in a small text notation (three voices, notes, drums, a waveform and envelope each); the server turns it into SID registers and facey plays it like any tune, under the title with "(original)". It takes up to a minute. Pieces are kept in `~/.facey64/compositions/` as plain text you can read and edit, he can play them again, and you can favourite them. Notes assume a PAL machine's clock, so an NTSC one plays them a little sharp. Music programs (`.prg` files in folders whose path has "music" or "sid" in it, such as two-SID demos) can be asked for by name too: facey cannot draw those, so the Ultimate runs the program on its own, facey's screen goes away, and he is relaunched after `MUSIC_MINUTES` (`bot sids` finds them; `MUSIC_PRG=0` leaves them out). Once a tune has been asked for, the next one follows when it ends (a different one, mostly new to him, a favourite now and then) until you press a key or ask him to stop; set `MUSIC_AUTOPLAY=0` to play one tune only. `MUSIC_SECONDS` (default 180) is how much of a tune plays,
with a fade at the end.

To use the Ultimate's own player instead, which takes over the machine (facey comes back
after `MUSIC_MINUTES`, default 5, or at once with `bot launch`), set `MUSIC_MODE=ultimate`
in `bot config`. If a tune then cuts in while he is still talking, raise `MUSIC_DELAY`.

## Things to say

- "Remember that my name is ...": saved in `~/.facey64/memory.txt`.
- "Show me how to solder a capacitor": searches the web and opens a page.
- "Show me ...": pages you list in `~/.facey64/sites.txt`, one
  `name: address` a line, open without a search.

Recent conversation, remembered facts, the time and `LOCATION` are sent to the
Claude API with each question. API use and web searches are billed to your key.

## Typing to it (`bot run`)

A plain line is a question. A line starting with tags is spoken as typed, such as
`/happy /fireworks we did it` (moods: neutral happy sad annoyed surprised
thinking; effects: fireworks hearts sparkle glitch). `/persona monty` and
`/launch` also work.

## Code

- `shard/` C64 program; `dist/face.prg` is the built copy
- `server/` mini PC code; `screen/index.html` is the face for the mini PC's screen
- `protocol.md` message format

The server has no authentication: allow port 6464 (and 6465, if you open the screen page from other devices) on your LAN only.

## Building the C64 program

Only needed after changing `shard/`. Needs `git`, `make` and `cc65`:

```sh
git clone https://github.com/barryw/ultimate-uci-sdk vendor/ultimate-uci-sdk
make -C shard face.prg && cp shard/face.prg dist/
```

## License

MIT (see `LICENSE`). `dist/THIRD_PARTY.txt` covers the Ultimate SDK built into
`face.prg`.
