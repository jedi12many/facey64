#!/usr/bin/env bash
# Set up facey64 on the mini PC (Debian or Ubuntu based). Safe to re-run.
#
# usage: ./install.sh      run as yourself, not with sudo
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
repo="$PWD"
data="$HOME/.facey64"
(( EUID )) || { echo "run this as yourself, not root; it asks for sudo itself"; exit 1; }

# the project used to be called aight-bit-bot: retire that service and keep
# its settings, memory and voices
old="$HOME/.aight-bit-bot"
if [[ -f "$HOME/.config/systemd/user/aight-bit-bot.service" ]]; then
    systemctl --user stop aight-bit-bot 2>/dev/null || true
    rm -f "$HOME/.config/systemd/user/aight-bit-bot.service" \
          "$HOME/.config/autostart/aight-bit-bot.desktop"
fi
if [[ -d "$old" && ! -e "$data" ]]; then
    mv "$old" "$data"
    [[ -f "$data/config" ]] && sed -i "s#$old/#$data/#g" "$data/config"
    echo "moved your settings and memory to $data"
fi

need=()
command -v ffmpeg >/dev/null || need+=(ffmpeg)
command -v arecord >/dev/null || need+=(alsa-utils)
command -v xdg-open >/dev/null || need+=(xdg-utils)
command -v espeak-ng >/dev/null || need+=(espeak-ng)     # the digital voice (# synth: amiga)
python3 -c 'import ensurepip' 2>/dev/null || need+=(python3-venv)
if (( ${#need[@]} )); then
    echo "installing: ${need[*]}"
    sudo apt-get update && sudo apt-get install -y "${need[@]}"
fi

[[ -x .venv/bin/python ]] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade -r server/requirements.txt

mkdir -p "$data/voices"
chmod 700 "$data"
voice=en_GB-alan-medium
if [[ ! -f "$data/voices/$voice.onnx" ]]; then
    if [[ -f "$voice.onnx" && -f "$voice.onnx.json" ]]; then
        cp "$voice.onnx" "$voice.onnx.json" "$data/voices/"
    else
        .venv/bin/python -m piper.download_voices "$voice" --data-dir "$data/voices"
    fi
fi

# the voice of the bundled character Juno; a failed download only costs her voice
extra=en_US-amy-medium
if [[ ! -f "$data/voices/$extra.onnx" ]]; then
    .venv/bin/python -m piper.download_voices "$extra" --data-dir "$data/voices" \
        || echo "could not fetch $extra; fetch it later with: bot voice $extra"
fi

if [[ ! -f "$data/config" ]]; then
    read -rp "C64 Ultimate IP address [10.0.0.89]: " ip
    while [[ " $(hostname -I) " == *" ${ip:-10.0.0.89} "* ]]; do
        read -rp "That is this mini PC. The C64 Ultimate's address: " ip
    done
    read -rp "Where you live, for weather questions (town or ZIP, blank to skip): " place
    cat > "$data/config" <<CONF
# facey64 settings. After changing: bot restart
C64U_IP=${ip:-10.0.0.89}
PERSONA=monty
# STYLE=facey77
PIPER_MODEL=$data/voices/$voice.onnx
PITCH_MONTY=1.12
# PITCH_TENANT=0.9
# PIPER_MODEL_TENANT=$data/voices/another-voice.onnx
LOCATION=$place
# MIC=plughw:CARD=SoloCast
# WHISPER_MODEL=base.en
# "hey facey" (or "hey" and the character's name) wakes him up; 0 turns that off
#WAKE=1
# 1 to listen for it while a tune plays too (the mic may hear the music)
#WAKE_MUSIC=0
# TENANT_MODEL=claude-haiku-5-5
# WEB=0
# SID_ROOT=/USB0/HVSC      where your .sid files are on the Ultimate (then: bot sids)
# GAMES_ROOT=/SD/GAMES     where your games are on the Ultimate (then: bot games)
# facey (the default) plays tunes inside his own face; ultimate uses the
# Ultimate's player, which takes over the machine for a while
#MUSIC_MODE=facey
# how much of a tune to play, in seconds
#MUSIC_SECONDS=180
# 0 to leave out the .prg music programs found in folders with music or sid in their name
#MUSIC_PRG=1
# the model that writes original music when asked (a stronger one writes better)
#COMPOSE_MODEL=claude-sonnet-5-5
# 0 to stop after one tune instead of carrying on with the next
#MUSIC_AUTOPLAY=1
# only with MUSIC_MODE=ultimate: how long before facey returns (minutes), and
# seconds to wait after he finishes speaking before the tune starts (raise it
# if the tune cuts in on him)
#MUSIC_MINUTES=5
#MUSIC_DELAY=3
# 0: do not start the C64 program when you give the face to the C64 (bot launch does it by hand)
# AUTOLAUNCH=1
# your own songs, offered to the characters while a screen page is open (bot screen)
#MUSIC_DIR=~/Music
# the face on the mini PC's own screen (bot screen): SCREEN=0 turns it off
#SCREEN_PORT=6465
#SCREEN_HOST=127.0.0.1
# 1 to let other devices on your network use the control app too (it has no login)
#APP_LAN=0
CONF
fi

if [[ ! -f "$HOME/c64.pwd" ]]; then
    read -rsp "Ultimate network password (blank if none): " pw; echo
    (umask 077; printf '%s\n' "$pw" > "$HOME/c64.pwd")
fi
[[ -f "$HOME/claude.api" ]] || echo "no ~/claude.api: type-to-talk mode (bot run). Add ANTHROPIC_API_KEY=... to it for conversation."

ip="$(sed -n 's/^C64U_IP=//p' "$data/config")"
if command -v ufw >/dev/null && sudo ufw status | grep -q '^Status: active'; then
    src="$(ip -o -4 route get "$ip" | sed -n 's/.* src \([0-9.]*\).*/\1/p')"
    [[ -n "$src" ]] && sudo ufw allow from "${src%.*}.0/24" to any port 6464 proto tcp
fi

mkdir -p "$HOME/.local/bin" "$HOME/.config/systemd/user" "$HOME/.config/autostart"
ln -sf "$repo/tools/bot" "$HOME/.local/bin/bot"
cat > "$HOME/.config/systemd/user/facey64.service" <<UNIT
[Unit]
Description=facey64 server

[Service]
WorkingDirectory=$repo
ExecStart="$repo/.venv/bin/python" "$repo/server/serve.py"
Environment=PYTHONUNBUFFERED=1
# a plain file: not every system lets you read your own journal
StandardOutput=append:$data/server.log
StandardError=inherit
Restart=on-failure
RestartSec=5
UNIT
# started by the desktop at login, so it can open pages in your browser
cat > "$HOME/.config/autostart/facey64.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=facey64
Exec=sh -c "systemctl --user import-environment DISPLAY XAUTHORITY WAYLAND_DISPLAY; systemctl --user restart facey64"
DESKTOP
systemctl --user daemon-reload

echo
echo "done. start it now with:  ~/.local/bin/bot start"
