# Knowledge base

Established facts and known traps that are easy to get wrong, each with its evidence marker and source. Working rules (how to work, what needs
the maintainer's yes) are in `CLAUDE.md`; facts are here, so that they are versioned with the documentation and reach every reader, not only
an assistant. Started 24.11.2026.

| Topic | Established findings | Evidence and technical reference |
|---|---|---|
| Package power and MMIO | [RAPL power limits](rapl-power-limits.md) | [SB3 root cause](../research/01-sb3-root-cause.md), [Pro 10 battery and timing](../research/13-pro10-battery-and-timing.md), [MMIO evidence](../research/15-mmio-evidence.md) |
| SMF blobs and controllers | [Individual blobs](../devices/blobs/README.md), [blob format](../specs/blob-format.md), [engine](../specs/engine.md), [PID](../specs/controller.md) | [SMF architecture](../research/03-smf-architecture.md), [device survey](../research/04-smf-device-survey.md), [newer blobs](../research/09-newer-blobs.md) |
| Inputs and outputs | [How to trace a channel](smf-channels.md), [SSAM request behaviour](ssam-ec-requests.md), [corpus channel index](../devices/channels.md), [input adapters](../specs/inputs.md), [output adapters](../specs/outputs.md), [deviations](../specs/deviations.md) | [Linux interfaces](../research/05-linux-interfaces.md), [thermal outputs](../research/10-outputs.md), [fan and charging](../research/11-fan-charging.md), [remaining outputs](../research/12-remaining-outputs.md), [SB3 battery client](../research/16-sb3-battery-client.md) |
| dGPU | [SB3 clock caps](sb3-dgpu-clock.md), [stand-in service](../specs/dgpu-standin-service.md) | [Laptop Studio 1 and 2](../research/14-laptop-studio-dgpu.md) |
| Naming | [Laptop Go versus Surface Go](device-names.md) | [ACPI dumps](https://github.com/linux-surface/acpidumps) |
| Hardware and test practice | [Module signing](module-signing.md), [SB3 test practice](sb3-test-practice.md), [SB3 detach](sb3-detach-and-base.md), [SB3 sleep and hibernation](sb3-sleep-and-hibernation.md) | [Windows measurements](../research/02-windows-measurements-sb3.md), [closed-loop simulation](../research/07-closed-loop-simulation.md), [SB3 field tests](../research/08-field-tests-sb3.md), [safety simulation results](../research/17-safety-simulation-results.md) |

Rules for this folder:
- Every statement carries [C] (driver code, kernel or other source), [M] (measured, with device and date) or [H]; a source is named.
- A fact found on one device is stated for that device only. Nothing here is transferred to another device without its own evidence.
- When a fact changes (new measurement, correction), it is changed here in the same commit as the spec or plan it touches.
