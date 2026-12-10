package org.opengatestudio.android

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.usb.UsbDevice
import android.hardware.usb.UsbDeviceConnection
import android.hardware.usb.UsbEndpoint
import android.hardware.usb.UsbInterface
import android.hardware.usb.UsbManager
import android.os.Build
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Clean-room Android USB Host bridge backing `opengate_android.usb_bridge_shim`.
 *
 * Handles Sony VID 0x054C enumeration, forceful kernel MSC driver detachment via
 * `claimInterface(iface, true)`, 30s service-mode permission waiting across USB replugs,
 * and cooperative cancellation between steps.
 */
class UsbBridge(private val context: Context) {
    companion object {
        const val SONY_VID: Int = 0x054C
        const val DEFAULT_PERMISSION_TIMEOUT_MS: Long = 30_000L
        private const val ACTION_USB_PERMISSION = "org.opengatestudio.android.USB_PERMISSION"
        private const val MAX_BULK_CHUNK_BYTES: Int = 16_384
        private const val CLAIM_RETRY_ATTEMPTS: Int = 3
        private const val CLAIM_RETRY_DELAY_MS: Long = 150L
    }

    data class OpenHandle(
        val device: UsbDevice,
        val connection: UsbDeviceConnection,
        val claimedInterfaces: List<UsbInterface>,
        val endpointsByAddress: Map<Int, UsbEndpoint>
    )

    private val usbManager: UsbManager =
        context.getSystemService(Context.USB_SERVICE) as UsbManager
    private val openHandles = ConcurrentHashMap<Int, OpenHandle>()

    @Volatile
    private var lastErrorMessage: String = ""

    fun getLastErrorMessage(): String = lastErrorMessage

    fun findDevices(vendorId: Int?): List<Map<String, Any>> {
        val targetVid = vendorId ?: SONY_VID
        return usbManager.deviceList.values
            .filter { it.vendorId == targetVid }
            .sortedBy { it.deviceId }
            .map { dev ->
                val ifaces = (0 until dev.interfaceCount).map { idx ->
                    val iface = dev.getInterface(idx)
                    val eps = (0 until iface.endpointCount).map { eIdx ->
                        val ep = iface.getEndpoint(eIdx)
                        mapOf(
                            "address" to ep.address,
                            "attributes" to ep.attributes,
                            "maxPacketSize" to ep.maxPacketSize
                        )
                    }
                    mapOf(
                        "number" to iface.id,
                        "alternateSetting" to iface.alternateSetting,
                        "interfaceClass" to iface.interfaceClass,
                        "interfaceSubclass" to iface.interfaceSubclass,
                        "interfaceProtocol" to iface.interfaceProtocol,
                        "endpoints" to eps
                    )
                }
                val hasPerm = runCatching { usbManager.hasPermission(dev) }.getOrDefault(false)
                val serial = runCatching {
                    if (hasPerm) dev.serialNumber ?: "" else ""
                }.getOrDefault("")
                val productName = runCatching { dev.productName ?: "" }.getOrDefault("")
                mapOf(
                    "deviceId" to dev.deviceId,
                    "idVendor" to dev.vendorId,
                    "idProduct" to dev.productId,
                    "productName" to productName,
                    "serialNumber" to serial,
                    "hasPermission" to hasPerm,
                    "interfaces" to ifaces
                )
            }
    }

    fun findDevicesJson(vendorId: Int?): String {
        val targetVid = vendorId ?: SONY_VID
        val arr = JSONArray()
        usbManager.deviceList.values
            .filter { it.vendorId == targetVid }
            .sortedBy { it.deviceId }
            .forEach { dev ->
                val ifacesArr = JSONArray()
                for (idx in 0 until dev.interfaceCount) {
                    val iface = dev.getInterface(idx)
                    val epsArr = JSONArray()
                    for (eIdx in 0 until iface.endpointCount) {
                        val ep = iface.getEndpoint(eIdx)
                        epsArr.put(
                            JSONObject().apply {
                                put("address", ep.address)
                                put("attributes", ep.attributes)
                                put("maxPacketSize", ep.maxPacketSize)
                            }
                        )
                    }
                    ifacesArr.put(
                        JSONObject().apply {
                            put("number", iface.id)
                            put("alternateSetting", iface.alternateSetting)
                            put("interfaceClass", iface.interfaceClass)
                            put("interfaceSubclass", iface.interfaceSubclass)
                            put("interfaceProtocol", iface.interfaceProtocol)
                            put("endpoints", epsArr)
                        }
                    )
                }
                val hasPerm = runCatching { usbManager.hasPermission(dev) }.getOrDefault(false)
                val serial = runCatching {
                    if (hasPerm) dev.serialNumber ?: "" else ""
                }.getOrDefault("")
                val productName = runCatching { dev.productName ?: "" }.getOrDefault("")
                arr.put(
                    JSONObject().apply {
                        put("deviceId", dev.deviceId)
                        put("idVendor", dev.vendorId)
                        put("idProduct", dev.productId)
                        put("productName", productName)
                        put("serialNumber", serial)
                        put("hasPermission", hasPerm)
                        put("interfaces", ifacesArr)
                    }
                )
            }
        return arr.toString()
    }

