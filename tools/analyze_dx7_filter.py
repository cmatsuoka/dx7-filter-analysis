#!/usr/bin/env python3
"""Analyze DX7 test-suite audio captures and compare them.

Reads full test-suite recordings containing a stepped sine sweep, a noise burst,
and a silent noise-floor hold. Measures the analog output filter's frequency
response and harmonic distortion for every supplied capture, overlays all of
them on one plot, and exports a minimum-phase impulse response WAV.
"""

import argparse
import os
import pathlib
import warnings
from typing import TypedDict

import matplotlib.pyplot as plt
import numpy as np
import soundfile as sf
from numpy.typing import NDArray
from scipy.fft import irfft, next_fast_len, rfft, rfftfreq
from scipy.signal import hilbert, windows

FloatArray = NDArray[np.float64]


class SuiteResult(TypedDict):
    sr: int
    freqs: FloatArray
    mags_db: FloatArray
    thd_db: FloatArray
    noise_freqs: FloatArray
    noise_db: FloatArray
    silent_freqs: FloatArray
    silent_db: FloatArray


def load_mono_audio(
    path: str | os.PathLike[str], channel: int = 0
) -> tuple[int, FloatArray]:
    """Load FLAC or WAV (16/24/32-bit) cleanly as float64 mono."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Audio file not found: {path}")
    try:
        data, sr = sf.read(path, dtype="float64", always_2d=True)
    except RuntimeError as exc:
        raise ValueError(f"Could not read audio file {path!r}: {exc}") from exc
    if data.size == 0:
        raise ValueError(f"Audio file is empty: {path}")
    if not 0 <= channel < data.shape[1]:
        raise IndexError(
            f"channel {channel} out of range for {data.shape[1]}-channel file {path}"
        )
    return sr, data[:, channel]


def align_to_first_note(audio: FloatArray, threshold_db: float = -45.0) -> FloatArray:
    """Trim leading silence right up to the first stepped-sine burst."""
    if audio.size == 0:
        raise ValueError("Cannot align empty audio")
    thresh = 10 ** (threshold_db / 20.0)
    above = np.abs(audio) > thresh
    if not np.any(above):
        raise ValueError(
            f"No sample exceeds {threshold_db:g} dBFS; cannot locate first note"
        )
    idx = int(np.argmax(above))
    return audio[idx:]


def slice_suite_sections(
    audio: FloatArray,
    sr: int,
    num_notes: int = 116,
    hold_ms: float = 400,
    gap_ms: float = 100,
    pause_after_sines_s: float = 1.0,
    noise_s: float = 5.0,
    pause_after_silent_s: float = 1.0,
    silent_s: float = 5.0,
    edge_trim_s: float = 0.25,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Slice stepped-sine, noise, and silent-floor regions from an aligned suite."""
    if audio.size == 0:
        raise ValueError("Cannot slice an empty audio capture")
    if sr <= 0:
        raise ValueError(f"sr must be positive, got {sr}")
    if num_notes <= 0:
        raise ValueError(f"num_notes must be positive, got {num_notes}")
    if hold_ms < 0 or gap_ms < 0:
        raise ValueError(
            f"hold_ms and gap_ms must be non-negative, got {hold_ms} and {gap_ms}"
        )
    if hold_ms + gap_ms <= 0:
        raise ValueError("hold_ms + gap_ms must be positive")
    if pause_after_sines_s < 0 or pause_after_silent_s < 0:
        raise ValueError(
            "pauses must be non-negative, got "
            f"{pause_after_sines_s} and {pause_after_silent_s}"
        )
    if noise_s < 0 or silent_s < 0:
        raise ValueError(
            f"noise_s and silent_s must be non-negative, got {noise_s} and {silent_s}"
        )
    if edge_trim_s < 0:
        raise ValueError(f"edge_trim_s must be non-negative, got {edge_trim_s}")

    # Section order is stepped sine, silent floor, then the audible noise
    # burst.  Ending on the burst makes it obvious that the silent-floor
    # section is not the end of the take.
    sines_end_s = (num_notes * hold_ms + (num_notes - 1) * gap_ms) / 1000.0
    silent_start_s = sines_end_s + pause_after_sines_s
    silent_end_s = silent_start_s + silent_s
    noise_start_s = silent_end_s + pause_after_silent_s
    noise_end_s = noise_start_s + noise_s

    sines_seg = audio[: round(sines_end_s * sr)]
    noise_seg = audio[
        round((noise_start_s + edge_trim_s) * sr) : round(
            (noise_end_s - edge_trim_s) * sr
        )
    ]
    silent_seg = audio[
        round((silent_start_s + edge_trim_s) * sr) : round(
            (silent_end_s - edge_trim_s) * sr
        )
    ]
    # Captures recorded with the pre-2026 section order (noise before
    # silent floor) slice cleanly but produce swapped measurements with no
    # error.  The silent floor is always the quieter of the two segments;
    # a warning is much cheaper than a subtle mis-analysis.
    if noise_seg.size and silent_seg.size:
        noise_rms = float(np.sqrt(np.mean(noise_seg**2)))
        silent_rms = float(np.sqrt(np.mean(silent_seg**2)))
        if silent_rms > noise_rms:
            warnings.warn(
                "the silent-floor segment is louder than the noise-burst "
                "segment; the capture may use a legacy section order "
                "(noise before silent floor) or have swapped sections",
                stacklevel=2,
            )
    return sines_seg, noise_seg, silent_seg


