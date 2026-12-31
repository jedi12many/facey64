/*
 * 2: the face. Receives speech from server/serve.py, plays it on Ultimate Audio
 * and moves the mouth from the loudness track sent with it.
 *
 * Keys: space starts and stops talking, p next character, c colours, f effects,
 * s sid sounds, h quiet sid hum, r replay, m makeover, q quit.
 * While a pop-up asks something: 1-4 or return pick, x or n say no.
 * In the facey77 makeover the colour key changes the rain.
 * The server can write its own address into server_patch before uploading.
 * Keep string literals lowercase: cc65 turns uppercase into PETSCII graphics.
 */
#include <conio.h>
#include <stdio.h>
#include <string.h>
#include <ultimate.h>

/* face_draw.h draws here: the screen, or facey77's hidden copy */
uint8_t *screen_to = (uint8_t *)0x0400, *colour_to = (uint8_t *)0xd800;   /* fill.s reads these */
#define SCREEN screen_to
#define COLOUR colour_to
#include "face_draw.h"

#define RAIN_SCREEN ((uint8_t *)0x0400)
#define RAIN_COLOUR ((uint8_t *)0xd800)
#include "matrix.h"

#define PORT 6464
#define MAX_FRAMES 1200             /* 60 s at 20 frames a second */
#define JIFFY (*(volatile uint8_t *)0xa2)
#define SIDREG ((uint8_t *)0xd400)
#define SLEEP_AFTER 10800u          /* three quiet minutes */
#define THEMES 4
#define NOTES 6

/* music.s plays one frame of SID registers per interrupt, from the REU */
extern volatile uint8_t music_on;
extern uint8_t music_skip, music_duck, music_pos[3], music_frame[200];
extern uint8_t music_chips, music_stride, music_addr_lo[8], music_addr_hi[8];
static uint8_t chip_model[8];       /* 0 unknown, 1 6581, 2 8580, 3 either */
extern uint16_t music_left;
void music_start(void);
void music_stop(void);
void chars_init(void);              /* chars.s: our characters at $2000, and the screen using them */
void chars_off(void);
#define MUSIC_BASE 0x100000UL       /* above the two speech buffers */
#define MUSIC_BANKS 32              /* 2 MB of REU holds it all */
#define MUSIC_MAX 20000u            /* frames, 25 bytes for each chip */
#define MUSIC_BYTES 2000000UL       /* what the REU holds of it */
#define PAL (*(volatile uint8_t *)0x02a6)

/* found by these four bytes and filled in with the server's address */
static uint8_t server_patch[21] = { 0xde, 0x64, 0xc0, 0x9f };    /* + style */

static const uint8_t border[THEMES] = { 6, 5, 9, 12 };
static const uint8_t tints[THEMES] = { 0, 13, 8, 1 };    /* 0: mood colours */

enum { STING_BLIP = FXS, STINGS };
/* sid frequency high bytes, one note each five jiffies; 0 is a rest */
static const uint8_t tunes[STINGS][NOTES] = {
    { 0 },
    { 0x22, 0x2b, 0x33, 0x45, 0x00, 0x45 },     /* fireworks */
    { 0x2b, 0x33, 0x00, 0x2b, 0x45, 0x45 },     /* hearts */
    { 0x45, 0x52, 0x67, 0x8b, 0x00, 0x00 },     /* sparkle */
    { 0x80, 0x11, 0x90, 0x0a, 0x70, 0x00 },     /* glitch */
    { 0x00 },                                   /* sleep is silent */
    { 0x45, 0x33, 0x00, 0x00, 0x00, 0x00 }      /* heard you */
};

