/*
 * The face: a 16 x 16 cell picture (art/face.png, turned into faceart.h by
 * tools/mkface.py) drawn with characters of our own, kept in RAM at $2000. Most of
 * it is fixed; the pupils, the panel on the forehead, the corners of the mouth and
 * the tear columns are cells whose pixels this file redraws as the face moves.
 * Plain C with no C64 calls, so it can also be rendered on a PC to check it.
 */
#include <stdint.h>
#include <string.h>

#ifndef SCREEN
#define SCREEN ((uint8_t *)0x0400)
#define COLOUR ((uint8_t *)0xd800)
#endif

enum { NEUTRAL, HAPPY, SAD, ANNOYED, SURPRISED, THINKING, MOODS };

static const uint8_t mood_colour[MOODS] = { 3, 13, 14, 10, 1, 7 };
static uint8_t tint;            /* a theme's single colour, 0 for mood colours */

static const uint8_t *palette = mood_colour;

#define SHADE(mood) (tint ? tint : palette[mood])

enum { FX_NONE, FX_FIREWORKS, FX_HEARTS, FX_SPARKLE, FX_GLITCH, FX_SLEEP, FXS };

#ifdef __CC65__
/* fill.s does the work: set the six numbers, then call it */
uint8_t f_x, f_y, f_w, f_h, f_code, f_col;
void fill_go(void);
void cell_go(void);

static void fill(uint8_t x, uint8_t y, uint8_t w, uint8_t h,
                 uint8_t code, uint8_t colour)
{
    f_x = x;
    f_y = y;
    f_w = w;
    f_h = h;
    f_code = code;
    f_col = colour;
    fill_go();
}
#else
static void fill(uint8_t x, uint8_t y, uint8_t w, uint8_t h,
                 uint8_t code, uint8_t colour)
{
    uint8_t i, j;
    uint16_t at = (uint16_t)y * 40 + x;

    for (j = 0; j < h; ++j, at += 40)
        for (i = 0; i < w; ++i) {
            SCREEN[at + i] = code;
            COLOUR[at + i] = colour;
        }
}
#endif

#define BLOCK(x, y, w, h, c) fill(x, y, w, h, 160, c)
#define CLEAR(x, y, w, h)    fill(x, y, w, h, 32, 0)

#ifndef CHARS
#define CHARS ((uint8_t *)0x2000)           /* the character set: 256 glyphs of 8 bytes */
#endif
#include "faceart.h"

#define FACE_X 12                           /* where the picture's first cell is on the screen */
#define FACE_Y 2
#define MOVING 26

/* where each region's cells start among the moving cells */
enum { R_EYE_L = 0, R_EYE_R = 4, R_PANEL = 8, R_MOUTH_L = 16, R_MOUTH_R = 18,
       R_TEAR_L = 20, R_TEAR_R = 23 };

static uint8_t canvas[MOVING * 8];          /* the pixels of the moving cells, set bit = ink */
static uint8_t eye_phase;                   /* where a thinking pupil is on its circle */
static uint8_t panel_key = 255;             /* what the panel shows, to draw it only when it changes */

/* the character set gets the fixed tiles, and the moving cells start as drawn */
static void face_load(void)
{
    uint8_t i;

    for (i = 0; i < FACE_TILES; ++i)
        memcpy(CHARS + face_tile_code[i] * 8, face_tile[i], 8);
    memset(CHARS + 160 * 8, 0xff, 8);                       /* code 160: solid */
    for (i = 0; i < MOVING; ++i) {
        memcpy(canvas + i * 8, face_dyn_base[i], 8);
        memcpy(CHARS + face_dyn_code[i] * 8, canvas + i * 8, 8);
    }
}

/* send a region's pixels to the characters */
static void upload(uint8_t first, uint8_t n)
{
    uint8_t i;

    for (i = first; i < first + n; ++i)
        memcpy(CHARS + face_dyn_code[i] * 8, canvas + i * 8, 8);
}

