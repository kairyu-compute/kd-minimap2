cpu_target?=portable
CFLAGS=		-g -Wall -O3 -Wc++-compat #-Wextra
CPPFLAGS=	-DHAVE_KALLOC
INCLUDES=
OBJS=		kthread.o kalloc.o misc.o bseq.o whippet_io.o sketch.o sdust.o options.o index.o \
			lchain.o align.o hit.o seed.o jump.o map.o format.o pe.o esterr.o splitidx.o \
			ksw2_ll_sse.o
PROG=		minimap2
PROG_WHIPPET=	whippetmap
PROG_EXTRA=	sdust minimap2-lite
LIBS=		-lm -lz -lpthread

# Auto-detect host architecture when not explicitly overridden
UNAME_M := $(shell uname -m 2>/dev/null || echo unknown)
ifeq ($(origin arm_neon), undefined)
ifeq ($(origin aarch64), undefined)
ifeq ($(origin sse2only), undefined)
ifneq ($(filter arm64 aarch64,$(UNAME_M)),)
	arm_neon=1
	aarch64=1
else ifneq ($(filter armv7%,$(UNAME_M)),)
	arm_neon=1
endif
endif
endif
endif

ifneq ($(aarch64),)
	arm_neon=1
endif

ifeq ($(arm_neon),) # x86/x86_64 portable SIMD dispatch (no -march=native)
ifeq ($(sse2only),)
	OBJS+=ksw2_extz2_sse41.o ksw2_extd2_sse41.o ksw2_exts2_sse41.o ksw2_extz2_sse2.o ksw2_extd2_sse2.o ksw2_exts2_sse2.o ksw2_dispatch.o
else
	OBJS+=ksw2_extz2_sse.o ksw2_extd2_sse.o ksw2_exts2_sse.o
endif
else # ARM NEON / AArch64 portable build (no -mcpu=native)
	OBJS+=ksw2_extz2_neon.o ksw2_extd2_neon.o ksw2_exts2_neon.o
	INCLUDES+=-Isse2neon
ifeq ($(aarch64),)
	CFLAGS+=-D_FILE_OFFSET_BITS=64 -mfpu=neon -fsigned-char
else
	CFLAGS+=-D_FILE_OFFSET_BITS=64 -fsigned-char
endif
endif

# Auto-detect libdeflate unless HAVE_LIBDEFLATE=0 is explicitly requested
LIBDEFLATE_CFLAGS=
LIBDEFLATE_LIBS=
ifeq ($(origin HAVE_LIBDEFLATE), undefined)
	ifeq ($(shell pkg-config --exists libdeflate 2>/dev/null && echo 1),1)
		HAVE_LIBDEFLATE=1
		LIBDEFLATE_CFLAGS:=$(shell pkg-config --cflags libdeflate 2>/dev/null)
		LIBDEFLATE_LIBS:=$(shell pkg-config --libs libdeflate 2>/dev/null)
	else ifneq ($(wildcard /opt/homebrew/include/libdeflate.h),)
		HAVE_LIBDEFLATE=1
		LIBDEFLATE_CFLAGS=-I/opt/homebrew/include
		LIBDEFLATE_LIBS=-L/opt/homebrew/lib -ldeflate
	else ifneq ($(wildcard /usr/local/include/libdeflate.h),)
		HAVE_LIBDEFLATE=1
		LIBDEFLATE_CFLAGS=-I/usr/local/include
		LIBDEFLATE_LIBS=-L/usr/local/lib -ldeflate
	else ifneq ($(wildcard /usr/include/libdeflate.h),)
		HAVE_LIBDEFLATE=1
		LIBDEFLATE_LIBS=-ldeflate
	else
		HAVE_LIBDEFLATE=0
	endif
else ifeq ($(HAVE_LIBDEFLATE),1)
	ifeq ($(shell pkg-config --exists libdeflate 2>/dev/null && echo 1),1)
		LIBDEFLATE_CFLAGS:=$(shell pkg-config --cflags libdeflate 2>/dev/null)
		LIBDEFLATE_LIBS:=$(shell pkg-config --libs libdeflate 2>/dev/null)
	else ifneq ($(wildcard /opt/homebrew/include/libdeflate.h),)
		LIBDEFLATE_CFLAGS=-I/opt/homebrew/include
		LIBDEFLATE_LIBS=-L/opt/homebrew/lib -ldeflate
	else ifneq ($(wildcard /usr/local/include/libdeflate.h),)
		LIBDEFLATE_CFLAGS=-I/usr/local/include
		LIBDEFLATE_LIBS=-L/usr/local/lib -ldeflate
	else
		LIBDEFLATE_LIBS=-ldeflate
	endif
