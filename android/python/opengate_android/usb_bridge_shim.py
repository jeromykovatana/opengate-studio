# SPDX-License-Identifier: GPL-3.0-or-later
"""Clean-room pyusb-compatible Android USB-OTG shim for vendored sony-pmca-re.

Maps ``usb.core`` and ``usb.util`` calls from ``pmca.usb.driver.generic.libusb``
onto an injected Android ``UsbBridge`` implementation backed by ``UsbManager`` /
``UsbDeviceConnection`` with forceful interface claiming and 30s service-mode
enumeration timeouts.
"""
from __future__ import annotations

import json
import sys
import types
from dataclasses import dataclass
from typing import Any, Callable

DEFAULT_SERVICE_TIMEOUT_MS = 30_000

CTRL_OUT = 0x00
CTRL_IN = 0x80
CTRL_TYPE_STANDARD = 0x00
CTRL_TYPE_CLASS = 0x20
CTRL_TYPE_VENDOR = 0x40
CTRL_RECIPIENT_DEVICE = 0x00
CTRL_RECIPIENT_INTERFACE = 0x01
CTRL_RECIPIENT_ENDPOINT = 0x02
CTRL_RECIPIENT_OTHER = 0x03

ENDPOINT_IN = 0x80
ENDPOINT_OUT = 0x00
ENDPOINT_TYPE_BULK = 0x02


class AndroidUsbError(Exception):
    """Raised when the Android USB host bridge reports an I/O or permission error."""


class NoBackendError(AndroidUsbError):
    """Compatibility exception matching ``usb.core.NoBackendError``."""


class _BytePayload(bytes):
    """Bytes subclass providing pyusb's ``.tobytes()`` convenience method."""

    def tobytes(self) -> bytes:
        return bytes(self)


def _to_bytes(raw: Any) -> bytes:
    """Convert ``bytes``, buffer objects, or Chaquopy signed ``byte[]`` to ``bytes``."""
    if raw is None:
        return b""
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw)
    try:
        return bytes(raw)
    except ValueError:
        return bytes(int(b) & 0xFF for b in raw)


def _map_get(mapping: Any, key: str, default: Any = None) -> Any:
    """Read ``key`` from a Python ``dict`` or Chaquopy-wrapped ``java.util.Map``."""
    if isinstance(mapping, dict):
        return mapping.get(key, default)
    try:
        val = mapping.get(key)
        return default if val is None else val
    except Exception:
        try:
            return mapping[key]
        except Exception:
            return default


def _iter_sequence(seq: Any) -> list[Any]:
    """Convert Python sequences, Java arrays, or Chaquopy ``java.util.List`` proxies to ``list``."""
    if seq is None:
        return []
    if isinstance(seq, (list, tuple)):
        return list(seq)
    to_array = getattr(seq, "toArray", None)
    if callable(to_array):
        arr = to_array()
        return [arr[i] for i in range(len(arr))]
    size_fn = getattr(seq, "size", None)
    get_fn = getattr(seq, "get", None)
    if callable(size_fn) and callable(get_fn):
        return [get_fn(i) for i in range(_to_int(size_fn()))]
    return list(seq)


def _to_int(val: Any, default: int = 0) -> int:
    """Convert Python ``int`` or Chaquopy ``java.lang.Number`` / ``Integer`` to ``int``."""
    if val is None:
        return default
    if isinstance(val, (bool, int)):
        return int(val)
    int_val = getattr(val, "intValue", None)
    if callable(int_val):
        return int(int_val())
    return int(val)


def _read_raw_devices(bridge: Any, id_vendor: int | None) -> list[Any]:
    """Read raw device descriptors via ``findDevicesJson`` (preferred) or ``findDevices``."""
    find_json = getattr(bridge, "findDevicesJson", None)
    if callable(find_json):
        raw_json = find_json(id_vendor)
        parsed = json.loads(str(raw_json or "[]"))
        return parsed if isinstance(parsed, list) else []
    return _iter_sequence(bridge.findDevices(id_vendor))


