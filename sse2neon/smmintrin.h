/*
 * The MIT License
 *
 * Minimal SSE4.1-to-ARM64 NEON intrinsics for KSW2 alignment kernels
 * (WhippetMap / minimap2 ARM64 NEON acceleration).
 *
 * Permission is hereby granted, free of charge, to any person obtaining
 * a copy of this software and associated documentation files (the
 * "Software"), to deal in the Software without restriction, including
 * without limitation the rights to use, copy, modify, merge, publish,
 * distribute, sublicense, and/or sell copies of the Software, and to
 * permit persons to whom the Software is furnished to do so, subject to
 * the following conditions:
 *
 * The above copyright notice and this permission notice shall be
 * included in all copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
 * EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
 * MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
 * NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS
 * BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN
 * ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
 * CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */

#ifndef SSE2NEON_SMMINTRIN_H
#define SSE2NEON_SMMINTRIN_H

#include "emmintrin.h"

#if defined(__GNUC__) || defined(__clang__)
#define WHIPPET_NEON_INLINE static inline __attribute__((always_inline))
#else
#define WHIPPET_NEON_INLINE static inline
#endif

WHIPPET_NEON_INLINE __m128i _mm_max_epi8(__m128i a, __m128i b)
{
	return vreinterpretq_m128i_s8(vmaxq_s8(vreinterpretq_s8_m128i(a), vreinterpretq_s8_m128i(b)));
}

WHIPPET_NEON_INLINE __m128i _mm_min_epi8(__m128i a, __m128i b)
{
	return vreinterpretq_m128i_s8(vminq_s8(vreinterpretq_s8_m128i(a), vreinterpretq_s8_m128i(b)));
}

/*
 * SSE4.1 pblendvb semantics: for each 8-bit lane, select b when the MSB of
 * mask is 1, otherwise select a. Arithmetic right shift by 7 replicates the
 * MSB across each byte; when mask comes from a NEON compare, the compiler
 * folds the shift into the compare mask directly.
 */
WHIPPET_NEON_INLINE __m128i _mm_blendv_epi8(__m128i a, __m128i b, __m128i mask)
{
	uint8x16_t m = vreinterpretq_u8_s8(vshrq_n_s8(vreinterpretq_s8_m128i(mask), 7));
	return vreinterpretq_m128i_s8(vbslq_s8(m, vreinterpretq_s8_m128i(b), vreinterpretq_s8_m128i(a)));
}

#undef WHIPPET_NEON_INLINE

#endif /* SSE2NEON_SMMINTRIN_H */