static uint8_t buf[512];
static uint8_t header[11];
static uint8_t levels[2][MAX_FRAMES];
static uint8_t *track = levels[0];
static uint8_t slot;
static uint16_t frames, frame, age;
static char host[16];
static uint8_t sock;
static ultimate_audio_voice voice;
static uint8_t listening;
static uint8_t mood = NEUTRAL, mouth, talking, hum, ticks, last, look = 1, tear;
static uint8_t theme, fx, fx_step, fx_ticks, sound = 1, asleep, demo;
static uint8_t sting_id, note = NOTES, note_ticks;
static uint8_t volume = UA_VOLUME_MAX;
static uint16_t idle;
static uint8_t style;               /* 0: facey64, 1: facey77 */
static uint8_t waiting, linger, rain_ticks, fade_ticks, drawn;
static uint8_t music_was, music_style, music_cut;   /* music_cut: stopped by us, not run out */   /* music_style: facey77 was on, and comes back */
static uint16_t reu_banks;

/* the pop-up ("AP"): a box under the face, on rows 19 to 24, only while the server
 * has something to show */
#define POP_TOP 19
#define POP_LINES 4
#define POP_WIDTH 37
static char pop_text[POP_LINES + 1][POP_WIDTH];     /* the title, then the lines */
static uint8_t pop_on, pop_count, pop_choose, pop_style;   /* pop_style: facey77 was on */

/* our characters have capitals only: the server's ascii small letters become
 * capitals. in numbers, since cc65 turns a letter in quotes into petscii */
static void capitals(char *s)
{
    for (; *s; ++s)
        if (*s >= 0x61 && *s <= 0x7a)
            *s -= 32;
}

static void popup_draw(void)
{
    uint8_t i, old;

    if (!pop_on)
        return;
    for (i = POP_TOP; i < 25; ++i)
        cclearxy(0, i, 40);
    /* the title is told apart by colour: the face has the reversed letters */
    old = textcolor(7);
    cputsxy(2, POP_TOP, pop_text[0]);
    textcolor(1);
    for (i = 0; i < pop_count; ++i) {
        gotoxy(2, POP_TOP + 1 + i);
        if (pop_choose)
            cprintf("%u ", i + 1);
        cputs(pop_text[i + 1]);
    }
    textcolor(15);
    if (pop_choose)
        cputsxy(2, 24, "say yes or a number   x: no");
    textcolor(old);
}

static int check(const char *step, uint8_t err)
{
    if (err == ULTIMATE_OK)
        return 1;
    cclearxy(0, 24, 40);
    gotoxy(0, 24);
    cprintf("%s: %s", step, ultimate_strerror(err));
    return 0;
}

static void set_hum(uint8_t on)
{
    if (music_on)
        return;
    SIDREG[0] = 0x80;                  /* low note */
    SIDREG[1] = 0x03;
    SIDREG[5] = 0x99;                  /* slow attack and decay */
    SIDREG[6] = 0x49;                  /* low sustain, slow release */
    SIDREG[24] = 10;                   /* master volume, 0..15: tune by ear */
    SIDREG[4] = on ? 0x11 : 0x10;      /* triangle, gate on or off */
}

/* one jiffy of the current sound effect, on sid voice 2 */
static void sing(void)
{
    uint8_t wave;

    if (note >= NOTES || ++note_ticks < 5)
        return;
    note_ticks = 0;
    wave = sting_id == FX_GLITCH ? 0x80 : 0x10;       /* noise or triangle */
    SIDREG[11] = wave;                                /* gate off */
    if (++note >= NOTES || !tunes[sting_id][note])
        return;
    SIDREG[8] = tunes[sting_id][note];
    SIDREG[11] = wave | 1;
}

static void sting(uint8_t id)
{
    if (!sound || music_on)
        return;
    sting_id = id;
    SIDREG[7] = 0;
    SIDREG[12] = 0x09;                                /* quick attack */
    SIDREG[13] = 0x00;
    SIDREG[24] = 10;
    note = 0xff;
    note_ticks = 4;                                   /* start next jiffy */
}

static void draw_face(void)
{
    draw_brows(mood);                   /* the whole picture, then what moves in it */
    draw_eyes(mood, look, 0);
    mouth = 0;
    draw_mouth(mood, 0);
    draw_panel(mood, 0);
    popup_draw();                       /* the old face's mouth reaches into it */
}