endif

ifeq ($(HAVE_LIBDEFLATE),1)
	CPPFLAGS+=-DHAVE_LIBDEFLATE
	INCLUDES+=$(LIBDEFLATE_CFLAGS)
	LIBS+=$(LIBDEFLATE_LIBS)
endif

ifneq ($(asan),)
	CFLAGS+=-fsanitize=address
	LIBS+=-fsanitize=address -ldl
endif

ifneq ($(tsan),)
	CFLAGS+=-fsanitize=thread
	LIBS+=-fsanitize=thread -ldl
endif

ifeq ($(neon_sse2only),)
	NEON_KSW_FLAGS=-D__SSE2__ -D__SSE4_1__
else
	NEON_KSW_FLAGS=-DKSW_SSE2_ONLY -D__SSE2__
endif

.PHONY:all extra clean depend
.SUFFIXES:.c .o

.c.o:
		$(CC) -c $(CFLAGS) $(CPPFLAGS) $(INCLUDES) $< -o $@

all:$(PROG) $(PROG_WHIPPET)

extra:all $(PROG_EXTRA)

minimap2:main.o libminimap2.a
		$(CC) $(CFLAGS) main.o -o $@ -L. -lminimap2 $(LIBS)

whippetmap:main_whippetmap.o libminimap2.a
		$(CC) $(CFLAGS) main_whippetmap.o -o $@ -L. -lminimap2 $(LIBS)

main_whippetmap.o:main.c bseq.h minimap.h mmpriv.h kseq.h ketopt.h whippet_io.h
		$(CC) -c $(CFLAGS) $(CPPFLAGS) -DWHIPPETMAP_BIN $(INCLUDES) main.c -o $@

minimap2-lite:example.o libminimap2.a
		$(CC) $(CFLAGS) $< -o $@ -L. -lminimap2 $(LIBS)

libminimap2.a:$(OBJS)
		$(AR) -csru $@ $(OBJS)

sdust:sdust.c kalloc.o kalloc.h kdq.h kvec.h kseq.h ketopt.h sdust.h
		$(CC) -D_SDUST_MAIN $(CFLAGS) $< kalloc.o -o $@ -lz

# SSE-specific targets on x86/x86_64

ifeq ($(arm_neon),)   # if arm_neon is defined, compile this target with the default setting (i.e. no -msse2)
ksw2_ll_sse.o:ksw2_ll_sse.c ksw2.h kalloc.h
		$(CC) -c $(CFLAGS) -msse2 $(CPPFLAGS) $(INCLUDES) $< -o $@
endif

ksw2_extz2_sse41.o:ksw2_extz2_sse.c ksw2.h kalloc.h
		$(CC) -c $(CFLAGS) -msse4.1 $(CPPFLAGS) -DKSW_CPU_DISPATCH $(INCLUDES) $< -o $@

ksw2_extz2_sse2.o:ksw2_extz2_sse.c ksw2.h kalloc.h
		$(CC) -c $(CFLAGS) -msse2 -mno-sse4.1 $(CPPFLAGS) -DKSW_CPU_DISPATCH -DKSW_SSE2_ONLY $(INCLUDES) $< -o $@

ksw2_extd2_sse41.o:ksw2_extd2_sse.c ksw2.h kalloc.h
		$(CC) -c $(CFLAGS) -msse4.1 $(CPPFLAGS) -DKSW_CPU_DISPATCH $(INCLUDES) $< -o $@

ksw2_extd2_sse2.o:ksw2_extd2_sse.c ksw2.h kalloc.h
		$(CC) -c $(CFLAGS) -msse2 -mno-sse4.1 $(CPPFLAGS) -DKSW_CPU_DISPATCH -DKSW_SSE2_ONLY $(INCLUDES) $< -o $@

