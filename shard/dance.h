/*
 * Dance: what the screen does while a tune plays. The face steps aside (it only
 * comes back while you talk to him) and one of four scenes takes the screen, all
 * driven by the SID registers that music.s is playing (music_frame):
 *
 *   1  equaliser    thirteen bars, a note lifts the bar for its pitch (and its
 *                   neighbours); white caps hang and fall
 *   2  SID screen   the chip's registers, live: each voice's note, wave, envelope,
 *                   pulse width and level, and the filter
 *   3  aquarium     fish swim, dart on each note and speed up when it is loud;
 *                   bubbles rise from the bottom
 *   4  lava lamp    blobs of wax rise and sink; notes and drums give them a push,
 *                   loud passages speed them up, and the colours change as the
 *                   beats pile up
 *
 * The v key moves to the next scene. In the rainbow, when nearly every bar
 * reaches the top together (rarely, and never twice in four minutes) a
 * leprechaun pops up and runs away, and once in a long while a unicorn gallops
 * across instead, trailing a rainbow. The l and u keys show them on request. The border flashes on drums and bass.
 *
 * dance_step() is called thirty times a second (every other jiffy): it is the
 * cost of working out the three voices, not of drawing, that decides this.
 *
 * Plain C like face_draw.h, so it can be tried on a PC. The file that includes it
 * provides music_frame[25], talking, listening, waiting, draw_face(), and
 * dance_border(c), dance_border_rest(), dance_shake(n).
 *
 * The scenes use rows 0 to 20 (row 21 is the status line).
 */

#include <string.h>

#define BARS 13
#define FISH 6
#define BUBS 8
#define WEED 5

/* loudness in sixteenths to rows of bar */
static const uint8_t tower[16] = { 0, 1, 3, 4, 6, 7, 8, 10, 11, 12, 14, 15, 17, 18, 20, 21 };
/* border colour for each voice's beat */
static const uint8_t beat_colour[2][3] = { { 3, 7, 10 }, { 5, 13, 1 } };
static const uint8_t voice_bit[3] = { 1, 2, 4 };
static const uint8_t voice_at[3] = { 0, 7, 14 };
static const uint8_t fish_colour[FISH] = { 8, 7, 3, 10, 14, 13 };
static const uint8_t weed_at[WEED] = { 3, 9, 19, 27, 35 };

static uint8_t d_level[3], d_gate[3], d_hi[3], d_noise[3];
static uint8_t d_dart, d_flash, d_beat, d_mode, d_scene = 1, d_colours, d_idle, d_frame;

static uint8_t eq_h[BARS], eq_cap[BARS], eq_hold[BARS], eq_to[BARS], bar_at[40];
static uint8_t egg, egg_t, egg_wait, egg_y, egg_dir;        /* egg: 0 none, 1 leprechaun, 2 unicorn */
static int egg_x;
static uint16_t d_cool;                                     /* jiffies before another may appear */
static uint8_t fs_x[FISH], fs_y[FISH], fs_dir[FISH], fs_len[FISH], fs_wait[FISH], fs_cnt[FISH];
static uint8_t bb_x[BUBS], bb_y[BUBS];                      /* bb_y 0: free */

/* one cell, by its place in the screen */
#ifdef __CC65__
static void cell(uint8_t x, uint8_t y, uint8_t code, uint8_t colour)
{
    f_x = x;
    f_y = y;
    f_code = code;
    f_col = colour;
    cell_go();
}
#else
static void cell(uint8_t x, uint8_t y, uint8_t code, uint8_t colour)
{
    static uint16_t at;

    at = (uint16_t)y * 40 + x;
    SCREEN[at] = code;
    COLOUR[at] = colour;
}
#endif

/* ---- equaliser: a rainbow, one colour a bar ---- */

static const uint8_t rainbow[BARS] = { 2, 8, 8, 7, 7, 13, 5, 3, 14, 6, 6, 4, 4 };

static uint8_t bar_col(uint8_t i)
{
    return d_colours ? (i & 1 ? 13 : 5) : rainbow[i];
}

/* a bar's cell at height level (1 is the bottom row, 21 the top), two wide */
static void put2(uint8_t x, uint8_t level, uint8_t code, uint8_t colour)
{
    cell(x, 21 - level, code, colour);
    cell(x + 1, 21 - level, code, colour);
}

/* what the equaliser shows at a cell: the creatures draw over it and put it back */
static void restore(uint8_t x, uint8_t y)
{
    static uint8_t i, level;

    i = bar_at[x];
    level = 21 - y;
    if (i == 255 || level > eq_cap[i] || level == 0)
        cell(x, y, 32, 0);
    else if (level <= eq_h[i])
        cell(x, y, 160, bar_col(i));
    else if (level == eq_cap[i])
        cell(x, y, 160, 1);
    else
        cell(x, y, 32, 0);
}

static void eq_aim(uint8_t i, uint8_t h)
{
    if (i < BARS && h > eq_to[i])
        eq_to[i] = h;
}

static void egg_start(uint8_t which);

