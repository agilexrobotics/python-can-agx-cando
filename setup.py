import sys

from setuptools import setup

if sys.platform != "win32":
    raise RuntimeError(
        "python-can-agx-cando can only be built or installed on Windows."
    )

setup()