/* 0 the original face, 1 the robot's */
static void stop_fx(void);
static void set_face(uint8_t which)
{
    if (which == robot_face)
        return;
    robot_face = which;
    CLEAR(8, 0, 24, 21);                /* where either one is */
    stop_fx();
    draw_face();
}

static void stop_fx(void)
{
    if (fx == FX_GLITCH) {
        CLEAR(0, 0, 40, 21);
        draw_face();
    } else if (fx) {
        clear_margins();
    }
    fx = FX_NONE;
}

static void start_fx(uint8_t which)
{
    if (music_on)
        return;                     /* the margins belong to the music */
    stop_fx();
    if (which >= FXS)
        return;
    fx = which;
    fx_step = 0;
    fx_ticks = 5;
    sting(which);
}

/* any key or message: wake if dozing */
static void stir(void)
{
    idle = 0;
    if (asleep) {
        asleep = 0;
        stop_fx();
        draw_face();
    }
}

/* the title facey was sent for the tune that is playing, on row 22: a heart
 * (red for a favourite, grey for one that is not) and then its name */
static char now_title[40], who[24];
static uint8_t now_has, now_fav;

static void show_now(void)
{
    uint8_t old;

    cclearxy(0, 22, 40);
    if (pop_on) {
        popup_draw();
        return;
    }
    if (!music_on || !now_has) {         /* no tune: say who is listening */
        if (who[0]) {
            old = textcolor(12);
            cputsxy(2, 22, "talking to");
            textcolor(1);
            cputsxy(13, 22, who);
            textcolor(old);
        }
        return;
    }
    *(uint8_t *)(0x0400 + 22 * 40) = 83;        /* a heart, in the screen's own codes */
    *(uint8_t *)(0xd800 + 22 * 40) = now_fav ? 10 : 11;
    old = textcolor(1);
    cputsxy(2, 22, now_title);
    textcolor(old);
}

/* dance.h's windows onto the machine */
#define dance_border(c) bordercolor(c)
#define dance_border_rest() bordercolor(style ? 0 : border[theme])
#define XSCROLL (*(volatile uint8_t *)0xd016)
#define dance_shake(n) (XSCROLL = (XSCROLL & 0xf8) | (n))
#include "dance.h"

static void play(void)
{
    if (voice.length == 0)
        return;
    if (music_on)
        dance_mode(0);              /* the face, to talk with */
    if (hum)
        set_hum(0);
    if (check("configure", ultimate_audio_configure(&voice)) &&
        check("play", ultimate_audio_start(voice.channel, voice.flags))) {
        talking = 1;
        frame = 0;
        ticks = 0;
        last = JIFFY;
    }
}

/* called constantly; does its work once per elapsed jiffy (1/60 s) */
static void status(const char *text);
static void apply_theme(void);
static void set_style(uint8_t which);
static void tell_server(uint8_t byte);