static void eq_step(void)
{
    static uint8_t v, i, h, idx, x, c, nh, nc, old, changed, full;

    for (i = 0; i < BARS; ++i)
        eq_to[i] = 0;
    for (v = 0; v < 3; ++v) {
        if (d_level[v] < 16)
            continue;
        h = tower[d_level[v] >> 4];
        idx = d_noise[v] ? 11 : d_hi[v] / 20;
        if (idx >= BARS)
            idx = BARS - 1;
        eq_aim(idx, h);
        eq_aim(idx + 1, h - h / 4);
        eq_aim(idx + 2, h / 2);
        if (idx) {
            eq_aim(idx - 1, h - h / 4);
            if (idx > 1)
                eq_aim(idx - 2, h / 2);
        }
    }
    full = 0;
    for (i = 0; i < BARS; ++i) {
        x = 1 + 3 * i;
        old = eq_h[i];
        nh = eq_to[i];
        if (nh < old)                           /* fall, but not all at once */
            nh = old - nh > 3 ? old - 3 : nh;
        changed = nh != old;
        if (nh > old)
            fill(x, 21 - nh, 2, nh - old, 160, bar_col(i));
        else if (nh < old)
            fill(x, 21 - old, 2, old - nh, 32, 0);
        eq_h[i] = nh;

        c = eq_cap[i];
        nc = c;
        if (nh >= c) {
            nc = nh;
            eq_hold[i] = 12;
        } else if (eq_hold[i]) {
            --eq_hold[i];
        } else {
            nc = c - 1;
            eq_hold[i] = 2;
        }
        if (nc < nh)
            nc = nh;
        if (nc != c && c)                       /* the old cap: bar again, or nothing */
            put2(x, c, c <= nh ? 160 : 32, c <= nh ? bar_col(i) : 0);
        if (nc && (nc != c || changed))
            put2(x, nc, 160, 1);
        eq_cap[i] = nc;
        if (nc >= 18)
            ++full;
    }
    /* the rainbow complete: nearly every bar at the top together. rare, and then
     * not again for a good while */
    if (full >= 11 && !egg && !d_cool && d_mode == 1)
        egg_start((rnd() & 7) == 0 ? 2 : 1);
}

/* ---- the leprechaun, and the unicorn (the rainbow's easter eggs) ---- */

/* one letter, one colour; '.' is whatever is behind */
static uint8_t sp_col(char ch)
{
    switch (ch) {
    case 'g': return 5;     /* coat and hat */
    case 's': return 10;    /* face */
    case 'b': return 8;     /* beard */
    case 'y': return 7;     /* gold */
    case 'p': return 11;    /* the pot */
    case 'W': return 1;     /* unicorn */
    case 'H': return 7;     /* horn */
    case 'M': return 10;    /* mane */
    case 'T': return 4;     /* tail */
    case '1': return 2;     /* the rainbow he leaves behind */
    case '2': return 8;
    case '3': return 7;
    case '4': return 5;
    default:  return 14;
    }
}

/* facing right; the other way round is the same mirrored */
static const char *const sprite[4][5] = {
    { ".g..", "ggg.", "bsb.", "gggy", "g.gp" },
    { ".g..", "ggg.", "bsb.", "gggy", ".g.p" },
    { "111111......H.", "222222....MWW.", "333333TWWWWMW.", "444444.WWWWWW.", "555555.W..WW.." },
    { "111111......H.", "222222....MWW.", "333333TWWWWMW.", "444444.WWWWWW.", "555555..WW..W." }
};

static void egg_draw(void)
{
    static uint8_t r, w;
    static int8_t c;
    static int x;
    static char ch;
    static const char *row;

    w = egg == 1 ? 4 : 14;
    for (r = 0; r < 5; ++r) {
        row = sprite[(egg - 1) * 2 + (egg_t & 1)][r];
        for (c = -2; c < (int8_t)w + 2; ++c) {
            x = egg_x + c;
            if (x < 0 || x > 39)
                continue;
            ch = c < 0 || c >= (int8_t)w ? '.' : row[egg_dir ? c : w - 1 - c];
            if (ch == '.')
                restore(x, egg_y + r);
            else
                cell(x, egg_y + r, 160, sp_col(ch));
        }
    }
}

/* which: 1 the leprechaun, 2 the unicorn */
static void egg_start(uint8_t which)
{
    egg = which;
    egg_t = 0;
    egg_wait = 0;
    egg_dir = rnd() & 1;
    if (which == 1) {                           /* he pops up, stands a moment, runs */
        egg_x = 6 + rnd() % 25;
        egg_y = 15;
        egg_wait = 14;                          /* about half a second */
        dance_border(1);
        d_flash = 4;
    } else {                                    /* the unicorn gallops right across */
        egg_x = egg_dir ? -14 : 40;
        egg_y = 6;
    }
}

static void egg_step(void)
{
    if (!egg)
        return;
    ++egg_t;
    if (egg_wait)
        --egg_wait;
    else if (egg == 2 || (egg_t & 1))               /* the unicorn two cells a call, him one every other */
        egg_x += (egg == 1 ? 1 : 2) * (egg_dir ? 1 : -1);
    egg_draw();
    /* gone when even the margin round it is off the screen */
    if (egg_dir ? egg_x > 41 : egg_x < (egg == 1 ? -5 : -15)) {
        egg = 0;
        d_cool = 7200;                          /* four minutes */
    }
}

#ifdef __CC65__
#pragma code-name(push, "LOWCODE")      /* low memory: see face.cfg */
#endif
/* ---- the SID screen: what the three voices and the filter are doing ---- */

