#!/usr/bin/env python3
"""Generate MIDI test suites for DX7 filter analysis.

The self-contained suite (``dx7_full_test_suite.mid``) embeds the SINE LVL99,
SILENT FLR, and NOISE FM voices as single-voice SysEx dumps.  A single-voice
dump loads the DX7 edit buffer, so playing the file does not overwrite any
stored patch.  Each SysEx transfer is followed by a settle delay before the
first note of its section.

Three per-section files (``dx7_sine_sweep.mid``, ``dx7_silent_hold.mid`` and
``dx7_noise_burst.mid``) are also written for the manual fallback workflow,
in which the user loads the matching ``.syx`` file before each take.
"""

import os
import struct

try:
    from generate_dx7_test_bank import build_voice_sysex, build_voices
except ImportError:  # pragma: no cover - for ``python -m tools...``
    from tools.generate_dx7_test_bank import build_voice_sysex, build_voices

MAX_VARLEN = 0x0FFFFFFF
TPQN = 480
TEMPO_US = 500000  # 120 BPM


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


def midi_sysex_event(syx: bytes) -> bytes:
    """Encode a complete F0..F7 SysEx message as an SMF event."""
    if len(syx) < 2 or syx[0] != 0xF0 or syx[-1] != 0xF7:
        raise ValueError("SysEx message must start with F0 and end with F7")
    body = syx[1:]
    return b"\xF0" + varlen(len(body)) + body


def write_midi(filename: str | os.PathLike[str], track: bytearray) -> None:
    # The caller has already emitted the delta time for the end-of-track.
    track.extend(b"\xFF\x2F\x00")
    header = b"MThd" + struct.pack(">IHHH", 6, 0, 1, TPQN)
    track_chunk = b"MTrk" + struct.pack(">I", len(track)) + track
    try:
        with open(filename, "wb") as f:
            f.write(header + track_chunk)
    except OSError as exc:
        raise OSError(f"Could not write MIDI file {filename!r}: {exc}") from exc


def tempo_track() -> bytearray:
    track = bytearray()
    track.extend(b"\x00\xFF\x51\x03" + TEMPO_US.to_bytes(3, "big"))
    return track


def note_event(note: int, velocity: int) -> bytes:
    return bytes([0x90, note & 0x7F, velocity & 0x7F])


def note_off_event(note: int) -> bytes:
    return bytes([0x80, note & 0x7F, 0x00])