static void animate(void)
{
    uint8_t now = JIFFY;
    uint8_t open;

    if (music_was && !music_on) {       /* the tune ended, or a key stopped it */
        music_was = 0;
        now_has = 0;
        if (!music_cut)
            tell_server(0x45);          /* ascii "E": it ran out, so the server may go on */
        dance_end();
        if (music_style) {              /* the rain returns */
            music_style = 0;
            set_style(1);
        } else {
            apply_theme();
        }
        status("");
        show_now();                     /* which clears the line */
    }
    while (last != now) {
        ++last;
        ++age;
        sing();
        if (music_on && (last & 1))
            dance_step();               /* thirty times a second */

        if (fx && ++fx_ticks == 6) {
            fx_ticks = 0;
            draw_fx(fx, fx_step++);
            if (fx_step >= (fx == FX_GLITCH ? 8 : 32) && fx != FX_SLEEP)
                stop_fx();
        }

        if (!talking && !listening && !asleep && !music_on && ++idle == SLEEP_AFTER) {
            asleep = 1;
            draw_eyes(mood, look, 1);
            start_fx(FX_SLEEP);
        }

        if (talking && ++ticks == 3) {
            ticks = 0;
            open = frame < frames ? track[frame] : 0;
            if (open != mouth) {
                mouth = open;
                draw_mouth(mood, open);
                if (!robot_face)
                    popup_draw();
            }
            if (++frame >= frames) {
                talking = 0;
                linger = 120;
                draw_mouth(mood, mouth = 0);
                if (!robot_face)
                    popup_draw();
                if (hum)
                    set_hum(1);
            }
        }

        if (style) {
            ++rain_ticks;
            /* the face surfaces to speak, half shows while it listens */
            if (++fade_ticks >= 2) {
                uint8_t want = talking || linger ? 16 : listening || waiting ? 7 : 0;

                fade_ticks = 0;
                if (reveal < want)
                    ++reveal;
                else if (reveal > want)
                    --reveal;
            }
            if (linger && !talking)
                --linger;
        }

        if (asleep || (music_on && d_mode))
            continue;                               /* and the dance has the screen */
        if ((age & 255) == 0)
            draw_eyes(mood, look, 1);               /* blink */
        else if ((age & 255) == 8)
            draw_eyes(mood, look, 0);
        else if ((age & 511) == 300) {
            look = (age & 512) ? 0 : 2;             /* glance aside */
            draw_eyes(mood, look, 0);
        } else if ((age & 511) == 360) {
            look = 1;
            draw_eyes(mood, look, 0);
        }

        if ((age & 7) == 0) {
            if (mood == SAD) {
                draw_tears(tear);
                tear = (tear + 1) % 7;
            }
            if (robot_face && mood == THINKING && (age & 255) >= 8) {
                ++eye_phase;                        /* the pupils go round */
                draw_eyes(mood, look, 0);
            }
            draw_panel(mood, (uint8_t)(age >> 3));
        }
    }

    if (style && drawn != now) {    /* at most once a jiffy */
        drawn = now;
        if (rain_ticks >= 2) {              /* the same speed asleep or awake */
            rain_ticks = 0;
            rain_step(theme);
        }
        compose();
    }
}

static void status(const char *text)
{
    cclearxy(0, 21, 40);
    cputsxy(2, 21, text);
    popup_draw();
}

static void tell_server(uint8_t byte)
{
    static uint8_t key;
    uint16_t sent;

    key = byte;
    check("write", ultimate_net_write(sock, &key, 1, &sent));
}

/* the face of listening, and of waiting for the answer. By the space key the
 * server is told (tell); when the server heard the wake word it is the other
 * way round: it told us. */
static void begin_listening(uint8_t tell)
{
    if (listening)
        return;
    listening = 1;
    {
        ultimate_audio_stop(0);             /* keep ourselves off the mic */
        talking = 0;
        stop_fx();
        note = NOTES;
        if (music_on)
            dance_mode(0);
        else
            SIDREG[11] = 0;
        if (hum)
            set_hum(0);
        mood = SURPRISED;
        draw_face();
        status("listening... space when done");
        music_duck = 0;                     /* the mic would hear the music */
        if (tell)
            tell_server(0x54);              /* ascii "T" */
    }
}

static void end_listening(uint8_t tell)
{
    if (!listening)
        return;
    listening = 0;
    mood = THINKING;
    waiting = 1;
    draw_face();
    sting(STING_BLIP);
    status("");
    music_duck = 15;                        /* the music is back */
    if (tell)
        tell_server(0x53);                  /* ascii "S" */
}

/* tell the server to start or stop recording */
static void talk(void)
{
    if (listening)
        end_listening(1);
    else
        begin_listening(1);
}

/* the two key lines at the bottom: while music plays, only what works then */
static void show_help(void)
{
    cclearxy(0, 23, 40);
    cclearxy(0, 24, 40);
    if (music_on) {
        cputsxy(1, 23, "n new tune v scene space talk");
        cputsxy(1, 24, "p who  any other key stops the music");
    } else {
        cputsxy(1, 23, "space talk p who c colour m makeover");
        cputsxy(1, 24, "f fx s sfx h hum r again x face q quit");
    }
    popup_draw();
}