/* the SID's frequency register for each note from C0 up (a PAL clock) */
static const uint16_t note_reg[88] = {
    278, 295, 313, 331, 351, 372, 394, 417, 442, 468, 496, 526, 557, 590, 625, 662,
    702, 743, 788, 834, 884, 937, 992, 1051, 1114, 1180, 1250, 1325, 1403, 1487, 1575,
    1669, 1768, 1873, 1985, 2103, 2228, 2360, 2500, 2649, 2807, 2973, 3150, 3338,
    3536, 3746, 3969, 4205, 4455, 4720, 5001, 5298, 5613, 5947, 6300, 6675, 7072,
    7493, 7938, 8410, 8910, 9440, 10001, 10596, 11226, 11894, 12601, 13350, 14144,
    14985, 15876, 16820, 17820, 18880, 20003, 21192, 22452, 23787, 25202, 26700,
    28288, 29970, 31752, 33640u, 35641u, 37760u, 40005u, 42384u,
};
static const char note_name[24] = "C C#D D#E F F#G G#A A#B ";
static const uint8_t voice_col[3] = { 10, 13, 14 };

static uint16_t sv_freq[3], sv_pw[3], sf_cut;
static uint8_t sv_ctrl[3], sv_ad[3], sv_sr[3], sv_len[3], sf_mode, sf_route, sf_res, d_fresh;

/* text, in the screen's own codes (the capital letters are 1 to 26) */
static void txt(uint8_t x, uint8_t y, const char *s, uint8_t colour)
{
    static uint8_t c;

    for (; *s; ++s, ++x) {
        c = (uint8_t)*s;
        cell(x, y, c >= 'A' && c <= 'Z' ? c - 64 : c, colour);
    }
}

static void hex1(uint8_t x, uint8_t y, uint8_t d, uint8_t colour)
{
    d &= 15;
    cell(x, y, d < 10 ? 48 + d : d - 9, colour);
}

static void hex2(uint8_t x, uint8_t y, uint16_t v, uint8_t digits, uint8_t colour)
{
    static uint8_t i;

    for (i = 0; i < digits; ++i)
        hex1(x + digits - 1 - i, y, (uint8_t)(v >> (4 * i)), colour);
}

/* a label that is lit when its bit is set, dim when not */
static void flag(uint8_t x, uint8_t y, const char *s, uint8_t on, uint8_t colour)
{
    txt(x, y, s, on ? colour : 11);
}

static uint8_t voice_colour(uint8_t v)
{
    return d_colours ? (v == 1 ? 5 : 13) : voice_col[v];
}

static void sid_voice(uint8_t v)
{
    static uint8_t b, c, i, diff, now, ctrl, ad, sr, len, nearest;
    static uint16_t f, pw;
    static const uint8_t *r;

    r = music_frame + voice_at[v];
    b = 1 + 5 * v;
    c = voice_colour(v);
    f = r[0] | ((uint16_t)r[1] << 8);
    ctrl = r[4];
    ad = r[5];
    sr = r[6];
    pw = r[2] | ((uint16_t)(r[3] & 15) << 8);

    if (d_fresh || f != sv_freq[v]) {
        sv_freq[v] = f;
        hex2(28, b, f, 4, 1);
        if (f) {                                /* the nearest note */
            for (i = 0; i < 88 && note_reg[i] < f; ++i)
                ;
            nearest = i;
            if (i == 88)
                nearest = 87;
            else if (i && f - note_reg[i - 1] < note_reg[i] - f)
                nearest = i - 1;
            cell(17, b, note_name[(nearest % 12) * 2] & 63, 1);
            cell(18, b, note_name[(nearest % 12) * 2 + 1] == '#' ? 35 : 32, 1);
            cell(19, b, 48 + nearest / 12, 1);
        } else {
            txt(17, b, "---", 11);
        }
    }
    diff = d_fresh ? 255 : ctrl ^ sv_ctrl[v];
    if (diff & 0xf9) {                          /* waves, gate, sync and ring modulation */
        flag(1, b + 1, "TRI", ctrl & 0x10, c);
        flag(5, b + 1, "SAW", ctrl & 0x20, c);
        flag(9, b + 1, "PUL", ctrl & 0x40, c);
        flag(13, b + 1, "NOI", ctrl & 0x80, c);
        flag(18, b + 1, "GATE", ctrl & 1, c);
        flag(23, b + 1, "RING", ctrl & 4, c);
        flag(28, b + 1, "SYNC", ctrl & 2, c);
    }
    sv_ctrl[v] = ctrl;
    if (d_fresh || ad != sv_ad[v]) {
        sv_ad[v] = ad;
        hex1(2, b + 2, ad >> 4, 1);
        hex1(5, b + 2, ad, 1);
    }
    if (d_fresh || sr != sv_sr[v]) {
        sv_sr[v] = sr;
        hex1(8, b + 2, sr >> 4, 1);
        hex1(11, b + 2, sr, 1);
    }
    if (d_fresh || pw != sv_pw[v]) {
        sv_pw[v] = pw;
        hex2(17, b + 2, pw, 3, 1);
    }
    len = (uint8_t)(((uint16_t)d_level[v] * 38) >> 8);
    now = sv_len[v];
    if (len > now)
        fill(1 + now, b + 3, len - now, 1, 160, c);
    else if (len < now)
        fill(1 + len, b + 3, now - len, 1, 32, 0);
    sv_len[v] = len;
}

