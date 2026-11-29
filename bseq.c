#include <zlib.h>
#include <stdio.h>
#include <stdlib.h>
#include <ctype.h>
#include <assert.h>
#define __STDC_LIMIT_MACROS
#include "bseq.h"
#include "kvec.h"
#include "kseq.h"
#include "whippet_io.h"

/* Preserve exported kseq/kstream symbols for index.c (BED/ALT) and mappy ABI. */
KSEQ_INIT2(, gzFile, gzread)

/*
 * Fast buffered FASTA/FASTQ parser backed by whippet_io (libdeflate BGZF/gzip
 * with bounded-RAM streaming fallback and WHIPPETMAP_FORCE_ZLIB=1 escape hatch).
 * Mirrors kseq.h record parsing semantics exactly with a 256 KiB stream buffer.
 */
#define WSEQ_BUFSIZE 262144

typedef struct {
	int begin, end;
	int is_eof:2, bufsize:30;
	whippet_gz_t *f;
	unsigned char *buf;
} wstream_t;

typedef struct {
	kstring_t name, comment, seq, qual;
	int last_char;
	wstream_t *f;
} wseq_t;

static wstream_t *ws_init(whippet_gz_t *f)
{
	wstream_t *ws = (wstream_t*)calloc(1, sizeof(wstream_t));
	ws->f = f;
	ws->bufsize = WSEQ_BUFSIZE;
	ws->buf = (unsigned char*)malloc(WSEQ_BUFSIZE);
	return ws;
}

static void ws_destroy(wstream_t *ws)
{
	if (!ws) return;
	free(ws->buf);
	free(ws);
}

static inline int ws_eof(const wstream_t *ws)
{
	return (ws->is_eof && ws->begin >= ws->end);
}

static inline int ws_getc(wstream_t *ws)
{
	if (ws->is_eof && ws->begin >= ws->end) return -1;
	if (ws->begin >= ws->end) {
		ws->begin = 0;
		ws->end = whippet_io_read(ws->f, ws->buf, ws->bufsize);
		if (ws->end < ws->bufsize) ws->is_eof = 1;
		if (ws->end == 0) return -1;
	}
	return (int)ws->buf[ws->begin++];
}

static int ws_getuntil2(wstream_t *ws, int delimiter, kstring_t *str, int *dret, int append)
{
	if (dret) *dret = 0;
	str->l = append ? str->l : 0;
	if (ws->begin >= ws->end && ws->is_eof) return -1;
	for (;;) {
		int i;
		if (ws->begin >= ws->end) {
			if (!ws->is_eof) {
				ws->begin = 0;
				ws->end = whippet_io_read(ws->f, ws->buf, ws->bufsize);
				if (ws->end < ws->bufsize) ws->is_eof = 1;
				if (ws->end == 0) break;
			} else break;
		}
		if (delimiter == KS_SEP_LINE) {
			unsigned char *sep = (unsigned char*)memchr(ws->buf + ws->begin, '\n', (size_t)(ws->end - ws->begin));
			i = sep ? (int)(sep - ws->buf) : ws->end;
		} else if (delimiter > KS_SEP_MAX) {
			unsigned char *sep = (unsigned char*)memchr(ws->buf + ws->begin, delimiter, (size_t)(ws->end - ws->begin));
			i = sep ? (int)(sep - ws->buf) : ws->end;
		} else if (delimiter == KS_SEP_SPACE) {
			for (i = ws->begin; i < ws->end; ++i)
				if (isspace(ws->buf[i])) break;
		} else if (delimiter == KS_SEP_TAB) {
			for (i = ws->begin; i < ws->end; ++i)
				if (isspace(ws->buf[i]) && ws->buf[i] != ' ') break;
		} else i = 0;
		if (str->m - str->l < (size_t)(i - ws->begin + 1)) {
			str->m = str->l + (i - ws->begin) + 1;
			kroundup32(str->m);
			str->s = (char*)realloc(str->s, str->m);
		}
		memcpy(str->s + str->l, ws->buf + ws->begin, (size_t)(i - ws->begin));
		str->l += (size_t)(i - ws->begin);
		ws->begin = i + 1;
		if (i < ws->end) {
			if (dret) *dret = ws->buf[i];
			break;
		}
	}
	if (str->s == 0) {
		str->m = 1;
		str->s = (char*)calloc(1, 1);
	} else if (delimiter == KS_SEP_LINE && str->l > 1 && str->s[str->l - 1] == '\r') --str->l;
	str->s[str->l] = '\0';
	return (int)str->l;
}

static inline int ws_getuntil(wstream_t *ws, int delimiter, kstring_t *str, int *dret)
{
	return ws_getuntil2(ws, delimiter, str, dret, 0);
}

static wseq_t *wseq_init(whippet_gz_t *fd)
{
	wseq_t *s = (wseq_t*)calloc(1, sizeof(wseq_t));
	s->f = ws_init(fd);
	return s;
}

static void wseq_destroy(wseq_t *ks)
{
	if (!ks) return;
	free(ks->name.s); free(ks->comment.s); free(ks->seq.s); free(ks->qual.s);
	ws_destroy(ks->f);
	free(ks);
}