def describe_bridge_devices(bridge: Any, id_vendor: int | None = 0x054C) -> list[dict[str, Any]]:
    """Return privacy-safe Sony USB descriptors (no serials) from ``UsbBridge``."""
    out: list[dict[str, Any]] = []
    for desc in _read_raw_devices(bridge, id_vendor):
        vid = _to_int(_map_get(desc, "idVendor"))
        pid = _to_int(_map_get(desc, "idProduct"))
        if id_vendor is not None and vid != _to_int(id_vendor):
            continue
        ifaces_out: list[dict[str, Any]] = []
        for iface_d in _iter_sequence(_map_get(desc, "interfaces", [])):
            eps = _iter_sequence(_map_get(iface_d, "endpoints", []))
            ifaces_out.append({
                "number": _to_int(_map_get(iface_d, "number", 0)),
                "interfaceClass": _to_int(_map_get(iface_d, "interfaceClass")),
                "interfaceSubclass": _to_int(_map_get(iface_d, "interfaceSubclass", 0)),
                "interfaceProtocol": _to_int(_map_get(iface_d, "interfaceProtocol", 0)),
                "endpointCount": len(eps),
            })
        has_perm_raw = _map_get(desc, "hasPermission", None)
        raw_id = _map_get(desc, "deviceId")
        out.append({
            "deviceId": raw_id if isinstance(raw_id, str) else _to_int(raw_id),
            "idVendor": vid,
            "idProduct": pid,
            "productName": str(_map_get(desc, "productName", "") or ""),
            "hasPermission": None if has_perm_raw is None else bool(has_perm_raw),
            "interfaces": ifaces_out,
        })
    return out


@dataclass(frozen=True)
class AndroidUsbEndpoint:
    bEndpointAddress: int
    bmAttributes: int = ENDPOINT_TYPE_BULK
    wMaxPacketSize: int = 512


class AndroidUsbInterface:
    """Represents a single USB interface and supports ``[(0, 0)]`` endpoint lookup."""

    def __init__(
        self,
        interface_number: int,
        bInterfaceClass: int,
        bInterfaceProtocol: int,
        endpoints: list[AndroidUsbEndpoint],
        bInterfaceSubclass: int = 0,
    ) -> None:
        self.bInterfaceNumber = interface_number
        self.bInterfaceClass = bInterfaceClass
        self.bInterfaceSubclass = bInterfaceSubclass
        self.bInterfaceProtocol = bInterfaceProtocol
        self._endpoints = list(endpoints)

    def __iter__(self):
        return iter(self._endpoints)


class AndroidUsbConfiguration:
    """Represents the active USB configuration."""

    def __init__(self, interfaces: list[AndroidUsbInterface]) -> None:
        self._interfaces = list(interfaces)

    def __iter__(self):
        return iter(self._interfaces)

    def __getitem__(self, key: tuple[int, int]) -> AndroidUsbInterface:
        iface_num, _alt = key
        for iface in self._interfaces:
            if iface.bInterfaceNumber == iface_num:
                return iface
        if self._interfaces:
            return self._interfaces[0]
        raise KeyError(key)


