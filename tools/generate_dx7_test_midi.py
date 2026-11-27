#!/usr/bin/env python3
"""Generate a complete MIDI test suite for DX7 filter analysis.

Plays a stepped chromatic sine sweep (SINE LVL99), a 5-second NOISE FM
burst, and a 5-second SILENT FLR hold, with pauses between sections. The
resulting recording can be fed directly to analyze_dx7_filter.py.
"""

import os
import struct

MAX_VARLEN = 0x0FFFFFFF


def varlen(value: int) -> bytes:
    """Encode an integer as a MIDI variable-length quantity."""
    if value < 0:
        raise ValueError(f"varlen requires a non-negative value, got {value}")
    if value > MAX_VARLEN:
        raise ValueError(
            f"varlen value {value} exceeds MIDI maximum {MAX_VARLEN}"
        )
    chunks = [value & 0x7F]
    value >>= 7
    while value:
        chunks.append((value & 0x7F) | 0x80)
        value >>= 7
    chunks.reverse()
    return bytes(chunks)


def ms_to_ticks(ms: float, ms_per_tick: float) -> int:
    if ms_per_tick <= 0:
        raise ValueError(f"ms_per_tick must be positive, got {ms_per_tick}")
    return round(ms / ms_per_tick)


def build_full_test_midi(
    filename: str | os.PathLike[str] = "dx7_full_test_suite.mid",
    start_note: int = 12,  # C0 (~16.35 Hz)
    end_note: int = 127,  # G8 (~12,543 Hz; use +12 transpose for up to ~25 kHz)
    hold_ms: float = 400,  # 0.40s note sustain (plenty for a ~360ms steady FFT window)
    gap_ms: float = 100,  # 0.10s silence between stepped notes
    noise_ms: float = 5000,  # 5.0s NOISE FM hold
    silent_ms: float = 5000,  # 5.0s SILENT FLR hold
    velocity: int = 100,
) -> None:
    if not 0 <= start_note <= 127:
        raise ValueError(f"start_note must be in [0, 127], got {start_note}")
    if not 0 <= end_note <= 127:
        raise ValueError(f"end_note must be in [0, 127], got {end_note}")
    if start_note > end_note:
        raise ValueError(
            f"start_note ({start_note}) must not exceed end_note ({end_note})"
        )
    if not 0 <= velocity <= 127:
        raise ValueError(f"velocity must be in [0, 127], got {velocity}")
    if hold_ms < 0 or gap_ms < 0 or noise_ms < 0 or silent_ms < 0:
        raise ValueError(
            "hold_ms, gap_ms, noise_ms, and silent_ms must be non-negative, "
            f"got {hold_ms}, {gap_ms}, {noise_ms}, and {silent_ms}"
        )

    tpqn = 480
    tempo_us = 500000  # 120 BPM
    ms_per_tick = (tempo_us / 1000.0) / tpqn

    hold_ticks = ms_to_ticks(hold_ms, ms_per_tick)
    gap_ticks = ms_to_ticks(gap_ms, ms_per_tick)
    pause_ticks = ms_to_ticks(1000.0, ms_per_tick)
    noise_ticks = ms_to_ticks(noise_ms, ms_per_tick)
    silent_ticks = ms_to_ticks(silent_ms, ms_per_tick)
    tail_ticks = ms_to_ticks(2000.0, ms_per_tick)

    track = bytearray()

    # Tempo Meta Event (120 BPM)
    track.extend(b"\x00\xFF\x51\x03" + tempo_us.to_bytes(3, "big"))

    # --- SECTION 1: Stepped Sine (Patch 1 / Program 0: SINE LVL99) ---
    track.extend(b"\x00\xC0\x00")
    first_note = True
    for note in range(start_note, end_note + 1):
        delta = pause_ticks if first_note else gap_ticks
        first_note = False
        track.extend(varlen(delta) + bytes([0x90, note & 0x7F, velocity & 0x7F]))
        track.extend(varlen(hold_ticks) + bytes([0x80, note & 0x7F, 0x00]))

    # --- SECTION 2: Inharmonic-FM Noise (Patch 5 / Program 4: NOISE FM) ---
    # 1.0s pause after last stepped note, send Program Change 4, then hold C3 (60)
    track.extend(varlen(pause_ticks) + b"\xC0\x04")
    track.extend(b"\x00" + bytes([0x90, 60, velocity & 0x7F]))
    track.extend(varlen(noise_ticks) + bytes([0x80, 60, 0x00]))

    # --- SECTION 3: Active Noise Floor (Patch 6 / Program 5: SILENT FLR) ---
    # 1.0s pause after noise burst, send Program Change 5, then hold C3 (60)
    track.extend(varlen(pause_ticks) + b"\xC0\x05")
    track.extend(b"\x00" + bytes([0x90, 60, velocity & 0x7F]))
    track.extend(varlen(silent_ticks) + bytes([0x80, 60, 0x00]))

    # 2.0s trailing silence and End of Track
    track.extend(varlen(tail_ticks) + b"\xFF\x2F\x00")

    header = b"MThd" + struct.pack(">IHHH", 6, 0, 1, tpqn)
    track_chunk = b"MTrk" + struct.pack(">I", len(track)) + track

    try:
        with open(filename, "wb") as f:
            f.write(header + track_chunk)
    except OSError as exc:
        raise OSError(f"Could not write MIDI file {filename!r}: {exc}") from exc

    num_notes = end_note - start_note + 1
    lead_in_ms = 1000.0
    stepped_end_ms = (
        lead_in_ms + num_notes * hold_ms + (num_notes - 1) * gap_ms
    )
    noise_start_ms = stepped_end_ms + lead_in_ms
    noise_end_ms = noise_start_ms + noise_ms
    silent_start_ms = noise_end_ms + lead_in_ms
    silent_end_ms = silent_start_ms + silent_ms
    total_sec = (silent_end_ms + 2000.0) / 1000.0

    print(f"Saved {filename} ({total_sec:.1f}s total):")
    print(f"  {0.0:.1f}s - {lead_in_ms / 1000:.1f}s   : Lead-in silence")
    print(
        f"  {lead_in_ms / 1000:.1f}s - {stepped_end_ms / 1000:.1f}s  : "
        f"Patch 1 (SINE LVL99) notes {start_note}..{end_note}"
    )
    print(
        f"  {noise_start_ms / 1000:.1f}s - {noise_end_ms / 1000:.1f}s : "
        "Patch 5 (NOISE FM)"
    )
    print(
        f"  {silent_start_ms / 1000:.1f}s - {silent_end_ms / 1000:.1f}s : "
        "Patch 6 (SILENT FLR)"
    )


if __name__ == "__main__":
    build_full_test_midi()