    fun openAndClaim(deviceId: Int, timeoutMs: Int): Int? {
        lastErrorMessage = ""
        val device = usbManager.deviceList.values.firstOrNull { it.deviceId == deviceId }
        if (device == null) {
            lastErrorMessage = "USB device $deviceId disconnected before open"
            return null
        }

        if (!usbManager.hasPermission(device)) {
            val granted = requestPermissionBlocking(device, timeoutMs.toLong())
            if (!granted) {
                lastErrorMessage = "USB permission denied or timed out for 054c:%04x".format(device.productId)
                return null
            }
        }

        close(deviceId)
        val connection = usbManager.openDevice(device)
        if (connection == null) {
            lastErrorMessage = "UsbManager.openDevice returned null for 054c:%04x".format(device.productId)
            return null
        }

        val claimed = mutableListOf<UsbInterface>()
        val endpoints = mutableMapOf<Int, UsbEndpoint>()

        for (attempt in 0 until CLAIM_RETRY_ATTEMPTS) {
            claimed.clear()
            endpoints.clear()
            for (i in 0 until device.interfaceCount) {
                val iface = device.getInterface(i)
                // Force-claim detaches Android's built-in USB Mass Storage driver.
                if (connection.claimInterface(iface, true)) {
                    claimed.add(iface)
                    for (e in 0 until iface.endpointCount) {
                        val ep = iface.getEndpoint(e)
                        endpoints[ep.address] = ep
                    }
                }
            }
            if (claimed.isNotEmpty()) break
            if (attempt + 1 < CLAIM_RETRY_ATTEMPTS) {
                runCatching { Thread.sleep(CLAIM_RETRY_DELAY_MS) }
            }
        }

        if (claimed.isEmpty()) {
            connection.close()
            lastErrorMessage =
                "claimInterface(force=true) failed for ${device.interfaceCount} interface(s) on 054c:%04x".format(
                    device.productId
                )
            return null
        }

        openHandles[deviceId] = OpenHandle(device, connection, claimed, endpoints)
        return deviceId
    }

    fun bulkRead(handleId: Int, epAddress: Int, length: Int, timeoutMs: Int): ByteArray {
        val handle = openHandles[handleId] ?: error("Unknown USB handle $handleId")
        val endpoint = handle.endpointsByAddress[epAddress]
            ?: error("Unknown IN endpoint 0x${epAddress.toString(16)}")
        val reqLen = length.coerceIn(0, MAX_BULK_CHUNK_BYTES)
        if (reqLen == 0) return ByteArray(0)
        val buf = ByteArray(reqLen)
        val n = handle.connection.bulkTransfer(endpoint, buf, reqLen, timeoutMs)
        if (n < 0) error("bulkTransfer read failed ($n)")
        return buf.copyOf(n)
    }

    fun bulkWrite(handleId: Int, epAddress: Int, data: ByteArray, timeoutMs: Int): Int {
        val handle = openHandles[handleId] ?: error("Unknown USB handle $handleId")
        val endpoint = handle.endpointsByAddress[epAddress]
            ?: error("Unknown OUT endpoint 0x${epAddress.toString(16)}")
        if (data.isEmpty()) {
            val n = handle.connection.bulkTransfer(endpoint, data, 0, 0, timeoutMs)
            if (n < 0) error("bulkTransfer zero-length write failed ($n)")
            return 0
        }
        var offset = 0
        while (offset < data.size) {
            val chunk = minOf(MAX_BULK_CHUNK_BYTES, data.size - offset)
            val n = handle.connection.bulkTransfer(endpoint, data, offset, chunk, timeoutMs)
            if (n <= 0) error("bulkTransfer write failed ($n) at offset $offset/${data.size}")
            offset += n
        }
        return offset
    }

