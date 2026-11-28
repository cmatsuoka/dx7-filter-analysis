# DX7 Analog Output Stage Characterization & Modeling

A methodology and companion toolkit for capturing, analyzing, and modeling the analog tail of Yamaha DX7 synthesizers (including the original **DX7 Mark I**, **DX7S** and **DX7II**), and comparing hardware measurements against software FM emulators.

## Overview

The analog output stage of a DX7 (its DAC sample-and-hold circuitry, analog reconstruction low-pass filter, and output buffer amplifiers) adds a distinct high-frequency roll-off and noise profile to the raw digital FM synthesis engine.

To measure this stage accurately without tapping internal PCB traces, this workflow generates known excitation signals using the synthesizer's own internal FM operators and captures the output at **96 kHz**. Recording at 96 kHz prevents your audio interface's anti-aliasing filter from interfering with the audible band, allowing you to cleanly observe the synthesizer's filter knee and ultrasonic attenuation up to its internal Nyquist limit (~24.5 kHz).

---

## Available Test Patches

The calibration voices are embedded directly in `dx7_full_test_suite.mid` as
single-voice SysEx dumps, so no patch bank needs to be loaded and no stored
voice is overwritten. The self-contained suite uses three of the six voices
(`SINE LVL99`, `SILENT FLR`, and `NOISE FM`). Those three are also provided
as individual single-voice files for the manual fallback workflow, and the
full set below is available in the bulk bank (`dx7_calibration_bank.syx`).

Loading the bulk `dx7_calibration_bank.syx` as a 32-voice bank will replace
all internal voices; the embedded MIDI and the per-patch single-voice files
avoid that. The six diagnostic patches isolate specific linear and nonlinear
behaviors of the DAC and analog filter:

1. **`SINE LVL99` - Full-Scale Pure Sine**
   * **What it is:** A single, unmodulated sine carrier (Operator 1 in Algorithm 32 at Output Level `99`, coarse ratio `2`) with an instant gate envelope and zero vibrato.
   * **How to use it:** Trigger a chromatic scale across the full MIDI range (`C0` to `G8`); the coarse ratio of `2` shifts every note up one octave, so the same sequence reaches `C1` to `G9` (~25 kHz) in a single pass. Measuring the steady-state peak of each note maps the exact attenuation curve of the analog low-pass filter, which can then be converted into a minimum-phase impulse response.

2. **`SINE LVL85` & `SINE LVL70` - Reduced-Level Pure Sines**
   * **What they are:** Identical single-operator sine patches (also at coarse ratio `2`) with Operator 1 attenuated to Output Levels `85` and `70`.
   * **How to use them:** Run the same chromatic sequence at these lower amplitudes and compare their harmonic distortion and noise profiles against the full-scale pass. This reveals whether the DAC or analog output op-amps introduce level-dependent saturation, crossover distortion, or quantization artifacts.

3. **`LFO SWEEP` - Continuous Frequency Sweep**
   * **What it is:** A fixed-frequency sine carrier (`1000 Hz`) modulated by a slow, wide-range Triangle LFO at maximum pitch modulation depth (`PMD=99`, `PMS=7`).
   * **How to use it:** Hold a single note for several LFO cycles while monitoring a real-time spectrum analyzer or spectrogram. Because LFO pitch modulation avoids the coarse step-quantization noise caused by MIDI pitch bend or pitch envelopes, it provides a smooth, uninterrupted view of the filter's transition band and cutoff knee.

4. **`NOISE FM` - Inharmonic Dense-FM Source**
   * **What it is:** A `TRAIN`-inspired patch (Algorithm 5) with Operator 1 as a self-feedback carrier at a non-integer ratio (`Feedback = 7`) and Operators 2–6 in fixed mode at mutually inharmonic frequencies, all at full output level. The LFO and its tremolo are removed so the source is steady.
   * **How to use it:** Hold a single note for **5 seconds** and average its power spectrum. It is the least periodic broadband stimulus the operators can make without the LFO, and serves as a cross-check on the overall filter slope.
   * **Caveat:** The DX7 OPS has no noise generator, so this is **not true white noise** — it is a deterministic, dense inharmonic FM spectrum. Do not assume a flat source spectrum when interpreting the noise curve.

