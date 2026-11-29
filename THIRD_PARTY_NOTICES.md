# Third-Party Notices

WhippetMap (`0.1.0rc1`) is an MIT-licensed derivative of `minimap2` (`v2.31`, commit `3c28777e7e2dcc90f825de1b9f17a89cca7d4452`) and links or bundles only permissive open-source components.

## Upstream Project

### minimap2 (`v2.31`)
- Upstream repository: `https://github.com/lh3/minimap2`
- Pinned tag / commit: `v2.31` (`3c28777e7e2dcc90f825de1b9f17a89cca7d4452`)
- Copyright: Copyright (c) 2018- Dana-Farber Cancer Institute; Copyright (c) 2017-2018 Broad Institute, Inc. (authored by Heng Li)
- License: MIT License (see `LICENSE.txt`)

## Bundled Headers and Source Components

### klib (`kalloc.h`, `kdq.h`, `ketopt.h`, `khash.h`, `krmq.h`, `kseq.h`, `ksort.h`, `kthread.h`, `kvec.h`)
- Upstream authors: Attractive Chaos / Heng Li (bundled in upstream `minimap2`)
- License: MIT License

### sse2neon (`sse2neon/emmintrin.h`)
- Upstream repository: `https://github.com/jratcliff63367/sse2neon` (bundled in upstream `minimap2`, extended with `sse2neon/smmintrin.h` under MIT)
- License: MIT License

## Linked Runtime Libraries

### libdeflate (optional build-time acceleration, enabled by default when installed)
- Upstream repository: `https://github.com/ebiggers/libdeflate`
- Copyright: Copyright 2016 Eric Biggers
- License: MIT License
- Notes: Used for parallel BGZF block decompression and bounded single-member gzip decompression in `whippet_io.c`. Can be disabled at build time (`HAVE_LIBDEFLATE=0`) or bypassed at runtime (`WHIPPETMAP_FORCE_ZLIB=1`).

### zlib
- Upstream website: `https://zlib.net/`
- Copyright: Copyright (C) 1995-2024 Jean-loup Gailly and Mark Adler
- License: zlib License (permissive)
- Notes: Used for streaming inflate fallback on arbitrarily large or multi-member gzip streams, BED/ALT auxiliary file reading, and `WHIPPETMAP_FORCE_ZLIB=1` mode.