    fun controlTransferIn(
        handleId: Int,
        requestType: Int,
        request: Int,
        value: Int,
        index: Int,
        length: Int,
        timeoutMs: Int
    ): ByteArray {
        val handle = openHandles[handleId] ?: error("Unknown USB handle $handleId")
        val buf = ByteArray(length)
        val n = handle.connection.controlTransfer(
            requestType,
            request,
            value,
            index,
            buf,
            buf.size,
            timeoutMs
        )
        if (n < 0) error("controlTransfer IN failed ($n)")
        return buf.copyOf(n)
    }

    fun controlTransferOut(
        handleId: Int,
        requestType: Int,
        request: Int,
        value: Int,
        index: Int,
        data: ByteArray,
        timeoutMs: Int
    ): Int {
        val handle = openHandles[handleId] ?: error("Unknown USB handle $handleId")
        val buf = if (data.isEmpty()) null else data
        val n = handle.connection.controlTransfer(
            requestType,
            request,
            value,
            index,
            buf,
            data.size,
            timeoutMs
        )
        if (n < 0) error("controlTransfer OUT failed ($n)")
        return n
    }

    fun clearHalt(handleId: Int, epAddress: Int) {
        val handle = openHandles[handleId] ?: error("Unknown USB handle $handleId")
        val n = handle.connection.controlTransfer(
            0x02, // USB_DIR_OUT | USB_TYPE_STANDARD | USB_RECIP_ENDPOINT
            0x01, // USB_REQ_CLEAR_FEATURE
            0,    // ENDPOINT_HALT
            epAddress,
            null,
            0,
            5_000
        )
        if (n < 0) error("clearHalt failed ($n) on 0x${epAddress.toString(16)}")
    }

    fun controlTransfer(
        handleId: Int,
        requestType: Int,
        request: Int,
        value: Int,
        index: Int,
        dataOrLength: Any,
        timeoutMs: Int
    ): Any {
        return when (dataOrLength) {
            is Int -> controlTransferIn(handleId, requestType, request, value, index, dataOrLength, timeoutMs)
            is ByteArray -> controlTransferOut(handleId, requestType, request, value, index, dataOrLength, timeoutMs)
            else -> error("Unsupported controlTransfer payload: $dataOrLength")
        }
    }

    fun close(handleId: Int) {
        val handle = openHandles.remove(handleId) ?: return
        handle.claimedInterfaces.forEach { iface ->
            runCatching { handle.connection.releaseInterface(iface) }
        }
        runCatching { handle.connection.close() }
    }

    private fun requestPermissionBlocking(device: UsbDevice, timeoutMs: Long): Boolean {
        val granted = AtomicBoolean(false)
        val latch = CountDownLatch(1)

        val receiver = object : BroadcastReceiver() {
            override fun onReceive(ctx: Context?, intent: Intent?) {
                if (intent?.action == ACTION_USB_PERMISSION) {
                    val eventDev = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                        intent.getParcelableExtra(UsbManager.EXTRA_DEVICE, UsbDevice::class.java)
                    } else {
                        @Suppress("DEPRECATION")
                        intent.getParcelableExtra(UsbManager.EXTRA_DEVICE)
                    }
                    if (eventDev != null && eventDev.deviceId != device.deviceId) {
                        return
                    }
                    val allowed = intent.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, false) ||
                        usbManager.hasPermission(device)
                    granted.set(allowed)
                    latch.countDown()
                }
            }
        }

        val flags = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE
        } else {
            PendingIntent.FLAG_UPDATE_CURRENT
        }
        val permissionIntent = Intent(ACTION_USB_PERMISSION).apply {
            setPackage(context.packageName)
        }
        val permIntent = PendingIntent.getBroadcast(context, device.deviceId, permissionIntent, flags)
        val filter = IntentFilter(ACTION_USB_PERMISSION)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            context.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            @Suppress("DEPRECATION")
            context.registerReceiver(receiver, filter)
        }

        try {
            usbManager.requestPermission(device, permIntent)
            val waitMs = timeoutMs.coerceAtLeast(DEFAULT_PERMISSION_TIMEOUT_MS)
            val deadline = System.currentTimeMillis() + waitMs
            while (System.currentTimeMillis() < deadline) {
                if (usbManager.hasPermission(device)) {
                    granted.set(true)
                    break
                }
                if (latch.await(250L, TimeUnit.MILLISECONDS)) {
                    break
                }
            }
        } finally {
            runCatching { context.unregisterReceiver(receiver) }
        }
        return granted.get() || usbManager.hasPermission(device)
    }
}
