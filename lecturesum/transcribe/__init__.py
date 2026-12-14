import platform
import sys


def get_backend():
    if sys.platform == "darwin" and platform.machine() == "arm64":
        from .mlx_backend import MlxBackend
        return MlxBackend()
    raise NotImplementedError("Windows/Intel support is planned (Phase 4)")
