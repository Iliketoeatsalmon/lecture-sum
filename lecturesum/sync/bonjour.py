"""Bonjour (mDNS) advertisement of the sync server. Failures never stop the server."""
from __future__ import annotations

import logging
import socket

log = logging.getLogger(__name__)
SERVICE_TYPE = "_lecturesum._tcp.local."


class Bonjour:
    def __init__(self):
        self._zc = None
        self._info = None

    def register(self, port: int, fp: str, ips: list[str]) -> None:
        try:
            from zeroconf import ServiceInfo, Zeroconf
            short = socket.gethostname().split(".")[0]
            name = f"Lecture Sum on {short}"
            info = ServiceInfo(SERVICE_TYPE, f"{name}.{SERVICE_TYPE}", port=port,
                               properties={"fp": fp, "v": "1"},
                               addresses=[socket.inet_aton(i) for i in ips],
                               server=f"{short}.local.")
            zc = Zeroconf()
            zc.register_service(info)
            self._zc, self._info = zc, info
        except Exception:
            log.exception("Bonjour register failed")

    def unregister(self) -> None:
        zc, info, self._zc, self._info = self._zc, self._info, None, None
        if zc is None:
            return
        try:
            if info is not None:
                zc.unregister_service(info)
            zc.close()
        except Exception:
            log.exception("Bonjour unregister failed")
