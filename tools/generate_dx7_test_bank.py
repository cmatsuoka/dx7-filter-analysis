#!/usr/bin/env python3
"""Build the DX7 calibration voices for filter and DAC analysis.

Packs calibration voices (pure sines at several levels, an LFO sweep, an
inharmonic-FM noise source, and a silent floor patch) into a bulk-dump .syx
file, and exposes the raw packed voices plus a single-voice SysEx encoder so
the MIDI generator can embed them without touching the local patch bank.
"""


def normparm(value: int, maximum: int) -> int:
    """Normalise a 7-bit parameter to the DX7's native range."""
    if value <= maximum:
        return value
    return value * maximum // 255


def unpack_voice(packed: bytes | bytearray, offset: int = 0) -> bytearray:
    """Expand one 128-byte packed voice into the 155-byte DX7 dump order."""
    if len(packed) - offset < 128:
        raise ValueError("packed voice must be at least 128 bytes")

    out = bytearray(155)
    for op in range(6):
        base = offset + op * 17
        for i in range(11):
            out[op * 21 + i] = normparm(packed[base + i] & 0x7F, 99)

        curves = packed[base + 11] & 0x0F
        det_rs = packed[base + 12] & 0x7F
        kvs_ams = packed[base + 13] & 0x1F
        coarse_mode = packed[base + 15] & 0x3F

        out[op * 21 + 11] = curves & 0x03
        out[op * 21 + 12] = (curves >> 2) & 0x03
        out[op * 21 + 13] = det_rs & 0x07
        out[op * 21 + 14] = kvs_ams & 0x03
        out[op * 21 + 15] = (kvs_ams >> 2) & 0x07
        out[op * 21 + 16] = packed[base + 14] & 0x7F
        out[op * 21 + 17] = coarse_mode & 0x01
        out[op * 21 + 18] = (coarse_mode >> 1) & 0x1F
        out[op * 21 + 19] = packed[base + 16] & 0x7F
        out[op * 21 + 20] = (det_rs >> 3) & 0x7F

    for i in range(8):
        out[126 + i] = normparm(packed[offset + 102 + i] & 0x7F, 99)
    out[134] = normparm(packed[offset + 110] & 0x1F, 31)

    oks_fb = packed[offset + 111] & 0x0F
    lpms_lfw_lks = packed[offset + 116] & 0x7F

    out[135] = oks_fb & 0x07
    out[136] = oks_fb >> 3
    out[137] = packed[offset + 112] & 0x7F
    out[138] = packed[offset + 113] & 0x7F
    out[139] = packed[offset + 114] & 0x7F
    out[140] = packed[offset + 115] & 0x7F
    out[141] = lpms_lfw_lks & 0x01
    out[142] = (lpms_lfw_lks >> 1) & 0x07
    out[143] = lpms_lfw_lks >> 4
    out[144] = packed[offset + 117] & 0x7F
    for i in range(10):
        out[145 + i] = packed[offset + 118 + i] & 0x7F
    return out


def build_voice_sysex(voice: bytes | bytearray) -> bytes:
    """Wrap a packed voice in a DX7 single-voice dump message.

    A single-voice dump loads the edit buffer instead of overwriting a slot
    in the local 32-voice bank, which is exactly what the self-contained
    test MIDI needs.
    """
    if len(voice) != 128:
        raise ValueError(f"voice must be 128 bytes, got {len(voice)}")
    payload = unpack_voice(voice)
    checksum = (-sum(payload)) & 0x7F
    return bytes(
        [0xF0, 0x43, 0x00, 0x00, 0x01, 0x1B]
        + list(payload)
        + [checksum, 0xF7]
    )


