# Interoperability statement

This page states why this project analyses Microsoft's Surface drivers and what it does with the result. It is a statement of purpose
and practice, not legal advice. It is written against Article 6 of Directive 2009/24/EC and § 69e of the German Copyright Act (UrhG).
Where the project's practice differs from this text, the practice is the bug.

## 1. Purpose

The project is an independently created program: a Linux daemon (`src/surface_power/`) and kernel modules (`kernel/`, GPL-2.0-only).
It has to work together with two things Microsoft ships for Surface devices:

- the **configuration blob** that the device's own firmware stores in an EFI variable and that the daemon reads from that device;
- the **hardware interfaces** that the Windows drivers use to apply the blob's results (model-specific registers, memory-mapped
  registers, embedded-controller requests).

Microsoft publishes no documentation of either. Without the information below, a Linux program cannot read the blob in the way the
device's vendor intends, and cannot set power limits through the same interfaces without guessing at registers of real hardware.

## 2. What is analysed, by whom, and how

- The analysis is done by the maintainer. Tools run on the maintainer's machine; an AI coding assistant helps with reading and
  summarising.
- Sources are the driver and firmware packages that Microsoft offers for download for each Surface model, the blob of the maintainer's
  own Surface Book 3, and measurements on devices of the maintainer and of testers.
- Analysis is by static reading of the binaries (disassembly and decompilation) and by observation of running systems. The results are
  notes and specifications, never a rebuilt program.
- Where a question can be answered from public sources (the Linux kernel, public ACPI dumps, Microsoft's public documentation, tester
  measurements), those sources come first.

## 3. What is taken from the analysis

| Kept and published | Why it is needed for interoperability |
|---|---|
| Blob format: delivery forms, compression, line and parameter layout | Without it the daemon cannot read the device's blob. |
| Meaning of the blob's channels (inputs and outputs), their units and the value ranges the blob uses | Each input needs a Linux source and each output a Linux destination, in the right unit. |
| Target of each output: register or request, bit mask, unit | The daemon must write what Windows writes, and a kernel patch must be provable. |
| Behaviour of the evaluation blocks and controllers as far as the blob's results depend on it | The daemon must compute the result the blob defines; deviations are listed in `docs/specs/deviations.md`. |
| Which outputs have no effect on Linux (for example Windows telemetry only) | It decides what the daemon must not send and what testers need not check. |
| Per-device summaries of the blobs (`docs/devices/`) | Testers and reviewers need them to check that a profile matches a device and that kernel changes are proven per device. |

## 4. What is not taken and not published

- No Microsoft binary, no firmware image, no decompiled source, no raw blob, no part of one (checked by `scripts/check-repo.py`).
- No code structure, function names or variable names from the decompiled code. Specifications describe behaviour, and the Python code
  is written from the specifications, not from the decompiled text.
- No product keys or other machine-specific licence data (`docs/research/raw/` is local only).
- The information is not used to build a program that is substantially similar in its expression to Microsoft's. The daemon is written
  in a different language with a different structure; the kernel modules use Linux kernel interfaces.

## 5. Who gets the information

The documentation is public because the daemon and the kernel patches are public, and because a kernel patch has to name its evidence
to be reviewed. Nothing is given to a third party for any other purpose. The information is not sold and not used for a different
program.
