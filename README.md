# python-can-agx-cando

Local `python-can` plugin backed by `cando.dll`.

## Scope

This plugin exists to provide a Windows `python-can` backend for projects that need to access the target CAN module through `cando.dll`.

## Goals

- Do not patch `python-can`.
- Auto-select `x64` or `x32` DLL based on the running Python process architecture.
- Support Python `3.6+`.

## Interface name

After installation, use:

```python
import can

bus = can.Bus(interface="agx_cando", channel=0, bitrate=1_000_000)
```

## DLL lookup order

The plugin resolves `cando.dll` in this order:

1. package-local `agx_cando/bin/x64/cando.dll` for 64-bit Python
2. package-local `agx_cando/bin/x32/cando.dll` for 32-bit Python

## Install

```powershell
git clone https://github.com/agilexrobotics/python-can-agx-cando.git
cd python-can-agx-cando
pip3 install .
```

Current distribution mode is source-based installation from GitHub or a checked-out local repository.

Non-Windows source installs are blocked during packaging.

## Development

Run the original Python smoke tests (no hardware or test DLL required):

```powershell
python -m unittest discover -s tests -t .
```


Clean build artifacts and Python caches:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\clean-build-cache.ps1
```

## Notes

- This package expects a Windows environment.

## CAN FD and direct reception

Classic CAN is the default. For an FD adapter, use the rates configured on the bus:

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

`channel` selects the adapter index; the plugin uses controller 0. Startup drains stale frames before starting the controller. `recv()` reads directly from the DLL, without a background queue. Use `can.Notifier` for continuous reception. Message timestamps use host time at readout, not bus arrival time. Stop listeners before shutdown; closing interrupts blocked reads with `CanOperationError`. A successful send does not confirm peer acknowledgement.
