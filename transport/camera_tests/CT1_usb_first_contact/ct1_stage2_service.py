"""CT1 stages 2 and 3: service mode, settings backup, two file reads. Reads only.

Camera: USB Connection Mode = Mass Storage. On Windows, install libusb-win32 (or WinUSB)
with Zadig for Mass Storage (054C:0D95), and WinUSB for Service Mode (054C:0336,
Sony USB Device). A first live run normally ends with "install the WinUSB driver
for the service device and run again": that is expected.

  python -I -B ct1_stage2_service.py --dry-run     run against the simulated camera, list what is sent
  python -I -B ct1_stage2_service.py --list        show which Sony devices libusb can see; sends nothing
  python -I -B ct1_stage2_service.py --go --firmware-shown 6.02 [--no-probes]

Order in the service session: READ_HASP, backup read, backup saved and parsed,
then (unless --no-probes) DeviceInfo.xml and /proc/cmdline, then the stop request.
Every packet passes the guards in ct1_common. Nothing is retried.
"""
import argparse
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ct1_common as c
import ct1_compare

SENSER_PIDS = (0x02A9, 0x0336)


# ------------------------------------------------------------ the session

def phase_a(session, inner):
    """Mass-storage device: start request, then PMCA-RE's first exchange. The camera then re-enumerates."""
    from pmca.usb.sony import SonySenserAuthDevice
    driver = c.GuardedDriver(inner, session, "msc")
    auth = SonySenserAuthDevice(driver)
    session.say("Switching to service mode")
    auth.start()
    try:
        auth.authenticate()
    except c.GuardRefusal:
        raise
    except Exception as exc:
        # The camera may drop off the bus part-way through this exchange. PMCA-RE's own
        # instruction is to run again once the service device has appeared; we just go
        # on to look for that device. Nothing is sent again here.
        session.log("phase_a_exchange_ended", error="%s: %s" % (type(exc).__name__, exc))
        session.say("First exchange ended early (%s); looking for the service device" % type(exc).__name__)
    finally:
        session.results["auth_msc"] = ct1_compare.auth_summary(session.events, "msc")


def phase_b(session, inner, probes, pred):
    """Service device: authenticate, CT1's guarded reads, stop request (always)."""
    service_session(session, inner, lambda camera: reads(session, camera, probes, pred))


def service_session(session, inner, body, rules=None):
    """Authenticate on the service device, run body(camera) under the guard, always send the stop request."""
    from pmca.usb.sony import SonySenserAuthDevice, SonySenserCamera, SonySenserDevice
    driver = c.GuardedDriver(inner, session, "senser")
    session.results["service_usb_id"] = "%04x:%04x" % driver.getId()
    auth = SonySenserAuthDevice(driver)
    session.say("Authenticating")
    auth.start()
    try:
        try:
            auth.authenticate()
        finally:
            session.results["auth_service"] = ct1_compare.auth_summary(session.events, "senser")
        device = SonySenserDevice(driver)
        c.ServiceGuard(device, session, rules)
        body(SonySenserCamera(device))
    finally:
        c.send_stop_request(session, auth, driver)


