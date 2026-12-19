; Our own characters. The face is drawn with tiles that are not in the C64's character
; ROM, so the set lives in RAM at $2000 (face.cfg keeps that page of memory free) and
; the VIC is pointed at it. It starts as a copy of the ROM set, so text looks as before;
; the face's tiles replace some of the reversed characters (see tools/mkface.py).

        .export _chars_init, _chars_off, _charset

        .segment "CHARSET"
_charset:
        .res 2048

        .bss
saved:  .res 1

        .code
_chars_init:
        sei
        lda $01
        pha
        and #$fb                ; I/O out, character ROM in
        sta $01
        ldx #0
copy:   lda $d000,x
        sta $2000,x
        lda $d100,x
        sta $2100,x
        lda $d200,x
        sta $2200,x
        lda $d300,x
        sta $2300,x
        lda $d400,x
        sta $2400,x
        lda $d500,x
        sta $2500,x
        lda $d600,x
        sta $2600,x
        lda $d700,x
        sta $2700,x
        inx
        bne copy
        pla
        sta $01
        lda $d018               ; screen where it was, characters at $2000
        sta saved
        and #$f1
        ora #$08
        sta $d018
        cli
        rts

_chars_off:
        lda saved
        beq off
        sta $d018
off:    rts