static int wseq_read(wseq_t *seq)
{
	int c;
	wstream_t *ws = seq->f;
	if (seq->last_char == 0) {
		while ((c = ws_getc(ws)) != -1 && c != '>' && c != '@');
		if (c == -1) return -1;
		seq->last_char = c;
	}
	seq->comment.l = seq->seq.l = seq->qual.l = 0;
	if (ws_getuntil(ws, 0, &seq->name, &c) < 0) return -1;
	if (c != '\n') ws_getuntil(ws, KS_SEP_LINE, &seq->comment, 0);
	if (seq->seq.s == 0) {
		seq->seq.m = 256;
		seq->seq.s = (char*)malloc(seq->seq.m);
	}
	while ((c = ws_getc(ws)) != -1 && c != '>' && c != '+' && c != '@') {
		if (c == '\n') continue;
		seq->seq.s[seq->seq.l++] = (char)c;
		ws_getuntil2(ws, KS_SEP_LINE, &seq->seq, 0, 1);
	}
	if (c == '>' || c == '@') seq->last_char = c;
	if (seq->seq.l + 1 >= seq->seq.m) {
		seq->seq.m = seq->seq.l + 2;
		kroundup32(seq->seq.m);
		seq->seq.s = (char*)realloc(seq->seq.s, seq->seq.m);
	}
	seq->seq.s[seq->seq.l] = 0;
	if (c != '+') return (int)seq->seq.l;
	if (seq->qual.m < seq->seq.m) {
		seq->qual.m = seq->seq.m;
		seq->qual.s = (char*)realloc(seq->qual.s, seq->qual.m);
	}
	while ((c = ws_getc(ws)) != -1 && c != '\n');
	if (c == -1) return -2;
	while (ws_getuntil2(ws, KS_SEP_LINE, &seq->qual, 0, 1) >= 0 && seq->qual.l < seq->seq.l);
	seq->last_char = 0;
	if (seq->seq.l != seq->qual.l) return -2;
	return (int)seq->seq.l;
}

unsigned char seq_comp_table[256] = {
	  0,   1,	2,	 3,	  4,   5,	6,	 7,	  8,   9,  10,	11,	 12,  13,  14,	15,
	 16,  17,  18,	19,	 20,  21,  22,	23,	 24,  25,  26,	27,	 28,  29,  30,	31,
	 32,  33,  34,	35,	 36,  37,  38,	39,	 40,  41,  42,	43,	 44,  45,  46,	47,
	 48,  49,  50,	51,	 52,  53,  54,	55,	 56,  57,  58,	59,	 60,  61,  62,	63,
	 64, 'T', 'V', 'G', 'H', 'E', 'F', 'C', 'D', 'I', 'J', 'M', 'L', 'K', 'N', 'O',
	'P', 'Q', 'Y', 'S', 'A', 'A', 'B', 'W', 'X', 'R', 'Z',	91,	 92,  93,  94,	95,
	 96, 't', 'v', 'g', 'h', 'e', 'f', 'c', 'd', 'i', 'j', 'm', 'l', 'k', 'n', 'o',
	'p', 'q', 'y', 's', 'a', 'a', 'b', 'w', 'x', 'r', 'z', 123, 124, 125, 126, 127,
	128, 129, 130, 131, 132, 133, 134, 135, 136, 137, 138, 139, 140, 141, 142, 143,
	144, 145, 146, 147, 148, 149, 150, 151, 152, 153, 154, 155, 156, 157, 158, 159,
	160, 161, 162, 163, 164, 165, 166, 167, 168, 169, 170, 171, 172, 173, 174, 175,
	176, 177, 178, 179, 180, 181, 182, 183, 184, 185, 186, 187, 188, 189, 190, 191,
	192, 193, 194, 195, 196, 197, 198, 199, 200, 201, 202, 203, 204, 205, 206, 207,
	208, 209, 210, 211, 212, 213, 214, 215, 216, 217, 218, 219, 220, 221, 222, 223,
	224, 225, 226, 227, 228, 229, 230, 231, 232, 233, 234, 235, 236, 237, 238, 239,
	240, 241, 242, 243, 244, 245, 246, 247, 248, 249, 250, 251, 252, 253, 254, 255
};

#define CHECK_PAIR_THRES 1000000

struct mm_bseq_file_s {
	whippet_gz_t *fp;
	wseq_t *ks;
	mm_bseq1_t s;
};

mm_bseq_file_t *mm_bseq_open(const char *fn)
{
	mm_bseq_file_t *fp;
	whippet_gz_t *f;
	f = whippet_io_open(fn);
	if (f == 0) return 0;
	fp = (mm_bseq_file_t*)calloc(1, sizeof(mm_bseq_file_t));
	fp->fp = f;
	fp->ks = wseq_init(fp->fp);
	return fp;
}

void mm_bseq_close(mm_bseq_file_t *fp)
{
	wseq_destroy(fp->ks);
	whippet_io_close(fp->fp);
	free(fp);
}

static inline char *kstrdup(const kstring_t *s)
{
	char *t;
	t = (char*)malloc(s->l + 1);
	memcpy(t, s->s, s->l + 1);
	return t;
}