def reads(session, camera, probes, pred):
    hasp = camera.readHasp()
    session.save_bytes("hasp.bin", hasp)

    session.say("Reading the settings backup from memory")
    backup = camera.getBackupPresetData(True)
    if not backup:
        raise c.StopTest("the camera returned an empty backup")
    digest = session.save_bytes("backup_live.bin", backup)
    session.say("Backup saved: %d bytes, SHA-256 %s" % (len(backup), digest))
    outcomes, facts = ct1_compare.evaluate_backup(backup, pred)
    session.results["backup"] = {k: facts.get(k) for k in ("bytes", "sha256", "banks", "region", "version", "properties")}
    session.results["backup_outcomes"] = outcomes
    ct1_compare.print_outcomes(outcomes)
    if "banks" not in facts:
        raise c.StopTest("the backup does not parse as BK4; the file probes are skipped")
    if not probes:
        return

    for index, path in enumerate(c.PROBE_PATHS):
        key = "probe%d" % (index + 1)
        shown = "/" + path.decode().replace("../", "")
        session.say("Reading %s" % shown)
        result = session.results[key] = {"path": shown}
        try:
            camera._sendAdjustControlPacket(0x1001, 0x400F, b"\x00" + path)
            answer = camera._sendAdjustControlPacket(0x1001, 0x4011, b"\x00\xff\x00")
        except c.GuardRefusal:
            raise
        except Exception as exc:
            result["error"] = "%s: %s" % (type(exc).__name__, exc)
            session.say("  no answer: %s" % result["error"])
            if index == 0:
                raise c.StopTest("the known-answer read failed; stopping before the second read")
            break                                     # the last read: its failure is the result
        status = struct.unpack_from("<I", answer)[0] if len(answer) >= 4 else None
        payload = answer[4:]
        result.update(status=status, bytes=len(payload), sha256=c.sha256(payload), answer_bytes=len(answer))
        session.save_bytes("%s.bin" % key, payload)
        session.say("  status %s, %d bytes, SHA-256 %s" % (status, len(payload), result["sha256"]))
        if index == 0:
            want = pred["files"][shown]
            if (len(payload), result["sha256"]) != (want["bytes"], want["sha256"]):
                raise c.StopTest("DeviceInfo.xml does not match the %s file; stopping before the second read" % c.EXPECTED_FIRMWARE)
            session.say("  matches the file in the %s update" % c.EXPECTED_FIRMWARE)


# ------------------------------------------------------------ real USB devices

def libusb_devices():
    """(mass-storage handles, service handles) that libusb can see, Sony only."""
    import usb.core
    from pmca.usb.driver.generic import libusb
    try:
        msc = list(libusb.MscContext().listDevices(c.SONY_VID))
        vendor = list(libusb.VendorSpecificContext().listDevices(c.SONY_VID))
    except usb.core.NoBackendError:
        if sys.platform == "darwin":
            raise c.StopTest("pyusb found no libusb library. Run macos/setup.command again (it installs libusb-package)")
        raise c.StopTest("pyusb found no libusb library. The libusb-win32 driver is not installed yet: "
                         "do the Zadig step for the camera in Mass Storage mode, then run again")
    return msc, [d for d in vendor if d.idProduct in SENSER_PIDS]


def wait_for_service_device(session):
    for _ in range(10):
        time.sleep(0.5)
        try:
            _msc, senser = libusb_devices()
            if len(senser) == 1:
                return senser[0]
        except Exception:
            pass
    return None


def live(session, probes):
    pred = ct1_compare.load_predictions()
    inner = connect(session)
    try:
        phase_b(session, inner, probes, pred)
    finally:
        time.sleep(3)
        c.print_pnp(session, "after the stop request")


def _safe_usb_serial_sha256(dev_handle):
    """Return SHA-256 of USB iSerialNumber descriptor without storing raw serial, or None."""
    try:
        import usb.util
        raw = getattr(dev_handle, "handle", None) or getattr(dev_handle, "dev", None) or dev_handle
        idx = getattr(raw, "iSerialNumber", 0) or 0
        if not idx:
            return None
        serial = usb.util.get_string(raw, idx)
        if serial and serial.strip():
            return c.sha256(serial.strip().encode("utf-8"))
    except Exception:
        pass
    return None


def _try_open_libusb0_service_driver(session, handle):
    """Windows: try opening 054C:0336 via pyusb's libusb0 backend when bound to libusb-win32."""
    import usb.backend.libusb0 as libusb0_mod
    import usb.core
    from pmca.usb.driver.generic import libusb

    backend0 = libusb0_mod.get_backend()
    if backend0 is None:
        return None
    matches = []
    for dev in usb.core.find(find_all=True, idVendor=c.SONY_VID, idProduct=handle.idProduct, backend=backend0) or ():
        iface = next((i for cfg in dev for i in cfg), None)
        if iface is not None and iface.bInterfaceClass == libusb.USB_CLASS_VENDOR_SPECIFIC:
            matches.append(dev)
    if len(matches) != 1:
        return None
    h0 = libusb.UsbDeviceHandle(matches[0], matches[0].idVendor, matches[0].idProduct)
    try:
        drv = libusb.VendorSpecificContext().openDevice(h0)
    except Exception:
        return None
    session.log("senser_libusb0_fallback", pid="0x%04x" % handle.idProduct)
    return drv