static void apply_theme(void)
{
    tint = style ? 0 : tints[theme];
    bgcolor(0);
    bordercolor(style ? 0 : border[theme]);
    textcolor(tint ? tint : 15);
    show_help();
    draw_face();
}

/* swap between the plain face and the one behind the rain */
static void set_style(uint8_t which)
{
    style = which;
    screen_to = (uint8_t *)0x0400;
    colour_to = (uint8_t *)0xd800;
    CLEAR(0, 0, 40, 21);
    palette = mood_colour;
    if (style) {
        matrix_init();
        screen_to = shadow;
        colour_to = shadow_colour;
        palette = neon;
    }
    fx = FX_NONE;
    apply_theme();
}

static int command(char key)
{
    stir();
    if (pop_on && pop_choose) {         /* the question has the keys it uses */
        if (key == '\n')
            key = '1';
        if (key >= '1' && key < '1' + pop_count) {
            tell_server(key);           /* the same codes in ascii */
            return 1;
        }
        if (key == 'x' || key == 'n') {
            tell_server(0x58);          /* ascii "X" */
            return 1;
        }
    }
    if (music_on && (key == 'r' || key == 'f' || key == 's' || key == 'h' || key == 'c'
                     || key == 'm' || key == 'x' || key == '+' || key == '-'))
        return 1;                   /* these do nothing while music plays */
    if (music_on && key != ' ' && key != 'v' && key != 'l' && key != 'u' && key != 'n') {
        music_cut = 1;
        music_stop();               /* any other key ends the music */
        return 1;
    }
    if (key == 'q')
        return 0;
    if (key == ' ')
        talk();
    if (key == 'r' && !listening)
        play();
    if (key == 'h')
        set_hum(hum = !hum);
    if (key == 's') {
        sound = !sound;
        note = NOTES;
        if (!music_on)
            SIDREG[11] = 0;
        status(sound ? "sounds on" : "sounds off");
    }
    if (key == 'v' && music_on)
        dance_next();               /* the next scene */
    if ((key == 'l' || key == 'u') && music_on)
        dance_egg(key == 'l' ? 1 : 2);
    if (key == 'm') {
        set_style(!style);
    }
    if (key == 'c') {
        theme = (theme + 1) % THEMES;
        apply_theme();
    }
    if (key == 'f') {
        demo = demo % (FX_GLITCH) + 1;
        start_fx(demo);
    }
    if (key == 'x')
        set_face(!robot_face);
    if (key == 'p' && !listening)
        tell_server(0x50);                  /* ascii "P" */
    if (key == 'n' && !listening && !waiting) {
        stop_fx();                          /* ask for a different tune */
        mood = THINKING;
        waiting = 1;
        if (music_on)
            dance_mode(0);
        draw_face();
        sting(STING_BLIP);
        status("another tune...");
        tell_server(0x4e);                  /* ascii "N" */
    }
    return 1;
}

/*
 * Read up to want bytes into buf, animating while there is nothing to read.
 * The request is never larger than what is wanted (plus the firmware's 2-byte
 * count), so the next message stays queued. Returns 0 to quit.
 */
static int receive(uint32_t want, uint16_t *got)
{
    uint16_t ask = want > sizeof(buf) - 2 ? sizeof(buf) : (uint16_t)want + 2;
    uint8_t err;
    char key;

    do {
        animate();
        if (kbhit()) {
            key = cgetc();
            if (!command(key))
                return 0;
        }
        err = ultimate_net_read(sock, buf, ask, got);
        if (err == ULTIMATE_END) {
            check("server hung up", ULTIMATE_END);
            return 0;
        }
        if (!check("read", err))
            return 0;
    } while (*got == 0);
    return 1;
}