ksw2_exts2_sse41.o:ksw2_exts2_sse.c ksw2.h kalloc.h
		$(CC) -c $(CFLAGS) -msse4.1 $(CPPFLAGS) -DKSW_CPU_DISPATCH $(INCLUDES) $< -o $@

ksw2_exts2_sse2.o:ksw2_exts2_sse.c ksw2.h kalloc.h
		$(CC) -c $(CFLAGS) -msse2 -mno-sse4.1 $(CPPFLAGS) -DKSW_CPU_DISPATCH -DKSW_SSE2_ONLY $(INCLUDES) $< -o $@

ksw2_dispatch.o:ksw2_dispatch.c ksw2.h
		$(CC) -c $(CFLAGS) -msse4.1 $(CPPFLAGS) -DKSW_CPU_DISPATCH $(INCLUDES) $< -o $@

# NEON-specific targets on ARM (native NEON vmaxq_s8/vminq_s8/vbslq_s8 via sse2neon/smmintrin.h)

ksw2_extz2_neon.o:ksw2_extz2_sse.c ksw2.h kalloc.h sse2neon/smmintrin.h
		$(CC) -c $(CFLAGS) $(CPPFLAGS) $(NEON_KSW_FLAGS) $(INCLUDES) $< -o $@

ksw2_extd2_neon.o:ksw2_extd2_sse.c ksw2.h kalloc.h sse2neon/smmintrin.h
		$(CC) -c $(CFLAGS) $(CPPFLAGS) $(NEON_KSW_FLAGS) $(INCLUDES) $< -o $@

ksw2_exts2_neon.o:ksw2_exts2_sse.c ksw2.h kalloc.h sse2neon/smmintrin.h
		$(CC) -c $(CFLAGS) $(CPPFLAGS) $(NEON_KSW_FLAGS) $(INCLUDES) $< -o $@

# other non-file targets

clean:
		rm -fr gmon.out *.o a.out $(PROG) $(PROG_WHIPPET) $(PROG_EXTRA) *~ *.a *.dSYM build dist mappy*.so mappy.c python/mappy.c mappy.egg* .eggs

depend:
		(LC_ALL=C; export LC_ALL; makedepend -Y -- $(CFLAGS) $(CPPFLAGS) -- *.c)

# DO NOT DELETE

align.o: minimap.h mmpriv.h bseq.h kseq.h ksw2.h kalloc.h
bseq.o: bseq.h kvec.h kalloc.h kseq.h whippet_io.h
whippet_io.o: whippet_io.h kthread.h
esterr.o: mmpriv.h minimap.h bseq.h kseq.h
example.o: minimap.h kseq.h
format.o: kalloc.h mmpriv.h minimap.h bseq.h kseq.h
hit.o: mmpriv.h minimap.h bseq.h kseq.h kalloc.h khash.h
index.o: kthread.h bseq.h minimap.h mmpriv.h kseq.h ksw2.h kalloc.h kvec.h
index.o: khash.h ksort.h
jump.o: mmpriv.h minimap.h bseq.h kseq.h
kalloc.o: kalloc.h
ksw2_extd2_sse.o: ksw2.h kalloc.h
ksw2_exts2_sse.o: ksw2.h kalloc.h
ksw2_extz2_sse.o: ksw2.h kalloc.h
ksw2_ll_sse.o: ksw2.h kalloc.h
kthread.o: kthread.h
lchain.o: mmpriv.h minimap.h bseq.h kseq.h kalloc.h krmq.h
main.o: bseq.h minimap.h mmpriv.h kseq.h ketopt.h whippet_io.h
map.o: kthread.h kvec.h kalloc.h sdust.h mmpriv.h minimap.h bseq.h kseq.h
map.o: khash.h ksort.h
misc.o: mmpriv.h minimap.h bseq.h kseq.h ksort.h
options.o: mmpriv.h minimap.h bseq.h kseq.h
pe.o: mmpriv.h minimap.h bseq.h kseq.h kvec.h kalloc.h ksort.h
sdust.o: kalloc.h kdq.h kvec.h sdust.h
seed.o: mmpriv.h minimap.h bseq.h kseq.h kalloc.h ksort.h
sketch.o: kvec.h kalloc.h mmpriv.h minimap.h bseq.h kseq.h
splitidx.o: mmpriv.h minimap.h bseq.h kseq.h