def make_dx7_voice(name: str, op_levels: list[int], op_modes: list[int],
                   op_coarse: list[int], op_fine: list[int], op_detune: list[int],
                   alg: int = 31, feedback: int = 0, osc_sync: int = 1,
                   lfo_speed: int = 35, lfo_delay: int = 0, lfo_pmd: int = 0,
                   lfo_amd: int = 0, lfo_sync: int = 1, lfo_wave: int = 0,
                   pms: int = 3) -> bytearray:
    for label, values in (
        ("op_levels", op_levels),
        ("op_modes", op_modes),
        ("op_coarse", op_coarse),
        ("op_fine", op_fine),
        ("op_detune", op_detune),
    ):
        if len(values) != 6:
            raise ValueError(f"{label} must have 6 entries, got {len(values)}")

    def _check(label: str, value: int, lo: int, hi: int) -> None:
        if not lo <= value <= hi:
            raise ValueError(f"{label} must be in [{lo}, {hi}], got {value}")

    for i in range(6):
        _check(f"op_levels[{i}]", op_levels[i], 0, 99)
        _check(f"op_modes[{i}]", op_modes[i], 0, 1)
        _check(f"op_coarse[{i}]", op_coarse[i], 0, 31)
        _check(f"op_fine[{i}]", op_fine[i], 0, 99)
        _check(f"op_detune[{i}]", op_detune[i], 0, 14)

    _check("alg", alg, 0, 31)
    _check("feedback", feedback, 0, 7)
    _check("osc_sync", osc_sync, 0, 1)
    _check("lfo_speed", lfo_speed, 0, 99)
    _check("lfo_delay", lfo_delay, 0, 99)
    _check("lfo_pmd", lfo_pmd, 0, 99)
    _check("lfo_amd", lfo_amd, 0, 99)
    _check("lfo_sync", lfo_sync, 0, 1)
    _check("lfo_wave", lfo_wave, 0, 5)
    _check("pms", pms, 0, 7)
    try:
        name_bytes = name.ljust(10)[:10].encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError(f"voice name must be ASCII: {name!r}") from exc

    # Packed DX7 VMEM voice format: 128 bytes per voice
    v = bytearray(128)
    # Operators are stored in reverse order: OP6 (index 0) down to OP1 (index 5)
    for i in range(6):
        op_idx = 5 - i  # 0=OP1, 5=OP6
        base = i * 17
        # EG Rates R1..R4 (0-99)
        v[base + 0] = 99
        v[base + 1] = 99
        v[base + 2] = 99
        v[base + 3] = 99
        # EG Levels L1..L4 (0-99) - instant gate on/off
        v[base + 4] = 99
        v[base + 5] = 99
        v[base + 6] = 99
        v[base + 7] = 0
        # KBD Lev Scaling Break Point (39 = C3), L Depth, R Depth
        v[base + 8] = 39
        v[base + 9] = 0
        v[base + 10] = 0
        # Byte 11: L Curve (bits 0-1), R Curve (bits 2-3)
        v[base + 11] = 0
        # Byte 12: KBD Rate Scaling (bits 0-2), Detune (bits 3-6, 0..14, 7=0)
        det = op_detune[op_idx] & 0x0F
        v[base + 12] = (det << 3) | 0
        # Byte 13: Amp Mod Sens (bits 0-1), Key Vel Sens (bits 2-4)
        v[base + 13] = 0
        # Byte 14: Output Level (0-99)
        v[base + 14] = op_levels[op_idx] & 0x7F
        # Byte 15: Osc Mode (bit 0: 0=ratio, 1=fixed), Freq Coarse (bits 1-5)
        mode = op_modes[op_idx] & 0x01
        coarse = op_coarse[op_idx] & 0x1F
        v[base + 15] = (coarse << 1) | mode
        # Byte 16: Freq Fine (0-99)
        v[base + 16] = op_fine[op_idx] & 0x7F

    # Pitch EG Rates & Levels (bytes 102-109) - flat at 50
    for r in range(4):
        v[102 + r] = 99
        v[106 + r] = 50

    # Byte 110: Algorithm (0-31, where 31 = Alg 32)
    v[110] = alg & 0x1F
    # Byte 111: Feedback (bits 0-2), Osc Key Sync (bit 3)
    v[111] = ((osc_sync & 0x01) << 3) | (feedback & 0x07)
    # Bytes 112-115: LFO Speed, Delay, PMD, AMD
    v[112] = lfo_speed & 0x7F
    v[113] = lfo_delay & 0x7F
    v[114] = lfo_pmd & 0x7F
    v[115] = lfo_amd & 0x7F
    # Byte 116: LFO Sync (bit 0), LFO Wave (bits 1-3: 0=TR,1=SD,2=SU,3=SQ,4=SI,5=SH), Pitch Mod Sens (bits 4-6)
    v[116] = ((pms & 0x07) << 4) | ((lfo_wave & 0x07) << 1) | (lfo_sync & 0x01)
    # Byte 117: Transpose (24 = C3 / no transpose)
    v[117] = 24
    # Bytes 118-127: Voice Name (10 ASCII chars)
    v[118:128] = name_bytes
    return v