/* the SDK sets the REU registers one by one, so keep the music interrupt out */
static uint8_t stash(uint32_t at, uint16_t len)
{
    uint8_t err;

    __asm__("sei");
    err = ultimate_reu_stash((uint16_t)buf, at, len);
    __asm__("cli");
    return err;
}

static int receive_into(uint8_t *dst, uint16_t len)
{
    uint16_t done = 0, got;

    while (done < len) {
        if (!receive(len - done, &got))
            return 0;
        memcpy(dst + done, buf, got);
        done += got;
    }
    return 1;
}

/* read and throw away: the rest of a reply that was talked over */
static int discard(uint32_t len)
{
    uint16_t got;

    while (len) {
        if (!receive(len, &got))
            return 0;
        len -= got;
    }
    return 1;
}

/* "AM", frames (2), tune rate in hz (1), then 25 register values per frame.
 * "AS" is the same for a tune with several SID chips: after the rate comes the number
 * of chips (1), then an address code and a model for each (2 each), and every frame has
 * 25 registers for each chip, one after the other. The code is the chip's address
 * as the high bits of it: $42 is $d420, $e0 is $de00. */
static int receive_music(uint8_t several)
{
    static uint8_t info[4], chips[16];
    uint16_t count, got;
    uint32_t total, done = 0;
    uint8_t n, i, ok;

    now_has = 0;                        /* the title comes after the tune */

    if (!receive_into(info, several ? 4 : 3))
        return 0;
    n = several ? info[3] : 1;
    ok = n >= 1 && n <= 8;
    if (several && ok && !receive_into(chips, 2 * n))
        return 0;
    count = info[0] | ((uint16_t)info[1] << 8);
    total = (uint32_t)count * 25 * (ok ? n : 1);
    music_cut = 1;
    music_stop();                   /* never write over what is being played */
    if (listening || !ok || !count || count > MUSIC_MAX || total > MUSIC_BYTES
        || reu_banks < MUSIC_BANKS) {
        if (!listening)
            status("no room for that tune");
        return discard(total);
    }
    stir();
    while (done < total) {
        if (!receive(total - done, &got))
            return 0;
        if (!check("reu", stash(MUSIC_BASE + done, got)))
            return 0;
        done += got;
    }
    while (talking) {               /* let him finish what he was saying */
        animate();
        if (kbhit() && !command(cgetc()))
            return 0;
    }
    if (listening)
        return 1;
    note = NOTES;                   /* facey's own sid sounds stop here */
    music_pos[0] = MUSIC_BASE & 0xff;
    music_pos[1] = (MUSIC_BASE >> 8) & 0xff;
    music_pos[2] = (MUSIC_BASE >> 16) & 0xff;
    music_left = count;
    music_chips = n;
    music_stride = 25 * n;
    music_addr_lo[0] = 0;
    music_addr_hi[0] = 0xd4;
    chip_model[0] = 0;
    for (i = 0; several && i < n; ++i) {
        music_addr_lo[i] = (chips[2 * i] & 15) << 4;
        music_addr_hi[i] = 0xd0 + (chips[2 * i] >> 4);
        chip_model[i] = chips[2 * i + 1];
    }
    /* a 50 hz tune on a 60 hz machine: let every sixth interrupt go by */
    music_skip = (!PAL && info[2] <= 50) ? 6 : 0;
    music_start();
    music_cut = 0;
    music_was = 1;
    if (style) {                        /* the dance has the plain screen: rain would bury it */
        music_style = 1;
        set_style(0);
    }
    dance_begin(style);
    show_help();
    status("");
    return 1;
}

/* "AC", the length of its name, then the name: which character is active */
static int receive_who(void)
{
    if (!receive_into(header + 2, 1))
        return 0;
    if (header[2] > 20 || (header[2] && !receive_into((uint8_t *)who, header[2]))) {
        check("bad header", ULTIMATE_ERR_PROTOCOL);
        return 0;
    }
    who[header[2]] = 0;
    capitals(who);
    if (!receive_into(header + 2, 1))   /* and the face that character has */
        return 0;
    set_face(header[2] == 2);
    show_now();                         /* which shows it unless a tune is playing */
    return 1;
}