/* a pixel of a region w cells wide */
static void pixel(uint8_t first, uint8_t w, uint8_t x, uint8_t y, uint8_t on)
{
    uint8_t *b = canvas + (first + (y >> 3) * w + (x >> 3)) * 8 + (y & 7);

    if (on)
        *b |= 0x80 >> (x & 7);
    else
        *b &= ~(0x80 >> (x & 7));
}

static void paint(uint8_t first, uint8_t n, uint8_t value)
{
    memset(canvas + first * 8, value, n * 8);
}

/* the colours of the head and cheeks (C64 colour numbers: 3 cyan, 14 light blue, 15 light grey, 7 yellow) */
#define SKIN 3
#define CHEEKS 14

static uint8_t face_colour(uint8_t role, uint8_t mood)
{
    if (tint)
        return tint;
    if (palette == mood_colour)
        return role == 1 ? SKIN : role == 2 ? CHEEKS : mood_colour[mood];
    return role == 2 ? 11 : palette[mood];
}

/* the head: every cell in its place and colour (the moving ones with what they hold now) */
static void robot_brows(uint8_t mood)
{
    uint8_t x, y;
    uint16_t i;

    for (i = 0, y = 0; y < 16; ++y)
        for (x = 0; x < 16; ++x, ++i)
            fill(FACE_X + x, FACE_Y + y, 1, 1, face_code[i], face_colour(face_role[i], mood));
    memcpy(canvas + R_TEAR_L * 8, face_dyn_base[R_TEAR_L], 6 * 8);      /* no tears yet */
    upload(R_TEAR_L, 6);
    panel_key = 255;
}

/* the pupil, round and six pixels across: rows as bits */
static const uint8_t pupil[6] = { 0x1e, 0x3f, 0x3f, 0x3f, 0x3f, 0x1e };
static const int8_t ring_x[8] = { 0, 2, 3, 2, 0, -2, -3, -2 };
static const int8_t ring_y[8] = { -3, -2, 0, 2, 3, 2, 0, -2 };

/* look: 0 left, 1 centre, 2 right. The pupils slide inside the light squares; thinking
 * sends them round in opposite directions. */
static void robot_eyes(uint8_t mood, uint8_t look, uint8_t shut)
{
    uint8_t e, first, i, j, x, y;
    int8_t px;

    for (e = 0; e < 2; ++e) {
        first = e ? R_EYE_R : R_EYE_L;
        if (shut) {                                         /* a slit */
            paint(first, 4, 0);
            for (i = 0; i < 16; ++i) {
                pixel(first, 2, i, 7, 1);
                pixel(first, 2, i, 8, 1);
            }
        } else {
            paint(first, 4, 0xff);
            px = e ? 9 : 1;
            y = mood == SAD ? 5 : mood == ANNOYED ? 3 : 1;
            if (mood == THINKING) {
                i = e ? (8 - eye_phase) & 7 : eye_phase & 7;
                px = 5 + ring_x[i];
                y = 5 + ring_y[i];
            } else if (mood == SURPRISED) {
                px = 5;
                y = 5;
            } else if (look == 0) {
                px -= 8;
            } else if (look == 2) {
                px += 8;
            }
            if (px < 0)
                px = 0;
            if (px > 10)
                px = 10;
            x = (uint8_t)px;
            for (j = 0; j < 6; ++j)
                for (i = 0; i < 6; ++i)
                    if (pupil[j] & (0x20 >> i))
                        pixel(first, 2, x + i, y + j, 0);
        }
        upload(first, 4);
    }
}

/* the corner of the mouth is a 2 x 2 chequer of 4 pixel squares: one way it curls up at its
 * outer end (a smile), flipped it curls down; or it is filled in, or opens wide in black.
 * side 0 left, 1 right; state 0 as drawn, 1 flipped, 2 filled, 3 wide, 4 wider */