def make_noise_voice(name: str) -> bytearray:
    """Build the LFO-free inharmonic-FM noise source.

    Inspired by the ROM1A ``TRAIN`` patch: a self-feedback carrier at a
    non-integer ratio plus several fixed-frequency operators at mutually
    inharmonic frequencies, all at full output level. ``TRAIN``'s LFO and its
    tremolo are removed so the patch is a steady source; the operator
    envelopes and keyboard level/rate scaling are kept close to ``TRAIN`` so
    the feedback/FM interaction stays in the same dense, low-periodicity
    regime.

    The DX7 OPS has no noise generator, so this is not true white noise: it
    is a deterministic, inharmonic, broadband-ish FM spectrum. It is the
    least periodic source obtainable from the operators without the LFO.
    """
    # Operator 1 is the ratio-mode feedback carrier; OP2..OP6 are fixed at
    # inharmonic frequencies. Lists are indexed by OP number 1..6.
    op_levels = [99, 99, 99, 99, 99, 99]
    op_modes = [0, 1, 1, 1, 1, 1]
    op_coarse = [1, 3, 2, 3, 3, 3]
    op_fine = [37, 44, 91, 7, 61, 13]
    op_detune = [7, 7, 9, 5, 10, 7]

    v = make_dx7_voice(
        name, op_levels, op_modes, op_coarse, op_fine, op_detune,
        alg=4, feedback=7, osc_sync=1,
        lfo_speed=0, lfo_delay=0, lfo_pmd=0, lfo_amd=0,
        lfo_sync=0, lfo_wave=0, pms=0,
    )

    # Per-operator envelopes and keyboard shaping borrowed from ROM1A TRAIN.
    eg_rates = {
        1: (65, 24, 19, 57), 2: (39, 13, 12, 72), 3: (98, 29, 28, 33),
        4: (98, 29, 28, 27), 5: (42, 17, 25, 53), 6: (49, 17, 25, 53),
    }
    eg_levels = {
        1: (99, 85, 85, 0), 2: (99, 61, 66, 0), 3: (99, 0, 0, 0),
        4: (99, 0, 0, 0), 5: (99, 99, 99, 99), 6: (99, 99, 99, 98),
    }
    # break point, left depth, right depth, left curve, right curve
    kbd = {
        1: (39, 0, 98, 3, 0), 2: (52, 0, 0, 3, 0), 3: (99, 98, 0, 1, 1),
        4: (20, 0, 0, 1, 1), 5: (36, 0, 0, 3, 0), 6: (36, 0, 0, 3, 0),
    }
    key_rate_scaling = {1: 3, 2: 5, 3: 0, 4: 0, 5: 0, 6: 0}
    amp_mod_sens = {1: 0, 2: 0, 3: 0, 4: 0, 5: 3, 6: 0}

    for op in range(1, 7):
        base = (6 - op) * 17
        for j in range(4):
            v[base + j] = eg_rates[op][j]
            v[base + 4 + j] = eg_levels[op][j]
        bp, ld, rd, lc, rc = kbd[op]
        v[base + 8] = bp
        v[base + 9] = ld
        v[base + 10] = rd
        v[base + 11] = ((rc & 0x03) << 2) | (lc & 0x03)
        v[base + 12] = (v[base + 12] & 0x78) | (key_rate_scaling[op] & 0x07)
        v[base + 13] = (v[base + 13] & ~0x03) | (amp_mod_sens[op] & 0x03)

    return v