/* "AL", then 1: the server heard the wake word and is listening; 0: it has
 * what was said and is working on it */
static int receive_listen(void)
{
    if (!receive_into(header + 2, 1))
        return 0;
    stir();
    if (header[2])
        begin_listening(0);
    else
        end_listening(0);
    return 1;
}

static int receive_now(void)
{
    if (!receive_into(header + 2, 2))
        return 0;
    now_fav = header[2] & 1;
    if (header[3] > 37 || (header[3] && !receive_into((uint8_t *)now_title, header[3]))) {
        check("bad header", ULTIMATE_ERR_PROTOCOL);
        return 0;
    }
    now_title[header[3]] = 0;
    capitals(now_title);
    now_has = 1;
    show_now();
    return 1;
}

/* "AP", flags (1: the lines are choices), how many lines, then the title and each
 * line as a length and its letters. Nothing at all takes the box away. */
static int receive_popup(void)
{
    uint8_t i;
    char *to;

    if (!receive_into(header + 2, 2))
        return 0;
    pop_choose = header[2] & 1;
    pop_count = header[3];
    if (pop_count > POP_LINES) {
        check("bad header", ULTIMATE_ERR_PROTOCOL);
        return 0;
    }
    for (i = 0; i <= pop_count; ++i) {
        to = pop_text[i];
        if (!receive_into(header + 4, 1))
            return 0;
        if (header[4] >= POP_WIDTH) {
            check("bad header", ULTIMATE_ERR_PROTOCOL);
            return 0;
        }
        if (header[4] && !receive_into((uint8_t *)to, header[4]))
            return 0;
        to[header[4]] = 0;
        capitals(to);
    }
    stir();
    if (pop_count || pop_text[0][0]) {
        if (!pop_on) {
            if (music_on)
                dance_mode(0);          /* the face, not the dance, under the box */
            pop_style = style;
            pop_on = 1;
            if (style)
                set_style(0);           /* rain would bury it */
        }
        popup_draw();
        sting(STING_BLIP);
    } else if (pop_on) {
        pop_on = 0;
        for (i = POP_TOP; i < 25; ++i)
            cclearxy(0, i, 40);
        if (pop_style && !music_on)
            set_style(1);
        else
            apply_theme();
        status("");
        show_now();
    }
    return 1;
}