def _pnp_shows_libusb0_service(pnp_rows, pid):
    pid_tag = "PID_%04X" % pid
    for row in (pnp_rows or ()):
        iid = (row.get("instance_id") or "").upper()
        svc = (row.get("service") or "").lower()
        if pid_tag in iid and svc == "libusb0":
            return True
    return False


def _open_service_driver(session, handle, pnp_rows=None):
    """Open service device driver; handle Windows libusb1 + libusb-win32 (libusb0) cleanly."""
    from pmca.usb.driver.generic import libusb

    raw_dev = getattr(handle, "handle", None)
    backend_mod = type(getattr(raw_dev, "backend", None)).__module__ if raw_dev is not None else ""
    tried_libusb0 = False
    if sys.platform == "win32" and "libusb1" in backend_mod and _pnp_shows_libusb0_service(pnp_rows, handle.idProduct):
        tried_libusb0 = True
        drv0 = _try_open_libusb0_service_driver(session, handle)
        if drv0 is not None:
            session.results["libusb_backend"] = "usb.backend.libusb0"
            return drv0

    try:
        return libusb.VendorSpecificContext().openDevice(handle)
    except NotImplementedError as exc:
        if sys.platform == "win32" and not tried_libusb0:
            drv0 = _try_open_libusb0_service_driver(session, handle)
            if drv0 is not None:
                session.results["libusb_backend"] = "usb.backend.libusb0"
                return drv0
        raise c.StopTest(c.WINDOWS_SENSER_DRIVER_HELP) from exc


def _msc_retry_exception_types():
    types_list = [TimeoutError]
    try:
        from pmca.usb.driver.generic import GenericUsbException
        types_list.append(GenericUsbException)
    except ImportError:
        pass
    try:
        import usb.core
        if hasattr(usb.core, "USBTimeoutError"):
            types_list.append(usb.core.USBTimeoutError)
        if hasattr(usb.core, "USBError"):
            types_list.append(usb.core.USBError)
    except ImportError:
        pass
    return tuple(types_list)


def _reset_msc_endpoints(inner):
    """Perform USB Bulk-Only Mass Storage Reset (0x21 / 0xFF) and bulk endpoint clear_halt."""
    backend = getattr(inner, "backend", None)
    dev = getattr(backend, "dev", None)
    if backend is not None and hasattr(backend, "classInterfaceRequestOut"):
        try:
            backend.classInterfaceRequestOut(0xFF, 0, 0)
        except Exception:
            pass
    elif dev is not None and hasattr(dev, "ctrl_transfer"):
        try:
            dev.ctrl_transfer(0x21, 0xFF, 0, 0, b"")
        except Exception:
            pass

    eps = list(getattr(inner, "epIn", ()) or ()) + list(getattr(inner, "epOut", ()) or ())
    if not eps and backend is not None and hasattr(backend, "getEndpoints"):
        try:
            eps = [ep.bEndpointAddress for ep in backend.getEndpoints()]
        except Exception:
            eps = []
    for ep in eps:
        if backend is not None and hasattr(backend, "clearHalt"):
            try:
                backend.clearHalt(ep)
            except Exception:
                pass
        elif dev is not None and hasattr(dev, "clear_halt"):
            try:
                dev.clear_halt(ep)
            except Exception:
                pass


def first_msc_contact(session, inner):
    """Run initial MscDevice(inner).getDeviceInfo(); on macOS retry after BOMSR + clear_halt on USB/timeout errors."""
    from pmca.usb import MscDevice

    if sys.platform != "darwin":
        return MscDevice(inner).getDeviceInfo()

    retry_excs = _msc_retry_exception_types()
    try:
        return MscDevice(inner).getDeviceInfo()
    except retry_excs as exc:
        last_exc = exc

    for attempt in range(1, 4):
        session.log("msc_reset_retry", attempt=attempt, error="%s: %s" % (type(last_exc).__name__, last_exc))
        session.say("Initial MSC inquiry failed (%s); sending Bulk-Only Mass Storage Reset and retrying (%d/3)"
                    % (type(last_exc).__name__, attempt))
        _reset_msc_endpoints(inner)
        time.sleep(2)
        try:
            return MscDevice(inner).getDeviceInfo()
        except retry_excs as exc:
            last_exc = exc
            if attempt == 3:
                raise