def build_sysex_bank(voices: list[bytearray],
                     filename: str = "dx7_calibration_bank.syx") -> None:
    if not voices:
        raise ValueError("at least one voice is required")
    # Pad bank to 32 voices using the last voice if fewer are provided.
    # Copy first so the caller's list is not mutated.
    bank = list(voices[:32])
    while len(bank) < 32:
        bank.append(bank[-1])

    payload = bytearray()
    for idx, v in enumerate(bank):
        if len(v) != 128:
            raise ValueError(
                f"voice {idx} must be 128 bytes, got {len(v)}"
            )
        payload.extend(v)

    # DX7 32-voice bulk dump header + 4096 bytes + checksum + EOX
    header = bytearray([0xF0, 0x43, 0x00, 0x09, 0x20, 0x00])
    checksum = (~sum(payload) + 1) & 0x7F
    syx = header + payload + bytearray([checksum, 0xF7])

    with open(filename, "wb") as f:
        f.write(syx)
    print(f"Saved {filename} ({len(syx)} bytes)")


# --- Define Test Patches ---
def build_voices() -> list[bytearray]:
    return [
        # 1. Pure Sine 99 (for chromatic stepped-sine capture at full level)
        # Carrier OP1 uses coarse ratio 2 (one octave up) to reach higher
        # frequencies in the analysis.
        make_dx7_voice("SINE LVL99", [99, 0, 0, 0, 0, 0], [0]*6, [2, 1, 1, 1, 1, 1], [0]*6, [7]*6),

        # 2. Pure Sine 85 (for linearity / DAC resolution check)
        make_dx7_voice("SINE LVL85", [85, 0, 0, 0, 0, 0], [0]*6, [2, 1, 1, 1, 1, 1], [0]*6, [7]*6),

        # 3. Pure Sine 70 (for low-level DAC / noise floor check)
        make_dx7_voice("SINE LVL70", [70, 0, 0, 0, 0, 0], [0]*6, [2, 1, 1, 1, 1, 1], [0]*6, [7]*6),

        # 4. LFO Triangle Sweep (Fixed 1000 Hz base, slow triangle LFO, max PMD/PMS)
        # Note: In Fixed mode on DX7, Coarse=3 & Fine=0 sets 1000 Hz
        make_dx7_voice("LFO SWEEP ", [99, 0, 0, 0, 0, 0], [1, 0, 0, 0, 0, 0],
                       [3, 1, 1, 1, 1, 1], [0]*6, [7]*6,
                       lfo_speed=4, lfo_delay=0, lfo_pmd=99, lfo_wave=0, pms=7),

        # 5. Inharmonic-FM Noise (TRAIN-inspired, LFO removed, Feedback=7)
        make_noise_voice("NOISE FM"),

        # 6. Silent / Noise Floor (All operators at Level 0; hold a note to keep DAC/relay active)
        make_dx7_voice("SILENT FLR", [0, 0, 0, 0, 0, 0], [0]*6, [1]*6, [0]*6, [7]*6),
    ]


SINGLE_VOICE_FILES = {
    "sine_lvl99.syx": 0,
    "silent_flr.syx": 5,
    "noise_fm.syx": 4,
}


def write_single_voice_files(
    voices: list[bytearray],
    destinations: dict[str, int] = SINGLE_VOICE_FILES,
) -> None:
    for filename, index in destinations.items():
        syx = build_voice_sysex(voices[index])
        with open(filename, "wb") as f:
            f.write(syx)
        print(f"Saved {filename} ({len(syx)} bytes)")


def main() -> None:
    voices = build_voices()
    build_sysex_bank(voices)
    write_single_voice_files(voices)


if __name__ == "__main__":
    main()