static void sid_filter(void)
{
    static uint16_t cut;
    static uint8_t mode, route, res, c;

    cut = (music_frame[21] & 7) | ((uint16_t)music_frame[22] << 3);
    route = music_frame[23] & 15;
    res = music_frame[23] >> 4;
    mode = music_frame[24];
    c = d_colours ? 13 : 7;
    if (d_fresh || (mode ^ sf_mode) & 0xf0 || (route ^ sf_route) & 7) {
        flag(8, 16, "LP", mode & 0x10, c);
        flag(11, 16, "BP", mode & 0x20, c);
        flag(14, 16, "HP", mode & 0x40, c);
        flag(18, 16, "V1", route & 1, c);
        flag(21, 16, "V2", route & 2, c);
        flag(24, 16, "V3", route & 4, c);
        flag(28, 16, "3OFF", mode & 0x80, c);
    }
    if (d_fresh || cut != sf_cut) {
        sf_cut = cut;
        hex2(5, 17, cut, 3, 1);
    }
    if (d_fresh || res != sf_res) {
        sf_res = res;
        hex1(14, 17, res, 1);
    }
    if (d_fresh || (mode ^ sf_mode) & 15)
        hex1(22, 17, mode, 1);
    sf_mode = mode;
    sf_route = route;
}

/* ---- every SID chip of a tune that has several ---- */

/* Each chip gets a block: its address, then a line for each voice with the note, the
 * waveforms and a bar. Up to three chips go one under another; more, in two columns. */
static uint8_t mx_level[24], mx_gate[24], mx_len[24], mx_ctrl[24];
static uint16_t mx_freq[24];
static const uint8_t chip_col[8] = { 10, 13, 14, 7, 3, 5, 8, 4 };

static uint8_t mx_x(uint8_t chip)
{
    return music_chips > 3 ? (chip & 1) * 20 : 0;
}

static uint8_t mx_y(uint8_t chip)
{
    return music_chips > 3 ? (chip >> 1) * 5 : 1 + chip * 5;
}

static uint8_t mx_colour(uint8_t chip)
{
    return d_colours ? (chip & 1 ? 13 : 5) : chip_col[chip];
}

/* the nearest note to a frequency register, by halving: 88 notes from C0 */
static uint8_t mx_nearest(uint16_t f)
{
    static uint8_t lo, hi, mid;

    lo = 0;
    hi = 87;
    while (lo < hi) {
        mid = (lo + hi) >> 1;
        if (note_reg[mid] < f)
            lo = mid + 1;
        else
            hi = mid;
    }
    if (lo && f - note_reg[lo - 1] < note_reg[lo] - f)
        --lo;
    return lo;
}

static void mx_enter(void)
{
    static uint8_t k, x, y, m;
    static const char *model[4] = { "", " 6581", " 8580", " 6581/8580" };

    d_fresh = 1;
    for (k = 0; k < music_chips; ++k) {
        x = mx_x(k);
        y = mx_y(k);
        txt(x + 1, y, "SID", mx_colour(k));
        cell(x + 5, y, 49 + k, mx_colour(k));
        cell(x + 7, y, 36, 1);
        hex1(x + 8, y, music_addr_hi[k] >> 4, 1);
        hex1(x + 9, y, music_addr_hi[k], 1);
        hex1(x + 10, y, music_addr_lo[k] >> 4, 1);
        hex1(x + 11, y, music_addr_lo[k], 1);
        m = chip_model[k] & 3;
        if (m && music_chips <= 3)
            txt(x + 12, y, model[m], 11);
        for (m = 0; m < 3; ++m)
            mx_len[3 * k + m] = 0;
    }
    if (music_chips <= 3)
        txt(1, 0, "ALL THE SID CHIPS OF THIS TUNE", d_colours ? 5 : 15);
}

static void mx_voice(uint8_t k, uint8_t v)
{
    static uint8_t i, x, y, c, ctrl, gate, hi, target, lv, len, now, wide, diff;
    static uint16_t f;
    static const uint8_t *r;

    i = 3 * k + v;
    r = music_frame + 25 * k + voice_at[v];
    x = mx_x(k);
    y = mx_y(k) + 1 + v;
    c = mx_colour(k);
    wide = music_chips <= 3;
    ctrl = r[4];
    hi = r[1];
    f = r[0] | ((uint16_t)hi << 8);
    gate = ctrl & 1;
    lv = mx_level[i];
    if (gate) {
        if (!mx_gate[i])
            lv = 255;
        else if (hi != (mx_freq[i] >> 8) && lv < 200)
            lv = 200;
        target = r[6] & 0xf0;
        if (lv > target)
            lv -= ((lv - target) >> 2) + 1;
    } else if (lv) {
        lv -= (lv >> 2) + 1;
    }
    mx_gate[i] = gate;
    mx_level[i] = lv;

    if (d_fresh || f != mx_freq[i]) {
        mx_freq[i] = f;
        if (f) {
            now = mx_nearest(f);
            cell(x + 1, y, note_name[(now % 12) * 2] & 63, c);
            cell(x + 2, y, note_name[(now % 12) * 2 + 1] == '#' ? 35 : 32, c);
            cell(x + 3, y, 48 + now / 12, c);
        } else {
            txt(x + 1, y, "---", 11);
        }
    }
    diff = d_fresh ? 255 : ctrl ^ mx_ctrl[i];
    if (diff & 0xf0) {
        cell(x + 5, y, 20, ctrl & 0x10 ? c : 11);       /* T */
        cell(x + 6, y, 19, ctrl & 0x20 ? c : 11);       /* S */
        cell(x + 7, y, 16, ctrl & 0x40 ? c : 11);       /* P */
        cell(x + 8, y, 14, ctrl & 0x80 ? c : 11);       /* N */
    }
    mx_ctrl[i] = ctrl;
    len = (uint8_t)(((uint16_t)lv * (wide ? 28 : 9)) >> 8);
    now = mx_len[i];
    if (len > now)
        fill(x + 10 + now, y, len - now, 1, 160, c);
    else if (len < now)
        fill(x + 10 + len, y, now - len, 1, 32, 0);
    mx_len[i] = len;
}

