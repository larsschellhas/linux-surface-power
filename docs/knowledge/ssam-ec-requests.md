# How the SSAM EC answers requests for something that is not there

07.12.2026. Measured on the Surface Book 3 15" (SKU `Surface_Book_3_1899`) only, with read requests through the SSAM debug device
(`/dev/surface/aggregator`). Raw files: `raw/arbeitsordner/ssam-dptf-lesen.log` (battery, 14.11.2026, kernel 7.2) and
`raw/arbeitsordner/e1-fan-test/` (fan, 07.12.2026, 7.3.6-1-surface).

## A missing instance does not behave the same for every command
- **Battery (TC `0x02`), instance 2:** `0x0b`, `0x0c`, `0x0d`, `0x0f` and `0x53` are answered at once with the four bytes `0x80000000`
  [M, 14.11.2026].
- **Fan (TC `0x05`), speed request `0x01`, instances that do not exist** (SAM 2 and 3, KIP 3 and 4, twice each): **no answer**; every
  request ends with `ETIMEDOUT` after 3.0 s. The existing fans (SAM 1, KIP 1 and 2) answer in 2–4 ms, also right after a timeout, and the
  kernel log stays empty [M, 07.12.2026].

So a node for a fan that does not exist gives a `fan1_input` that costs 3 s per read [M for this EC; H for other devices].

## What one unanswered request costs the others
- The request times out after 3 s and at most three requests are pending on the controller (`SSH_RTL_REQUEST_TIMEOUT`,
  `SSH_RTL_MAX_PENDING`, `drivers/platform/surface/aggregator/ssh_request_layer.c`) [C].
- `surface_fan` sends the request once per read, without retry; the hwmon core holds a per-device lock around the read, so one fan device
  keeps at most one request pending, however many programs read it [C, `drivers/hwmon/hwmon.c`, pdx86/for-next `651456dcd86b`].

## Without an adapter
- The adapter rating (`0x0f`, instance 1) reads 0, not `0x80000000` [M, 01. and 07.12.2026].