def analyze_stepped_sine_segment(
    sines_audio: FloatArray,
    sr: int,
    start_note: int = 12,
    end_note: int = 127,
    transpose: int = 0,
    hold_ms: float = 400,
    gap_ms: float = 100,
    carrier_ratio: float = 2.0,
    thd_min_level_db: float = 40.0,
    thd_ref_max_hz: float = 2000.0,
    thd_nyquist: float = 24548.0,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Extract fundamental magnitude (dB) and 2nd-5th harmonic THD (dBc) per note.

    THD is only meaningful while the fundamental is well above the noise floor
    and its harmonics still fit below the source's Nyquist frequency.  Notes
    whose fundamental has been attenuated by more than ``thd_min_level_db``
    below the passband level, or whose 2nd harmonic exceeds ``thd_nyquist``,
    are reported as NaN so they are omitted from plots instead of showing a
    noise-dominated ratio (e.g. the VDX7 spike just under 24.5 kHz).
    """
    if sr <= 0:
        raise ValueError(f"sr must be positive, got {sr}")
    if carrier_ratio <= 0:
        raise ValueError(f"carrier_ratio must be positive, got {carrier_ratio}")
    if thd_min_level_db < 0:
        raise ValueError(
            f"thd_min_level_db must be non-negative, got {thd_min_level_db}"
        )
    if thd_ref_max_hz <= 0:
        raise ValueError(f"thd_ref_max_hz must be positive, got {thd_ref_max_hz}")
    if not 0 <= start_note <= 127:
        raise ValueError(f"start_note must be in [0, 127], got {start_note}")
    if not 0 <= end_note <= 127:
        raise ValueError(f"end_note must be in [0, 127], got {end_note}")
    if start_note > end_note:
        raise ValueError(
            f"start_note ({start_note}) must not exceed end_note ({end_note})"
        )
    if hold_ms < 0 or gap_ms < 0:
        raise ValueError(
            f"hold_ms and gap_ms must be non-negative, got {hold_ms} and {gap_ms}"
        )
    if sines_audio.size == 0:
        raise ValueError("Cannot analyze an empty stepped-sine segment")

    step_samples = round((hold_ms + gap_ms) / 1000.0 * sr)
    # Analyse the steady part of each note: skip the onset transient (5% of
    # the hold) and use the remaining 90%.  At the default 400 ms hold this
    # is a ~360 ms window, whose ~2.8 Hz main lobe is narrow enough to place
    # the lowest notes (MIDI 12 is ~16 Hz) on the correct spectral peak.
    offset_samples = round(0.05 * hold_ms / 1000.0 * sr)
    win_samples = round(0.90 * hold_ms / 1000.0 * sr)
    if step_samples <= 0 or win_samples <= 1:
        raise ValueError(
            "hold_ms/gap_ms and sample rate produce an empty analysis window"
        )
    # Zero-pad so the peak location is interpolated rather than snapped to a
    # coarse bin; the underlying resolution is still set by win_samples.
    nfft = next_fast_len(win_samples * 4)
    win = windows.blackmanharris(win_samples)
    win_norm = np.sum(win) / 2.0

    # A harmonic is only a real, unaliased component if it lies below both the
    # analysis Nyquist and the source's native Nyquist.
    band_limit = sr / 2.0
    if thd_nyquist > 0:
        band_limit = min(band_limit, thd_nyquist)

    freqs: list[float] = []
    mags_db: list[float] = []
    thd_db: list[float] = []

    for i, note in enumerate(range(start_note, end_note + 1)):
        start = i * step_samples + offset_samples
        end = start + win_samples
        if end > len(sines_audio):
            break

        seg = sines_audio[start:end] * win
        spec = np.abs(rfft(seg, n=nfft)) / win_norm
        fft_freqs = rfftfreq(nfft, 1.0 / sr)

        expected_f = 440.0 * (2.0 ** ((note + transpose - 69) / 12.0)) * carrier_ratio
        if expected_f >= sr / 2.0 - 200:
            break

        # Find the fundamental within +/- 3% of the expected frequency, but
        # never narrower than a couple of main-lobe widths: below ~65 Hz a
        # 3% span is smaller than the window's own resolution.
        tol = max(expected_f * 0.03, 2.0 * sr / win_samples)
        mask = (fft_freqs >= expected_f - tol) & (fft_freqs <= expected_f + tol)
        if not np.any(mask):
            continue
        f_idx = int(np.where(mask)[0][np.argmax(spec[mask])])
        f0_amp = float(spec[f_idx])
        # Parabolic interpolation of the (zero-padded) peak for a continuous
        # frequency estimate instead of a bin-quantised one.
        if 0 < f_idx < len(spec) - 1:
            y0, y1, y2 = np.log(np.maximum(spec[f_idx - 1 : f_idx + 2], 1e-30))
            denom = y0 - 2.0 * y1 + y2
            delta = 0.5 * (y0 - y2) / denom if denom != 0.0 else 0.0
        else:
            delta = 0.0
        bin_width = float(fft_freqs[1] - fft_freqs[0])
        f0_freq = float(fft_freqs[f_idx]) + delta * bin_width
        # Keep the x-axis strictly increasing; fall back to the nominal note
        # frequency if interpolation lands on or below the previous note.
        if freqs and f0_freq <= freqs[-1]:
            f0_freq = expected_f
        if freqs and f0_freq <= freqs[-1]:
            continue

        # Measure 2nd through 5th harmonic power for THD, using only harmonics
        # that are still below the source's Nyquist limit.
        harm_power = 0.0
        harmonics_used = 0
        for h in range(2, 6):
            hf = f0_freq * h
            if hf < band_limit:
                hmask = (fft_freqs >= hf * 0.98) & (fft_freqs <= hf * 1.02)
                if np.any(hmask):
                    harm_power += float(np.max(spec[hmask])) ** 2
                    harmonics_used += 1

        freqs.append(f0_freq)
        mags_db.append(20 * np.log10(max(f0_amp, 1e-12)))
        if harmonics_used == 0:
            thd_db.append(np.nan)
        else:
            thd_db.append(
                20 * np.log10(max(np.sqrt(harm_power) / max(f0_amp, 1e-12), 1e-12))
            )

    if not freqs:
        raise ValueError(
            "No notes could be analyzed from the stepped-sine segment "
            "(audio too short or notes out of range)"
        )

    freqs_a = np.asarray(freqs, dtype=np.float64)
    mags_a = np.asarray(mags_db, dtype=np.float64)
    thd_a = np.asarray(thd_db, dtype=np.float64)

    # Gate THD where the fundamental has fallen too far below the passband:
    # there the harmonic/fundamental ratio is dominated by noise and filter
    # rolloff rather than distortion.
    ref_mask = freqs_a <= thd_ref_max_hz
    ref_db = float(np.median(mags_a[ref_mask] if np.any(ref_mask) else mags_a))
    thd_a[mags_a < ref_db - thd_min_level_db] = np.nan

    return freqs_a, mags_a, thd_a


def fractional_octave_smooth(
    freqs: FloatArray, db_vals: FloatArray, fraction: float = 12.0
) -> FloatArray:
    """Apply 1/N-octave Gaussian-weighted smoothing in log-frequency space."""
    if fraction <= 0:
        raise ValueError(f"fraction must be positive, got {fraction}")
    smoothed = np.array(db_vals, dtype=np.float64, copy=True)
    valid = freqs > 0
    log_f = np.log2(freqs[valid])
    vals = db_vals[valid]
    sigma = (1.0 / fraction) / 2.355  # FWHM = 1/fraction octave

    out = np.empty_like(vals)
    for i, lf in enumerate(log_f):
        # Limit window to +/- 3 sigma for fast execution
        lo = np.searchsorted(log_f, lf - 3 * sigma)
        hi = np.searchsorted(log_f, lf + 3 * sigma)
        w = np.exp(-0.5 * ((log_f[lo:hi] - lf) / sigma) ** 2)
        out[i] = np.sum(w * vals[lo:hi]) / np.sum(w)

    smoothed[valid] = out
    return smoothed


def analyze_noise_segment(
    seg_audio: FloatArray,
    sr: int,
    nfft: int = 16384,
    smooth_fraction: float = 12.0,
) -> tuple[FloatArray, FloatArray]:
    """Compute Welch-averaged & fraction-octave smoothed power spectrum (dBFS)."""
    if sr <= 0:
        raise ValueError(f"sr must be positive, got {sr}")
    if nfft <= 0:
        raise ValueError(f"nfft must be positive, got {nfft}")
    if seg_audio.size == 0:
        raise ValueError("Cannot analyze an empty noise/silence segment")

    if seg_audio.size < nfft:
        nfft = 1 << int(np.floor(np.log2(seg_audio.size)))
        if nfft < 256:
            raise ValueError(
                f"Segment has only {seg_audio.size} samples; too short for analysis"
            )

    hop = nfft // 2
    win = windows.hann(nfft)
    win_norm = np.sum(win) / 2.0
    psd = np.zeros(nfft // 2 + 1)
    count = 0

    for start in range(0, len(seg_audio) - nfft + 1, hop):
        frame = seg_audio[start : start + nfft] * win
        psd += (np.abs(rfft(frame)) / win_norm) ** 2
        count += 1

    if count == 0:
        raise ValueError("No analysis frames produced for the noise/silence segment")
    psd /= count
    freqs = np.asarray(rfftfreq(nfft, 1.0 / sr), dtype=np.float64)
    db_spec = np.asarray(10 * np.log10(np.maximum(psd, 1e-24)), dtype=np.float64)

    if smooth_fraction:
        db_spec = fractional_octave_smooth(freqs, db_spec, fraction=smooth_fraction)

    return freqs, db_spec


def generate_min_phase_ir(
    freqs: FloatArray,
    mags_db: FloatArray,
    sr: int = 96000,
    ir_len: int = 4096,
    out_wav: str | os.PathLike[str] = "dx7_hardware_filter_ir.wav",
) -> FloatArray:
    """Export a 96 kHz 32-bit float minimum-phase impulse response WAV."""
    freqs = np.asarray(freqs, dtype=np.float64)
    mags_db = np.asarray(mags_db, dtype=np.float64)
    if freqs.size == 0:
        raise ValueError("Cannot build an IR from an empty frequency response")
    if freqs.shape != mags_db.shape:
        raise ValueError(
            f"freqs and mags_db must have equal shape, got {freqs.shape} "
            f"and {mags_db.shape}"
        )
    if freqs.size > 1 and np.any(np.diff(freqs) <= 0):
        raise ValueError("freqs must be strictly increasing")
    if sr <= 0 or ir_len <= 0:
        raise ValueError(f"sr and ir_len must be positive, got {sr} and {ir_len}")

    nfft = ir_len * 4
    grid_freqs = rfftfreq(nfft, 1.0 / sr)

    ref_db = np.interp(1000.0, freqs, mags_db)
    norm_db = mags_db - ref_db

    interp_db = np.interp(grid_freqs, freqs, norm_db, left=norm_db[0], right=-90.0)
    mag_linear = 10 ** (interp_db / 20.0)

    # Minimum-phase reconstruction via Hilbert transform
    log_mag = np.log(np.maximum(mag_linear, 1e-10))
    full_log_mag = np.concatenate([log_mag, log_mag[-2:0:-1]])
    min_phase = -np.imag(hilbert(full_log_mag))[: len(log_mag)]

    H = mag_linear * np.exp(1j * min_phase)
    ir = irfft(H, n=nfft)[:ir_len]

    # Smooth fade on the last 10% of the IR to prevent truncation ringing
    fade_len = ir_len // 10
    if fade_len > 0:
        ir[-fade_len:] *= np.linspace(1.0, 0.0, fade_len)

    peak = float(np.max(np.abs(ir)))
    if peak == 0.0:
        raise ValueError("Cannot normalize a silent IR (all samples are zero)")
    ir = ir / peak * (10 ** (-1.0 / 20.0))
    sf.write(out_wav, ir.astype(np.float32), sr, subtype="FLOAT")
    print(f"Exported minimum-phase IR: {out_wav} ({ir_len} samples @ {sr} Hz)")
    return ir


def process_full_suite(
    suite_path: str | os.PathLike[str],
    transpose: int = 0,
    channel: int = 0,
    carrier_ratio: float = 2.0,
    thd_min_level_db: float = 40.0,
    thd_ref_max_hz: float = 2000.0,
    thd_nyquist: float = 24548.0,
) -> SuiteResult:
    """Extract stepped-sine curve, THD, noise slope, and noise floor from one file."""
    sr, raw = load_mono_audio(suite_path, channel=channel)
    aligned = align_to_first_note(raw)
    sines_seg, noise_seg, silent_seg = slice_suite_sections(aligned, sr)

    f, m, t = analyze_stepped_sine_segment(
        sines_seg,
        sr,
        transpose=transpose,
        carrier_ratio=carrier_ratio,
        thd_min_level_db=thd_min_level_db,
        thd_ref_max_hz=thd_ref_max_hz,
        thd_nyquist=thd_nyquist,
    )
    nf, nm = analyze_noise_segment(noise_seg, sr)
    sf_freqs, sf_mag = analyze_noise_segment(silent_seg, sr)

    return {
        "sr": sr,
        "freqs": f,
        "mags_db": m,
        "thd_db": t,
        "noise_freqs": nf,
        "noise_db": nm,
        "silent_freqs": sf_freqs,
        "silent_db": sf_mag,
    }


def merge_suite_with_hi(
    suite_res: SuiteResult,
    hi_suite_path: str | os.PathLike[str] | None = None,
    channel: int = 0,
    carrier_ratio: float = 2.0,
    thd_min_level_db: float = 40.0,
    thd_ref_max_hz: float = 2000.0,
    thd_nyquist: float = 24548.0,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    f1, m1, t1 = suite_res["freqs"], suite_res["mags_db"], suite_res["thd_db"]
    if hi_suite_path:
        hi_res = process_full_suite(
            hi_suite_path,
            transpose=12,
            channel=channel,
            carrier_ratio=carrier_ratio,
            thd_min_level_db=thd_min_level_db,
            thd_ref_max_hz=thd_ref_max_hz,
            thd_nyquist=thd_nyquist,
        )
        f2, m2, t2 = hi_res["freqs"], hi_res["mags_db"], hi_res["thd_db"]
        keep = f2 > f1[-1] if f1.size else np.ones_like(f2, dtype=bool)
        f = np.concatenate([f1, f2[keep]])
        m = np.concatenate([m1, m2[keep]])
        t = np.concatenate([t1, t2[keep]])
    else:
        f, m, t = f1, m1, t1

    m = m - np.interp(1000.0, f, m)
    return f, m, t


def default_hi_path(
    path: str | os.PathLike[str],
) -> pathlib.Path | None:
    """Return the auto-detected +12 transpose capture for a suite, if present."""
    p = pathlib.Path(path)
    candidate = p.with_name(f"{p.stem}_plus12{p.suffix}")
    return candidate if candidate.is_file() else None


def run_comparison(
    captures: list[str | os.PathLike[str]],
    channel: int = 0,
    carrier_ratio: float = 2.0,
    thd_min_level_db: float = 40.0,
    thd_ref_max_hz: float = 2000.0,
    thd_nyquist: float = 24548.0,
    out_ir_path: str | os.PathLike[str] = "dx7_hardware_filter_ir.wav",
    out_plot_path: str | os.PathLike[str] = "dx7_filter_comparison.png",
) -> None:
    if not captures:
        raise ValueError("At least one capture is required")

    analyses: list[tuple[str, SuiteResult, FloatArray, FloatArray, FloatArray]] = []
    for capture_path in captures:
        base = process_full_suite(
            capture_path,
            transpose=0,
            channel=channel,
            carrier_ratio=carrier_ratio,
            thd_min_level_db=thd_min_level_db,
            thd_ref_max_hz=thd_ref_max_hz,
            thd_nyquist=thd_nyquist,
        )
        f, m, t = merge_suite_with_hi(
            base,
            default_hi_path(capture_path),
            channel=channel,
            carrier_ratio=carrier_ratio,
            thd_min_level_db=thd_min_level_db,
            thd_ref_max_hz=thd_ref_max_hz,
            thd_nyquist=thd_nyquist,
        )
        analyses.append((os.path.basename(os.fspath(capture_path)), base, f, m, t))

    # The impulse response is derived from the first capture.
    _label, first_res, first_f, first_m, _first_t = analyses[0]
    generate_min_phase_ir(
        first_f,
        first_m,
        sr=first_res["sr"],
        out_wav=out_ir_path,
    )

    _fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 8), sharex=True)
    cmap = plt.get_cmap("tab10")

    for i, (label, res, f, m, t) in enumerate(analyses):
        color = cmap(i % 10)
        noise_norm = res["noise_db"] - np.interp(
            1000.0, res["noise_freqs"], res["noise_db"]
        )

        ax1.semilogx(f, m, label=f"{label} (Stepped Sine)", lw=2, color=color)
        ax1.semilogx(
            res["noise_freqs"],
            noise_norm,
            label=f"{label} Inharmonic Noise",
            lw=1.2,
            ls="--",
            alpha=0.65,
            color=color,
        )

        ax2.semilogx(f, t, label=f"{label} THD (2nd-5th)", lw=1.5, color=color)
        ax2.semilogx(
            res["silent_freqs"],
            res["silent_db"],
            label=f"{label} Noise Floor (dBFS)",
            lw=1.2,
            ls=":",
            alpha=0.75,
            color=color,
        )

    ax1.set_ylabel("Magnitude (dB, rel 1 kHz)")
    ax1.set_title("DX7 Analog Output Filter Frequency Response & Distortion")
    ax1.set_ylim(-30, 3)
    ax1.set_xlim(20, 30000)
    ax1.grid(True, which="both", alpha=0.3)
    ax1.legend()

    ax2.set_ylabel("THD (dBc) / Noise Floor (dBFS)")
    ax2.set_xlabel("Frequency (Hz)")
    ax2.set_ylim(-140, -20)
    ax2.grid(True, which="both", alpha=0.3)
    ax2.legend()

    plt.tight_layout()
    plt.savefig(out_plot_path, dpi=150)
    plt.show()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Analyse DX7 test-suite recordings, export a minimum-phase "
            "impulse response, and plot a comparison."
        )
    )
    parser.add_argument(
        "captures",
        nargs="+",
        metavar="CAPTURE",
        help=(
            "one or more suite captures (WAV/FLAC); each is analyzed and "
            "plotted in a distinct color"
        ),
    )
    parser.add_argument(
        "--channel",
        type=int,
        default=0,
        help="channel index to analyse (default: %(default)s)",
    )
    parser.add_argument(
        "--carrier-ratio",
        type=float,
        default=2.0,
        metavar="RATIO",
        help=(
            "carrier coarse ratio used by the sine test patch (default: %(default)s)"
        ),
    )
    parser.add_argument(
        "--thd-min-level-db",
        type=float,
        default=40.0,
        metavar="DB",
        help=(
            "omit THD where the fundamental is more than this many dB below "
            "the passband level (default: %(default)s)"
        ),
    )
    parser.add_argument(
        "--thd-ref-max-hz",
        type=float,
        default=2000.0,
        metavar="HZ",
        help=(
            "upper frequency used to estimate the passband reference level "
            "(default: %(default)s)"
        ),
    )
    parser.add_argument(
        "--thd-nyquist",
        type=float,
        default=24548.0,
        metavar="HZ",
        help=(
            "source Nyquist frequency below which harmonics are considered "
            "unaliased; use 48000 for a 96 kHz engine or <=0 to disable "
            "(default: %(default)s)"
        ),
    )
    parser.add_argument(
        "--out-ir",
        default="dx7_hardware_filter_ir.wav",
        metavar="PATH",
        help="impulse response output (default: %(default)s)",
    )
    parser.add_argument(
        "--out-plot",
        default="dx7_filter_comparison.png",
        metavar="PATH",
        help="comparison plot output (default: %(default)s)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)

    run_comparison(
        captures=args.captures,
        channel=args.channel,
        carrier_ratio=args.carrier_ratio,
        thd_min_level_db=args.thd_min_level_db,
        thd_ref_max_hz=args.thd_ref_max_hz,
        thd_nyquist=args.thd_nyquist,
        out_ir_path=args.out_ir,
        out_plot_path=args.out_plot,
    )


if __name__ == "__main__":
    main()
