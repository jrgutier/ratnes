"""Tests for tools/lift/exact: exact interpreter for the lifted NES machine L.

Compiles tools/lift/exact (skips if no C compiler is present), checks synthetic
mapper-0 ROMs built with tests/harness.py (NMI counter, controller reads, $2002
polling across oracle policies, and every side condition), and—when the private
Super Mario Bros. image and console RAM trace are present—verifies that published
run 1715 matches all 2,048 bytes of console RAM on every frame.
"""
import gzip
import os
import re
import shutil
import subprocess
import tempfile
import unittest

import harness

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXACT_DIR = os.path.join(ROOT, "tools", "lift", "exact")

DEFAULT_SMB_ROM = "~/.cache/ratnes/work/lift/rom/smb.nes"
DEFAULT_SMB_PAD = "~/.cache/ratnes/work/corpus/pads/smb/1715.pad"
DEFAULT_SMB_TRACE = "~/.cache/ratnes/work/harness/out_smb_v2/smb.ratnes.ramtrace.gz"


def build_nrom128(code_8000, nmi_code, nmi_addr=0x8100, chr_data=b""):
    """Build a 16 KiB NROM-128 iNES image with reset at $8000 and NMI at nmi_addr."""
    prg = bytearray([0xEA] * 16384)
    prg[0 : len(code_8000)] = code_8000
    nmi_off = nmi_addr - 0x8000
    prg[nmi_off : nmi_off + len(nmi_code)] = nmi_code
    # Vectors at $FFFA-$FFFF (mirrored to $BFFA-$BFFF -> offset 0x3FFA)
    prg[0x3FFA] = nmi_addr & 0xFF
    prg[0x3FFB] = (nmi_addr >> 8) & 0xFF
    prg[0x3FFC] = 0x00
    prg[0x3FFD] = 0x80
    prg[0x3FFE] = nmi_addr & 0xFF
    prg[0x3FFF] = (nmi_addr >> 8) & 0xFF
    return harness.ines(bytes(prg), chr_data=chr_data, mapper=0)


# Standard minimal reset: SEI, CLD, LDX #$FF, TXS, LDA $2002/BPL, LDA #$80, STA $2000, JMP idle
STD_RESET = bytes([
    0x78,             # SEI
    0xD8,             # CLD
    0xA2, 0xFF,       # LDX #$FF
    0x9A,             # TXS
    0xAD, 0x02, 0x20, # LDA $2002 (wait VBL; does not touch V flag)
    0x10, 0xFB,       # BPL -5
    0xA9, 0x80,       # LDA #$80
    0x8D, 0x00, 0x20, # STA $2000
    0x4C, 0x0F, 0x80, # idle ($800F): JMP $800F
])


def parse_ram_dump(stdout):
    hex_lines = [ln.strip() for ln in stdout.splitlines() if len(ln.strip()) == 64]
    raw = bytes.fromhex("".join(hex_lines))
    assert len(raw) == 2048, f"expected 2048 RAM bytes, got {len(raw)}"
    return raw


def make_trace_gz(frames):
    """Build a gzipped ramtrace-1 stream from a sequence of 2,048-byte RAM frames."""
    raw = b"".join(frames)
    assert len(raw) == 2048 * len(frames)
    return gzip.compress(raw)


