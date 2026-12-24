---
name: principle-boundary-discipline
description: "Apply when wiring validation, error handling, or framework adapters. Concentrate guards at system boundaries (CLI, config, network, external APIs, registers, DMA buffers, bus frames); trust internal types and keep business logic in pure functions."
disable-model-invocation: true
---

# Boundary Discipline

Validate, narrow types, and handle errors where data crosses a system boundary (CLI args, config files, external APIs, network). In firmware, a boundary is also a peripheral register, a DMA buffer, a serial, CAN, or fieldbus frame, a sensor sample, and flash contents. Inside, trust the types: no re-validation and no redundant nil checks. Parse raw data into domain types at the boundary, and keep transport and framework types out of the public surface. Business logic lives in pure functions with no framework dependencies. The shell that calls them is thin.

The output stage is a boundary too. Clamp or reject a command once, right before it reaches a PWM, gate driver, or actuator, even when the caller is internal code.

Two tests. Is this data crossing a boundary right now? If not, the validation is redundant. Can this be a pure function the shell just calls? If yes, extract it.