static void mx_step(void)
{
    static uint8_t k, v;

    for (k = 0; k < music_chips; ++k)
        for (v = 0; v < 3; ++v)
            mx_voice(k, v);
    d_fresh = 0;
}

static void sid_enter(void)
{
    static uint8_t v, b, c;

    if (music_chips > 1) {
        mx_enter();
        return;
    }

    c = d_colours ? 5 : 15;
    txt(1, 0, "SID 1 OF 1  3 VOICES  VALUES IN HEX", c);
    for (v = 0; v < 3; ++v) {
        b = 1 + 5 * v;
        txt(1, b, "VOICE", voice_colour(v));
        cell(7, b, 49 + v, voice_colour(v));
        txt(12, b, "NOTE", c);
        txt(23, b, "FREQ", c);
        txt(1, b + 2, "A", c);
        txt(4, b + 2, "D", c);
        txt(7, b + 2, "S", c);
        txt(10, b + 2, "R", c);
        txt(14, b + 2, "PW", c);
        sv_len[v] = 0;
    }
    txt(1, 16, "FILTER", c);
    txt(1, 17, "CUT", c);
    txt(10, 17, "RES", c);
    txt(18, 17, "VOL", c);
    d_fresh = 1;
}

static void sid_step(void)
{
    static uint8_t v;

    if (music_chips > 1) {
        mx_step();
        return;
    }
    for (v = 0; v < 3; ++v)
        sid_voice(v);
    sid_filter();
    d_fresh = 0;
}

#ifdef __CC65__
#pragma code-name(pop)
#endif
/* ---- aquarium ---- */

static const uint8_t pat3[2][3] = { { 60, 62, 60 }, { 62, 60, 62 } };          /* left, right */
static const uint8_t pat5[2][5] = { { 60, 62, 160, 160, 60 }, { 62, 60, 160, 160, 62 } };

static void fish_draw(uint8_t i, uint8_t erase)
{
    static uint8_t k, n, colour;
    static const uint8_t *pat;

    n = fs_len[i];
    pat = n == 3 ? pat3[fs_dir[i]] : pat5[fs_dir[i]];
    colour = fish_colour[i];
    for (k = 0; k < n; ++k)
        if (erase)
            cell(fs_x[i] + k, fs_y[i], 32, 0);
        else
            cell(fs_x[i] + k, fs_y[i], pat[k], colour);
}

static void fish_move(uint8_t i)
{
    static uint8_t turn;

    turn = fs_dir[i] ? fs_x[i] + fs_len[i] >= 40 : fs_x[i] == 0;
    if (rnd() < 20) {                           /* drift up or down: all of it moves */
        fish_draw(i, 1);
        if (rnd() & 1) {
            if (fs_y[i] < 13)
                ++fs_y[i];
        } else if (fs_y[i] > 1) {
            --fs_y[i];
        }
    } else if (!turn) {                         /* sideways: only the trailing cell goes */
        cell(fs_dir[i] ? fs_x[i] : fs_x[i] + fs_len[i] - 1, fs_y[i], 32, 0);
    }
    if (turn)
        fs_dir[i] = !fs_dir[i];
    else
        fs_x[i] += fs_dir[i] ? 1 : -1;
    fish_draw(i, 0);
}

static void bubble(uint8_t x)
{
    static uint8_t i;

    for (i = 0; i < BUBS; ++i)
        if (!bb_y[i]) {
            bb_x[i] = x;
            bb_y[i] = 16;
            return;
        }
}

/* what lies on the sand: a treasure chest with coins, or a wrecked ship, by turns */
static uint8_t wreck, chest, spark;
static const uint8_t coin_x[3] = { 13, 15, 16 };

static void sunken(void)
{
    chest = !(wreck++ & 1);
    spark = 0;
    if (chest) {
        fill(12, 17, 6, 1, 160, 8);             /* lid */
        fill(12, 18, 6, 2, 160, 9);             /* body */
        fill(14, 18, 2, 1, 160, 7);             /* the lock */
        cell(13, 16, 81, 7);                    /* coins spilling out */
        cell(15, 16, 81, 7);
        cell(16, 16, 81, 7);
    } else {
        fill(28, 18, 7, 1, 160, 9);             /* hull */
        fill(29, 19, 5, 1, 160, 8);
        fill(31, 14, 1, 4, 93, 11);             /* mast */
        fill(32, 14, 2, 3, 160, 1);             /* torn sail */
        cell(33, 16, 32, 0);
        cell(30, 17, 160, 1);
    }
}