static int receive_message(void)
{
    uint16_t got, rate, count;
    uint32_t length, base, done = 0;
    uint8_t next, more;

    if (!receive_into(header, 2))
        return 0;
    if (header[0] == 0x41 && header[1] == 0x4d)     /* ascii "AM" */
        return receive_music(0);
    if (header[0] == 0x41 && header[1] == 0x53)     /* ascii "AS": a tune with several SIDs */
        return receive_music(1);
    if (header[0] == 0x41 && header[1] == 0x43)     /* ascii "AC": who is active */
        return receive_who();
    if (header[0] == 0x41 && header[1] == 0x4c)     /* ascii "AL": listening begins or ends */
        return receive_listen();
    if (header[0] == 0x41 && header[1] == 0x50)     /* ascii "AP": the pop-up */
        return receive_popup();
    if (header[0] == 0x41 && header[1] == 0x4e)     /* ascii "AN": what is playing */
        return receive_now();
    if (header[0] == 0x41 && header[1] == 0x58) {   /* ascii "AX": stop the music */
        music_cut = 1;
        music_stop();
        return 1;
    }
    if (!receive_into(header + 2, sizeof(header) - 2))
        return 0;
    count = header[9] | ((uint16_t)header[10] << 8);
    if (header[0] != 0x41 || header[1] != 0x46 ||   /* ascii "AF" */
        count > MAX_FRAMES) {
        check("bad header", ULTIMATE_ERR_PROTOCOL);
        return 0;
    }
    rate = header[2] | ((uint16_t)header[3] << 8);
    length = header[4] | ((uint32_t)header[5] << 8) |
             ((uint32_t)header[6] << 16) | ((uint32_t)header[7] << 24);
    more = header[8] & 0x80;    /* a later sentence of the same reply */
    next = header[8] & 0x07;
    if (next >= MOODS)
        next = NEUTRAL;

    if (more && listening)
        return discard(count + length);
    stir();
    waiting = 0;

    if (!more) {                /* a new reply replaces whatever is going on */
        ultimate_audio_stop(0);
        talking = 0;
        voice.length = 0;
        if (listening) {
            listening = 0;
            status("");
        }
        mood = THINKING;
        if (music_on)
            dance_mode(0);
        draw_face();
    }

    /* load into the buffer that is not playing, 512k apart */
    slot ^= 1;
    base = slot ? 0x80000UL : 0;
    if (!receive_into(levels[slot], count))
        return 0;
    while (done < length) {
        if (!receive(length - done, &got))
            return 0;
        if (!check("reu", stash(base + done, got)))
            return 0;
        done += got;
    }

    while (talking) {           /* let the previous sentence finish */
        animate();
        if (kbhit() && !command(cgetc()))
            return 0;
    }
    if (listening)              /* cut off while loading or waiting */
        return 1;

    mood = next;
    frames = count;
    track = levels[slot];
    draw_face();
    if ((header[8] >> 3) & 0x0f)
        start_fx((header[8] >> 3) & 0x0f);
    voice.channel = 0;
    voice.flags = 0;            /* signed 8-bit mono, no loop */
    voice.volume = volume;
    voice.pan = UA_PAN_CENTER;
    voice.reu_address = base;
    voice.length = length;
    voice.rate = rate;
    play();
    return 1;
}

/* a few seconds to pick a look; otherwise the configured one */
static uint8_t choose_style(void)
{
    uint16_t ticks_left = 240;
    uint8_t seen = JIFFY;
    char key;

    printf("\n4: facey64   7: facey77\n");
    while (ticks_left) {
        if (kbhit()) {
            key = cgetc();
            if (key == '4')
                return 0;
            if (key == '7')
                return 1;
        }
        if (seen != JIFFY) {
            seen = JIFFY;
            --ticks_left;
        }
    }
    return server_patch[20] == 7;
}

static void ask_host(void)
{
    uint8_t n = 0;
    char c;

    printf("server ip: ");
    cursor(1);
    while ((c = cgetc()) != '\n') {
        if (c == CH_DEL && n > 0) {
            --n;
            cputc(c);
        } else if (((c >= '0' && c <= '9') || c == '.') && n < sizeof(host) - 1) {
            host[n++] = c;
            cputc(c);
        }
    }
    cursor(0);
    host[n] = 0;
    printf("\n");
}

int main(void)
{
    static uint8_t look_wanted;

    clrscr();
    printf("facey64\n\n");

    if (ultimate_init() != ULTIMATE_OK || !ultimate_reu_available() ||
        ultimate_audio_init() != ULTIMATE_OK) {
        printf("check command interface, reu and\nultimate audio in the f2 menu\n");
        return 1;
    }
    reu_banks = ultimate_reu_size();
    if (server_patch[4]) {
        memcpy(host, server_patch + 4, sizeof(host) - 1);
        printf("server %s\n", host);
    } else {
        ask_host();
    }
    look_wanted = choose_style();
    while (!check("connect", ultimate_net_connect(host, PORT, &sock))) {
        printf("\n\nis the server running? r retries,\nany other key types a new address\n");
        if (cgetc() != 'r')
            ask_host();
    }

    clrscr();
    chars_init();
    face_load();
    last = JIFFY;
    set_style(look_wanted);
    tell_server(0x56);                  /* ascii "V": this one can show pop-ups */

    while (receive_message())
        ;

    music_stop();
    chars_off();
    ultimate_audio_stop(0);
    set_hum(0);
    SIDREG[11] = 0;
    return 0;
}
