import ctypes
import importlib
import pathlib
import runpy
import sys
import threading
import time
import types
import unittest
from unittest import mock


class FakeCanModule(types.ModuleType):
    def __init__(self):
        super().__init__("can")

        class BusABC:
            def __init__(self, channel=None, can_filters=None, **kwargs):
                del kwargs
                self.channel = channel
                self.channel_info = ""
                self._filters = can_filters
                self._shutdown = False

            def set_filters(self, filters=None):
                self._filters = filters

            def shutdown(self):
                self._shutdown = True

        class CanInitializationError(Exception):
            pass

        class CanOperationError(Exception):
            pass

        class Message:
            def __init__(
                self,
                arbitration_id=0,
                data=None,
                is_extended_id=False,
                is_remote_frame=False,
                is_error_frame=False,
                is_fd=False, bitrate_switch=False, error_state_indicator=False,
                dlc=None,
                channel=None,
                timestamp=None,
            ):
                payload = bytes(data or b"")
                self.arbitration_id = arbitration_id
                self.data = payload
                self.is_extended_id = is_extended_id
                self.is_remote_frame = is_remote_frame
                self.is_error_frame = is_error_frame
                self.is_fd = is_fd
                self.bitrate_switch = bitrate_switch
                self.error_state_indicator = error_state_indicator
                self.is_rx = True
                self.dlc = len(payload) if dlc is None else dlc
                self.channel = channel
                self.timestamp = timestamp

        self.BusABC = BusABC
        self.CanInitializationError = CanInitializationError
        self.CanOperationError = CanOperationError
        self.Message = Message


class FakeCFunc:
    def __init__(self, func):
        self.func = func
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self.func(*args)


class FakeDll:
    def __init__(self, device_count=1):
        self.device_count = device_count
        self.list_handle_value = 0x101
        self.dev_handle_value = 0x202
        self.started_mode = None
        self.sent_frames = []
        self.last_bitrate = None
        self.closed = False
        self.stopped = False
        self.read_frames = []
        self.events = []
        self.freed = False
        self.list_freed = False

        self.cando_list_malloc = FakeCFunc(self._cando_list_malloc)
        self.cando_list_free = FakeCFunc(self._cando_list_free)
        self.cando_list_scan = FakeCFunc(self._cando_list_scan)
        self.cando_list_num = FakeCFunc(self._cando_list_num)
        self.cando_malloc = FakeCFunc(self._cando_malloc)
        self.cando_free = FakeCFunc(self._cando_free)
        self.cando_open = FakeCFunc(self._cando_open)
        self.cando_close = FakeCFunc(self._cando_close)
        self.cando_channel_set_bitrate = FakeCFunc(self._cando_channel_set_bitrate)
        self.cando_start = FakeCFunc(self._cando_start)
        self.cando_stop = FakeCFunc(self._cando_stop)
        self.cando_frame_send = FakeCFunc(self._cando_frame_send)
        self.cando_frame_read = FakeCFunc(self._cando_frame_read)
        self.cando_frame_read_fd = FakeCFunc(self._cando_frame_read)
        self.cando_dev_last_error = FakeCFunc(lambda handle: 15)
        self.cando_channel_set_dbitrate = FakeCFunc(mock.Mock(return_value=True))
        self.cando_channel_start = FakeCFunc(lambda h, ch, mode: self._cando_start(h, mode))
        self.cando_channel_stop = FakeCFunc(lambda h, ch: self._cando_stop(h))
        self.cando_frame_send_fd = FakeCFunc(mock.Mock(return_value=True))

    def _cando_list_malloc(self, out_ptr):
        out_ptr._obj.value = self.list_handle_value
        return True

    def _cando_list_free(self, handle):
        del handle
        self.list_freed = True
        return True

    def _cando_list_scan(self, handle):
        del handle
        return True

    def _cando_list_num(self, handle, count_ptr):
        del handle
        count_ptr._obj.value = self.device_count
        return True

    def _cando_malloc(self, list_handle, index, out_ptr):
        del list_handle
        if int(index) >= self.device_count:
            return False
        out_ptr._obj.value = self.dev_handle_value
        return True

    def _cando_free(self, handle):
        del handle
        self.freed = True
        return True

    def _cando_open(self, handle):
        del handle
        self.events.append("open")
        return True

    def _cando_close(self, handle):
        del handle
        self.closed = True
        return True

    def _cando_channel_set_bitrate(self, handle, channel, bitrate):
        del handle
        self.events.append("timing")
        self.last_bitrate = (channel, bitrate)
        return True

    def _cando_start(self, handle, mode):
        del handle
        self.events.append("start")
        self.started_mode = int(mode)
        return True

    def _cando_stop(self, handle):
        del handle
        self.events.append("stop")
        self.stopped = True
        return True

    def _cando_frame_send(self, handle, frame_ptr):
        del handle
        frame = frame_ptr._obj
        self.sent_frames.append(
            {
                "echo_id": int(frame.echo_id),
                "can_id": int(frame.can_id),
                "can_dlc": int(frame.can_dlc),
                "channel": int(frame.channel),
                "data": bytes(frame.data[: frame.can_dlc]),
            }
        )
        return True

    def _cando_frame_read(self, handle, frame_ptr, timeout_ms):
        del handle
        if self.started_mode is None and self.events[-1:] != ["drain"]:
            self.events.append("drain")
        if not self.read_frames:
            if int(timeout_ms) > 0:
                time.sleep(min(int(timeout_ms), 5) / 1000.0)
            return False

        next_frame = self.read_frames.pop(0)
        target = frame_ptr._obj
        target.echo_id = next_frame.echo_id
        target.can_id = next_frame.can_id
        target.can_dlc = next_frame.can_dlc
        target.channel = next_frame.channel
        target.flags = next_frame.flags
        target.reserved = next_frame.reserved
        target.timestamp_us = next_frame.timestamp_us
        for idx in range(len(next_frame.data)):
            target.data[idx] = next_frame.data[idx]
        return True