class TestLiftExact(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        harness.need_c("zlib.h")
        cls.tmp = tempfile.TemporaryDirectory(prefix="test_lift_")
        cls.build_dir = os.path.join(cls.tmp.name, "build")
        cls.exact_bin = os.path.join(cls.build_dir, "lift-exact")
        res = subprocess.run(
            ["make", "-C", EXACT_DIR, f"OUT={cls.build_dir}"],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            cls.tmp.cleanup()
            raise AssertionError(f"failed to build tools/lift/exact:\n{res.stdout}\n{res.stderr}")

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "tmp"):
            cls.tmp.cleanup()

    def write_file(self, name, data):
        path = os.path.join(self.tmp.name, name)
        mode = "wb" if isinstance(data, (bytes, bytearray)) else "w"
        with open(path, mode) as f:
            f.write(data)
        return path

    def run_exact(self, *args):
        return subprocess.run([self.exact_bin, *map(str, args)], capture_output=True, text=True, timeout=60)

    def search_files(self, extra=b""):
        # Save the previous pad's high six bits, then shift both pads into
        # $20/$21. The saved bits let us observe which masked sibling survived.
        nmi = bytes.fromhex("""
            A9 00 8D 00 20 AD 02 20
            A5 20 29 FC 85 22
            A9 01 8D 16 40 A9 00 8D 16 40 A2 08
            AD 16 40 4A 66 20 AD 17 40 4A 66 21 CA D0 F1
        """) + extra + bytes.fromhex("A9 80 8D 00 20 40")
        rom = self.write_file("search.nes", build_nrom128(STD_RESET, nmi))
        pads = self.write_file("search.pad", "R.......|.L......\n" * 17)
        return rom, pads

    def search_modes(self):
        # Normal CI has no GPU. On a GPU host this switch requires the actual
        # kernels and full-state differential replay, with no CPU fallback.
        modes = [("--cpu",), ()]
        if os.environ.get("RATNES_LIFT_TEST_GPU"):
            modes.extend([("--gpu",), ("--gpu-check",)])
        return modes

    def check_bfs(self, expected, *options, extra=b""):
        rom, pad = self.search_files(extra)
        for mode in self.search_modes():
            with self.subTest(mode=mode):
                r = self.run_exact("bfs", rom, pad, "--threads", 1, "--max-depth", len(expected),
                                   "--max-mem-mb", 4, *options, *mode)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                layers = re.findall(r"depth \d+ states (\d+) expanded (\d+) pruned (\d+) dups (\d+)", r.stdout)
                self.assertEqual([tuple(map(int, row)) for row in layers], expected, r.stdout)
                if mode == ("--gpu-check",):
                    total = sum(row[1] for row in expected)
                    self.assertIn(f"checked {total} transitions against CPU", r.stderr)

    def test_search_multiple_batches(self):
        # The 4 MiB cap forces duplicates to cross batch boundaries.
        self.check_bfs([(256, 256, 0, 0), (256, 65536, 0, 65280), (256, 65536, 0, 65280)],
                       "--key", "0020")

    def test_search_reuses_consumed_parents(self):
        # Six current bits and three previous bits. The last layers wrap the
        # queue even with the largest number of rows that fits in 4 MiB.
        layers = [(64, 256, 0, 192), (512, 16384, 0, 15872)]
        self.check_bfs(layers + [(512, 131072, 0, 130560)] * 5, "--key", "0020,0022",
                       "--mask-byte", "0020:3F", "--mask-byte", "0022:1C")

    def test_search_keeps_first_masked_representative(self):
        # First pad per low two bits is 0, 1, 2, 3. A racing representative
        # can leave nonzero high bits in $22 and increase the next layer.
        self.check_bfs([(4, 256, 0, 252), (4, 1024, 0, 1020), (4, 1024, 0, 1020)],
                       "--key", "0020,0022", "--mask-byte", "0020:03")

    def test_search_prunes_before_dedup(self):
        # Reference position 128. Unpruned earlier pads share all four keys.
        opts = ("--key", "0020", "--mask-byte", "0020:03", "--budget-pos", "0030:0020")
        self.check_bfs([(4, 256, 128, 124), (4, 1024, 512, 508)], *opts, "--budget-W", 0)
        self.check_bfs([(0, 256, 256, 0)], *opts, "--budget-W", -256)

    def test_search_error_is_not_pruned_or_merged(self):
        # Only the last input reaches the unofficial opcode. The budget would
        # discard every input, and the key ignores the difference.
        rom, pad = self.search_files(bytes.fromhex("A5 20 C9 FF D0 01 1A"))
        for mode in self.search_modes():
            with self.subTest(mode=mode):
                r = self.run_exact("bfs", rom, pad, "--key", "0030", "--max-depth", 1,
                                   "--budget-pos", "0030:0020", "--budget-W", -256, *mode)
                self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
                self.assertIn("depth 1 ERROR: unofficial_opcode", r.stdout)

    def test_search_full_ram_partial_layer(self):
        rom, pad = self.search_files()
        for mode in self.search_modes():
            with self.subTest(mode=mode):
                r = self.run_exact("bfs", rom, pad, "--key", "all", "--threads", 2,
                                   "--max-depth", 3, "--max-mem-mb", 4, *mode)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("depth 1 states 256 expanded 256 pruned 0 dups 0", r.stdout)
                self.assertIn("depth 2 OOM_PARTIAL", r.stdout)
                self.assertNotIn("depth 3 ", r.stdout)

    def test_search_button_masks_and_partial_batch(self):
        rom, pad = self.search_files()
        csv = os.path.join(self.tmp.name, "counts.csv")
        for mode in self.search_modes():
            with self.subTest(mode=mode):
                r = self.run_exact("buttons", rom, pad, "--key", "0020-0021", "--threads", 2,
                                   "--mask-byte", "0020:F3", "--mask-byte", "0021:0F",
                                   "--mask2-byte", "0020:F0", "--mask2-byte", "0021:00",
                                   "--write-csv", csv, *mode)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                with open(csv) as f:
                    self.assertEqual(f.read().splitlines()[1:],
                                     [f"{i},1024,64,16,16" for i in range(1, 18)])
                if mode == ("--gpu-check",):
                    self.assertIn("checked 1114112 transitions against CPU", r.stderr)

    def test_search_button_extremes(self):
        # Force both a half-full table with every key distinct and a single
        # occupied slot shared by every lane. Only one key mask is requested.
        rom, pad = self.search_files()
        csv = os.path.join(self.tmp.name, "extremes.csv")
        for mode in self.search_modes():
            for key, expected in [("0020-0021", "1,65536,256"), ("0030", "1,1,1")]:
                with self.subTest(mode=mode, key=key):
                    r = self.run_exact("buttons", rom, pad, "--max-steps", 1, "--key", key,
                                       "--threads", 32, "--write-csv", csv, *mode)
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    with open(csv) as f:
                        self.assertEqual(f.read().splitlines(), ["step,d65536_k1,d256_k1", expected])

    def test_search_buttons_error_on_second_controller(self):
        # The reference inputs are legal. Pad 2 = $ff trips the side condition
        # late in the sweep even though all the keys seen so far are equal.
        rom, pad = self.search_files(bytes.fromhex("A5 21 C9 FF D0 01 1A"))
        for mode in self.search_modes():
            with self.subTest(mode=mode):
                r = self.run_exact("buttons", rom, pad, "--max-steps", 1, "--key", "0030", *mode)
                self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
                self.assertIn("buttons_sweep failed", r.stderr)
                self.assertNotIn("buttons_sweep:", r.stdout)
                if mode in (("--gpu",), ("--gpu-check",)):
                    self.assertIn("input ff00: unofficial_opcode", r.stderr)

    def test_reject_non_mapper0(self):
        rom_path = self.write_file("m1.nes", harness.ines(b"\xEA", mapper=1))
        r = self.run_exact("run", rom_path, "--steps", "1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("mapper", r.stderr.lower())

    def test_nmi_counter(self):
        # NMI: disable NMI, read $2002, 16-bit increment $10/$11, enable NMI, RTI
        nmi = bytes([
            0xA9, 0x00,       # LDA #$00
            0x8D, 0x00, 0x20, # STA $2000
            0xAD, 0x02, 0x20, # LDA $2002
            0xE6, 0x10,       # INC $10
            0xD0, 0x02,       # BNE +2
            0xE6, 0x11,       # INC $11
            0xA9, 0x80,       # LDA #$80
            0x8D, 0x00, 0x20, # STA $2000
            0x40,             # RTI
        ])
        rom_path = self.write_file("counter.nes", build_nrom128(STD_RESET, nmi))
        r = self.run_exact("run", rom_path, "--steps", "300", "--dump-ram")
        self.assertEqual(r.returncode, 0, r.stderr)
        ram = parse_ram_dump(r.stdout)
        count = ram[0x10] | (ram[0x11] << 8)
        self.assertEqual(count, 300)

    def _counter_rom_and_frames(self, count):
        """Return (rom_path, pad_path, [ram0, ..., ram_count]) for the simple NMI counter."""
        nmi = bytes([
            0xA9, 0x00,       # LDA #$00
            0x8D, 0x00, 0x20, # STA $2000
            0xAD, 0x02, 0x20, # LDA $2002
            0xE6, 0x10,       # INC $10
            0xD0, 0x02,       # BNE +2
            0xE6, 0x11,       # INC $11
            0xA9, 0x80,       # LDA #$80
            0x8D, 0x00, 0x20, # STA $2000
            0x40,             # RTI
        ])
        rom_path = self.write_file("counter_inc.nes", build_nrom128(STD_RESET, nmi))
        pad_path = self.write_file("counter_inc.pad", "........\n" * (count + 2))
        frames = []
        for s in range(count + 1):
            r = self.run_exact("run", rom_path, "--steps", str(s), "--dump-ram")
            self.assertEqual(r.returncode, 0, r.stderr)
            frames.append(parse_ram_dump(r.stdout))
        return rom_path, pad_path, frames

    def test_compare_unmatched_final_frame_is_incomplete(self):
        # Final trace frame never matches the lifted RAM: must be INCOMPLETE, not MATCH or lag.
        rom_path, pad_path, frames = self._counter_rom_and_frames(3)
        bad_final = bytearray(frames[3])
        bad_final[0x10] = 0xFF
        bad_trace = self.write_file("incomplete.ramtrace.gz", make_trace_gz(frames[:3] + [bytes(bad_final)]))
        r_bad = self.run_exact("run", rom_path, "--pad", pad_path, "--compare", bad_trace)
        self.assertNotEqual(r_bad.returncode, 0, r_bad.stdout + r_bad.stderr)
        self.assertNotIn("status=MATCH", r_bad.stdout)
        self.assertIn("status=INCOMPLETE", r_bad.stdout)
        self.assertIn("lag_frames=0", r_bad.stdout)
        self.assertNotIn("first_lag_frames", r_bad.stdout)

    def test_compare_match_lag_and_truncated(self):
        rom_path, pad_path, frames = self._counter_rom_and_frames(3)

        # Control: matching trace reports MATCH with 0 lag frames.
        ok_trace = self.write_file("ok.ramtrace.gz", make_trace_gz(frames))
        r_ok = self.run_exact("run", rom_path, "--pad", pad_path, "--compare", ok_trace)
        self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)
        self.assertIn("status=MATCH", r_ok.stdout)
        self.assertIn("lag_frames=0", r_ok.stdout)

        # Control: proved interior lag frame reports MATCH with 1 lag frame.
        lag_trace = self.write_file("lag.ramtrace.gz", make_trace_gz([frames[0], frames[1], frames[1], frames[2], frames[3]]))
        r_lag = self.run_exact("run", rom_path, "--pad", pad_path, "--compare", lag_trace)
        self.assertEqual(r_lag.returncode, 0, r_lag.stdout + r_lag.stderr)
        self.assertIn("status=MATCH", r_lag.stdout)
        self.assertIn("lag_frames=1", r_lag.stdout)
        self.assertIn("first_lag_frames: 2", r_lag.stdout)

        # Interior proved lag followed by unmatched final frame: only the interior lag counts.
        bad_final = bytearray(frames[3])
        bad_final[0x10] = 0xFF
        lag_bad = self.write_file("lag_incomplete.ramtrace.gz", make_trace_gz([frames[0], frames[1], frames[1], frames[2], bytes(bad_final)]))
        r_lb = self.run_exact("run", rom_path, "--pad", pad_path, "--compare", lag_bad)
        self.assertNotEqual(r_lb.returncode, 0, r_lb.stdout + r_lb.stderr)
        self.assertNotIn("status=MATCH", r_lb.stdout)
        self.assertIn("status=INCOMPLETE", r_lb.stdout)
        self.assertIn("lag_frames=1", r_lb.stdout)
        self.assertIn("first_lag_frames: 2", r_lb.stdout)

        # Truncating comparison with --steps before the final frame is also INCOMPLETE.
        r_trunc = self.run_exact("run", rom_path, "--pad", pad_path, "--compare", ok_trace, "--steps", "2")
        self.assertNotEqual(r_trunc.returncode, 0, r_trunc.stdout + r_trunc.stderr)
        self.assertNotIn("status=MATCH", r_trunc.stdout)
        self.assertIn("status=INCOMPLETE", r_trunc.stdout)
        self.assertIn("lag_frames=0", r_trunc.stdout)

    def test_controller_reads(self):
        # NMI: disable NMI, read $2002, strobe $4016 (1->0), read 8 bits from $4016 -> $20
        # and 8 bits from $4017 -> $21 (MSB first via ROL, matching A..Right shift order),
        # enable NMI, RTI.
        nmi = bytes([
            0xA9, 0x00, 0x8D, 0x00, 0x20, # LDA #$00; STA $2000
            0xAD, 0x02, 0x20,             # LDA $2002
            0xA9, 0x01, 0x8D, 0x16, 0x40, # LDA #$01; STA $4016
            0xA9, 0x00, 0x8D, 0x16, 0x40, # LDA #$00; STA $4016
            0xA2, 0x08,                   # LDX #$08
            # loop1 ($8114):
            0xAD, 0x16, 0x40,             # LDA $4016
            0x4A,                         # LSR A (bit 0 -> C)
            0x66, 0x20,                   # ROR $20 (LSB first -> matches RLDUTSBA bit order!)
            0xAD, 0x17, 0x40,             # LDA $4017
            0x4A,                         # LSR A
            0x66, 0x21,                   # ROR $21
            0xCA,                         # DEX
            0xD0, 0xF1,                   # BNE loop1 (-15)
            0xA9, 0x80, 0x8D, 0x00, 0x20, # LDA #$80; STA $2000
            0x40,                         # RTI
        ])
        rom_path = self.write_file("joy.nes", build_nrom128(STD_RESET, nmi))
        # RLDUTSBA: R...T.BA = 0x80|0x08|0x02|0x01 = 0x8B; .L.U.S.. = 0x40|0x10|0x04 = 0x54
        pad_path = self.write_file("joy.pad", "........|........\nR...T.BA|.L.U.S..\n")
        r = self.run_exact("run", rom_path, "--pad", pad_path, "--dump-ram")
        self.assertEqual(r.returncode, 0, r.stderr)
        ram = parse_ram_dump(r.stdout)
        self.assertEqual(ram[0x20], 0x8B)
        self.assertEqual(ram[0x21], 0x54)

    def test_poll_2002_and_policy_invariance(self):
        # NMI: disable NMI, read $2002, wait bit 6 clear (BIT $2002; BVS -5),
        # wait bit 6 set (BIT $2002; BVC -5), INC $30, enable NMI, RTI.
        nmi = bytes([
            0xA9, 0x00, 0x8D, 0x00, 0x20, # disable NMI
            0xAD, 0x02, 0x20,             # clear vbl
            0x2C, 0x02, 0x20, 0x70, 0xFB, # loop1: BIT $2002; BVS loop1
            0x2C, 0x02, 0x20, 0x50, 0xFB, # loop2: BIT $2002; BVC loop2
            0xE6, 0x30,                   # INC $30
            0xA9, 0x80, 0x8D, 0x00, 0x20, # enable NMI
            0x40,                         # RTI
        ])
        rom_path = self.write_file("poll2002.nes", build_nrom128(STD_RESET, nmi))
        pad_path = self.write_file("poll2002.pad", "........\n" * 40)
        for policy in ("alt1", "delay5", "random", "alt1_inv", "delay13"):
            r = self.run_exact("run", rom_path, "--pad", pad_path, "--policy", policy, "--dump-ram")
            self.assertEqual(r.returncode, 0, f"policy {policy}: {r.stderr}")
            ram = parse_ram_dump(r.stdout)
            self.assertEqual(ram[0x30], 40)
        pc = self.run_exact("policy-check", rom_path, pad_path)
        self.assertEqual(pc.returncode, 0, pc.stdout + pc.stderr)
        self.assertIn("diff_bytes=0", pc.stdout)

    def test_side_cond_unofficial_opcode(self):
        nmi = bytes([
            0xA9, 0x00, 0x8D, 0x00, 0x20,
            0xAD, 0x02, 0x20,
            0x1A, # unofficial NOP
            0xA9, 0x80, 0x8D, 0x00, 0x20,
            0x40,
        ])
        rom_path = self.write_file("unoff.nes", build_nrom128(STD_RESET, nmi))
        r = self.run_exact("run", rom_path, "--steps", "1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("unofficial_opcode", r.stderr)

    def test_side_cond_jump_into_ram(self):
        nmi = bytes([
            0xA9, 0x00, 0x8D, 0x00, 0x20,
            0xAD, 0x02, 0x20,
            0x4C, 0x50, 0x00, # JMP $0050 (RAM)
        ])
        rom_path = self.write_file("jmpram.nes", build_nrom128(STD_RESET, nmi))
        r = self.run_exact("run", rom_path, "--steps", "1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("jump_or_return_into_ram", r.stderr)

    def test_side_cond_return_into_ram(self):
        nmi = bytes([
            0xA9, 0x00, 0x8D, 0x00, 0x20,
            0xAD, 0x02, 0x20,
            0xA9, 0x00, 0x48, # LDA #$00; PHA
            0xA9, 0x50, 0x48, # LDA #$50; PHA
            0x60,             # RTS -> $0051 (RAM)
        ])
        rom_path = self.write_file("rtsram.nes", build_nrom128(STD_RESET, nmi))
        r = self.run_exact("run", rom_path, "--steps", "1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("jump_or_return_into_ram", r.stderr)

    def test_side_cond_pc_outside_rom(self):
        nmi = bytes([
            0xA9, 0x00, 0x8D, 0x00, 0x20,
            0xAD, 0x02, 0x20,
            0x4C, 0x00, 0x60, # JMP $6000 (outside $8000-$FFFF)
        ])
        rom_path = self.write_file("outrom.nes", build_nrom128(STD_RESET, nmi))
        r = self.run_exact("run", rom_path, "--steps", "1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("pc_outside_rom", r.stderr)

    def test_side_cond_sp_out_of_range(self):
        # NMI starts at S=FF, pushes 3 bytes -> S=FC; 6 more PHA -> S=F6 < sp_min=F8
        nmi = bytes([
            0xA9, 0x00, 0x8D, 0x00, 0x20,
            0xAD, 0x02, 0x20,
            0x48, 0x48, 0x48, 0x48, 0x48, 0x48,
            0x68, 0x68, 0x68, 0x68, 0x68, 0x68,
            0xA9, 0x80, 0x8D, 0x00, 0x20,
            0x40,
        ])
        rom_path = self.write_file("sprange.nes", build_nrom128(STD_RESET, nmi))
        r = self.run_exact("run", rom_path, "--steps", "1", "--sp-min", "F8")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("sp_out_of_range", r.stderr)

    def test_side_cond_early_nmi_enable(self):
        # Enables NMI, then writes RAM $10 before RTI
        nmi = bytes([
            0xA9, 0x00, 0x8D, 0x00, 0x20,
            0xAD, 0x02, 0x20,
            0xA9, 0x80, 0x8D, 0x00, 0x20,
            0x85, 0x10, # STA $10 AFTER enabling NMI!
            0x40,
        ])
        rom_path = self.write_file("earlynmi.nes", build_nrom128(STD_RESET, nmi))
        r = self.run_exact("run", rom_path, "--steps", "1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("nmi_enabled_before_last_write", r.stderr)

    def test_side_cond_no_2002_read(self):
        # Disables NMI, does NOT read $2002, re-enables NMI
        nmi = bytes([
            0xA9, 0x00, 0x8D, 0x00, 0x20,
            0xA9, 0x80, 0x8D, 0x00, 0x20,
            0x40,
        ])
        rom_path = self.write_file("no2002.nes", build_nrom128(STD_RESET, nmi))
        r = self.run_exact("run", rom_path, "--steps", "1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no_2002_read_between_nmi_disable_and_enable", r.stderr)

    def test_side_cond_idle_write_2000(self):
        # Reset enters idle loop that writes $2000 on every iteration
        bad_reset = bytes([
            0x78, 0xD8, 0xA2, 0xFF, 0x9A,
            0x2C, 0x02, 0x20, 0x10, 0xFB,
            # idle ($800A): LDA #$80; STA $2000; JMP $800A
            0xA9, 0x80,
            0x8D, 0x00, 0x20,
            0x4C, 0x0A, 0x80,
        ])
        nmi = bytes([0x40])
        rom_path = self.write_file("idle2000.nes", build_nrom128(bad_reset, nmi))
        r = self.run_exact("run", rom_path, "--steps", "1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("write_2000_in_idle_loop", r.stderr)

    def test_smb_1715_matches_console(self):
        rom_path = os.path.expanduser(os.environ.get("RATNES_SMB_ROM", DEFAULT_SMB_ROM))
        corpus = os.path.expanduser(os.environ.get("RATNES_CORPUS", "~/.cache/ratnes/work/corpus"))
        pad_path = os.path.join(corpus, "pads", "smb", "1715.pad")
        if not os.path.exists(pad_path):
            pad_path = os.path.expanduser(DEFAULT_SMB_PAD)
        trace_path = os.path.expanduser(os.environ.get("RATNES_SMB_TRACE", DEFAULT_SMB_TRACE))

        if not (os.path.exists(rom_path) and os.path.exists(pad_path) and os.path.exists(trace_path)):
            self.skipTest("private SMB image, 1715.pad, or console trace absent")

        steps = os.path.join(self.tmp.name, "1715.step.pad")
        output = ("--write-step-pads", steps) if os.environ.get("RATNES_LIFT_TEST_GPU") else ()
        r = self.run_exact("run", rom_path, "--pad", pad_path, "--compare", trace_path, *output)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("status=MATCH", r.stdout)
        self.assertIn("frames=17868", r.stdout)
        self.assertIn("steps=17845", r.stdout)
        if output:
            # Check both all-RAM starts from docs/lift.md with the lag-aligned inputs.
            for start, states in [(188, 30824), (344, 31232)]:
                with self.subTest(start=start):
                    r = self.run_exact("bfs", rom_path, steps, "--start-step", start, "--key", "all",
                                       "--max-depth", 2, "--max-mem-mb", 128, "--gpu-check")
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    self.assertIn(f"depth 2 states {states} expanded 65536", r.stdout)
                    self.assertIn("checked 65792 transitions against CPU", r.stderr)


if __name__ == "__main__":
    unittest.main()