static void tank_enter(void)
{
    static uint8_t i, h;

    fill(0, 20, 40, 1, 160, 8);                 /* sand */
    for (i = 0; i < WEED; ++i)
        for (h = 0; h < 3 + (i & 1); ++h)
            cell(weed_at[i], 19 - h, 160, 5);
    sunken();
    for (i = 0; i < FISH; ++i) {
        fs_len[i] = i & 1 ? 5 : 3;
        fs_dir[i] = (i >> 1) & 1;
        fs_x[i] = 4 + i * 5;
        fs_y[i] = 2 + i * 2;
        fs_wait[i] = 7 + 2 * (i & 1);               /* a cell every 7 to 9 steps */
        fs_cnt[i] = 0;
        fish_draw(i, 0);
    }
    for (i = 0; i < BUBS; ++i)
        bb_y[i] = 0;
}

static void tank_step(uint8_t note, uint8_t loud)
{
    static uint8_t v, i, w, x, rise;

    if (d_dart)
        --d_dart;
    for (v = 0; v < 3; ++v)
        if (note & voice_bit[v]) {
            if (!d_dart) {                      /* a dart, but not on every note */
                fish_move(v);
                fish_move(v);
                fish_move(v + 3);
                d_dart = 12;
            }
            x = (uint8_t)(((uint16_t)d_hi[v] * 5) >> 5);
            bubble(x > 39 ? 39 : x);
        }
    for (i = 0; i < FISH; ++i) {
        w = fs_wait[i] - (loud >> 6 > 2 ? 2 : loud >> 6);   /* a little quicker when loud */
        if (++fs_cnt[i] >= w) {
            fs_cnt[i] = 0;
            fish_move(i);
        }
    }
    if (chest) {                                /* a coin glints now and then */
        if (spark) {
            cell(coin_x[spark - 1], 16, 81, 7);
            spark = 0;
        } else if (!(rnd() & 15)) {
            spark = 1 + rnd() % 3;
            cell(coin_x[spark - 1], 16, 81, 1);
        }
    }
    rise = (rise + 1) & 3;                      /* bubbles rise every fourth step */
    for (i = 0; i < BUBS && !rise; ++i)
        if (bb_y[i]) {
            cell(bb_x[i], bb_y[i], 32, 0);
            if (--bb_y[i]) {
                if (!(rnd() & 3) && bb_x[i] < 39)
                    ++bb_x[i];
                cell(bb_x[i], bb_y[i], 87, 3);
            }
        }
}

/* ---- the lava lamp: blobs of wax rise and sink in a glass ---- */

#define BLOBS 5
#define LROWS 15                        /* the glass: screen rows 3 to 17 */
#define LWIDE 20                        /* columns 10 to 29 */

/* half the width of the glass on each of its rows: wide at the bottom */
static const uint8_t lamp_hw[LROWS] = { 4, 4, 5, 5, 5, 6, 6, 7, 7, 8, 8, 8, 9, 9, 9 };
/* liquid, then the wax from the bottom (hot) to the top (cool), for each palette */
static const uint8_t lamp_pal_col[3][4] = {
    { 2, 7, 8, 10 }, { 6, 1, 3, 14 }, { 4, 7, 10, 15 }
};
static const uint8_t blob_rows[3] = { 3, 5, 7 };
static const uint8_t blob_hw[3][7] = {
    { 1, 2, 1, 0, 0, 0, 0 }, { 1, 2, 2, 2, 1, 0, 0 }, { 1, 2, 3, 3, 3, 2, 1 }
};
static const int8_t sway[16] = { 0, 1, 2, 2, 3, 2, 2, 1, 0, -1, -2, -2, -3, -2, -2, -1 };
static const uint8_t lb_kind[BLOBS] = { 2, 0, 1, 0, 0 };
static const uint16_t lb_start[BLOBS] = { 300, 150, 60, 380, 220 };
static const int8_t lb_off[BLOBS] = { 0, -3, 2, -1, 3 };    /* where each sits across the glass */

static uint8_t lamp_now[LROWS * LWIDE], lamp_shown[LROWS * LWIDE], lamp_pool[2 * LWIDE];
static uint16_t row_off[LROWS], lb_y[BLOBS];    /* the centre, in 32nds of a row */
static int8_t lb_v[BLOBS], lb_bs[BLOBS];        /* speed now, and the speed it settles to */
static uint8_t lb_ph[BLOBS], lb_key[BLOBS][2], lamp_pal, lamp_t;
static uint16_t lamp_rows;                      /* the rows that may need drawing */

static uint8_t lamp_liquid(void)
{
    return d_colours ? 11 : lamp_pal_col[lamp_pal][0];
}

