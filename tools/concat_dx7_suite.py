#!/usr/bin/env python3
"""Join three separately recorded DX7 fallback takes into one suite capture.

The manual fallback workflow records the stepped sine, silent floor, and
noise burst as three independent takes.  This tool trims each take to its
known content length and inserts the exact pauses expected by
``analyze_dx7_filter.py``, producing a single continuous suite file.

Record each take from the start of its MIDI file, at the same sample rate
and gain, then run:

    concat_dx7_suite.py SINE.wav SILENT.wav NOISE.wav OUT.wav

The silent take has no audio to align to, so it is trimmed using the fixed
lead-in from its MIDI file.
"""

import argparse
import pathlib
import sys

import numpy as np
import soundfile as sf
from numpy.typing import NDArray

try:
    from analyze_dx7_filter import align_to_first_note
except ImportError:  # pragma: no cover - for ``python -m tools...``
    from tools.analyze_dx7_filter import align_to_first_note

FloatArray = NDArray[np.float64]


def read_mono(path: str, channel: int = 0) -> tuple[int, FloatArray]:
    data, sr = sf.read(path, dtype="float64", always_2d=True)
    if data.size == 0:
        raise ValueError(f"Audio file is empty: {path}")
    if not 0 <= channel < data.shape[1]:
        raise IndexError(
            f"channel {channel} out of range for {data.shape[1]}-channel "
            f"file {path}"
        )
    return sr, data[:, channel]


def take_samples(
    audio: FloatArray,
    sr: int,
    start_s: float,
    length_s: float,
    label: str,
) -> FloatArray:
    start = round(start_s * sr)
    length = round(length_s * sr)
    if start + length > audio.size:
        raise ValueError(
            f"{label} take is too short: need {start + length} samples at "
            f"{sr} Hz, got {audio.size}"
        )
    return audio[start : start + length]


def build_suite(
    sine: FloatArray,
    sr: int,
    silent: FloatArray,
    noise: FloatArray,
    *,
    num_notes: int = 116,
    hold_ms: float = 400.0,
    gap_ms: float = 100.0,
    pause_ms: float = 1000.0,
    silent_ms: float = 5000.0,
    noise_ms: float = 5000.0,
    lead_in_ms: float = 1000.0,
    tail_ms: float = 2000.0,
    threshold_db: float = -45.0,
) -> FloatArray:
    sine_s = (num_notes * hold_ms + (num_notes - 1) * gap_ms) / 1000.0
    silent_s = silent_ms / 1000.0
    noise_s = noise_ms / 1000.0
    pause_s = pause_ms / 1000.0

    sine_seg = take_samples(
        align_to_first_note(sine, threshold_db), sr, 0.0, sine_s, "sine"
    )
    silent_seg = take_samples(
        silent, sr, lead_in_ms / 1000.0, silent_s, "silent"
    )
    noise_seg = take_samples(
        align_to_first_note(noise, threshold_db), sr, 0.0, noise_s, "noise"
    )

    pause = np.zeros(round(pause_s * sr), dtype=np.float64)
    tail = np.zeros(round(tail_ms / 1000.0 * sr), dtype=np.float64)
    return np.concatenate(
        [sine_seg, pause, silent_seg, pause, noise_seg, tail]
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Concatenate separate DX7 fallback takes into one suite capture."
        )
    )
    parser.add_argument("sine", metavar="SINE", help="stepped-sine take")
    parser.add_argument("silent", metavar="SILENT", help="silent-floor take")
    parser.add_argument("noise", metavar="NOISE", help="noise-burst take")
    parser.add_argument("out", metavar="OUT", help="output suite file")
    parser.add_argument("--channel", type=int, default=0)
    parser.add_argument("--num-notes", type=int, default=116)
    parser.add_argument("--hold-ms", type=float, default=400.0)
    parser.add_argument("--gap-ms", type=float, default=100.0)
    parser.add_argument("--pause-ms", type=float, default=1000.0)
    parser.add_argument("--silent-ms", type=float, default=5000.0)
    parser.add_argument("--noise-ms", type=float, default=5000.0)
    parser.add_argument("--lead-in-ms", type=float, default=1000.0)
    parser.add_argument("--tail-ms", type=float, default=2000.0)
    parser.add_argument("--threshold-db", type=float, default=-45.0)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    sr_sine, sine = read_mono(args.sine, args.channel)
    sr_silent, silent = read_mono(args.silent, args.channel)
    sr_noise, noise = read_mono(args.noise, args.channel)
    if not sr_sine == sr_silent == sr_noise:
        raise ValueError(
            "All takes must use the same sample rate: "
            f"{sr_sine}, {sr_silent}, {sr_noise}"
        )

    suite = build_suite(
        sine,
        sr_sine,
        silent,
        noise,
        num_notes=args.num_notes,
        hold_ms=args.hold_ms,
        gap_ms=args.gap_ms,
        pause_ms=args.pause_ms,
        silent_ms=args.silent_ms,
        noise_ms=args.noise_ms,
        lead_in_ms=args.lead_in_ms,
        tail_ms=args.tail_ms,
        threshold_db=args.threshold_db,
    )
    suffix = pathlib.Path(args.out).suffix.lower()
    subtype = "PCM_24" if suffix in {".flac", ".fla"} else "FLOAT"
    sf.write(args.out, suite, sr_sine, subtype=subtype)
    print(
        f"Wrote {args.out}: {suite.size} samples at {sr_sine} Hz "
        f"({suite.size / sr_sine:.1f}s)"
    )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, IndexError) as exc:
        print(f"concat_dx7_suite: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
