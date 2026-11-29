#ifndef WHIPPET_IO_H
#define WHIPPET_IO_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

struct whippet_gz_s;
typedef struct whippet_gz_s whippet_gz_t;

/* Configure thread count for parallel BGZF reads and memory budget cap (0 = default). */
void whippet_io_set_config(int n_threads, uint64_t mem_budget_bytes);

/* Open a FASTA/FASTQ file or "-" for stdin (plain, gzip, or BGZF). */
whippet_gz_t *whippet_io_open(const char *fn);

/*
 * Read up to len uncompressed bytes into buf.
 * Always fills len bytes unless true EOF or an unrecoverable error occurs,
 * returning 0 on EOF (never negative, matching kseq.h invariants).
 */
int whippet_io_read(whippet_gz_t *fp, void *buf, int len);

void whippet_io_close(whippet_gz_t *fp);

#ifdef __cplusplus
}
#endif

#endif /* WHIPPET_IO_H */
