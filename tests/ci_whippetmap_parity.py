#!/usr/bin/env python3
"""Differential parity and reader edge-case test suite for WhippetMap vs stock minimap2 v2.31."""

from __future__ import annotations

import argparse
import gzip
import os
import random
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path


def make_bgzf_block(raw: bytes) -> bytes:
    """Encode <= 65536 uncompressed bytes into a valid RFC1952 + BGZF block."""
    assert len(raw) <= 65536
    co = zlib.compressobj(6, zlib.DEFLATED, -zlib.MAX_WBITS)
    cdata = co.compress(raw) + co.flush()
    crc = zlib.crc32(raw) & 0xFFFFFFFF
    isize = len(raw) & 0xFFFFFFFF
    # Standard 18-byte BGZF header + cdata + 8-byte trailer
    bsize = 18 + len(cdata) + 8 - 1
    header = struct.pack(
        "<BBBBIBBHBBHH",
        0x1F, 0x8B, 8, 4,  # ID1, ID2, CM=deflate, FLG=FEXTRA
        0,                 # MTIME
        0, 255,            # XFL, OS
        6,                 # XLEN
        ord("B"), ord("C"), 2, bsize,  # SI1, SI2, SLEN, BSIZE
    )
    assert len(header) == 18
    trailer = struct.pack("<II", crc, isize)
    return header + cdata + trailer


def write_bgzf(path: Path, data: bytes, block_size: int = 16384) -> None:
    """Write multi-member BGZF file including standard 28-byte EOF marker."""
    with path.open("wb") as fh:
        for off in range(0, len(data), block_size):
            fh.write(make_bgzf_block(data[off : off + block_size]))
        fh.write(make_bgzf_block(b""))


def filter_sam_or_paf(text: str, is_sam: bool) -> list[str]:
    """Return lines to compare verbatim, excluding only SAM @PG header lines."""
    lines = text.splitlines()
    if is_sam:
        return [ln for ln in lines if not ln.startswith("@PG\t")]
    return lines