static void corner(uint8_t side, uint8_t state)
{
    uint8_t first = side ? R_MOUTH_R : R_MOUTH_L;
    uint8_t *c = canvas + (first + (side ? 0 : 1)) * 8;     /* the cell next to the mouth */
    uint8_t *o = canvas + (first + (side ? 1 : 0)) * 8;     /* and the one outside it */
    uint8_t a = side ? 0xf0 : 0x0f, b = side ? 0x0f : 0xf0, i;

    memcpy(canvas + first * 8, face_dyn_base[first], 16);
    if (state == 1) {
        i = a;
        a = b;
        b = i;
    }
    for (i = 0; i < 8; ++i) {
        if (state == 2)
            c[i] = 0xff;
        else if (state >= 3)
            c[i] = 0;
        else
            c[i] = i < 4 ? a : b;
    }
    if (state == 4)
        memset(o, 0, 8);
    upload(first, 2);
}

/* open: 0 at rest, 1..3 talking. At rest the mood is in the corners. */
static void robot_mouth(uint8_t mood, uint8_t open)
{
    uint8_t l, r;

    if (open) {
        l = r = open == 1 ? 2 : open == 2 ? 3 : 4;
    } else {
        l = r = mood == SAD || mood == ANNOYED ? 1 : 0;
        if (mood == HAPPY)
            l = r = 3;
        else if (mood == SURPRISED)
            l = r = 4;
        else if (mood == THINKING)
            l = 2;
    }
    corner(0, l);
    corner(1, r);
}

/* the forehead panel, 8 x 16 big pixels of 2 x 2: what he feels */
static const uint8_t panel_art[4][16] = {
    { 0, 0, 0, 0, 0, 0x66, 0xff, 0xff, 0xff, 0x7e, 0x3c, 0x18, 0, 0, 0, 0 },          /* heart */
    { 0, 0, 0, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0, 0, 0x18, 0x18, 0, 0 },    /* ! */
    { 0, 0, 0, 0, 0x3c, 0x66, 0x06, 0x0c, 0x18, 0x18, 0, 0x18, 0x18, 0, 0, 0 },       /* ? */
    { 0, 0, 0x06, 0x0c, 0x18, 0x30, 0x7e, 0x0c, 0x18, 0x30, 0x60, 0x40, 0, 0, 0, 0 }  /* zigzag */
};
static const uint8_t doubled[16] = { 0x00, 0x03, 0x0c, 0x0f, 0x30, 0x33, 0x3c, 0x3f,
                                     0xc0, 0xc3, 0xcc, 0xcf, 0xf0, 0xf3, 0xfc, 0xff };

static void panel_row(uint8_t y, uint8_t left, uint8_t right)
{
    uint8_t at = (R_PANEL + (y >> 3) * 2) * 8 + (y & 7);

    canvas[at] = left;
    canvas[at + 8] = right;
}

/* step counts in about eighths of a second; the picture is only redrawn when it changes */
static void robot_panel(uint8_t mood, uint8_t step)
{
    static uint8_t rows[16];
    uint8_t key, y, d, c;

    key = mood == NEUTRAL ? (step >> 2) & 1
        : mood == SAD ? step & 15
        : mood == ANNOYED ? (step >> 1) & 1 : 0;
    if (panel_key == (uint8_t)(mood * 32 + key))
        return;
    panel_key = (uint8_t)(mood * 32 + key);
    if (mood == NEUTRAL) {
        for (y = 0; y < 32; ++y) {
            c = (((y >> 1) + key) & 1) ? 0xcc : 0x33;
            panel_row(y, c, c);
        }
    } else {
        memset(rows, 0, sizeof(rows));
        if (mood == SAD) {                                  /* drops fall */
            for (d = 0; d < 3; ++d) {
                y = (key + d * 5) & 15;
                rows[y] |= 0x40 >> d * 2 >> (d == 2);
                rows[(y + 1) & 15] |= 0x40 >> d * 2 >> (d == 2);
            }
        } else if (mood == HAPPY) {
            memcpy(rows, panel_art[0], 16);
        } else if (mood == SURPRISED) {
            memcpy(rows, panel_art[1], 16);
        } else if (mood == THINKING) {
            memcpy(rows, panel_art[2], 16);
        } else if (key) {                                   /* annoyed flashes */
            memcpy(rows, panel_art[3], 16);
        }
        for (y = 0; y < 16; ++y) {
            panel_row(2 * y, doubled[rows[y] >> 4], doubled[rows[y] & 15]);
            panel_row(2 * y + 1, doubled[rows[y] >> 4], doubled[rows[y] & 15]);
        }
    }
    upload(R_PANEL, 8);
}