/* the whole lamp but the wax: cap, glass, liquid and base */
static void lamp_paint(void)
{
    static uint8_t r, hw, c;

    c = d_colours ? 5 : 12;
    fill(18, 0, 4, 1, 160, c);
    fill(17, 1, 6, 1, 160, c);
    fill(16, 2, 8, 1, 160, c);
    for (r = 0; r < LROWS; ++r) {
        hw = lamp_hw[r];
        cell(19 - hw, 3 + r, 160, c);
        cell(20 + hw, 3 + r, 160, c);
        fill(20 - hw, 3 + r, 2 * hw, 1, 160, lamp_liquid());
    }
    fill(10, 18, 20, 1, 160, c);
    fill(8, 19, 24, 1, 160, 11);
    fill(7, 20, 26, 1, 160, d_colours ? 5 : 11);
    memset(lamp_shown, 0, sizeof lamp_shown);
    lamp_rows = 0x7fff;
}

/* mark the rows a blob covers, centred on row cy */
static void lamp_mark(uint8_t kind, int8_t cy)
{
    static uint8_t nr, k;
    static int8_t r;

    nr = blob_rows[kind];
    for (k = 0; k < nr; ++k) {
        r = cy - nr / 2 + k;
        if (r >= 0 && r < LROWS)
            lamp_rows |= 1u << r;
    }
}

/* where the wax is, from the blobs and the pool at the bottom */
static void lamp_build(void)
{
    static uint8_t i, k, nr, half, c, lo, hi;
    static int8_t r, cy;

    memset(lamp_now, 0, sizeof lamp_now);
    memcpy(lamp_now + 13 * LWIDE, lamp_pool, sizeof lamp_pool);
    for (i = 0; i < BLOBS; ++i) {
        nr = blob_rows[lb_kind[i]];
        cy = (int8_t)(lb_y[i] >> 5);
        c = (uint8_t)(10 + lb_off[i] + sway[(lb_ph[i] >> 3) & 15]);
        for (k = 0; k < nr; ++k) {
            r = cy - nr / 2 + k;
            if (r < 0 || r >= LROWS)
                continue;
            half = blob_hw[lb_kind[i]][k];
            lo = 10 - lamp_hw[r];
            hi = 10 + lamp_hw[r];               /* one past the glass */
            if (c - half > lo)
                lo = c - half;
            if (c + half + 1 < hi)
                hi = c + half + 1;
            if (hi > lo)
                memset(lamp_now + row_off[r] + lo, 1, hi - lo);
        }
    }
}

static uint8_t wax_colour(uint8_t r)
{
    if (d_colours)
        return r < 5 ? 1 : r < 10 ? 13 : 5;
    return lamp_pal_col[lamp_pal][r < 5 ? 3 : r < 10 ? 2 : 1];
}

static void lamp_show(void)
{
    static uint8_t r, c;
    static uint8_t *a, *b;

    for (r = 0; r < LROWS; ++r) {
        if (!(lamp_rows & (1u << r)))
            continue;
        a = lamp_now + row_off[r];
        b = lamp_shown + row_off[r];
        for (c = 0; c < LWIDE; ++c)
            if (a[c] != b[c]) {
                cell(10 + c, 3 + r, 160, a[c] ? wax_colour(r) : lamp_liquid());
                b[c] = a[c];
            }
    }
    lamp_rows = 0;
}

static void lamp_enter(void)
{
    static uint8_t i, k, w, c;

    for (i = 0; i < LROWS; ++i)
        row_off[i] = i * LWIDE;
    memset(lamp_pool, 0, sizeof lamp_pool);
    for (k = 0; k < 2; ++k) {                           /* the pool: two rows at the bottom */
        w = lamp_hw[13 + k] - (k == 0 ? 2 : 0);
        for (c = 10 - w; c < 10 + w; ++c)
            lamp_pool[k * LWIDE + c] = 1;
    }
    lamp_pal = 0;
    lamp_t = 0;
    for (i = 0; i < BLOBS; ++i) {
        lb_y[i] = lb_start[i];
        lb_bs[i] = (i & 1 ? -2 : 3) - (i == 4);
        lb_v[i] = lb_bs[i];
        lb_ph[i] = i * 37;
        lb_key[i][0] = (uint8_t)(lb_y[i] >> 5);
        lb_key[i][1] = (lb_ph[i] >> 3) & 15;
    }
    lamp_paint();
    lamp_build();
    lamp_show();
}

static void lamp_kick(uint8_t i)
{
    if (lb_v[i] >= 0 && lb_v[i] < 9)
        lb_v[i] += 3;
    else if (lb_v[i] < 0 && lb_v[i] > -9)
        lb_v[i] -= 3;
}