def build_full_test_midi(
    filename: str | os.PathLike[str] = "dx7_full_test_suite.mid",
    start_note: int = 12,  # C0 (~16.35 Hz)
    end_note: int = 127,  # G8 (~12,543 Hz; use +12 transpose for up to ~25 kHz)
    hold_ms: float = 400,  # 0.40s note sustain (plenty for a ~360ms steady FFT window)
    gap_ms: float = 100,  # 0.10s silence between stepped notes
    silent_ms: float = 5000,  # 5.0s SILENT FLR hold
    noise_ms: float = 5000,  # 5.0s NOISE FM hold
    lead_in_ms: float = 1000,  # lead-in before the first note
    pause_ms: float = 1000,  # gap between sections
    sysex_setup_ms: float = 500,  # instrument settle time after a voice dump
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
    if hold_ms < 0 or gap_ms < 0 or silent_ms < 0 or noise_ms < 0:
        raise ValueError(
            "hold_ms, gap_ms, silent_ms, and noise_ms must be non-negative, "
            f"got {hold_ms}, {gap_ms}, {silent_ms}, and {noise_ms}"
        )
    if lead_in_ms < 0 or pause_ms < 0 or sysex_setup_ms < 0:
        raise ValueError(
            "lead_in_ms, pause_ms, and sysex_setup_ms must be non-negative"
        )
    if sysex_setup_ms > lead_in_ms or sysex_setup_ms > pause_ms:
        raise ValueError(
            "sysex_setup_ms must not exceed lead_in_ms or pause_ms "
            f"(got {sysex_setup_ms} vs {lead_in_ms} and {pause_ms})"
        )

    ms_per_tick = (TEMPO_US / 1000.0) / TPQN

    def ticks(ms: float) -> int:
        return ms_to_ticks(ms, ms_per_tick)

    hold_ticks = ticks(hold_ms)
    gap_ticks = ticks(gap_ms)
    lead_ticks = ticks(lead_in_ms)
    pause_ticks = ticks(pause_ms)
    setup_ticks = ticks(sysex_setup_ms)
    silent_ticks = ticks(silent_ms)
    noise_ticks = ticks(noise_ms)
    tail_ticks = ticks(2000.0)

    voices = build_voices()
    sine_syx = build_voice_sysex(voices[0])
    silent_syx = build_voice_sysex(voices[5])
    noise_syx = build_voice_sysex(voices[4])

    track = tempo_track()

    # --- SECTION 1: Stepped sine (SINE LVL99) ---
    track.extend(varlen(lead_ticks - setup_ticks) + midi_sysex_event(sine_syx))
    first_note = True
    for note in range(start_note, end_note + 1):
        delta = setup_ticks if first_note else gap_ticks
        first_note = False
        track.extend(varlen(delta) + note_event(note, velocity))
        track.extend(varlen(hold_ticks) + note_off_event(note))

    # --- SECTION 2: Active analog noise floor (SILENT FLR) ---
    # Send the voice dump partway through the pause, then leave a settle
    # window before the held note so the edit buffer is ready.
    track.extend(varlen(pause_ticks - setup_ticks) + midi_sysex_event(silent_syx))
    track.extend(varlen(setup_ticks) + note_event(60, velocity))
    track.extend(varlen(silent_ticks) + note_off_event(60))

    # --- SECTION 3: Inharmonic-FM noise (NOISE FM) ---
    # Ending on the audible burst is a clear cue that the take is not over
    # during the silent-floor section.
    track.extend(varlen(pause_ticks - setup_ticks) + midi_sysex_event(noise_syx))
    track.extend(varlen(setup_ticks) + note_event(60, velocity))
    track.extend(varlen(noise_ticks) + note_off_event(60))

    track.extend(varlen(tail_ticks))
    write_midi(filename, track)

    num_notes = end_note - start_note + 1
    stepped_end_ms = (
        lead_in_ms + num_notes * hold_ms + (num_notes - 1) * gap_ms
    )
    silent_start_ms = stepped_end_ms + pause_ms
    silent_end_ms = silent_start_ms + silent_ms
    noise_start_ms = silent_end_ms + pause_ms
    noise_end_ms = noise_start_ms + noise_ms
    total_sec = (noise_end_ms + 2000.0) / 1000.0

    print(f"Saved {filename} ({total_sec:.1f}s total, embedded SysEx):")
    print(f"  {0.0:.1f}s - {lead_in_ms / 1000:.1f}s   : Lead-in silence")
    print(
        f"  {lead_in_ms / 1000:.1f}s - {stepped_end_ms / 1000:.1f}s  : "
        f"SINE LVL99 notes {start_note}..{end_note}"
    )
    print(
        f"  {silent_start_ms / 1000:.1f}s - {silent_end_ms / 1000:.1f}s : "
        "SILENT FLR (analog noise floor)"
    )
    print(
        f"  {noise_start_ms / 1000:.1f}s - {noise_end_ms / 1000:.1f}s : "
        "NOISE FM (inharmonic burst)"
    )
    print(
        f"  Voice dumps are sent {sysex_setup_ms:.0f}ms before each section."
    )


def build_sine_sweep_midi(
    filename: str | os.PathLike[str] = "dx7_sine_sweep.mid",
    start_note: int = 12,
    end_note: int = 127,
    hold_ms: float = 400,
    gap_ms: float = 100,
    lead_in_ms: float = 1000,
    velocity: int = 100,
) -> None:
    """Write the manual-fallback stepped-sine file (no embedded SysEx)."""
    ms_per_tick = (TEMPO_US / 1000.0) / TPQN
    hold_ticks = ms_to_ticks(hold_ms, ms_per_tick)
    gap_ticks = ms_to_ticks(gap_ms, ms_per_tick)
    lead_ticks = ms_to_ticks(lead_in_ms, ms_per_tick)

    track = tempo_track()
    first_note = True
    for note in range(start_note, end_note + 1):
        delta = lead_ticks if first_note else gap_ticks
        first_note = False
        track.extend(varlen(delta) + note_event(note, velocity))
        track.extend(varlen(hold_ticks) + note_off_event(note))
    track.extend(varlen(ms_to_ticks(2000.0, ms_per_tick)))
    write_midi(filename, track)
    print(f"Saved {filename} (manual fallback, load sine_lvl99.syx first)")


def build_hold_midi(
    filename: str | os.PathLike[str],
    voice_name: str,
    hold_ms: float = 5000,
    lead_in_ms: float = 1000,
    note: int = 60,
    velocity: int = 100,
) -> None:
    """Write a manual-fallback single-note hold file (no embedded SysEx)."""
    ms_per_tick = (TEMPO_US / 1000.0) / TPQN
    lead_ticks = ms_to_ticks(lead_in_ms, ms_per_tick)
    hold_ticks = ms_to_ticks(hold_ms, ms_per_tick)

    track = tempo_track()
    track.extend(varlen(lead_ticks) + note_event(note, velocity))
    track.extend(varlen(hold_ticks) + note_off_event(note))
    track.extend(varlen(ms_to_ticks(2000.0, ms_per_tick)))
    write_midi(filename, track)
    print(f"Saved {filename} (manual fallback, load {voice_name} first)")


def build_fallback_midis() -> None:
    build_sine_sweep_midi()
    build_hold_midi("dx7_silent_hold.mid", "silent_flr.syx")
    build_hold_midi("dx7_noise_burst.mid", "noise_fm.syx")


if __name__ == "__main__":
    build_full_test_midi()
    build_fallback_midis()