class AndroidUsbDevice:
    """pyusb-compatible device wrapper backed by an Android ``UsbBridge``."""

    def __init__(
        self,
        bridge: Any,
        device_id: Any,
        id_vendor: int,
        id_product: int,
        interfaces: list[AndroidUsbInterface],
        *,
        serial_number: str = "",
        default_timeout: int = DEFAULT_SERVICE_TIMEOUT_MS,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        self._bridge = bridge
        self.device_id = device_id
        self.idVendor = int(id_vendor)
        self.idProduct = int(id_product)
        self.serial_number = serial_number
        self.iSerialNumber = 1 if serial_number else 0
        self.default_timeout = int(default_timeout)
        self._cancel_check = cancel_check
        self._config = AndroidUsbConfiguration(interfaces)
        self._handle: Any = None

    def __iter__(self):
        return iter([self._config])

    def get_active_configuration(self) -> AndroidUsbConfiguration:
        return self._config

    def _ensure_open(self) -> Any:
        if self._cancel_check is not None and self._cancel_check():
            raise AndroidUsbError("Cancelled before opening USB device")
        if self._handle is None:
            dev_id = self.device_id if isinstance(self.device_id, str) else _to_int(self.device_id)
            try:
                self._handle = self._bridge.openAndClaim(dev_id, self.default_timeout)
            except Exception as exc:
                raise AndroidUsbError(f"openAndClaim failed: {exc}") from exc
            if self._handle is None:
                detail = ""
                get_err = getattr(self._bridge, "getLastErrorMessage", None)
                if callable(get_err):
                    try:
                        detail = str(get_err() or "").strip()
                    except Exception:
                        detail = ""
                msg = detail or "USB permission denied or device disconnected"
                raise AndroidUsbError(msg)
        return self._handle

    def is_kernel_driver_active(self, interface: int = 0) -> bool:
        return False

    def detach_kernel_driver(self, interface: int = 0) -> None:
        # Android UsbDeviceConnection.claimInterface(iface, true) detaches kernel MSC driver.
        self._ensure_open()

    def clear_halt(self, ep: Any) -> None:
        ep_addr = ep.bEndpointAddress if hasattr(ep, "bEndpointAddress") else int(ep)
        if hasattr(self._bridge, "clearHalt"):
            try:
                self._bridge.clearHalt(self._ensure_open(), int(ep_addr))
            except Exception as exc:
                raise AndroidUsbError(f"clearHalt failed: {exc}") from exc

    def read(self, ep: Any, length: int, timeout: int | None = None) -> _BytePayload:
        ep_addr = ep.bEndpointAddress if hasattr(ep, "bEndpointAddress") else int(ep)
        eff_timeout = self.default_timeout if timeout is None else int(timeout)
        handle = self._ensure_open()
        try:
            raw = self._bridge.bulkRead(handle, int(ep_addr), int(length), eff_timeout)
        except Exception as exc:
            raise AndroidUsbError(f"bulkRead failed: {exc}") from exc
        return _BytePayload(_to_bytes(raw))

    def write(self, ep: Any, data: bytes | bytearray, timeout: int | None = None) -> int:
        ep_addr = ep.bEndpointAddress if hasattr(ep, "bEndpointAddress") else int(ep)
        eff_timeout = self.default_timeout if timeout is None else int(timeout)
        handle = self._ensure_open()
        payload = bytes(data)
        try:
            written = self._bridge.bulkWrite(handle, int(ep_addr), payload, eff_timeout)
        except Exception as exc:
            raise AndroidUsbError(f"bulkWrite failed: {exc}") from exc
        return len(payload) if written is None else int(written)

    def ctrl_transfer(
        self,
        bmRequestType: int,
        bRequest: int,
        wValue: int = 0,
        wIndex: int = 0,
        data_or_wLength: bytes | int = 0,
        timeout: int | None = None,
    ) -> Any:
        eff_timeout = self.default_timeout if timeout is None else int(timeout)
        handle = self._ensure_open()
        is_in = isinstance(data_or_wLength, int)
        try:
            if is_in and hasattr(self._bridge, "controlTransferIn"):
                res = self._bridge.controlTransferIn(
                    handle,
                    int(bmRequestType),
                    int(bRequest),
                    int(wValue),
                    int(wIndex),
                    int(data_or_wLength),
                    eff_timeout,
                )
            elif not is_in and hasattr(self._bridge, "controlTransferOut"):
                res = self._bridge.controlTransferOut(
                    handle,
                    int(bmRequestType),
                    int(bRequest),
                    int(wValue),
                    int(wIndex),
                    bytes(data_or_wLength),
                    eff_timeout,
                )
            else:
                payload: Any = int(data_or_wLength) if is_in else bytes(data_or_wLength)
                res = self._bridge.controlTransfer(
                    handle,
                    int(bmRequestType),
                    int(bRequest),
                    int(wValue),
                    int(wIndex),
                    payload,
                    eff_timeout,
                )
        except Exception as exc:
            raise AndroidUsbError(f"controlTransfer failed: {exc}") from exc
        if is_in:
            return _BytePayload(_to_bytes(res))
        return len(data_or_wLength) if res is None else int(res)

    def reset(self) -> None:
        if self._handle is not None and hasattr(self._bridge, "resetDevice"):
            try:
                self._bridge.resetDevice(self._handle)
            except Exception as exc:
                raise AndroidUsbError(f"resetDevice failed: {exc}") from exc

    def dispose(self) -> None:
        if self._handle is not None:
            try:
                self._bridge.close(self._handle)
            finally:
                self._handle = None


class AndroidUsbBackend:
    """Implements ``usb.core.find`` against a Kotlin/Java or Python test ``UsbBridge``."""

    def __init__(
        self,
        bridge: Any,
        *,
        default_timeout_ms: int = DEFAULT_SERVICE_TIMEOUT_MS,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        self.bridge = bridge
        self.default_timeout_ms = int(default_timeout_ms)
        self.cancel_check = cancel_check

    def find(
        self,
        find_all: bool = False,
        idVendor: int | None = None,
        idProduct: int | None = None,
        **_: Any,
    ) -> list[AndroidUsbDevice] | AndroidUsbDevice | None:
        if self.cancel_check is not None and self.cancel_check():
            return [] if find_all else None

        raw_devices = _read_raw_devices(self.bridge, idVendor)
        devices: list[AndroidUsbDevice] = []
        for desc in raw_devices:
            vid = _to_int(_map_get(desc, "idVendor"))
            pid = _to_int(_map_get(desc, "idProduct"))
            if idVendor is not None and vid != _to_int(idVendor):
                continue
            if idProduct is not None and pid != _to_int(idProduct):
                continue

            ifaces: list[AndroidUsbInterface] = []
            for iface_d in _iter_sequence(_map_get(desc, "interfaces", [])):
                eps = [
                    AndroidUsbEndpoint(
                        bEndpointAddress=_to_int(_map_get(ep_d, "address")),
                        bmAttributes=_to_int(_map_get(ep_d, "attributes", ENDPOINT_TYPE_BULK), ENDPOINT_TYPE_BULK),
                        wMaxPacketSize=_to_int(_map_get(ep_d, "maxPacketSize", 512), 512),
                    )
                    for ep_d in _iter_sequence(_map_get(iface_d, "endpoints", []))
                ]
                ifaces.append(
                    AndroidUsbInterface(
                        interface_number=_to_int(_map_get(iface_d, "number", 0)),
                        bInterfaceClass=_to_int(_map_get(iface_d, "interfaceClass")),
                        bInterfaceProtocol=_to_int(_map_get(iface_d, "interfaceProtocol", 0)),
                        endpoints=eps,
                        bInterfaceSubclass=_to_int(_map_get(iface_d, "interfaceSubclass", 0)),
                    )
                )

            raw_dev_id = _map_get(desc, "deviceId")
            dev_id = raw_dev_id if isinstance(raw_dev_id, str) else _to_int(raw_dev_id)
            devices.append(
                AndroidUsbDevice(
                    self.bridge,
                    dev_id,
                    vid,
                    pid,
                    ifaces,
                    serial_number=str(_map_get(desc, "serialNumber", "") or ""),
                    default_timeout=self.default_timeout_ms,
                    cancel_check=self.cancel_check,
                )
            )

        if find_all:
            return devices
        return devices[0] if devices else None


_SAVED_USB_MODULES: dict[str, types.ModuleType] | None = None


def _clear_pmca_libusb_cache() -> None:
    """Drop cached ``pmca.usb.driver.generic.libusb`` module & parent attribute."""
    sys.modules.pop("pmca.usb.driver.generic.libusb", None)
    generic_pkg = sys.modules.get("pmca.usb.driver.generic")
    if generic_pkg is not None and hasattr(generic_pkg, "libusb"):
        delattr(generic_pkg, "libusb")


def install_usb_shim(
    bridge: Any,
    *,
    default_timeout_ms: int = DEFAULT_SERVICE_TIMEOUT_MS,
    cancel_check: Callable[[], bool] | None = None,
) -> AndroidUsbBackend:
    """Install ``usb``, ``usb.core``, and ``usb.util`` into ``sys.modules``."""
    global _SAVED_USB_MODULES
    if _SAVED_USB_MODULES is None:
        _SAVED_USB_MODULES = {
            k: v for k, v in sys.modules.items() if k == "usb" or k.startswith("usb.")
        }
    for name in [k for k in sys.modules if k == "usb" or k.startswith("usb.")]:
        sys.modules.pop(name, None)
    _clear_pmca_libusb_cache()

    backend = AndroidUsbBackend(
        bridge,
        default_timeout_ms=default_timeout_ms,
        cancel_check=cancel_check,
    )

    usb_mod = types.ModuleType("usb")
    usb_core = types.ModuleType("usb.core")
    usb_util = types.ModuleType("usb.util")

    usb_core.USBError = AndroidUsbError  # type: ignore[attr-defined]
    usb_core.NoBackendError = NoBackendError  # type: ignore[attr-defined]
    usb_core.find = backend.find  # type: ignore[attr-defined]

    def _dispose_resources(dev: Any) -> None:
        if hasattr(dev, "dispose"):
            dev.dispose()

    def _endpoint_direction(address: int) -> int:
        return int(address) & ENDPOINT_IN

    def _endpoint_type(attributes: int) -> int:
        return int(attributes) & 0x03

    def _get_string(dev: Any, index: int, langid: int | None = None) -> str:
        del langid
        if index and hasattr(dev, "serial_number"):
            return str(dev.serial_number or "")
        return ""

    def _find_descriptor(desc_iter: Any, **kwargs: Any) -> Any:
        custom_match = kwargs.pop("custom_match", None)
        find_all = bool(kwargs.pop("find_all", False))
        matches = []
        for item in desc_iter:
            if all(getattr(item, k, None) == v for k, v in kwargs.items()):
                if custom_match is None or custom_match(item):
                    matches.append(item)
        if find_all:
            return matches
        return matches[0] if matches else None

    usb_util.CTRL_OUT = CTRL_OUT  # type: ignore[attr-defined]
    usb_util.CTRL_IN = CTRL_IN  # type: ignore[attr-defined]
    usb_util.CTRL_TYPE_STANDARD = CTRL_TYPE_STANDARD  # type: ignore[attr-defined]
    usb_util.CTRL_TYPE_CLASS = CTRL_TYPE_CLASS  # type: ignore[attr-defined]
    usb_util.CTRL_TYPE_VENDOR = CTRL_TYPE_VENDOR  # type: ignore[attr-defined]
    usb_util.CTRL_RECIPIENT_DEVICE = CTRL_RECIPIENT_DEVICE  # type: ignore[attr-defined]
    usb_util.CTRL_RECIPIENT_INTERFACE = CTRL_RECIPIENT_INTERFACE  # type: ignore[attr-defined]
    usb_util.CTRL_RECIPIENT_ENDPOINT = CTRL_RECIPIENT_ENDPOINT  # type: ignore[attr-defined]
    usb_util.CTRL_RECIPIENT_OTHER = CTRL_RECIPIENT_OTHER  # type: ignore[attr-defined]
    usb_util.ENDPOINT_IN = ENDPOINT_IN  # type: ignore[attr-defined]
    usb_util.ENDPOINT_OUT = ENDPOINT_OUT  # type: ignore[attr-defined]
    usb_util.ENDPOINT_TYPE_BULK = ENDPOINT_TYPE_BULK  # type: ignore[attr-defined]
    usb_util.dispose_resources = _dispose_resources  # type: ignore[attr-defined]
    usb_util.endpoint_direction = _endpoint_direction  # type: ignore[attr-defined]
    usb_util.endpoint_type = _endpoint_type  # type: ignore[attr-defined]
    usb_util.find_descriptor = _find_descriptor  # type: ignore[attr-defined]
    usb_util.get_string = _get_string  # type: ignore[attr-defined]

    usb_mod.core = usb_core  # type: ignore[attr-defined]
    usb_mod.util = usb_util  # type: ignore[attr-defined]

    sys.modules["usb"] = usb_mod
    sys.modules["usb.core"] = usb_core
    sys.modules["usb.util"] = usb_util
    return backend


def uninstall_usb_shim() -> None:
    """Remove installed ``usb`` shim modules and restore prior ``sys.modules`` entries."""
    global _SAVED_USB_MODULES
    for name in [k for k in sys.modules if k == "usb" or k.startswith("usb.")]:
        sys.modules.pop(name, None)
    _clear_pmca_libusb_cache()
    if _SAVED_USB_MODULES is not None:
        sys.modules.update(_SAVED_USB_MODULES)
        _SAVED_USB_MODULES = None
