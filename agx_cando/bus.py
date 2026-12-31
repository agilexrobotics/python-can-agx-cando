import ctypes
import math
import threading
import time

from can import BusABC, CanInitializationError, CanOperationError, Message

from .dll import load_cando_dll

try:
    from can import CanProtocol
except ImportError:
    CanProtocol = None

CANDO_MODE_NORMAL = 0
CANDO_MODE_LISTEN_ONLY = 1 << 0
CANDO_MODE_LOOP_BACK = 1 << 1
CANDO_MODE_ONE_SHOT = 1 << 3
CANDO_MODE_NO_ECHO_BACK = 1 << 8

CANDO_ID_EXTENDED = 0x80000000
CANDO_ID_RTR = 0x40000000
CANDO_ID_ERR = 0x20000000
CANDO_ID_MASK = 0x1FFFFFFF

CHANNEL_FD = 0x100
HW_TIMESTAMP = 0x10
OVERFLOW, FD, BRS, ESI = 1, 2, 4, 8
READ_TIMEOUT = 15
NO_ECHO = 0xFFFFFFFF
DLC_LENGTHS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)

_BOOL = ctypes.c_bool
_U8 = ctypes.c_uint8
_U32 = ctypes.c_uint32
_VOID_P = ctypes.c_void_p


class CandoFrame(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("echo_id", _U32),
        ("can_id", _U32),
        ("can_dlc", _U8),
        ("channel", _U8),
        ("flags", _U8),
        ("reserved", _U8),
        ("data", _U8 * 8),
        ("timestamp_us", _U32),
    ]


class CandoFrameFD(ctypes.Structure):
    _pack_ = 1
    _fields_ = CandoFrame._fields_[:-2] + [("data", _U8 * 64), ("timestamp_us", _U32)]


class _DeviceInfo(object):
    def __init__(self, serial, fw_version, hw_version):
        self.serial = serial
        self.fw_version = fw_version
        self.hw_version = hw_version


class _CandoApi(object):
    def __init__(self):
        self.dll = load_cando_dll()
        self._bind_functions()

    def _bind_functions(self):
        dll = self.dll
        dll.cando_list_malloc.argtypes = [ctypes.POINTER(_VOID_P)]
        dll.cando_list_malloc.restype = _BOOL
        dll.cando_list_free.argtypes = [_VOID_P]
        dll.cando_list_free.restype = _BOOL
        dll.cando_list_scan.argtypes = [_VOID_P]
        dll.cando_list_scan.restype = _BOOL
        dll.cando_list_num.argtypes = [_VOID_P, ctypes.POINTER(_U8)]
        dll.cando_list_num.restype = _BOOL

        dll.cando_malloc.argtypes = [_VOID_P, _U8, ctypes.POINTER(_VOID_P)]
        dll.cando_malloc.restype = _BOOL
        dll.cando_free.argtypes = [_VOID_P]
        dll.cando_free.restype = _BOOL
        dll.cando_open.argtypes = [_VOID_P]
        dll.cando_open.restype = _BOOL
        dll.cando_close.argtypes = [_VOID_P]
        dll.cando_close.restype = _BOOL
        dll.cando_get_serial_number_str.argtypes = [_VOID_P]
        dll.cando_get_serial_number_str.restype = ctypes.c_wchar_p
        dll.cando_get_dev_info.argtypes = [_VOID_P, ctypes.POINTER(_U32), ctypes.POINTER(_U32)]
        dll.cando_get_dev_info.restype = _BOOL
        dll.cando_channel_set_bitrate.argtypes = [_VOID_P, _U8, _U32]
        dll.cando_channel_set_bitrate.restype = _BOOL
        dll.cando_start.argtypes = [_VOID_P, _U32]
        dll.cando_start.restype = _BOOL
        dll.cando_stop.argtypes = [_VOID_P]
        dll.cando_stop.restype = _BOOL
        dll.cando_frame_send.argtypes = [_VOID_P, ctypes.POINTER(CandoFrame)]
        dll.cando_frame_send.restype = _BOOL
        dll.cando_frame_read.argtypes = [_VOID_P, ctypes.POINTER(CandoFrame), _U32]
        dll.cando_frame_read.restype = _BOOL

        dll.cando_dev_last_error.argtypes = [_VOID_P]
        dll.cando_dev_last_error.restype = ctypes.c_int
        dll.cando_channel_set_dbitrate.argtypes = [_VOID_P, _U8, _U32]
        dll.cando_channel_set_dbitrate.restype = _BOOL
        dll.cando_channel_start.argtypes = [_VOID_P, _U8, _U32]
        dll.cando_channel_start.restype = _BOOL
        dll.cando_channel_stop.argtypes = [_VOID_P, _U8]
        dll.cando_channel_stop.restype = _BOOL
        dll.cando_frame_read_fd.argtypes = [_VOID_P, ctypes.POINTER(CandoFrameFD), _U32]
        dll.cando_frame_read_fd.restype = _BOOL
        dll.cando_frame_send_fd.argtypes = [_VOID_P, _U8, ctypes.POINTER(CandoFrameFD)]
        dll.cando_frame_send_fd.restype = _BOOL

    def scan(self):
        list_handle = _VOID_P()
        if not self.dll.cando_list_malloc(ctypes.byref(list_handle)):
            raise CanInitializationError("cando_list_malloc failed")
        try:
            if not self.dll.cando_list_scan(list_handle):
                raise CanInitializationError("cando_list_scan failed")
            count = _U8()
            if not self.dll.cando_list_num(list_handle, ctypes.byref(count)):
                raise CanInitializationError("cando_list_num failed")
            return int(count.value)
        finally:
            self.dll.cando_list_free(list_handle)

    def describe(self, index):
        list_handle = _VOID_P()
        dev_handle = _VOID_P()
        if not self.dll.cando_list_malloc(ctypes.byref(list_handle)):
            raise CanInitializationError("cando_list_malloc failed")
        try:
            if not self.dll.cando_list_scan(list_handle):
                raise CanInitializationError("cando_list_scan failed")
            if not self.dll.cando_malloc(list_handle, index, ctypes.byref(dev_handle)):
                raise CanInitializationError("cando_malloc failed for channel %s" % index)
            try:
                if not self.dll.cando_open(dev_handle):
                    raise CanInitializationError("cando_open failed for channel %s" % index)
                fw = _U32()
                hw = _U32()
                serial = self.dll.cando_get_serial_number_str(dev_handle) or ""
                if not self.dll.cando_get_dev_info(dev_handle, ctypes.byref(fw), ctypes.byref(hw)):
                    raise CanInitializationError("cando_get_dev_info failed")
                return _DeviceInfo(serial=serial, fw_version=int(fw.value), hw_version=int(hw.value))
            finally:
                if dev_handle:
                    self.dll.cando_close(dev_handle)
                    self.dll.cando_free(dev_handle)
        finally:
            self.dll.cando_list_free(list_handle)


