import ctypes
import os
from pathlib import Path


def is_64bit_process():
    return ctypes.sizeof(ctypes.c_void_p) == 8


def arch_dir_name():
    return "x64" if is_64bit_process() else "x32"


def resolve_cando_dll_path():
    path = Path(__file__).resolve().parent / "bin" / arch_dir_name() / "cando.dll"
    if not path.is_file():
        raise FileNotFoundError("cando.dll not found: %s" % path)
    return path


def load_cando_dll():
    if os.name != "nt":
        raise OSError("agx_cando is supported on Windows only")
    return ctypes.WinDLL(str(resolve_cando_dll_path()))
