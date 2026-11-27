# DX7 Analog Output Stage Characterization & Modeling

A methodology and companion toolkit for capturing, analyzing, and modeling the analog tail of Yamaha DX7 synthesizers (including the original **DX7 Mark I**, **DX7S** and **DX7II**), and comparing hardware measurements against software FM emulators.

## Overview

The analog output stage of a DX7 (its DAC sample-and-hold circuitry, analog reconstruction low-pass filter, and output buffer amplifiers) adds a distinct high-frequency roll-off and noise profile to the raw digital FM synthesis engine.

To measure this stage accurately without tapping internal PCB traces, this workflow generates known excitation signals using the synthesizer's own internal FM operators and captures the output at **96 kHz**. Recording at 96 kHz prevents your audio interface's anti-aliasing filter from interfering with the audible band, allowing you to cleanly observe the synthesizer's filter knee and ultrasonic attenuation up to its internal Nyquist limit (~24.5 kHz).

---

## Available Test Patches

The calibration SysEx bank (`dx7_calibration_bank.syx`) contains six diagnostic patches designed to isolate specific linear and nonlinear behaviors of the DAC and analog filter:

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

## Recording a Real DX7

A short checklist for anyone with access to hardware. Follow it exactly so your captures are comparable with the simulators and with other contributors.

**1. Prepare the synthesizer**
* Warm the unit up for ~10 minutes so the analog stage is stable.
* Set the volume knob to maximum (or a marked position) and leave it there for every take, adjust level only at the interface.
* **DX7II:** select **Single** voice mode, disable **Dual/Split**, and center **Pan**.
* **DX7 Mark I:** use the single-operator patches from the bank as-is to avoid internal digital summing overflow.

**2. Prepare the interface**
* Sample rate **96 kHz**, bit depth **24-bit**, save as `.wav` or `.flac` (lossless).
* Use a **line input**, not the Hi-Z/instrument input.
* Record one channel for the standard capture. Record both Left and Right only if you want to inspect channel-to-channel tolerances.
* Disable every form of processing: high-pass filter, limiter, compressor, gate, EQ, noise reduction, and any effects on the DX7 itself (record dry).

**3. Set the level**
* Play the first, loudest note (`SINE LVL99`) and raise the interface gain until its peaks reach about **-6 dBFS** (never clip, the instant-gate onsets can overshoot).
* Set gain **once** and do not touch it again during the take. The quieter patches, the noise burst, and the silent-floor section must all be recorded at this same setting so their relative levels stay meaningful.

**4. Record**
* Play `dx7_full_test_suite.mid` from start to finish in a single continuous pass; the stepped sines, the 5 s noise burst, and the 5 s silent-floor hold are all captured in that one take.

**5. Submit**
* Submit the raw file as `.wav` or `.flac`. Do not normalize, edit, gate, or denoise it. All normalization and analysis happen downstream.

#### THD validity
THD is only plotted while it is meaningful. A point is omitted (set to `NaN`) when the fundamental has fallen more than `--thd-min-level-db` (default `40`) below the passband reference estimated below `--thd-ref-max-hz` (default `2000`), or when its harmonics no longer fit below `--thd-nyquist` (default `24548`, the DX7's native Nyquist). This suppresses the noise-dominated ratio that appears once the output filter has cut the carrier, and the aliased "harmonics" that VDX7/msfa render above their native band.

The analyzer script ends with `plt.show()`. On a headless machine set `MPLBACKEND=Agg` to write the PNG without opening a window.