def connect(session):
    """Find the camera, switch it to service mode if needed, return the service device's driver."""
    c.use_pmca()
    pnp_rows = c.print_pnp(session, "start")
    msc, senser = libusb_devices()
    try:
        session.results["libusb_backend"] = type((msc + senser)[0].handle.backend).__module__
    except Exception:
        session.results["libusb_backend"] = None
    if len(msc) + len(senser) != 1:
        hint = "Unplug other Sony USB devices" if sys.platform == "darwin" else "Check the Zadig step and unplug other Sony USB devices"
        raise c.StopTest("libusb sees %d Sony mass-storage and %d Sony service devices; exactly one camera is "
                         "needed. %s" % (len(msc), len(senser), hint))
    handle = senser[0] if senser else None
    serial_sha = _safe_usb_serial_sha256(handle) if not msc else None
    if msc:
        from pmca.usb.driver.generic import libusb
        from pmca.usb.sony import isSonyMscCamera
        inner = libusb.MscContext().openDevice(msc[0])
        if sys.platform == "darwin":
            inner = take_over_from_macos(session, inner) or inner
        serial_sha = _safe_usb_serial_sha256(getattr(getattr(inner, "backend", None), "dev", None) or msc[0])
        session.log("note", text="SCSI TEST UNIT READY and INQUIRY through PMCA-RE MscDevice")
        info = first_msc_contact(session, inner)
        session.results["msc_usb_id"] = "%04x:%04x" % (msc[0].idVendor, msc[0].idProduct)
        session.results["msc_inquiry"] = {"manufacturer": info.manufacturer, "model": info.model}
        session.say("%s %s is a camera in mass storage mode (%s)"
                    % (info.manufacturer, info.model, session.results["msc_usb_id"]))
        if not isSonyMscCamera(info):
            raise c.StopTest("the mass-storage device does not identify as a Sony camera")
        phase_a(session, inner)
        session.say("Waiting for the camera to switch")
        handle = wait_for_service_device(session)
        pnp_rows = c.print_pnp(session, "after the switch")
        if handle is None:
            there = [r for r in pnp_rows if sys.platform == "win32" and "PID_0336" in (r.get("instance_id") or "").upper()]
            if there:
                session.results["service_device_seen_by_windows"] = c.mask_instance_id(there[0]["instance_id"])
                raise c.StopTest("EXPECTED on a first run: the camera is in service mode (054C:0336) but that "
                                 "device has no libusb driver yet. Leave the camera connected and on, install "
                                 "WinUSB for 'Sony USB Device' (054C:0336) with Zadig, then run this command again")
            if any(e.get("kind") == "phase_a_exchange_ended" for e in session.events):
                msg = ("phase_a ended early and service mode (054C:0336) never enumerated within 5 seconds. "
                       "A 10-second battery pull cold boot is required (a cable replug is not enough)")
                session.say(msg)
                raise c.StopTest(msg)
            raise c.StopTest("the camera did not come back as a service device within 5 seconds")
        if serial_sha is None:
            serial_sha = _safe_usb_serial_sha256(handle)
    session.results["service_interface_class"] = 255         # it was listed by interface class 255
    session.results["camera_usb_identity"] = {
        "msc_usb_id": session.results.get("msc_usb_id"),
        "service_usb_id": "%04x:%04x" % (handle.idVendor, handle.idProduct),
        "serial_sha256": serial_sha,
        "msc_inquiry": session.results.get("msc_inquiry"),
    }
    session.say("Found a camera in service mode")
    service_drv = _open_service_driver(session, handle, pnp_rows=pnp_rows)
    service_dev = getattr(getattr(service_drv, "backend", None), "dev", None)
    if service_dev is not None and hasattr(service_dev, "default_timeout"):
        service_dev.default_timeout = c.SERVICE_USB_TIMEOUT_MS
    return service_drv