static inline void wseq2bseq(wseq_t *ks, mm_bseq1_t *s, int with_qual, int with_comment)
{
	size_t i, n = ks->seq.l;
	char *seq;
	if (ks->name.l == 0)
		fprintf(stderr, "[WARNING]\033[1;31m empty sequence name in the input.\033[0m\n");
	s->name = kstrdup(&ks->name);
	seq = kstrdup(&ks->seq);
	for (i = 0; i < n; ++i) { // convert U/u to T/t (auto-vectorizable)
		unsigned char c = (unsigned char)seq[i];
		seq[i] = (char)(c - (unsigned char)((c | 0x20u) == (unsigned char)'u'));
	}
	s->seq = seq;
	s->qual = with_qual && ks->qual.l? kstrdup(&ks->qual) : 0;
	s->comment = with_comment && ks->comment.l? kstrdup(&ks->comment) : 0;
	s->l_seq = (int)n;
}

mm_bseq1_t *mm_bseq_read3(mm_bseq_file_t *fp, int64_t chunk_size, int with_qual, int with_comment, int frag_mode, int *n_)
{
	int64_t size = 0;
	int ret;
	kvec_t(mm_bseq1_t) a = {0,0,0};
	wseq_t *ks = fp->ks;
	*n_ = 0;
	if (fp->s.seq) {
		kv_resize(mm_bseq1_t, 0, a, 256);
		kv_push(mm_bseq1_t, 0, a, fp->s);
		size = fp->s.l_seq;
		memset(&fp->s, 0, sizeof(mm_bseq1_t));
	}
	while ((ret = wseq_read(ks)) >= 0) {
		mm_bseq1_t *s;
		assert(ks->seq.l <= INT32_MAX);
		if (a.m == 0) kv_resize(mm_bseq1_t, 0, a, 256);
		kv_pushp(mm_bseq1_t, 0, a, &s);
		wseq2bseq(ks, s, with_qual, with_comment);
		size += s->l_seq;
		if (size >= chunk_size) {
			if (frag_mode && a.a[a.n-1].l_seq < CHECK_PAIR_THRES) {
				while ((ret = wseq_read(ks)) >= 0) {
					wseq2bseq(ks, &fp->s, with_qual, with_comment);
					if (mm_qname_same(fp->s.name, a.a[a.n-1].name)) {
						kv_push(mm_bseq1_t, 0, a, fp->s);
						memset(&fp->s, 0, sizeof(mm_bseq1_t));
					} else break;
				}
			}
			break;
		}
	}
	if (ret < -1) {
		if (a.n) fprintf(stderr, "[WARNING]\033[1;31m failed to parse the FASTA/FASTQ record next to '%s'. Continue anyway.\033[0m\n", a.a[a.n-1].name);
		else fprintf(stderr, "[WARNING]\033[1;31m failed to parse the first FASTA/FASTQ record. Continue anyway.\033[0m\n");
	}
	*n_ = a.n;
	return a.a;
}

mm_bseq1_t *mm_bseq_read2(mm_bseq_file_t *fp, int64_t chunk_size, int with_qual, int frag_mode, int *n_)
{
	return mm_bseq_read3(fp, chunk_size, with_qual, 0, frag_mode, n_);
}

mm_bseq1_t *mm_bseq_read(mm_bseq_file_t *fp, int64_t chunk_size, int with_qual, int *n_)
{
	return mm_bseq_read2(fp, chunk_size, with_qual, 0, n_);
}

mm_bseq1_t *mm_bseq_read_frag2(int n_fp, mm_bseq_file_t **fp, int64_t chunk_size, int with_qual, int with_comment, int *n_)
{
	int i;
	int64_t size = 0;
	kvec_t(mm_bseq1_t) a = {0,0,0};
	*n_ = 0;
	if (n_fp < 1) return 0;
	while (1) {
		int n_read = 0;
		for (i = 0; i < n_fp; ++i)
			if (wseq_read(fp[i]->ks) >= 0)
				++n_read;
		if (n_read < n_fp) {
			if (n_read > 0)
				fprintf(stderr, "[W::%s]\033[1;31m query files have different number of records; extra records skipped.\033[0m\n", __func__);
			break; // some file reaches the end
		}
		if (a.m == 0) kv_resize(mm_bseq1_t, 0, a, 256);
		for (i = 0; i < n_fp; ++i) {
			mm_bseq1_t *s;
			kv_pushp(mm_bseq1_t, 0, a, &s);
			wseq2bseq(fp[i]->ks, s, with_qual, with_comment);
			size += s->l_seq;
		}
		if (size >= chunk_size) break;
	}
	*n_ = a.n;
	return a.a;
}

mm_bseq1_t *mm_bseq_read_frag(int n_fp, mm_bseq_file_t **fp, int64_t chunk_size, int with_qual, int *n_)
{
	return mm_bseq_read_frag2(n_fp, fp, chunk_size, with_qual, 0, n_);
}

int mm_bseq_eof(mm_bseq_file_t *fp)
{
	return (ws_eof(fp->ks->f) && fp->s.seq == 0);
}