static void lamp_step(uint8_t note, uint8_t hit, uint8_t loud)
{
    static uint8_t i, v, pal, nr, speed, moved, row, phase;
    static int16_t y;

    if (!d_colours) {                           /* the colours change as the beats pile up */
        pal = (d_beat >> 5) % 3;
        if (pal != lamp_pal) {
            lamp_pal = pal;
            lamp_paint();
            lamp_build();
            lamp_show();
        }
    }
    for (v = 0; v < 3; ++v)
        if (note & voice_bit[v])
            lamp_kick(v);
    if (hit)
        for (i = 0; i < BLOBS; ++i)
            lamp_kick(i);
    if (++lamp_t < 5)
        return;
    lamp_t = 0;                                 /* the wax moves a few times a second */
    speed = 1 + (loud >> 7);
    moved = 0;
    for (i = 0; i < BLOBS; ++i) {
        ++lb_ph[i];
        if (lb_v[i] > lb_bs[i])
            --lb_v[i];
        else if (lb_v[i] < lb_bs[i])
            ++lb_v[i];
        nr = blob_rows[lb_kind[i]] / 2;
        y = (int16_t)lb_y[i] + lb_v[i] * speed;
        if (y < (int16_t)(nr * 32 + 16)) {      /* the top: sink */
            y = nr * 32 + 16;
            lb_bs[i] = 2 + (rnd() & 1);
            lb_v[i] = lb_bs[i];
        } else if (y > (int16_t)((13 - nr) * 32)) {     /* the pool: rise again */
            y = (13 - nr) * 32;
            lb_bs[i] = -(2 + (rnd() & 1));
            lb_v[i] = lb_bs[i];
        }
        lb_y[i] = (uint16_t)y;
        row = (uint8_t)(lb_y[i] >> 5);
        phase = (lb_ph[i] >> 3) & 15;
        if (lb_key[i][0] != row || lb_key[i][1] != phase) {
            lamp_mark(lb_kind[i], (int8_t)lb_key[i][0]);        /* where it was */
            lamp_mark(lb_kind[i], (int8_t)row);                 /* and where it is */
            lb_key[i][0] = row;
            lb_key[i][1] = phase;
            moved = 1;
        }
    }
    if (moved) {                                /* only when something moved a cell */
        lamp_build();
        lamp_show();
    }
}

/* ---- the whole screen ---- */

/* 0: the face (to talk with), 1 to 3: a scene */
static void dance_mode(uint8_t m)
{
    static uint8_t i;

    if (m == d_mode)
        return;
    d_mode = m;
    d_idle = 0;
    egg = 0;
    CLEAR(0, 0, 40, 21);
    if (!m) {
        draw_face();
        return;
    }
    d_scene = m;
    for (i = 0; i < BARS; ++i)
        eq_h[i] = eq_cap[i] = eq_hold[i] = 0;
    if (m == 2)
        sid_enter();
    if (m == 3)
        tank_enter();
    if (m == 4)
        lamp_enter();
}

static void dance_begin(uint8_t colours)
{
    static uint8_t i;

    d_colours = colours;
    d_level[0] = d_level[1] = d_level[2] = 0;
    d_gate[0] = d_gate[1] = d_gate[2] = 0;
    d_flash = d_beat = d_frame = 0;
    d_cool = 600;                                   /* the first twenty seconds are quiet */
    for (i = 0; i < 40; ++i)
        bar_at[i] = 255;
    for (i = 0; i < BARS; ++i)
        bar_at[1 + 3 * i] = bar_at[2 + 3 * i] = i;
    d_mode = 255;
    dance_mode(d_scene);
}

static void dance_end(void)
{
    CLEAR(0, 0, 40, 21);
    d_mode = 0;
    dance_shake(0);
    dance_border_rest();
}

/* the l and u keys: let one of them out now (to see them), whatever the odds */
static void dance_egg(uint8_t which)
{
    dance_mode(1);
    if (!egg)
        egg_start(which);
}

/* the v key: the next scene, or back to the scene from the face */
static void dance_next(void)
{
    dance_mode(d_mode ? d_mode % 4 + 1 : d_scene);
}

/* once an interrupt's worth of time: read the registers and move things */
static void dance_step(void)
{
    static uint8_t v, hit, note, loudest, ctrl, gate, hi, target, lv;
    static const uint8_t *r;

    ++d_frame;
    if (d_cool)
        --d_cool;
    hit = note = loudest = 0;
    for (v = 0; v < 3; ++v) {
        r = music_frame + voice_at[v];
        ctrl = r[4];
        gate = ctrl & 1;
        hi = r[1];
        lv = d_level[v];
        d_noise[v] = ctrl & 0x80;
        if (gate) {
            if (!d_gate[v]) {                       /* a note starts */
                lv = 255;
                note |= voice_bit[v];
                if (d_noise[v] || hi < 0x10)        /* drums, or something low */
                    hit = 1;
            } else if (hi != d_hi[v] && lv < 200) {
                lv = 200;                           /* an arpeggio step */
            }
            target = r[6] & 0xf0;                   /* it falls towards the sustain */
            if (lv > target)
                lv -= ((lv - target) >> 2) + 1;
        } else if (lv) {
            lv -= (lv >> 2) + 1;                    /* and away when the key is up */
        }
        d_gate[v] = gate;
        d_hi[v] = hi;
        d_level[v] = lv;
        if (lv > loudest)
            loudest = lv;
    }

    if (hit) {
        ++d_beat;
        d_flash = 2;
        dance_border(beat_colour[d_colours][d_beat % 3]);
    }
    if (d_flash && !--d_flash)
        dance_border_rest();

    if (!d_mode) {                                  /* the face, while he talks: then back */
        if (talking || listening || waiting || pop_on)
            d_idle = 0;
        else if (d_idle < 120 && ++d_idle == 120)
            dance_mode(d_scene);
    } else if (d_mode == 1) {
        eq_step();
        egg_step();                                 /* after the bars: it draws over them */
    } else if (d_mode == 2) {
        sid_step();
    } else if (d_mode == 3) {
        tank_step(note, loudest);
    } else {
        lamp_step(note, hit, loudest);
    }
}