5. **`SILENT FLR` - Active Analog Noise Floor**
   * **What it is:** A patch with all six operators set to `Output Level = 0`.
   * **How to use it:** Hold a MIDI note for **5 seconds** during recording. Keeping a note gated on ensures the synthesizer's voice channel stays active and any output muting relay remains open while sending zero digital audio, isolating the true analog hiss, power-supply hum, and DAC idle noise floor.

---

## Recording Methods

Use **exactly one** of the two methods for a submission. Do not mix them in
the same capture.

### Method 1: Self-contained MIDI (recommended for convenience)

Use this if your MIDI player and interface forward SysEx messages. Play
`dx7_full_test_suite.mid` from start to finish. The file embeds the three
required voices as single-voice SysEx dumps, which load the DX7 edit buffer
without overwriting any stored patch. Each dump is sent 500 ms before its
section, and the sections run in this order:

1. Stepped sine (`SINE LVL99`)
2. Silent floor (`SILENT FLR`)
3. Inharmonic noise (`NOISE FM`)

Do not load any `.syx` file for this method. If the voice does not change or
the later sections are wrong, your player is probably filtering SysEx; use
Method 2 instead.

### Method 2: Manual per-patch takes (maximum control, no SysEx in the MIDI)

Use this if your player cannot send SysEx, or if you want to load each voice
explicitly. Send each single-voice file to the DX7 with a SysEx librarian or
editor, then record three separate takes, always at the same gain and sample
rate:

| Load this single-voice file | Record this MIDI file |
| --- | --- |
| `sine_lvl99.syx` | `dx7_sine_sweep.mid` |
| `silent_flr.syx` | `dx7_silent_hold.mid` |
| `noise_fm.syx` | `dx7_noise_burst.mid` |

The `.syx` files are single-voice dumps, so they load the edit buffer and do
not overwrite an internal patch. Wait about half a second after loading a
voice before starting playback. When all three takes are recorded, join them
with the exact section timing expected by the analyzer:

```sh
python tools/concat_dx7_suite.py SINE.wav SILENT.wav NOISE.wav suite.wav
```

Analyze `suite.wav` as usual. The helper trims each take to its content and
inserts the required pauses.

To regenerate the test files, run the generators from the repository root
(`dx7_full_test_suite.mid`, the three `.syx` files, and the fallback MIDIs):

```sh
python tools/generate_dx7_test_bank.py && python tools/generate_dx7_test_midi.py
```

---

## Recording a Real DX7

A short checklist for anyone with access to hardware. Follow it exactly so your captures are comparable with the simulators and with other contributors.

**1. Prepare the synthesizer**
* Warm the unit up for ~10 minutes so the analog stage is stable.
* Set the volume knob to maximum (or a marked position) and leave it there for every take, adjust level only at the interface.
* **DX7II:** select **Single** voice mode, disable **Dual/Split**, and center **Pan**.
* Set the DX7's MIDI receive channel to **1**: the test files use channel 1 and SysEx device number 0.
* **DX7 Mark I:** use the single-operator calibration voices as-is to avoid internal digital summing overflow.

**2. Prepare the interface**
* Sample rate **96 kHz**, bit depth **24-bit**, save as `.wav` or `.flac` (lossless).
* Use a **line input**, not the Hi-Z/instrument input.
* Record one channel for the standard capture. Record both Left and Right only if you want to inspect channel-to-channel tolerances.
* Disable every form of processing: high-pass filter, limiter, compressor, gate, EQ, noise reduction, and any effects on the DX7 itself (record dry).

**3. Set the level**
* Play the first, loudest note (`SINE LVL99`) and raise the interface gain until its peaks reach about **-6 dBFS** (never clip, the instant-gate onsets can overshoot).
* Set gain **once** and do not touch it again during the take. The quieter patches, the noise burst, and the silent-floor section must all be recorded at this same setting so their relative levels stay meaningful.

**4. Record**
* Use one of the two recording methods above. Method 1 captures everything in
  a single continuous pass, while Method 2 records three separate files.

**5. Submit**
* Submit the raw suite file as `.wav` or `.flac`. Do not normalize, edit, gate,
  or denoise it. All normalization and analysis happen downstream.