/* step: 0..6, how far the tears have run down the cheeks */
static void robot_tears(uint8_t step)
{
    uint8_t e, y, i, j, first;

    for (e = 0; e < 2; ++e) {
        first = e ? R_TEAR_R : R_TEAR_L;
        paint(first, 3, 0xff);
        y = (e ? (step + 3) % 7 : step) * 3;
        for (j = 0; j < 4; ++j)
            for (i = 3; i < 5; ++i)
                pixel(first, 1, i, y + j, 0);
    }
    upload(R_TEAR_L, 6);
}

#ifdef __CC65__
#pragma code-name(push, "LOWCODE")      /* low memory: see face.cfg */
#endif
/* ---- the original face: solid blocks, with eyebrows ---- */

/* left brow, one row per column, outer end first; the right brow mirrors it */
static const uint8_t brows[MOODS][6] = {
    { 5, 5, 5, 5, 5, 5 },
    { 5, 4, 4, 4, 4, 5 },
    { 6, 6, 5, 5, 4, 4 },
    { 4, 4, 5, 5, 6, 6 },
    { 3, 3, 3, 3, 3, 3 },
    { 4, 3, 3, 3, 4, 4 }
};

/* look: 0 left, 1 centre, 2 right */
static void classic_eyes(uint8_t mood, uint8_t look, uint8_t shut)
{
    uint8_t e, x, c = SHADE(mood);
    uint8_t top = mood == ANNOYED ? 9 : 8;
    uint8_t height = mood == ANNOYED ? 3 : 5;
    uint8_t py = mood == THINKING ? 8 : 10;

    for (e = 0; e < 2; ++e) {
        x = e ? 25 : 9;
        CLEAR(x, 8, 6, 5);
        if (shut) {
            BLOCK(x, 10, 6, 1, c);
        } else {
            BLOCK(x, top, 6, height, c);
            CLEAR(x + look * 2, py, 2, 2);
        }
    }
}

static void classic_brows(uint8_t mood)
{
    uint8_t i;

    CLEAR(10, 13, 1, 8);                /* no tears */
    CLEAR(29, 13, 1, 8);
    CLEAR(9, 3, 22, 4);
    for (i = 0; i < 6; ++i) {
        BLOCK(9 + i, brows[mood][i], 1, 1, SHADE(mood));
        /* thinking raises one brow only */
        BLOCK(30 - i, mood == THINKING ? 5 : brows[mood][i], 1, 1,
              SHADE(mood));
    }
}

/* open: 0 at rest, 1..3 talking */
static void classic_mouth(uint8_t mood, uint8_t open)
{
    uint8_t c = SHADE(mood);

    CLEAR(13, 14, 14, 7);
    if (!open && mood == SURPRISED)
        open = 2;
    if (open) {
        BLOCK(15, 17 - open, 10, open * 2 + 1, c);
        CLEAR(16, 18 - open, 8, open * 2 - 1);
    } else if (mood == HAPPY) {
        BLOCK(14, 16, 2, 1, c);
        BLOCK(24, 16, 2, 1, c);
        BLOCK(16, 17, 8, 1, c);
    } else if (mood == SAD || mood == ANNOYED) {
        BLOCK(16, 17, 8, 1, c);
        BLOCK(14, 18, 2, 1, c);
        BLOCK(24, 18, 2, 1, c);
    } else {
        BLOCK(15, 17, 10, 1, c);
    }
}