def take_over_from_macos(session, inner):
    """macOS keeps its own mass-storage driver on the camera. libusb can talk to it only once that driver lets go,
    which macOS allows only as root (and, on macOS 27.2, only when started from Terminal with Removable Volumes
    access). The card is unmounted first; then PMCA-RE's UsbBackend.reset() detaches the driver from interface 0,
    we verify interface 0 no longer reports a kernel driver attached, and we probe claim_interface(0) +
    release_interface(0) because Darwin's is_kernel_driver_active(0) can return False when IOUSBMassStorageDriver
    still holds exclusive ownership. Nothing is sent to the camera here."""
    import os
    import time
    import usb.core
    import usb.util
    if os.geteuid() != 0:
        raise c.StopTest("macOS holds the camera with its own mass-storage driver, and taking it over needs admin "
                         "rights. Run the launchers in the macos folder: they ask for your password")
    c.unmount_sony_disks(session)
    try:
        inner.reset()
    except usb.core.USBError as exc:
        session.log("macos_detach_failed", error=str(exc))
        raise c.StopTest(
            "macOS did not let go of the camera's mass-storage driver (%s). "
            "On macOS 27+, run directly from Terminal.app (or click 'Use Terminal Instead') and check "
            "Removable Volumes permission. Nothing was sent to the camera." % exc
        )

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        try:
            rows = c.ioreg_sony_devices()
        except Exception:
            break
        if not rows or not any("IOUSBMassStorage" in (row.get("service") or "") for row in rows):
            break
        time.sleep(0.15)

    dev = getattr(getattr(inner, "backend", None), "dev", None)
    if dev is not None:
        is_active = getattr(dev, "is_kernel_driver_active", None)
        if callable(is_active):
            try:
                still_active = bool(is_active(0))
            except NotImplementedError:
                still_active = False
            except usb.core.USBError as exc:
                session.log("macos_detach_check_failed", interface=0, error=str(exc))
                raise c.StopTest(
                    "macOS could not verify that its mass-storage driver detached from interface 0 (%s). "
                    "On macOS 27+, processes launched outside Terminal.app cannot capture USB Mass Storage even "
                    "as root — run directly from Terminal.app (or click 'Use Terminal Instead') and allow "
                    "Removable Volumes access. Nothing was sent to the camera." % exc
                )
            if still_active:
                session.log("macos_detach_still_active", interface=0)
                raise c.StopTest(
                    "macOS kept its mass-storage driver attached to interface 0 even after reset(). "
                    "On macOS 27+, non-Terminal launchers (such as IDE terminals, app wrappers, or launchd jobs, "
                    "even as root) do not receive USB capture attribution — run directly from Terminal.app "
                    "(or click 'Use Terminal Instead') and check System Settings > Privacy & Security > "
                    "Files & Folders > Removable Volumes. Nothing was sent to the camera."
                )
        time.sleep(0.15)
        last_exc = None
        reopened = False
        for attempt in range(10):
            try:
                usb.util.claim_interface(dev, 0)
                last_exc = None
                break
            except usb.core.USBError as exc:
                last_exc = exc
                if attempt == 3 and not reopened:
                    reopened = True
                    try:
                        usb.util.dispose_resources(dev)
                    except Exception:
                        pass
                    try:
                        msc_new, _ = libusb_devices()
                        if len(msc_new) == 1:
                            from pmca.usb.driver.generic import libusb
                            inner = libusb.MscContext().openDevice(msc_new[0])
                            new_dev = getattr(getattr(inner, "backend", None), "dev", None)
                            if new_dev is not None:
                                dev = new_dev
                    except Exception:
                        pass
                time.sleep(0.3)
        if last_exc is not None:
            session.log("macos_claim_failed", interface=0, error="%s: %s" % (type(last_exc).__name__, last_exc))
            raise c.StopTest(
                "macOS did not let go of the camera's mass-storage driver "
                "(claiming interface 0 failed: %s). On macOS (especially macOS 27+), USB Mass Storage capture "
                "requires Removable Volumes permission and Terminal attribution — non-Terminal hosts (IDE "
                "terminals, app wrappers, or launchd jobs) can fail even as root (click Allow if prompted, "
                "check System Settings > Privacy & Security > Files & Folders > Removable Volumes, or run "
                "directly in Terminal.app / click 'Use Terminal Instead'). Nothing was sent." % last_exc
            )
        if hasattr(usb.util, "release_interface"):
            try:
                usb.util.release_interface(dev, 0)
            except usb.core.USBError as exc:
                session.log(
                    "note",
                    text="macOS interface 0 probe release returned %s: %s" % (type(exc).__name__, exc),
                )

    session.log("note", text="macOS mass-storage driver detached through PMCA-RE UsbBackend.reset")
    session.say("macOS let go of the camera")
    return inner


