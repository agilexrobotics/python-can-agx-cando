import can


def main() -> int:
    configs = can.detect_available_configs(interfaces=["agx_cando"])
    print("configs:", configs)
    if not configs:
        print("No devices detected.")
        return 1

    bus = can.Bus(interface="agx_cando", channel=0, bitrate=1_000_000, local_loopback=True)
    try:
        msg = can.Message(arbitration_id=0x456, data=[0xAA, 0xBB, 0xCC, 0xDD], is_extended_id=False)
        bus.send(msg)
        rx = bus.recv(timeout=2.0)
        print("recv:", rx)
        if rx is None or rx.is_error_frame or rx.is_remote_frame:
            return 1
        return 0 if rx.arbitration_id == msg.arbitration_id and rx.data == msg.data else 1
    finally:
        bus.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