/* step: 0..6 rows down from under each eye */
static void classic_tears(uint8_t step)
{
    CLEAR(10, 13, 1, 8);
    CLEAR(29, 13, 1, 8);
    BLOCK(10, 13 + step, 1, 2, tint ? tint : 3);
    BLOCK(29, 13 + (step + 3) % 7, 1, 2, tint ? tint : 3);
}

#ifdef __CC65__
#pragma code-name(pop)
#endif
/* ---- which one ---- */

static uint8_t robot_face;              /* 0 the original face, 1 the robot's */

static void draw_brows(uint8_t mood)
{
    if (robot_face)
        robot_brows(mood);
    else
        classic_brows(mood);
}

static void draw_eyes(uint8_t mood, uint8_t look, uint8_t shut)
{
    if (robot_face)
        robot_eyes(mood, look, shut);
    else
        classic_eyes(mood, look, shut);
}

static void draw_mouth(uint8_t mood, uint8_t open)
{
    if (robot_face)
        robot_mouth(mood, open);
    else
        classic_mouth(mood, open);
}

static void draw_panel(uint8_t mood, uint8_t step)
{
    if (robot_face)
        robot_panel(mood, step);
}

static void draw_tears(uint8_t step)
{
    if (robot_face)
        robot_tears(step);
    else
        classic_tears(step);
}

/*
 * Effects live in the margins beside the face (columns 0-11 and 28-39, rows
 * 0-20); only the glitch runs across the face, which the caller redraws after.
 */
static void put(int8_t x, int8_t y, uint8_t code, uint8_t colour)
{
    if (x >= 0 && x < 40 && y >= 0 && y < 21)
        fill(x, y, 1, 1, code, tint ? tint : colour);
}

static void clear_margins(void)
{
    CLEAR(0, 0, 12, 21);
    CLEAR(28, 0, 12, 21);
}

static uint16_t noise = 0xace1;

static uint8_t rnd(void)
{
    noise ^= noise << 7;
    noise ^= noise >> 9;
    noise ^= noise << 8;
    return (uint8_t)noise;
}

static void draw_fx(uint8_t fx, uint8_t step)
{
    static const int8_t dx[8] = { 0, 1, 1, 1, 0, -1, -1, -1 };
    static const int8_t dy[8] = { -1, -1, 0, 1, 1, 1, 0, -1 };
    static const uint8_t bright[4] = { 7, 10, 13, 3 };
    uint8_t i, r, side, t, x, y;

    if (fx == FX_GLITCH) {
        for (i = 0; i < 24; ++i) {
            x = rnd() % 40;
            y = rnd() % 21;
            put(x, y, (rnd() & 1) ? 160 : 32, bright[rnd() & 3]);
        }
        return;
    }
    clear_margins();
    if (fx == FX_FIREWORKS) {
        for (side = 0; side < 2; ++side) {
            t = step + side * 4;
            r = t & 7;
            if (r > 4)
                continue;
            x = side ? 35 : 4;
            y = 4 + (t >> 3) * 7 % 13;
            for (i = 0; i < 8; ++i)
                put(x + dx[i] * r, y + dy[i] * r, r < 3 ? 42 : 46,
                    bright[((t >> 3) + side) & 3]);
        }
    } else if (fx == FX_HEARTS) {
        for (i = 0; i < 8; ++i) {
            x = (i & 1) ? 32 + i % 7 : 1 + i % 7;
            y = 20 - (step + i * 5) % 21;
            put(x, y, 83, (i & 2) ? 10 : 2);
        }
    } else if (fx == FX_SPARKLE) {
        for (i = 0; i < 10; ++i) {
            r = i * 37 + (step >> 1) * 11;
            x = (i & 1) ? 31 + r % 9 : r % 9;
            put(x, (uint8_t)(r * 7) % 21, ((step + i) & 2) ? 91 : 46,
                bright[i & 3]);
        }
    } else if (fx == FX_SLEEP) {
        for (i = 0; i < 3; ++i) {
            t = (step / 3 + i * 3) % 9;
            put(31 + t / 2 + i, 10 - t, 26, 14);        /* z */
        }
    }
}