class AgxCandoBus(BusABC):
    def __init__(
        self,
        channel=0,
        can_filters=None,
        bitrate=1000000,
        local_loopback=True,
        receive_own_messages=True,
        fd=False,
        data_bitrate=5000000,
        **kwargs
    ):
        super().__init__(channel=channel, can_filters=can_filters, **kwargs)
        self._api = _CandoApi()
        self._channel_index = int(channel or 0)
        self._bitrate = bitrate
        self._receive_own_messages = receive_own_messages
        self._loopback = local_loopback
        self._fd = fd
        self._data_bitrate = data_bitrate
        if CanProtocol is not None and fd:
            self._can_protocol = CanProtocol.CAN_FD
        self._read_lock = threading.Lock()
        self._last_timestamp = None
        self._last_read_at = None
        self._state_cond = threading.Condition()
        self._shutdown_lock = threading.Lock()
        self._active_calls = 0
        self._closing = False
        self._shutdown_complete = False
        self._list_handle = _VOID_P()
        self._dev_handle = _VOID_P()
        self._filters = can_filters

        self._open_device()
        self.channel_info = "agx_cando channel=%s" % self._channel_index

    def _open_device(self):
        dll = self._api.dll
        if not isinstance(self._bitrate, int) or not 0 < self._bitrate <= 0xFFFFFFFF:
            raise CanInitializationError("Unsupported bitrate: %s" % self._bitrate)

        if self._fd and (not isinstance(self._data_bitrate, int) or not 0 < self._data_bitrate <= 0xFFFFFFFF):
            raise CanInitializationError("Invalid data_bitrate")
        if not dll.cando_list_malloc(ctypes.byref(self._list_handle)):
            raise CanInitializationError("cando_list_malloc failed")
        try:
            if not dll.cando_list_scan(self._list_handle):
                raise CanInitializationError("cando_list_scan failed")

            count = _U8()
            if not dll.cando_list_num(self._list_handle, ctypes.byref(count)):
                raise CanInitializationError("cando_list_num failed")
            if int(count.value) <= self._channel_index:
                raise CanInitializationError(
                    "Channel %s out of range, detected %s device(s)"
                    % (self._channel_index, int(count.value))
                )

            if not dll.cando_malloc(self._list_handle, self._channel_index, ctypes.byref(self._dev_handle)):
                raise CanInitializationError("cando_malloc failed for channel %s" % self._channel_index)
            opened = False
            for _ in range(20):
                if dll.cando_open(self._dev_handle):
                    opened = True
                    break
                time.sleep(0.1)
            if not opened:
                raise CanInitializationError("cando_open failed for channel %s" % self._channel_index)

            if not dll.cando_stop(self._dev_handle):
                raise CanInitializationError("cando_stop failed before startup drain")

            if not dll.cando_channel_set_bitrate(self._dev_handle, 0, self._bitrate):
                raise CanInitializationError("cando_channel_set_bitrate failed: %s" % self._bitrate)

            if self._fd and not dll.cando_channel_set_dbitrate(self._dev_handle, 0, self._data_bitrate):
                raise CanInitializationError("cando_channel_set_dbitrate failed")
            self._discard_pending()

            mode = CANDO_MODE_LOOP_BACK if self._loopback else CANDO_MODE_NORMAL
            mode |= CANDO_MODE_ONE_SHOT
            if self._fd:
                if not dll.cando_channel_start(self._dev_handle, 0, mode | HW_TIMESTAMP | CHANNEL_FD):
                    raise CanInitializationError("cando_channel_start failed")
            else:
                if not self._receive_own_messages:
                    mode |= CANDO_MODE_NO_ECHO_BACK
                if not dll.cando_start(self._dev_handle, mode):
                    raise CanInitializationError("cando_start failed")
        except Exception:
            self._close_handles()
            raise

    def _close_handles(self):
        dll = self._api.dll
        if self._dev_handle:
            if self._fd:
                dll.cando_channel_stop(self._dev_handle, 0)
            else:
                dll.cando_stop(self._dev_handle)
            if not dll.cando_close(self._dev_handle) or not dll.cando_free(self._dev_handle):
                raise CanOperationError("Device cleanup failed; retry shutdown")
            self._dev_handle = _VOID_P()
        if self._list_handle:
            dll.cando_list_free(self._list_handle)
            self._list_handle = _VOID_P()

    def _read(self, timeout_ms):
        dll = self._api.dll
        frame = CandoFrameFD() if self._fd else CandoFrame()
        read = dll.cando_frame_read_fd if self._fd else dll.cando_frame_read
        if read(self._dev_handle, ctypes.byref(frame), timeout_ms):
            return frame
        error = dll.cando_dev_last_error(self._dev_handle)
        # Last error is shared: a concurrent successful send may have cleared it.
        if error not in (READ_TIMEOUT, 0):
            raise CanOperationError("CAN read failed (error %d)" % error)
        return None

    def _discard_pending(self):
        quiet = time.monotonic()
        deadline = quiet + 0.250
        while time.monotonic() < deadline:
            try:
                frame = self._read(5)
            except CanOperationError as exc:
                raise CanInitializationError("Startup drain failed: %s" % exc) from exc
            now = time.monotonic()
            if now >= deadline:
                break
            if frame is not None:
                quiet = now
            elif now - quiet >= 0.100:
                return
            else:
                time.sleep(0.001)
        raise CanInitializationError("Startup drain timeout")

    def _enter_call(self):
        with self._state_cond:
            if self._closing:
                return False
            self._active_calls += 1
            return True

    def _leave_call(self):
        with self._state_cond:
            self._active_calls -= 1
            self._state_cond.notify_all()

    def send(self, msg, timeout=None):
        del timeout
        if msg.is_error_frame:
            raise CanOperationError("CAN error frames are receive-only")
        fd = getattr(msg, "is_fd", False)
        brs = getattr(msg, "bitrate_switch", False)
        esi = getattr(msg, "error_state_indicator", False)
        if fd and (not self._fd or msg.is_remote_frame):
            raise CanOperationError("FD requires fd=True and cannot use RTR")
        if not fd and (brs or esi):
            raise CanOperationError("BRS and ESI require an FD frame")
        if not 0 <= msg.arbitration_id <= (CANDO_ID_MASK if msg.is_extended_id else 0x7FF):
            raise CanOperationError("Invalid arbitration ID")
        if msg.dlc not in DLC_LENGTHS or (not fd and msg.dlc > 8):
            raise CanOperationError("Invalid CAN payload length")
        if len(msg.data) != (0 if msg.is_remote_frame else msg.dlc):
            raise CanOperationError("Payload does not match DLC")
        frame = CandoFrameFD() if fd else CandoFrame()
        frame.echo_id = 0 if self._receive_own_messages else NO_ECHO
        frame.can_id = msg.arbitration_id
        if msg.is_extended_id:
            frame.can_id |= CANDO_ID_EXTENDED
        if msg.is_remote_frame:
            frame.can_id |= CANDO_ID_RTR
        frame.can_dlc = DLC_LENGTHS.index(msg.dlc)
        frame.data[:len(msg.data)] = msg.data
        if not self._enter_call():
            raise CanOperationError("CAN bus is closing or closed")
        try:
            dll = self._api.dll
            if fd:
                frame.flags = FD | (BRS if brs else 0) | (ESI if esi else 0)
                ok = dll.cando_frame_send_fd(self._dev_handle, 0, ctypes.byref(frame))
            else:
                ok = dll.cando_frame_send(self._dev_handle, ctypes.byref(frame))
            if not ok:
                raise CanOperationError("CAN send failed")
        finally:
            self._leave_call()

    def _recv_internal(self, timeout):
        deadline = None if timeout is None else time.monotonic() + max(timeout, 0)
        if not self._enter_call():
            raise CanOperationError("CAN bus is closing or closed")
        try:
            if not self._read_lock.acquire(timeout=-1 if timeout is None else max(0, timeout)):
                return None, False
            try:
                return self._receive_until(deadline), False
            finally:
                self._read_lock.release()
        finally:
            self._leave_call()

    def _receive_until(self, deadline):
        # Bound each DLL wait so shutdown never frees a handle during a read.
        while not self._closing:
            wait = 0.05 if deadline is None else min(0.05, max(0, deadline - time.monotonic()))
            frame = self._read(math.ceil(wait * 1000))
            if frame is not None:
                if frame.flags & OVERFLOW:
                    raise CanOperationError("CAN receive overflow")
                if frame.channel == 0 and (self._receive_own_messages or frame.echo_id == NO_ECHO):
                    now = time.monotonic()
                    if (self._last_timestamp is None or now - self._last_read_at >= 2147.483648 or
                            (frame.timestamp_us - self._last_timestamp) % (1 << 32) < (1 << 31)):
                        self._last_timestamp = frame.timestamp_us
                        self._last_read_at = now
                        return self._decode(frame)
            if deadline is not None and time.monotonic() >= deadline:
                return None
        raise CanOperationError("CAN bus is closing or closed")

    def _decode(self, frame):
        fd = bool(frame.flags & FD)
        remote = bool(frame.can_id & CANDO_ID_RTR)
        if frame.can_dlc > (15 if fd else 8) or (fd and (not self._fd or remote)):
            raise CanOperationError("Invalid received CAN frame")
        length = DLC_LENGTHS[frame.can_dlc]
        msg = Message(
            arbitration_id=frame.can_id & CANDO_ID_MASK,
            is_extended_id=bool(frame.can_id & CANDO_ID_EXTENDED),
            is_remote_frame=remote,
            is_error_frame=bool(frame.can_id & CANDO_ID_ERR),
            is_fd=fd,
            bitrate_switch=bool(frame.flags & BRS),
            error_state_indicator=bool(frame.flags & ESI),
            dlc=length,
            data=bytearray() if remote else bytearray(frame.data[:length]),
            channel=self._channel_index,
            timestamp=time.time(),
        )
        if hasattr(msg, "is_rx"):
            msg.is_rx = frame.echo_id == NO_ECHO
        return msg

    def set_filters(self, filters=None):
        self._filters = filters

    def shutdown(self):
        if getattr(self, "_shutdown_lock", None) is None:
            return
        with self._shutdown_lock:
            if self._shutdown_complete:
                return
            with self._state_cond:
                self._closing = True
                deadline = time.monotonic() + 2.0
                while self._active_calls:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise CanOperationError("CAN operations still active; handles retained, retry shutdown later")
                    self._state_cond.wait(remaining)
            self._close_handles()
            super().shutdown()
            self._shutdown_complete = True

    @staticmethod
    def _detect_available_configs():
        api = _CandoApi()
        count = api.scan()
        return [{"interface": "agx_cando", "channel": i} for i in range(count)]
