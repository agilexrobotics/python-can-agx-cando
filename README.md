# python-can-agx-cando

Windows backend for classic CAN and CAN FD using the python-can interface `agx_cando`. The plugin loads the bundled `cando.dll` matching the Python process (x32 or x64).

## Install

From the repository root on Windows:

```powershell
python -m pip install .
```

## Examples

- `python examples/detect_and_loopback.py` lists adapters and checks a classic CAN loopback frame.
- `python examples/single_send_recv.py` uses loopback by default. Use `--physical` only on an isolated bus with a responding peer. It prints the next frame, not a verified response.
- `python examples/concurrent_send_recv_benchmark.py` measures loopback with a Notifier, counting each sequence once. This is not a physical bus throughput measurement.

The adapter index is zero-based. The default is adapter 0, controller 0, 1 Mbit/s, classic CAN, local loopback and echo delivery enabled. Set `local_loopback=False` for the physical bus.

## CAN FD and direct reception

Classic CAN is the default. Both classic CAN and CAN FD allow automatic retransmission after arbitration loss. For an FD adapter, use the rates configured on the bus:

```python
import can

bus = can.Bus(interface="agx_cando", channel=0, fd=True, bitrate=1_000_000,
              data_bitrate=5_000_000, local_loopback=False, receive_own_messages=False)
try:
    msg = bus.recv(timeout=1.0)
    if msg is not None:
        print(msg.is_fd, msg.bitrate_switch, msg.error_state_indicator, msg.data)
finally:
    bus.shutdown()
```

Use `is_fd=True` on outgoing FD messages. `Message.dlc` is a byte count: 0–8, 12, 16, 20, 24, 32, 48 or 64. Other sizes are rejected, not padded. FD mode also accepts classic frames. BRS and ESI are passed through; FD remote frames and error-frame transmission are not supported.

Startup drains stale frames before starting the controller. `recv()` reads from the DLL's internal receive queue without a Python background thread. Frames are returned in DLL order, even if device timestamps go backwards. Message timestamps use host time at readout, not bus arrival time. Stop listeners before shutdown; closing interrupts blocked reads with `CanOperationError`. A successful send does not confirm peer acknowledgement.

### Continuous reception

Both modes keep hardware echoes identifiable. With `receive_own_messages=False`, the plugin discards echoes while reading, not while sending. With it enabled, echoes have `is_rx=False`. For sustained transmission, keep reading even on a send-only adapter: unread frames can fill the DLL's 4096-frame queue, which drops the oldest frames to keep the newest ones and raises a receive-overflow error on the next read. Use one consumer per bus; do not call `bus.recv()` alongside a Notifier.

```python
with can.Bus(interface="agx_cando", channel=0, bitrate=1_000_000,
             local_loopback=False, receive_own_messages=False) as bus:
    notifier = can.Notifier(bus, [print], timeout=0.05)
    try:
        # Run the application here while the Notifier consumes incoming frames.
        input("Press Enter to stop listening... ")
    finally:
        notifier.stop()
```

## Operational limits

- A successful send means submission, not acknowledgement. The backend does not enforce the Python `send(timeout=...)` deadline. Automatic retransmission can deliver queued frames after a peer reconnects. Check freshness before acting on time-sensitive messages.
- Some adapters report persistent RX ESI or misidentify classic frames as FD during mixed traffic. The plugin preserves the reported flags rather than guessing from the payload length.
- CAN error frames are returned as messages. DLL read failures such as error 17 raise `CanOperationError`; they are not ordinary receive timeouts. Check listener errors after recovery.

## Offline tests

```powershell
python -m unittest discover -s tests -t .
```
