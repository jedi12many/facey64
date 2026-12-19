# Needs cc65 and a copy of the Ultimate SDK in ../vendor (see ../README.md).
SDK  ?= ../vendor/ultimate-uci-sdk
CL65 ?= cl65
LIB  := $(SDK)/bindings/cc65/build/ultimate.lib

all: play.prg face.prg

# face.prg keeps $2000-$27FF free for the characters (face.cfg, chars.s)
face.prg: face.c face_draw.h faceart.h matrix.h dance.h compose.s music.s fill.s chars.s face.cfg $(LIB)
	$(CL65) -t c64 -C face.cfg -Osir -I $(SDK)/include -o $@ $(filter %.c %.s,$^) $(LIB)

# faceart.h is made from art/face.png (needs Pillow); it is kept in the repository
faceart.h: art/face.png ../tools/mkface.py
	python3 ../tools/mkface.py art/face.png faceart.h

%.prg: %.c $(LIB)
	$(CL65) -t c64 -Osir -I $(SDK)/include -o $@ $(filter %.c %.s,$^) $(LIB)

$(LIB):
	$(MAKE) -C $(SDK) lib

clean:
	rm -f *.prg *.o

.PHONY: all clean