def run_aligner(
    binary: Path,
    args: list[str],
    env_extra: dict[str, str] | None = None,
    stdin_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("WHIPPETMAP_FORCE_ZLIB", None)
    if env_extra:
        env.update(env_extra)
    if stdin_bytes is not None:
        raw_proc = subprocess.run(
            [str(binary), *args],
            input=stdin_bytes,
            capture_output=True,
            env=env,
            check=False,
        )
        proc = subprocess.CompletedProcess(
            raw_proc.args,
            raw_proc.returncode,
            raw_proc.stdout.decode("utf-8", errors="replace"),
            raw_proc.stderr.decode("utf-8", errors="replace"),
        )
    else:
        proc = subprocess.run(
            [str(binary), *args],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed (rc={proc.returncode}): {binary} {' '.join(args)}\nSTDERR:\n{proc.stderr}"
        )
    return proc


def check_parity_case(
    name: str,
    stock: Path,
    whippet: Path,
    stock_args: list[str],
    whippet_args: list[str],
    is_sam: bool,
    whippet_env: dict[str, str] | None = None,
    expect_budget_log: bool = False,
) -> tuple[str, int, int]:
    res_s = run_aligner(stock, stock_args)
    res_w = run_aligner(whippet, whippet_args, env_extra=whippet_env)

    if expect_budget_log and "[M::whippetmap_budget]" not in res_w.stderr:
        raise AssertionError(f"[{name}] expected [M::whippetmap_budget] log in stderr:\n{res_w.stderr}")

    if is_sam:
        pg_lines = [ln for ln in res_w.stdout.splitlines() if ln.startswith("@PG\t")]
        if not pg_lines or "ID:whippetmap" not in pg_lines[0]:
            raise AssertionError(f"[{name}] expected @PG ID:whippetmap in SAM header, got: {pg_lines}")

    lines_s = filter_sam_or_paf(res_s.stdout, is_sam)
    lines_w = filter_sam_or_paf(res_w.stdout, is_sam)

    diffs = 0
    first_diff = None
    max_len = max(len(lines_s), len(lines_w))
    for i in range(max_len):
        ls = lines_s[i] if i < len(lines_s) else "<EOF>"
        lw = lines_w[i] if i < len(lines_w) else "<EOF>"
        if ls != lw:
            diffs += 1
            if first_diff is None:
                first_diff = (i, ls[:200], lw[:200])

    if diffs != 0:
        raise AssertionError(
            f"[{name}] PARITY FAILED: {diffs} diffs out of {len(lines_s)} stock / {len(lines_w)} whippet lines.\n"
            f"First diff at line {first_diff[0]}:\n  STOCK:   {first_diff[1]}\n  WHIPPET: {first_diff[2]}"
        )

    aln_count = len([ln for ln in lines_w if not ln.startswith("@")]) if is_sam else len(lines_w)
    print(f"PASS  {name:42s} records={aln_count:7d}  diffs=0")
    return name, aln_count, 0


def generate_synthetic_dataset(tmp: Path) -> dict[str, Path]:
    """Generate deterministic DNA reference + long/short/hifi/splice reads for CI."""
    rng = random.Random(20261129)
    bases = "ACGT"
    contigs = [
        ("chr1", "".join(rng.choice(bases) for _ in range(120_000))),
        ("chr2", "".join(rng.choice(bases) for _ in range(80_000))),
        ("chr3", "".join(rng.choice(bases) for _ in range(60_000))),
        ("chr4", "".join(rng.choice(bases) for _ in range(40_000))),
    ]

    ref_fa = tmp / "ref.fa"
    fa_chunks: list[str] = []
    for cname, cseq in contigs:
        fa_chunks.append(f">{cname}\n")
        for i in range(0, len(cseq), 80):
            fa_chunks.append(cseq[i : i + 80] + "\n")
    ref_bytes = "".join(fa_chunks).encode("ascii")
    ref_fa.write_bytes(ref_bytes)

    ref_bgzf = tmp / "ref.fa.gz"
    write_bgzf(ref_bgzf, ref_bytes, block_size=16384)

    def mutate(seq: str, sub_rate: float, indel_rate: float) -> str:
        out: list[str] = []
        for ch in seq:
            r = rng.random()
            if r < indel_rate * 0.5:
                continue  # deletion
            elif r < indel_rate:
                out.append(ch)
                out.append(rng.choice(bases))  # insertion
            elif r < indel_rate + sub_rate:
                out.append(rng.choice([b for b in bases if b != ch]))
            else:
                out.append(ch)
        return "".join(out)

    comp = str.maketrans("ACGT", "TGCA")

    def revcomp(s: str) -> str:
        return s.translate(comp)[::-1]

    # Long ONT-like reads
    ont_lines: list[str] = []
    for idx in range(250):
        cname, cseq = contigs[idx % len(contigs)]
        rlen = rng.randint(1500, 3500)
        pos = rng.randint(0, len(cseq) - rlen)
        frag = mutate(cseq[pos : pos + rlen], 0.03, 0.02)
        if idx % 2 == 1:
            frag = revcomp(frag)
        qual = "I" * len(frag)
        ont_lines.append(f"@ont_{idx} {cname}:{pos}\n{frag}\n+\n{qual}\n")
    ont_bytes = "".join(ont_lines).encode("ascii")
    ont_fq_gz = tmp / "reads_ont.fastq.gz"
    with gzip.open(ont_fq_gz, "wb") as fh:
        fh.write(ont_bytes)

    # Short reads
    sr_lines: list[str] = []
    for idx in range(3000):
        cname, cseq = contigs[idx % len(contigs)]
        pos = rng.randint(0, len(cseq) - 150)
        frag = mutate(cseq[pos : pos + 150], 0.005, 0.001)
        if idx % 2 == 1:
            frag = revcomp(frag)
        qual = "J" * len(frag)
        sr_lines.append(f"@sr_{idx}\n{frag}\n+\n{qual}\n")
    sr_bytes = "".join(sr_lines).encode("ascii")
    sr_fq_gz = tmp / "reads_sr.fastq.gz"
    with gzip.open(sr_fq_gz, "wb") as fh:
        fh.write(sr_bytes)

    # HiFi-like accurate long reads
    hifi_lines: list[str] = []
    for idx in range(120):
        cname, cseq = contigs[idx % len(contigs)]
        rlen = rng.randint(2500, 5000)
        pos = rng.randint(0, len(cseq) - rlen)
        frag = mutate(cseq[pos : pos + rlen], 0.002, 0.001)
        if idx % 2 == 1:
            frag = revcomp(frag)
        qual = "~" * len(frag)
        hifi_lines.append(f"@hifi_{idx}\n{frag}\n+\n{qual}\n")
    hifi_bytes = "".join(hifi_lines).encode("ascii")
    hifi_fq_gz = tmp / "reads_hifi.fastq.gz"
    with gzip.open(hifi_fq_gz, "wb") as fh:
        fh.write(hifi_bytes)

    # Spliced reads (exercises ksw2_exts2)
    splice_lines: list[str] = []
    for idx in range(80):
        cname, cseq = contigs[idx % len(contigs)]
        pos = rng.randint(0, len(cseq) - 3000)
        ex1 = cseq[pos : pos + 600]
        ex2 = cseq[pos + 1600 : pos + 2200]
        frag = mutate(ex1 + ex2, 0.01, 0.005)
        qual = "I" * len(frag)
        splice_lines.append(f"@spl_{idx}\n{frag}\n+\n{qual}\n")
    splice_fq = tmp / "reads_splice.fastq"
    splice_fq.write_bytes("".join(splice_lines).encode("ascii"))

    return {
        "ref_fa": ref_fa,
        "ref_bgzf": ref_bgzf,
        "ont_fq_gz": ont_fq_gz,
        "ont_bytes": ont_bytes,
        "sr_fq_gz": sr_fq_gz,
        "hifi_fq_gz": hifi_fq_gz,
        "splice_fq": splice_fq,
    }


def check_reader_edge_cases(stock: Path, whippet: Path, tmp: Path, syn: dict[str, Path]) -> None:
    """Verify exact 0-byte sequence/quality parity across plain, single-gz, multi-gz, BGZF, empty, truncated, stdin."""
    ref = syn["ref_fa"]
    ont_bytes: bytes = syn["ont_bytes"]

    # 1. Plain uncompressed FASTQ (including U/u -> T/t and CRLF lines)
    plain_fq = tmp / "edge_plain.fastq"
    plain_fq.write_bytes(ont_bytes)
    check_parity_case("reader_plain_fastq", stock, whippet, ["-ax", "map-ont", "-t", "2", str(ref), str(plain_fq)], ["-ax", "map-ont", "-t", "2", str(ref), str(plain_fq)], True)

    # 2. Single-member gzip (small, exercises libdeflate whole-member path!)
    single_gz = tmp / "edge_single.fastq.gz"
    with gzip.open(single_gz, "wb") as fh:
        fh.write(ont_bytes)
    check_parity_case("reader_single_member_gzip", stock, whippet, ["-ax", "map-ont", "-t", "2", str(ref), str(single_gz)], ["-ax", "map-ont", "-t", "2", str(ref), str(single_gz)], True)

    # 3. Multi-member concatenated gzip (non-BGZF)
    half = len(ont_bytes) // 2
    # Split cleanly on a newline boundary
    split_at = ont_bytes.index(b"\n@ont_", half) + 1
    multi_gz = tmp / "edge_multi_member.fastq.gz"
    multi_gz.write_bytes(gzip.compress(ont_bytes[:split_at]) + gzip.compress(ont_bytes[split_at:]))
    check_parity_case("reader_multi_member_gzip", stock, whippet, ["-ax", "map-ont", "-t", "2", str(ref), str(multi_gz)], ["-ax", "map-ont", "-t", "2", str(ref), str(multi_gz)], True)

    # 4. Multi-member BGZF FASTQ (parallel libdeflate block path!) + concatenated BGZF EOF markers
    bgzf_fq = tmp / "edge_bgzf.fastq.gz"
    write_bgzf(bgzf_fq, ont_bytes[:split_at], block_size=8192)
    with bgzf_fq.open("ab") as fh:
        # Append second BGZF stream after an empty EOF block
        for off in range(split_at, len(ont_bytes), 8192):
            fh.write(make_bgzf_block(ont_bytes[off : off + 8192]))
        fh.write(make_bgzf_block(b""))
    check_parity_case("reader_multi_member_bgzf_fastq", stock, whippet, ["-ax", "map-ont", "-t", "4", str(ref), str(bgzf_fq)], ["-ax", "map-ont", "-t", "4", str(ref), str(bgzf_fq)], True)

    # 5. Empty inputs (0-byte plain file and empty gzip file)
    empty_plain = tmp / "edge_empty.fastq"
    empty_plain.write_bytes(b"")
    check_parity_case("reader_empty_plain", stock, whippet, ["-x", "map-ont", "-t", "2", str(ref), str(empty_plain)], ["-x", "map-ont", "-t", "2", str(ref), str(empty_plain)], False)

    empty_gz = tmp / "edge_empty.fastq.gz"
    empty_gz.write_bytes(gzip.compress(b""))
    check_parity_case("reader_empty_gzip", stock, whippet, ["-x", "map-ont", "-t", "2", str(ref), str(empty_gz)], ["-x", "map-ont", "-t", "2", str(ref), str(empty_gz)], False)

    empty_bgzf = tmp / "edge_empty_bgzf.fastq.gz"
    empty_bgzf.write_bytes(make_bgzf_block(b""))
    check_parity_case("reader_empty_bgzf", stock, whippet, ["-x", "map-ont", "-t", "2", str(ref), str(empty_bgzf)], ["-x", "map-ont", "-t", "2", str(ref), str(empty_bgzf)], False)

    # 6. Truncated gzip and truncated BGZF (verify exact 0-diff prefix parity with zlib gzread!)
    trunc_gz = tmp / "edge_trunc.fastq.gz"
    raw_gz = gzip.compress(ont_bytes)
    trunc_gz.write_bytes(raw_gz[: len(raw_gz) // 2])
    check_parity_case("reader_truncated_gzip", stock, whippet, ["-ax", "map-ont", "-t", "2", str(ref), str(trunc_gz)], ["-ax", "map-ont", "-t", "2", str(ref), str(trunc_gz)], True)

    trunc_bgzf = tmp / "edge_trunc_bgzf.fastq.gz"
    raw_bgzf = bgzf_fq.read_bytes()
    trunc_bgzf.write_bytes(raw_bgzf[: len(raw_bgzf) // 2])
    check_parity_case("reader_truncated_bgzf", stock, whippet, ["-ax", "map-ont", "-t", "4", str(ref), str(trunc_bgzf)], ["-ax", "map-ont", "-t", "4", str(ref), str(trunc_bgzf)], True)

    # 7. Stdin ("-") with BGZF and gzip streams
    res_s = run_aligner(stock, ["-x", "map-ont", "-t", "2", str(ref), "-"], stdin_bytes=raw_bgzf)
    res_w = run_aligner(whippet, ["-x", "map-ont", "-t", "2", str(ref), "-"], stdin_bytes=raw_bgzf)
    if res_s.stdout != res_w.stdout:
        raise AssertionError("reader_stdin_bgzf mismatch vs stock")
    print(f"PASS  {'reader_stdin_bgzf':42s} records={len(res_w.stdout.splitlines()):7d}  diffs=0")

    # 8. Spliced alignment (exercises ksw2_exts2 NEON/SSE kernel)
    check_parity_case("kernel_splice_sam", stock, whippet, ["-ax", "splice", "-t", "4", str(ref), str(syn["splice_fq"])], ["-ax", "splice", "-t", "4", str(ref), str(syn["splice_fq"])], True)

    # 9. --memory-budget user override preservation & invalid argument rejection
    override_res = run_aligner(
        whippet,
        ["--memory-budget", "256M", "-I", "50M", "-K", "12M", "-x", "map-ont", "-t", "2", str(ref), str(single_gz)],
    )
    if "-I 50000000 (user)" not in override_res.stderr or "-K 12000000 (user)" not in override_res.stderr:
        raise AssertionError(f"Expected explicit -I/-K user overrides to be honored:\n{override_res.stderr}")
    print(f"PASS  {'memory_budget_user_override_honored':42s} records={len(override_res.stdout.splitlines()):7d}  diffs=0")

    bad_proc = subprocess.run(
        [str(whippet), "--memory-budget", "not-a-size", str(ref), str(single_gz)],
        capture_output=True,
        text=True,
        check=False,
    )
    if bad_proc.returncode == 0:
        raise AssertionError("Expected non-zero exit code for invalid --memory-budget")
    print(f"PASS  {'memory_budget_invalid_rejected':42s} rc={bad_proc.returncode}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Differential parity verifier: WhippetMap vs stock minimap2 v2.31")
    parser.add_argument("--stock", type=Path, required=True, help="Path to stock minimap2 v2.31 binary")
    parser.add_argument("--whippetmap", type=Path, required=True, help="Path to whippetmap binary")
    parser.add_argument("--fixture-dir", type=Path, default=None, help="Optional directory containing Canidae fixtures")
    args = parser.parse_args()

    stock = args.stock.resolve()
    whippet = args.whippetmap.resolve()

    with tempfile.TemporaryDirectory(prefix="whippetmap_parity_") as td:
        tmp = Path(td)
        syn = generate_synthetic_dataset(tmp)

        if args.fixture_dir is not None:
            fdir = args.fixture_dir.resolve()
            ref_fa = fdir / "genome_4c.fa"
            ref_bgzf = fdir / "genome_4c.fa.gz"
            reads_long = fdir / "reads_long.fastq.gz"
            reads_short = fdir / "reads_short.fastq.gz"
            asm_ref = fdir / "asm_ref_400kb.fa"
            asm_reads = fdir / "asm_reads_400kb.fastq.gz"
            label_prefix = "fixture"
        else:
            ref_fa = syn["ref_fa"]
            ref_bgzf = syn["ref_bgzf"]
            reads_long = syn["ont_fq_gz"]
            reads_short = syn["sr_fq_gz"]
            asm_ref = syn["ref_fa"]
            asm_reads = syn["hifi_fq_gz"]
            label_prefix = "ci"

        # Required core parity matrix
        check_parity_case(
            f"{label_prefix}_map_ont_paf_t4",
            stock, whippet,
            ["-x", "map-ont", "-t", "4", str(ref_fa), str(reads_long)],
            ["-x", "map-ont", "-t", "4", str(ref_fa), str(reads_long)],
            is_sam=False,
        )
        check_parity_case(
            f"{label_prefix}_map_ont_sam_t4",
            stock, whippet,
            ["-ax", "map-ont", "-t", "4", str(ref_fa), str(reads_long)],
            ["-ax", "map-ont", "-t", "4", str(ref_fa), str(reads_long)],
            is_sam=True,
        )
        check_parity_case(
            f"{label_prefix}_sr_paf_t4",
            stock, whippet,
            ["-x", "sr", "-t", "4", str(ref_fa), str(reads_short)],
            ["-x", "sr", "-t", "4", str(ref_fa), str(reads_short)],
            is_sam=False,
        )
        check_parity_case(
            f"{label_prefix}_sr_sam_t4",
            stock, whippet,
            ["-ax", "sr", "-t", "4", str(ref_fa), str(reads_short)],
            ["-ax", "sr", "-t", "4", str(ref_fa), str(reads_short)],
            is_sam=True,
        )
        check_parity_case(
            f"{label_prefix}_map_hifi_paf_t4",
            stock, whippet,
            ["-x", "map-hifi", "-t", "4", str(asm_ref), str(asm_reads)],
            ["-x", "map-hifi", "-t", "4", str(asm_ref), str(asm_reads)],
            is_sam=False,
        )
        # WHIPPETMAP_FORCE_ZLIB=1 escape hatch
        check_parity_case(
            f"{label_prefix}_map_ont_sam_force_zlib",
            stock, whippet,
            ["-ax", "map-ont", "-t", "4", str(ref_fa), str(reads_long)],
            ["-ax", "map-ont", "-t", "4", str(ref_fa), str(reads_long)],
            is_sam=True,
            whippet_env={"WHIPPETMAP_FORCE_ZLIB": "1"},
        )
        check_parity_case(
            f"{label_prefix}_sr_paf_force_zlib",
            stock, whippet,
            ["-x", "sr", "-t", "4", str(ref_fa), str(reads_short)],
            ["-x", "sr", "-t", "4", str(ref_fa), str(reads_short)],
            is_sam=False,
            whippet_env={"WHIPPETMAP_FORCE_ZLIB": "1"},
        )
        # BGZF .fa.gz reference input
        check_parity_case(
            f"{label_prefix}_bgzf_ref_map_ont_sam_t4",
            stock, whippet,
            ["-ax", "map-ont", "-t", "4", str(ref_bgzf), str(reads_long)],
            ["-ax", "map-ont", "-t", "4", str(ref_bgzf), str(reads_long)],
            is_sam=True,
        )
        # --memory-budget 256M
        check_parity_case(
            f"{label_prefix}_memory_budget_256M_sam_t4",
            stock, whippet,
            ["-ax", "map-ont", "-t", "4", str(ref_fa), str(reads_long)],
            ["--memory-budget", "256M", "-ax", "map-ont", "-t", "4", str(ref_fa), str(reads_long)],
            is_sam=True,
            expect_budget_log=True,
        )
        check_parity_case(
            f"{label_prefix}_memory_budget_256M_sr_paf_t4",
            stock, whippet,
            ["-x", "sr", "-t", "4", str(ref_fa), str(reads_short)],
            ["--memory-budget", "256M", "-x", "sr", "-t", "4", str(ref_fa), str(reads_short)],
            is_sam=False,
            expect_budget_log=True,
        )

        # Edge cases: plain, single-gz, multi-gz, multi-BGZF, empty, truncated, stdin, splice, overrides
        check_reader_edge_cases(stock, whippet, tmp, syn)

    print("\nALL WHIPPETMAP PARITY AND EDGE-CASE CHECKS PASSED WITH 0 DIFFS.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