# ------------------------------------------------------------ dry run

def dry_run_lines():
    """Run the real stage code and the real PMCA-RE classes against the simulated camera."""
    import contextlib
    import io
    import ct1_sim
    c.use_pmca()
    pred = ct1_compare.load_predictions()
    session = c.Session("dry_run", write=False)
    msc = ct1_sim.SimDriver("msc")
    senser = ct1_sim.SimDriver("senser", ct1_sim.default_backup(), ct1_sim.default_files())
    with contextlib.redirect_stdout(io.StringIO()):
        phase_a(session, msc)
        phase_b(session, senser, True, pred)
    if msc.unexpected or senser.unexpected:
        raise AssertionError("simulated camera saw something off the list: %r" % (msc.unexpected + senser.unexpected))
    lines, device, auth = [], None, 0

    def flush_auth():
        nonlocal auth
        if auth:
            lines.append("  %d authentication packets of 516 bytes on bulk endpoint 0 "
                         "(PMCA-RE SonySenserAuthDevice.authenticate)" % auth)
            auth = 0

    for e in session.events:
        if e.get("dev") and e["dev"] != device:
            flush_auth()
            device = e["dev"]
            lines.append("To the mass-storage device (after SCSI TEST UNIT READY and INQUIRY):" if device == "msc"
                         else "To the service device 054C:0336:")
        if e["kind"] == "usb_vendor_out":
            flush_auth()
            lines.append("  vendor request out: request %d, value %s, index %s, no data  (%s)"
                         % (e["request"], e["value"], e["index"], e["name"]))
        elif e["kind"] == "usb_out" and e["bytes"] == 516:
            auth += 1
        elif e["kind"] == "service_out":
            flush_auth()
            body = bytes.fromhex(e["hex"])
            lines.append("  service packet type 0x%02x, body %s  (%s%s)"
                         % (e["pfunc"], body.hex(" "), e["name"],
                            ": " + body[5:].decode() if e["name"] == "SET_FILE_PATH" else ""))
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--list", action="store_true")
    mode.add_argument("--go", action="store_true")
    parser.add_argument("--firmware-shown", help="the version the camera's menu shows (must be 6.02)")
    parser.add_argument("--no-probes", action="store_true", help="backup only; skip the two file reads")
    args = parser.parse_args()

    if args.dry_run:
        print("Stage 2 and 3 would send, in this order:")
        print("\n".join(dry_run_lines()))
        return
    if args.list:
        try:
            c.use_pmca()
            session = c.Session("list", write=False)
            c.print_pnp(session, "now")
            msc, senser = libusb_devices()
        except c.StopTest as exc:
            print(exc, file=sys.stderr)
            raise SystemExit(1)
        print("libusb sees: %d Sony mass-storage device(s) %s, %d Sony service device(s) %s"
              % (len(msc), ["%04x:%04x" % (d.idVendor, d.idProduct) for d in msc],
                 len(senser), ["%04x:%04x" % (d.idVendor, d.idProduct) for d in senser]))
        print("Nothing was sent to any device.")
        return
    if args.firmware_shown != c.EXPECTED_FIRMWARE:
        raise SystemExit("Pass --firmware-shown with the version on the camera's menu. CT1 is prepared for "
                         "%s only; anything else stops here." % c.EXPECTED_FIRMWARE)
    with c.Session("stage2_service") as session:
        session.results["firmware_shown_on_camera"] = args.firmware_shown
        live(session, not args.no_probes)
        print("No setting was written and no file was written to the camera.")
    if session.status in ("stopped", "failed"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