def import_modules():
    for name in list(sys.modules):
        if name == "agx_cando" or name.startswith("agx_cando."):
            sys.modules.pop(name)
    sys.modules["can"] = FakeCanModule()
    package = importlib.import_module("agx_cando")
    bus_mod = importlib.import_module("agx_cando.bus")
    dll_mod = importlib.import_module("agx_cando.dll")
    return package, bus_mod, dll_mod, sys.modules["can"]


def fake_bus(bus_mod, vendor):
    return mock.patch.object(bus_mod, "load_cando_dll", return_value=vendor)


class SmokeTests(unittest.TestCase):
    def tearDown(self):
        sys.modules.pop("can", None)
        for name in list(sys.modules):
            if name == "agx_cando" or name.startswith("agx_cando."):
                sys.modules.pop(name)

    def test_detect_available_configs_reports_each_device(self):
        _, bus_mod, _, _ = import_modules()
        fake_dll = FakeDll(device_count=3)

        with fake_bus(bus_mod, fake_dll):
            configs = bus_mod.AgxCandoBus._detect_available_configs()

        self.assertEqual(
            configs,
            [
                {"interface": "agx_cando", "channel": 0},
                {"interface": "agx_cando", "channel": 1},
                {"interface": "agx_cando", "channel": 2},
            ],
        )

    def test_send_encodes_classic_extended_remote_flags(self):
        _, bus_mod, _, can_mod = import_modules()
        fake_dll = FakeDll(device_count=1)

        with fake_bus(bus_mod, fake_dll):
            bus = bus_mod.AgxCandoBus(channel=0, bitrate=1_000_000, local_loopback=False)
            try:
                message = can_mod.Message(
                    arbitration_id=0x1ABCDE,
                    dlc=3,
                    is_extended_id=True,
                    is_remote_frame=True,
                )
                bus.send(message)
            finally:
                bus.shutdown()

        self.assertEqual(len(fake_dll.sent_frames), 1)
        self.assertEqual(fake_dll.started_mode, bus_mod.CANDO_MODE_NORMAL)
        sent = fake_dll.sent_frames[0]
        self.assertEqual(sent["can_dlc"], 3)
        self.assertEqual(sent["data"], bytes(3))
        self.assertEqual(
            sent["can_id"],
            0x1ABCDE
            | bus_mod.CANDO_ID_EXTENDED
            | bus_mod.CANDO_ID_RTR,
        )

    def test_error_and_short_fd_frames_are_not_sent_as_classic(self):
        _, bus_mod, _, can_mod = import_modules()
        dll = FakeDll()
        with fake_bus(bus_mod, dll):
            bus = bus_mod.AgxCandoBus(bitrate=500_000)
            try:
                self.assertEqual(dll.last_bitrate, (0, 500_000))
                for flag in ("is_error_frame", "is_fd"):
                    msg = can_mod.Message(arbitration_id=1, data=b"abc")
                    setattr(msg, flag, True)
                    with self.assertRaises(can_mod.CanOperationError):
                        bus.send(msg)
                self.assertEqual(dll.sent_frames, [])
            finally:
                bus.shutdown()

    def test_unsupported_device_bitrate_does_not_start(self):
        _, bus_mod, _, can_mod = import_modules()
        dll = FakeDll()
        dll.cando_channel_set_bitrate.func = mock.Mock(return_value=False)
        with fake_bus(bus_mod, dll):
            with self.assertRaisesRegex(can_mod.CanInitializationError, "cando_channel_set_bitrate"):
                bus_mod.AgxCandoBus(bitrate=500_000)
        self.assertNotIn("start", dll.events)
        self.assertTrue(dll.closed and dll.freed and dll.list_freed)

    def test_classic_filters_echo_without_suppressing_hardware_echo(self):
        _, bus_mod, _, can_mod = import_modules()
        fake_dll = FakeDll(device_count=1)

        with fake_bus(bus_mod, fake_dll):
            bus = bus_mod.AgxCandoBus(
                channel=0,
                bitrate=1_000_000,
                local_loopback=True,
                receive_own_messages=False,
            )
            try:
                bus.send(can_mod.Message(arbitration_id=0x123, data=b"\x01", is_extended_id=False))
                self.assertEqual(fake_dll.started_mode, bus_mod.CANDO_MODE_LOOP_BACK)
                self.assertEqual(fake_dll.sent_frames[0]["echo_id"], 0)
                for echo in (0, 0xFFFFFFFF):
                    frame = bus_mod.CandoFrame(echo_id=echo, can_id=0x123, can_dlc=1)
                    frame.data[0] = 1
                    fake_dll.read_frames.append(frame)
                msg, _ = bus._recv_internal(0.1)
                self.assertTrue(msg.is_rx)
                self.assertEqual(bytes(msg.data), b"\x01")
                self.assertEqual(fake_dll.read_frames, [])
            finally:
                bus.shutdown()

    def test_receive_own_messages_true_keeps_loopback_echo_enabled(self):
        _, bus_mod, _, can_mod = import_modules()
        fake_dll = FakeDll(device_count=1)

        with fake_bus(bus_mod, fake_dll):
            bus = bus_mod.AgxCandoBus(
                channel=0,
                bitrate=1_000_000,
                local_loopback=True,
                receive_own_messages=True,
            )
            try:
                bus.send(can_mod.Message(arbitration_id=0x123, data=b"\x01", is_extended_id=False))
            finally:
                bus.shutdown()

        self.assertEqual(fake_dll.started_mode, bus_mod.CANDO_MODE_LOOP_BACK)
        self.assertEqual(fake_dll.sent_frames[0]["echo_id"], 0)

    def test_recv_internal_decodes_frame_bits_into_message(self):
        _, bus_mod, _, _ = import_modules()
        fake_dll = FakeDll(device_count=1)

        with fake_bus(bus_mod, fake_dll):
            bus = bus_mod.AgxCandoBus(channel=0, bitrate=500_000, local_loopback=False)
            try:
                frame = bus_mod.CandoFrame()
                frame.can_id = 0x123 | bus_mod.CANDO_ID_EXTENDED | bus_mod.CANDO_ID_RTR
                frame.can_dlc = 2
                frame.data[0] = 0xAB
                frame.data[1] = 0xCD
                frame.timestamp_us = 42
                fake_dll.read_frames.append(frame)

                msg, already_filtered = bus._recv_internal(timeout=0)
            finally:
                bus.shutdown()

        self.assertFalse(already_filtered)
        self.assertEqual(msg.arbitration_id, 0x123)
        self.assertTrue(msg.is_extended_id)
        self.assertTrue(msg.is_remote_frame)
        self.assertFalse(msg.is_error_frame)
        self.assertEqual(bytes(msg.data), b"")
        self.assertEqual(msg.dlc, 2)

    def test_startup_stops_and_drains_before_starting_controller(self):
        _, bus_mod, _, _ = import_modules()
        fake_dll = FakeDll()
        fake_dll.read_frames.append(bus_mod.CandoFrame())

        with fake_bus(bus_mod, fake_dll):
            bus = bus_mod.AgxCandoBus(local_loopback=False, receive_own_messages=False)
            try:
                self.assertEqual(
                    fake_dll.events,
                    ["open", "stop", "timing", "drain", "start"],
                )
                self.assertEqual(fake_dll.read_frames, [])
                self.assertEqual(
                    fake_dll.started_mode,
                    bus_mod.CANDO_MODE_NORMAL,
                )
            finally:
                bus.shutdown()

    def test_startup_stop_failure_does_not_drain_or_start(self):
        _, bus_mod, _, can_mod = import_modules()
        fake_dll = FakeDll()
        fake_dll.cando_stop.func = mock.Mock(return_value=False)

        with fake_bus(bus_mod, fake_dll):
            with self.assertRaisesRegex(can_mod.CanInitializationError, "cando_stop failed"):
                bus_mod.AgxCandoBus()

        self.assertNotIn("drain", fake_dll.events)
        self.assertIsNone(fake_dll.started_mode)
        self.assertTrue(fake_dll.closed and fake_dll.freed and fake_dll.list_freed)

    def test_startup_drain_failure_closes_handles_without_starting(self):
        _, bus_mod, _, can_mod = import_modules()
        fake_dll = FakeDll()

        with fake_bus(bus_mod, fake_dll):
            fake_dll.cando_dev_last_error.func = lambda h: 38
            with self.assertRaisesRegex(can_mod.CanInitializationError, "Startup drain failed"):
                bus_mod.AgxCandoBus()

        self.assertIsNone(fake_dll.started_mode)
        self.assertTrue(fake_dll.closed and fake_dll.freed and fake_dll.list_freed)

    def test_controller_start_failure_closes_handles(self):
        _, bus_mod, _, can_mod = import_modules()
        fake_dll = FakeDll()
        fake_dll.cando_start.func = mock.Mock(return_value=False)

        with fake_bus(bus_mod, fake_dll):
            with self.assertRaisesRegex(can_mod.CanInitializationError, "cando_start failed"):
                bus_mod.AgxCandoBus()

        self.assertIn("drain", fake_dll.events)
        self.assertTrue(fake_dll.closed and fake_dll.freed and fake_dll.list_freed)

    def test_fd_lengths_flags_and_mixed_receive(self):
        _, mod, _, can = import_modules()
        dll = FakeDll()
        with fake_bus(mod, dll):
            bus = mod.AgxCandoBus(fd=True, data_bitrate=2000000, local_loopback=False)
        self.addCleanup(bus.shutdown)
        self.assertEqual(ctypes.sizeof(mod.CandoFrameFD), 80)
        self.assertEqual(dll.started_mode, mod.HW_TIMESTAMP | mod.CHANNEL_FD)
        dll.cando_channel_set_dbitrate.func.assert_called_once_with(bus._dev_handle, 0, 2000000)
        for dlc, size in enumerate([0,1,2,3,4,5,6,7,8,12,16,20,24,32,48,64]):
            data = bytes(range(size))
            bus.send(can.Message(arbitration_id=0x12345, is_extended_id=True, data=data,
                                 is_fd=True, bitrate_switch=True, error_state_indicator=True))
            frame = dll.cando_frame_send_fd.func.call_args[0][2]._obj
            self.assertEqual((frame.can_dlc, frame.flags, frame.can_id), (dlc, 14, 0x80012345))
            frame.echo_id = 0xFFFFFFFF
            dll.read_frames.append(frame)
            msg, _ = bus._recv_internal(0)
            self.assertTrue(msg.is_fd and msg.bitrate_switch and msg.error_state_indicator)
            self.assertEqual((msg.dlc, bytes(msg.data)), (size, data))
        dll.read_frames.append(mod.CandoFrameFD(can_id=1, can_dlc=8, echo_id=0xFFFFFFFF))
        self.assertFalse(bus._recv_internal(0)[0].is_fd)
        bus.send(can.Message(arbitration_id=1, data=b"abc"))
        self.assertEqual(dll.sent_frames[0]["data"], b"abc")

    def test_fd_invalid_lengths_and_flags(self):
        _, mod, _, can = import_modules()
        dll = FakeDll()
        with fake_bus(mod, dll):
            bus = mod.AgxCandoBus(fd=True)
        self.addCleanup(bus.shutdown)
        for kwargs in [dict(is_fd=True, data=bytes(9)), dict(is_fd=True, data=bytes(65)),
                       dict(is_fd=True, is_remote_frame=True), dict(bitrate_switch=True),
                       dict(is_fd=True, dlc=12, data=bytes(8))]:
            with self.assertRaises(can.CanOperationError):
                bus.send(can.Message(**kwargs))
        dll.cando_frame_send_fd.func.assert_not_called()

    def test_direct_timeout_disconnect_and_overflow(self):
        _, mod, _, can = import_modules()
        dll = FakeDll()
        with fake_bus(mod, dll):
            bus = mod.AgxCandoBus()
        self.addCleanup(bus.shutdown)
        self.assertEqual(bus._recv_internal(0), (None, False))
        dll.read_frames.append(mod.CandoFrame(flags=1))
        with self.assertRaisesRegex(can.CanOperationError, "overflow"):
            bus._recv_internal(0)
        for error in (17, 38):
            dll.cando_dev_last_error.func = mock.Mock(return_value=error)
            with self.assertRaisesRegex(can.CanOperationError, "error %d" % error):
                bus._recv_internal(None)

    def test_fd_software_filter_preserves_identical_peer_frame(self):
        _, mod, _, can = import_modules()
        dll = FakeDll()
        with fake_bus(mod, dll):
            bus = mod.AgxCandoBus(fd=True, receive_own_messages=False)
        self.addCleanup(bus.shutdown)
        bus.send(can.Message(arbitration_id=0x123, is_fd=True, data=bytes(64)))
        echo = dll.cando_frame_send_fd.func.call_args[0][2]._obj
        self.assertEqual(echo.echo_id, 0)
        peer = mod.CandoFrameFD.from_buffer_copy(echo)
        peer.echo_id = 0xFFFFFFFF
        dll.read_frames.extend([echo, peer])
        msg, _ = bus._recv_internal(0.1)
        self.assertTrue(msg.is_rx and msg.is_fd)
        self.assertEqual(msg.dlc, 64)
        self.assertEqual(dll.read_frames, [])

    def test_mixed_frames_keep_dll_order_across_timestamp_regression_and_wrap(self):
        _, mod, _, _ = import_modules()
        dll = FakeDll()
        with fake_bus(mod, dll):
            bus = mod.AgxCandoBus(fd=True, receive_own_messages=True)
        self.addCleanup(bus.shutdown)
        dll.read_frames.extend([
            mod.CandoFrameFD(echo_id=0xFFFFFFFF, can_id=1, timestamp_us=930802056),
            mod.CandoFrameFD(echo_id=0, can_id=2, timestamp_us=930670676),
            mod.CandoFrameFD(echo_id=0xFFFFFFFF, can_id=3, flags=mod.FD, timestamp_us=1414248409),
            mod.CandoFrameFD(echo_id=0xFFFFFFFF, can_id=4, timestamp_us=930627944),
            mod.CandoFrameFD(echo_id=0xFFFFFFFF, can_id=5, timestamp_us=0xFFFFFFFE),
            mod.CandoFrameFD(echo_id=0xFFFFFFFF, can_id=6, timestamp_us=1),
        ])
        for expected in range(1, 7):
            msg, _ = bus._recv_internal(0)
            self.assertIsNotNone(msg)
            self.assertEqual(msg.arbitration_id, expected)
            self.assertEqual(msg.is_rx, expected != 2)
            self.assertEqual(msg.is_fd, expected == 3)

    def test_shutdown_interrupts_infinite_read(self):
        _, mod, _, can = import_modules()
        dll = FakeDll()
        with fake_bus(mod, dll):
            bus = mod.AgxCandoBus()
        started = threading.Event()
        stopped = threading.Event()
        def read(h, frame, timeout):
            started.set()
            time.sleep(timeout / 1000.0)
            return False
        dll.cando_frame_read.func = read
        def receive():
            try:
                bus._recv_internal(None)
            except can.CanOperationError:
                stopped.set()
        worker = threading.Thread(target=receive, daemon=True)
        worker.start()
        self.assertTrue(started.wait(1))
        bus.shutdown()
        worker.join(1)
        self.assertTrue(stopped.is_set() and dll.freed)

    def test_repeated_load_uses_only_packaged_dll_without_changing_path(self):
        _, _, dll_mod, _ = import_modules()
        for arch in ("x32", "x64"):
            with self.subTest(arch=arch), mock.patch.object(dll_mod, "arch_dir_name", return_value=arch):
                path = dll_mod.resolve_cando_dll_path()
                self.assertEqual(path.parts[-3:], ("bin", arch, "cando.dll"))
                windows = types.SimpleNamespace(name="nt", environ={"PATH": "initial"}, pathsep=";")
                with mock.patch.object(dll_mod, "os", windows), mock.patch.object(
                    ctypes, "WinDLL", create=True
                ) as load:
                    dll_mod.load_cando_dll()
                    dll_mod.load_cando_dll()
                    self.assertEqual(load.call_args_list, [mock.call(str(path))] * 2)
                    self.assertEqual(dll_mod.os.environ["PATH"], "initial")

    def test_missing_dll_reports_selected_architecture(self):
        _, _, dll_mod, _ = import_modules()
        with mock.patch.object(dll_mod, "arch_dir_name", return_value="missing-arch"):
            with self.assertRaisesRegex(FileNotFoundError, "missing-arch"):
                dll_mod.resolve_cando_dll_path()

    def test_negative_adapter_index_is_rejected_before_open(self):
        _, mod, _, can = import_modules()
        dll = FakeDll()
        with fake_bus(mod, dll), self.assertRaisesRegex(can.CanInitializationError, "out of range"):
            mod.AgxCandoBus(channel=-1)
        self.assertNotIn("open", dll.events)
        self.assertTrue(dll.list_freed)

    def test_load_cando_dll_rejects_non_windows_platforms(self):
        _, _, dll_mod, _ = import_modules()

        with mock.patch.object(dll_mod.os, "name", "posix"):
            with self.assertRaises(OSError):
                dll_mod.load_cando_dll()

    def test_setup_py_only_allows_windows_installs(self):
        repo_root = pathlib.Path(__file__).resolve().parent.parent
        fake_setuptools = types.ModuleType("setuptools")
        fake_setuptools.find_packages = mock.Mock(return_value=["agx_cando"])
        fake_setuptools.setup = mock.Mock()

        with mock.patch.dict(sys.modules, {"setuptools": fake_setuptools}):
            with mock.patch.object(sys, "platform", "win32"):
                runpy.run_path(str(repo_root / "setup.py"), run_name="__main__")

            fake_setuptools.setup.assert_called_once()
            self.assertEqual(
                fake_setuptools.setup.call_args[1]["name"],
                "python-can-agx-cando",
            )

            for platform in ("linux", "darwin"):
                with self.subTest(platform=platform):
                    fake_setuptools.setup.reset_mock()
                    fake_setuptools.find_packages.reset_mock()
                    with mock.patch.object(sys, "platform", platform):
                        with self.assertRaisesRegex(
                            RuntimeError,
                            "can only be built or installed on Windows",
                        ):
                            runpy.run_path(
                                str(repo_root / "setup.py"), run_name="__main__"
                            )
                    fake_setuptools.setup.assert_not_called()
                    fake_setuptools.find_packages.assert_not_called()


if __name__ == "__main__":
    unittest.main()
