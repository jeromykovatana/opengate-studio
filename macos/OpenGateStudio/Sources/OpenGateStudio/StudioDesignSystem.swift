import AppKit
import OpenGateStudioCore
import SwiftUI

// MARK: - Shared Surfaces & Badges

public struct StudioSurface<Content: View>: View {
    private let accent: Color?
    private let cornerRadius: CGFloat
    private let padding: CGFloat
    @ViewBuilder private let content: () -> Content

    public init(
        accent: Color? = nil,
        cornerRadius: CGFloat = 12,
        padding: CGFloat = 16,
        @ViewBuilder content: @escaping () -> Content
    ) {
        self.accent = accent
        self.cornerRadius = cornerRadius
        self.padding = padding
        self.content = content
    }

    public var body: some View {
        content()
            .padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .fill(Color(nsColor: .controlBackgroundColor))
            )
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .strokeBorder(
                        accent?.opacity(0.32) ?? Color.primary.opacity(0.08),
                        lineWidth: 1
                    )
            )
    }
}

public struct StudioStatusPill: View {
    private let text: String
    private let systemImage: String?
    private let color: Color

    public init(_ text: String, systemImage: String? = nil, color: Color = .secondary) {
        self.text = text
        self.systemImage = systemImage
        self.color = color
    }

    public var body: some View {
        HStack(spacing: 4) {
            if let systemImage {
                Image(systemName: systemImage)
            }
            Text(text)
        }
        .font(.caption.weight(.semibold))
        .padding(.horizontal, 9)
        .padding(.vertical, 3.5)
        .background(color.opacity(0.14))
        .foregroundStyle(color)
        .clipShape(Capsule())
    }
}

public struct StudioCallout: View {
    private let icon: String
    private let color: Color
    private let title: String
    private let detail: String

    public init(icon: String, color: Color, title: String, detail: String) {
        self.icon = icon
        self.color = color
        self.title = title
        self.detail = detail
    }

    public var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: icon)
                .font(.callout.weight(.semibold))
                .foregroundStyle(color)
                .frame(width: 18, alignment: .center)
                .padding(.top, 1)

            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.callout.weight(.semibold))
                    .foregroundStyle(color)
                Text(detail)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(11)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .fill(color.opacity(0.09))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .strokeBorder(color.opacity(0.28), lineWidth: 1)
        )
    }
}

// MARK: - Body Setup Profile

public struct BodySetupProfile {
    public let bodyId: String
    public let shortModelName: String
    public let displayName: String
    public let requiredFirmware: String
    public let firmwareBadge: String
    public let firmwareCaution: String?
    public let bodySpecificMovieSetting: String?
    public let powerSaveDetail: String
    public let hasMonitorPowerSave: Bool
    public let stillsModeTitle: String
    public let stillsShortHint: String
    public let stillsModeInstruction: String
    public let isFX3: Bool
    public let isPowerSwitchResetBody: Bool

    public static func forBody(id: String, bodyInfo: BodyInfo?) -> BodySetupProfile {
        switch id {
        case "a7s3_501":
            let fw = bodyInfo?.firmware ?? "5.01"
            return BodySetupProfile(
                bodyId: id,
                shortModelName: "Sony a7S III",
                displayName: bodyInfo?.displayName ?? "a7S III 5.01",
                requiredFirmware: fw,
                firmwareBadge: "a7S III -> Ver. \(fw)",
                firmwareCaution: nil,
                bodySpecificMovieSetting: nil,
                powerSaveDetail: "MENU > Setup > Power Setting Option: Power Save Start Time = Off · Power Save by Monitor = Off · Auto Power OFF Temp. = High",
                hasMonitorPowerSave: true,
                stillsModeTitle: "Mode Dial -> Stills",
                stillsShortHint: "top dial on M / S / A / P",
                stillsModeInstruction: "Turn the top mode dial to a Stills position (M / S / A / P) before booting.",
                isFX3: false,
                isPowerSwitchResetBody: true
            )
        case "fx3_702":
            let fw = bodyInfo?.firmware ?? "7.02"
            return BodySetupProfile(
                bodyId: id,
                shortModelName: "Sony FX3",
                displayName: bodyInfo?.displayName ?? "FX3 7.02",
                requiredFirmware: fw,
                firmwareBadge: "FX3 -> Ver. \(fw) (ILME-FX3 only)",
                firmwareCaution: "Verify Model Name is ILME-FX3 (NOT ILME-FX3A) in MENU > Setup > Setup Option > Version.",
                bodySpecificMovieSetting: "De-Squeeze Display = Off",
                powerSaveDetail: "MENU > Setup > Power Setting Option: Power Save Start Time = Off · Auto Power OFF Temp. = High",
                hasMonitorPowerSave: false,
                stillsModeTitle: "MODE Button -> Stills",
                stillsShortHint: "MODE button set to Stills",
                stillsModeInstruction: "Press the MODE button and select Stills before connecting USB.",
                isFX3: true,
                isPowerSwitchResetBody: false
            )
        case "fx3a_200", "fx3a_202":
            let defaultFw = id == "fx3a_202" ? "2.02" : "2.00"
            let fw = bodyInfo?.firmware ?? defaultFw
            return BodySetupProfile(
                bodyId: id,
                shortModelName: "Sony FX3A",
                displayName: bodyInfo?.displayName ?? "ILME-FX3A (FX3A) \(fw)",
                requiredFirmware: fw,
                firmwareBadge: "FX3A -> Ver. \(fw) (ILME-FX3A only)",
                firmwareCaution: "Verify Model Name is ILME-FX3A (NOT ILME-FX3) in MENU > Setup > Setup Option > Version.",
                bodySpecificMovieSetting: "De-Squeeze Display = Off",
                powerSaveDetail: "MENU > Setup > Power Setting Option: Power Save Start Time = Off · Auto Power OFF Temp. = High",
                hasMonitorPowerSave: false,
                stillsModeTitle: "MODE Button -> Stills",
                stillsShortHint: "MODE button set to Stills",
                stillsModeInstruction: "Press the MODE button and select Stills before connecting USB.",
                isFX3: true,
                isPowerSwitchResetBody: false
            )
        case "fx30_601":
            let fw = bodyInfo?.firmware ?? "6.01"
            return BodySetupProfile(
                bodyId: id,
                shortModelName: "Sony FX30",
                displayName: bodyInfo?.displayName ?? "ILME-FX30 (FX30) \(fw)",
                requiredFirmware: fw,
                firmwareBadge: "FX30 -> Ver. \(fw)",
                firmwareCaution: nil,
                bodySpecificMovieSetting: "De-Squeeze Display = Off · File Format = XAVC HS 4K / XAVC S 4K / XAVC S-I 4K",
                powerSaveDetail: "MENU > Setup > Power Setting Option: Power Save Start Time = Off · Auto Power OFF Temp. = High",
                hasMonitorPowerSave: false,
                stillsModeTitle: "MODE Button -> Stills",
                stillsShortHint: "MODE button set to Stills",
                stillsModeInstruction: "Press the MODE button and select Stills before connecting USB.",
                isFX3: false,
                isPowerSwitchResetBody: false
            )
        case "a6700_200":
            let fw = bodyInfo?.firmware ?? "2.00"
            return BodySetupProfile(
                bodyId: id,
                shortModelName: "Sony a6700",
                displayName: bodyInfo?.displayName ?? "ILCE-6700 (A6700) \(fw)",
                requiredFirmware: fw,
                firmwareBadge: "a6700 -> Ver. \(fw)",
                firmwareCaution: nil,
                bodySpecificMovieSetting: "Auto Framing = Off · Focus Map = Off",
                powerSaveDetail: "MENU > Setup > Power Setting Option: Power Save Start Time = Off · Power Save by Monitor = Off · Auto Power OFF Temp. = High",
                hasMonitorPowerSave: true,
                stillsModeTitle: "Still/Movie/S&Q Switch -> Still",
                stillsShortHint: "Still/Movie/S&Q switch on Still + dial on M / S / A / P",
                stillsModeInstruction: "Set the Still/Movie/S&Q switch to Still and mode dial to M / S / A / P before connecting USB.",
                isFX3: false,
                isPowerSwitchResetBody: false
            )
        case "a7iv_602":
            let fw = bodyInfo?.firmware ?? "6.02"
            return BodySetupProfile(
                bodyId: id,
                shortModelName: "Sony a7 IV",
                displayName: bodyInfo?.displayName ?? "ILCE-7M4 (A7 IV) \(fw)",
                requiredFirmware: fw,
                firmwareBadge: "a7 IV -> Ver. \(fw)",
                firmwareCaution: nil,
                bodySpecificMovieSetting: "APS-C S35 Shooting = Off · Auto Framing = Off",
                powerSaveDetail: "MENU > Setup > Power Setting Option: Power Save Start Time = Off · Power Save by Monitor = Off · Auto Power OFF Temp. = High",
                hasMonitorPowerSave: true,
                stillsModeTitle: "Still/Movie/S&Q Dial -> Still",
                stillsShortHint: "Still/Movie/S&Q dial on Still + mode dial on M / S / A / P",
                stillsModeInstruction: "Set the Still/Movie/S&Q sub-dial to Still and top mode dial to M / S / A / P before connecting USB.",
                isFX3: false,
                isPowerSwitchResetBody: false
            )
        case "a7c_203":
            let fw = bodyInfo?.firmware ?? "2.03"
            return BodySetupProfile(
                bodyId: id,
                shortModelName: "Sony a7C",
                displayName: bodyInfo?.displayName ?? "a7C 2.03",
                requiredFirmware: fw,
                firmwareBadge: "a7C -> Ver. \(fw)",
                firmwareCaution: nil,
                bodySpecificMovieSetting: "File Format = XAVC S 4K · 24p 100M",
                powerSaveDetail: "MENU > Setup > Power Setting Option: Power Save Start Time = Off · Power Save by Monitor = Off · Auto Power OFF Temp. = High",
                hasMonitorPowerSave: true,
                stillsModeTitle: "Mode Dial -> Stills",
                stillsShortHint: "top dial on M / S / A / P",
                stillsModeInstruction: "Turn the top mode dial to a Stills position (M / S / A / P) before connecting USB.",
                isFX3: false,
                isPowerSwitchResetBody: true
            )
        case "zve10_203":
            let fw = bodyInfo?.firmware ?? "2.03"
            return BodySetupProfile(
                bodyId: id,
                shortModelName: "Sony ZV-E10",
                displayName: bodyInfo?.displayName ?? "ZV-E10 2.03",
                requiredFirmware: fw,
                firmwareBadge: "ZV-E10 -> Ver. \(fw)",
                firmwareCaution: nil,
                bodySpecificMovieSetting: "File Format = XAVC S 4K · 24p 100M",
                powerSaveDetail: "MENU > Setup > Power Setting Option: Power Save Start Time = Off · Power Save by Monitor = Off · Auto Power OFF Temp. = High",
                hasMonitorPowerSave: true,
                stillsModeTitle: "Still/Movie/S&Q Button -> Still",
                stillsShortHint: "Still/Movie/S&Q set to Still",
                stillsModeInstruction: "Press the top Still/Movie/S&Q button until the camera is in Stills mode.",
                isFX3: false,
                isPowerSwitchResetBody: true
            )
        default:
            let fw = bodyInfo?.firmware ?? "2.02"
            return BodySetupProfile(
                bodyId: id,
                shortModelName: "Sony ZV-E1",
                displayName: bodyInfo?.displayName ?? "ZV-E1 2.02",
                requiredFirmware: fw,
                firmwareBadge: "ZV-E1 -> Ver. \(fw)",
                firmwareCaution: nil,
                bodySpecificMovieSetting: "Auto Framing = Off",
                powerSaveDetail: "MENU > Setup > Power Setting Option: Power Save Start Time = Off · Power Save by Monitor = Off · Auto Power OFF Temp. = High",
                hasMonitorPowerSave: true,
                stillsModeTitle: "Still/Movie/S&Q Button -> Still",
                stillsShortHint: "Still/Movie/S&Q set to Still",
                stillsModeInstruction: "Press the top Still/Movie/S&Q button until the camera is in Stills mode.",
                isFX3: false,
                isPowerSwitchResetBody: true
            )
        }
    }
}

// MARK: - Modular Feature Pack Metadata

public enum PackStabilityTier {
    case recommended
    case experimental
    case untestedHardware

    public var badgeText: String {
        switch self {
        case .recommended: return "Recommended"
        case .experimental: return "Experimental"
        case .untestedHardware: return "Untested"
        }
    }

    public var color: Color {
        switch self {
        case .recommended: return .green
        case .experimental: return .orange
        case .untestedHardware: return .orange
        }
    }
}

public struct ModularPackDescriptor: Identifiable {
    public let id: String
    public let title: String
    public let subtitle: String
    public let icon: String
    public let tier: PackStabilityTier

    public static func descriptor(for packId: String, bodyId: String) -> ModularPackDescriptor {
        switch packId {
        case "core_open_gate":
            let coreSubtitle: String
            if bodyId == "a7c_203" {
                coreSubtitle = "Enables DFE-matched full 6000x4000 3:2 open-gate readout (NTSC/PAL auto-detect) squeezed into 3840x2160 XAVC S 4K."
            } else if bodyId == "zve10_203" {
                coreSubtitle = "Enables full 6000x4000 3:2 sensor readout squeezed into 3840x2160 XAVC S 4K (1.185x post vertical de-squeeze)."
            } else {
                coreSubtitle = "Enables 3840x2560 full-sensor 3:2 readout in volatile RAM."
            }
            return ModularPackDescriptor(
                id: packId,
                title: "Open-Gate 3:2 Core",
                subtitle: coreSubtitle,
                icon: "camera.aperture",
                tier: .recommended
            )
        case "dfe_diag_guard":
            return ModularPackDescriptor(
                id: packId,
                title: "DFE Refresh Guard & Logging",
                subtitle: "Standalone S-Ele Refresh norestart (.text branch) and DrvSgc0Start DFE diagnostic logging (0x0f) in volatile RAM (already bundled inside Open-Gate Core).",
                icon: "stethoscope",
                tier: .untestedHardware
            )
        case "movie_nr_off":
            return ModularPackDescriptor(
                id: packId,
                title: "Movie Noise Reduction Off",
                subtitle: "Bypasses CAMNRMOV Y/C noise reduction across all ISOs in volatile RAM.",
                icon: "wand.and.stars",
                tier: .untestedHardware
            )
        case "scinetone_gamma":
            return ModularPackDescriptor(
                id: packId,
                title: "S-Cinetone Gamma (PP Cine1)",
                subtitle: "Loads a clean-room analytic 1025-entry S-Cinetone transfer curve into Picture Profile Cine1 (Bank 0/1) in volatile RAM.",
                icon: "paintpalette",
                tier: .untestedHardware
            )
        case "raster_2560":
            return ModularPackDescriptor(
                id: packId,
                title: "True 3840x2560 3:2 Raster",
                subtitle: "Experimental native 3840x2560 H.264 output across movie size, encoder, and MP4 muxer (leave off for Safe Daily 3:2).",
                icon: "aspectratio",
                tier: .experimental
            )
        case "mp4_3x2":
            return ModularPackDescriptor(
                id: packId,
                title: "Native 3:2 MP4 & Gyro",
                subtitle: "Writes native 3840x2560 MP4 dimensions and preserves Sony rtmd gyro metadata.",
                icon: "film.stack",
                tier: .recommended
            )
        case "anamorphic_3x2":
            return ModularPackDescriptor(
                id: packId,
                title: "Native 3:2 Auto-Desqueeze MP4 & Gyro",
                subtitle: "Tags squeezed 3840x2160 open-gate clips with 3:2 auto-desqueeze container/VPRF metadata and NonRealTimeMeta XML aspectRatio=\"3:2\" while preserving Sony rtmd gyro.",
                icon: "film.stack",
                tier: .recommended
            )
        case "hfr_fallback":
            return ModularPackDescriptor(
                id: packId,
                title: "HFR 16:9 Auto-Fallback (50p / 60p / 120p)",
                subtitle: "3840x2560 3:2 at 24p/25p/30p with seamless 16:9 fallback at 50p/60p/120p & S35 (replaces mp4_3x2, screen_3x2, hdmi32).",
                icon: "arrow.triangle.2.circlepath",
                tier: .experimental
            )
        case "screen_3x2":
            let screenTitle: String
            let screenSubtitle: String
            switch bodyId {
            case "fx3_702", "fx3a_200", "fx3a_202", "fx30_601":
                screenTitle = "3:2 Rear LCD & Native De-Squeeze"
                screenSubtitle = "Uncropped 3:2 viewfinder framing with live aspect cycle or native de-squeeze."
            case "a6700_200", "a7iv_602":
                screenTitle = "3:2 Rear LCD Fill & Focus Frames"
                screenSubtitle = "Uncropped 3:2 viewfinder framing with live aspect cycle or native de-squeeze."
            case "a7s3_501":
                screenTitle = "3:2 LCD / EVF & C3 Aspect Cycle"
                screenSubtitle = "Uncropped 3:2 viewfinder framing with live aspect cycle or native de-squeeze."
            case "a7c_203":
                screenTitle = "3:2 LCD & EVF Live View"
                screenSubtitle = "Renders 3:2 Movie live view on Rear LCD (640x428) & OLED EVF (1024x682) via av-cam.bin VdfInputCmdSetYuvLayoutOption 0x169134 (LCD slot[1] & EVF slot[13] isCrop=2 + SMP cache sync) plus matching 3x3 grid & Movie AF corner brackets (viewUnified2.so), leaving libObj.so, HDMI, Stills, Magnifier & Playback untouched."
            case "zve10_203":
                screenTitle = "3:2 LCD Live View"
                screenSubtitle = "Renders 3:2 Movie live view on Rear LCD (640x428) via av-cam.bin VdfInputCmdSetYuvLayoutOption 0x163FCC (r7->vt[+0x8dc](r7) LCD slot[1] & EVF slot[13] isCrop=2 + SMP cache sync) plus matching 3x3 grid & Movie AF brackets (viewUnified2.so), leaving HDMI, S&Q, Stills, Magnifier & Playback untouched."
            default:
                screenTitle = "3:2 LCD Framing & C2 Cycle"
                screenSubtitle = "Uncropped 3:2 viewfinder framing with live aspect cycle or native de-squeeze."
            }
            return ModularPackDescriptor(
                id: packId,
                title: screenTitle,
                subtitle: screenSubtitle,
                icon: "rectangle.aspectratio",
                tier: .recommended
            )
        case "hdmi32":
            return ModularPackDescriptor(
                id: packId,
                title: "HDMI 3:2 Output",
                subtitle: "Outputs a clean 3:2 open-gate feed over HDMI for external monitors and recorders.",
                icon: "display",
                tier: .experimental
            )
        case "high_bitrate":
            return ModularPackDescriptor(
                id: packId,
                title: "High-Bitrate Long-GOP (200M / 300M)",
                subtitle: "Unlocks 200 Mbps and 300 Mbps Long-GOP options in XAVC HS and XAVC S.",
                icon: "speedometer",
                tier: .experimental
            )
        case "high_bitrate_30p":
            return ModularPackDescriptor(
                id: packId,
                title: "High-Bitrate 30p Long-GOP (200M / 300M)",
                subtitle: "Unlocks 200M / 300M Long-GOP 29.97p profiles in XAVC HS 4K and XAVC S 4K.",
                icon: "gauge.with.dots.needle.67percent",
                tier: .experimental
            )
        case "xavc_si":
            return ModularPackDescriptor(
                id: packId,
                title: "XAVC S-I All-Intra 3:2",
                subtitle: "Enables 3:2 open-gate recording in XAVC S-I intra-frame mode (24p / 25p / 30p).",
                icon: "waveform.path.ecg.rectangle",
                tier: .experimental
            )
        case "fhd60_oversample":
            return ModularPackDescriptor(
                id: packId,
                title: "1080p 50p / 60p 6K Oversampling (Standalone)",
                subtitle: "Redirects 1080p 59.94p/50p drive mode 0x0B20 -> 0x0820 6K 1:1 readout on stock sensor window (credit: gudelgado1, GPL-3.0; mutually exclusive with core_open_gate).",
                icon: "rectangle.3.group",
                tier: .experimental
            )
        case "fhd60_3x2":
            return ModularPackDescriptor(
                id: packId,
                title: "2K 50p / 60p 3:2 Binned Open Gate (Standalone)",
                subtitle: "Experimental 1920x1280 3:2 binned readout at 50p/59.94p (standalone — replaces 4K open-gate packs).",
                icon: "rectangle.3.group",
                tier: .experimental
            )
        case "og_57k":
            return ModularPackDescriptor(
                id: packId,
                title: "5.7K (5760x3840) 3:2 Open Gate (Standalone)",
                subtitle: "Experimental 5760x3840 1:1 sensor readout + XAVC S/HS 300M M=1 (standalone — mutually exclusive with 4K). Warning: K16 sits in CamShadow NVRAM (BKID 0x00030072); run K17 putback before normal power-off.",
                icon: "rectangle.3.group",
                tier: .experimental
            )
        case "v60_cardspeed":
            return ModularPackDescriptor(
                id: packId,
                title: "V60 SD Card Unlock (All-Intra)",
                subtitle: "Lowers XAVC S-I minimum media-speed gate (600/1350 -> 400 Mbps) for V60 UHS-II SD cards.",
                icon: "sdcard",
                tier: .experimental
            )
        case "pal25_hevc":
            return ModularPackDescriptor(
                id: packId,
                title: "PAL 25p HEVC 10-bit",
                subtitle: "Patches XAVC S 4K 25p 100M in volatile RAM to record HEVC 4:2:0 10-bit.",
                icon: "film",
                tier: .experimental
            )
        case "pal25_hevc_422":
            return ModularPackDescriptor(
                id: packId,
                title: "PAL 25p HEVC 4:2:2 10-bit",
                subtitle: "Patches XAVC S 4K 25p 4:2:2 10-bit VPC lookup in /usr/lib/appFw.so (VPC 2 -> 7) via COW mprotect.",
                icon: "film.stack",
                tier: .experimental
            )
        case "nr_off":
            return ModularPackDescriptor(
                id: packId,
                title: "Spatial + Temporal NR Off",
                subtitle: "Bypasses internal coprocessor spatial and temporal noise reduction.",
                icon: "sparkles.rectangle.stack",
                tier: .experimental
            )
        case "ddxbase":
            let isHwProven = bodyId == "zve1_202" || bodyId == "fx30_601"
            let hwLabel = bodyId == "fx30_601" ? "FX30 6.01" : "ZV-E1 2.02"
            return ModularPackDescriptor(
                id: packId,
                title: "Open-Gate Dead/Hot-Pixel Fix (ddxbase)",
                subtitle: isHwProven
                    ? "Redirects open-gate defect lookup to Sony's full-sensor 0x8000 BASE list (HW A/B proven on \(hwLabel); credit: Maximapple)."
                    : "Redirects open-gate defect lookup to Sony's full-sensor 0x8000 BASE list (byte + emulator verified; credit: Maximapple).",
                icon: "wand.and.stars.inverse",
                tier: isHwProven ? .recommended : .experimental
            )
        case "desqueeze_osd":
            return ModularPackDescriptor(
                id: packId,
                title: "De-Squeeze AF & HDMI Tracking Overlays",
                subtitle: "Scales AF and tracking boxes accurately during anamorphic de-squeeze on LCD & HDMI.",
                icon: "viewfinder.rectangular",
                tier: .experimental
            )
        case "anamorphic_17_18x":
            return ModularPackDescriptor(
                id: packId,
                title: "1.7x / 1.8x Anamorphic De-Squeeze",
                subtitle: "Maps 1.3x/2.0x de-squeeze menu options to adaptive 1.7x/1.8x across LCD & HDMI.",
                icon: "aspectratio.fill",
                tier: .experimental
            )
        case "hdmi32_pro":
            return ModularPackDescriptor(
                id: packId,
                title: "HDMI Cinema OSD 3:2 + VDF Info",
                subtitle: "Preserves 3:2 Cinema OSD bounds cleanly when HDMI Info. Display is On.",
                icon: "tv.and.mediabox",
                tier: .experimental
            )
        case "burst_zv":
            return ModularPackDescriptor(
                id: packId,
                title: "ZV-E1 Continuous Hi+ 80 ms Burst (~12.5 fps)",
                subtitle: "Reduces ZV-E1 Continuous Hi+ RAW burst interval from 100 ms to 80 ms (~12.5 fps, 14-bit ARW).",
                icon: "camera.shutter.button",
                tier: .experimental
            )
        case "shutter_angle":
            return ModularPackDescriptor(
                id: packId,
                title: "Synthetic Shutter Angle + HUD (C1 Toggle)",
                subtitle: "19 cinema shutter angles (360°–5.6°) with live OSD degree readout and C1 toggle in Movie Manual-Tv.",
                icon: "dial.medium",
                tier: .experimental
            )
        case "cine_ei":
            return ModularPackDescriptor(
                id: packId,
                title: "Cine EI / Quick (Base ISO 800/12800)",
                subtitle: "Enables Cine EI / Cine EI Quick and dual Base ISO 800/12800 in volatile RAM with BK4 ≤ 1 clamp.",
                icon: "film",
                tier: .experimental
            )
        case "zv_ftp_ram":
            return ModularPackDescriptor(
                id: packId,
                title: "Experimental ZV-E1 FTP PID RAM Unlock",
                subtitle: "Experimental COW .rodata/PT_LOAD[1] FTP PID RAM unlock (run Zprobe first; cold boot restores).",
                icon: "network",
                tier: .experimental
            )
        case "wildcard_menu":
            return ModularPackDescriptor(
                id: packId,
                title: "Experimental Wildcard Op-Customize Slot",
                subtitle: "Experimental unlinked RAM Stage-1/Stage-2 Operation Customize wildcard slot loader (cold boot restores).",
                icon: "list.bullet.rectangle",
                tier: .experimental
            )
        case "fx3_playback":
            return ModularPackDescriptor(
                id: packId,
                title: "FX3 Open-Gate Playback Fix",
                subtitle: "Experimental FX3 playback path patch for 3:2 open-gate clips (untested on hardware).",
                icon: "play.rectangle.on.rectangle",
                tier: .untestedHardware
            )
        case "fx30_playback":
            return ModularPackDescriptor(
                id: packId,
                title: "FX30 Open-Gate Playback Fix",
                subtitle: "In-camera 3:2 playback decoder patch for FX30 6.01 open-gate clips (HW verified #27).",
                icon: "play.rectangle.on.rectangle",
                tier: .experimental
            )
        default:
            return ModularPackDescriptor(
                id: packId,
                title: packId,
                subtitle: "",
                icon: "puzzlepiece",
                tier: .experimental
            )
        }
    }
}

// MARK: - Mock Camera State Friendly Labels

extension MockCameraState {
    public var friendlyName: String {
        switch self {
        case .stock:
            return "Clean Stock"
        case .mixedPowerswitch:
            return "Warm Power-Switch (Blocked)"
        case .applied:
            return "Open-Gate Active"
        }
    }
}

// MARK: - 3:2 Cinema Framing Preview Canvas

public struct DeliveryFramingCanvas: View {
    public let sourceWidth: Int
    public let sourceHeight: Int
    public let spec: DeliveryCropSpec?
    public let showActionSafe: Bool
    public let showTitleSafe: Bool

    public init(
        sourceWidth: Int,
        sourceHeight: Int,
        spec: DeliveryCropSpec?,
        showActionSafe: Bool,
        showTitleSafe: Bool
    ) {
        self.sourceWidth = sourceWidth
        self.sourceHeight = sourceHeight
        self.spec = spec
        self.showActionSafe = showActionSafe
        self.showTitleSafe = showTitleSafe
    }

    public var body: some View {
        GeometryReader { geo in
            let safeW = max(Double(sourceWidth), 1)
            let safeH = max(Double(sourceHeight), 1)
            let candidateH = geo.size.width * (safeH / safeW)
            let displayH = min(candidateH, geo.size.height)
            let displayW = displayH * (safeW / safeH)

            ZStack(alignment: .topLeading) {
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .fill(Color(white: 0.08))
                    .frame(width: displayW, height: displayH)

                if let spec {
                    let cropW = displayW * spec.normRect.width
                    let cropH = displayH * spec.normRect.height
                    let cropX = displayW * spec.normRect.x
                    let cropY = displayH * spec.normRect.y

                    // Dimmed matte outside active delivery crop
                    Path { path in
                        path.addRect(CGRect(x: 0, y: 0, width: displayW, height: displayH))
                        path.addRect(CGRect(x: cropX, y: cropY, width: cropW, height: cropH))
                    }
                    .fill(Color.black.opacity(0.45), style: FillStyle(eoFill: true))
                    .frame(width: displayW, height: displayH)
                    .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))

                    Rectangle()
                        .fill(Color.accentColor.opacity(0.10))
                        .overlay(
                            Rectangle()
                                .stroke(Color.white.opacity(0.92), lineWidth: 1.75)
                        )
                        .frame(width: cropW, height: cropH)
                        .offset(x: cropX, y: cropY)

                    if showActionSafe, let action = spec.actionSafe {
                        Rectangle()
                            .stroke(Color.yellow.opacity(0.80), style: StrokeStyle(lineWidth: 1, dash: [5, 4]))
                            .frame(
                                width: displayW * action.normRect.width,
                                height: displayH * action.normRect.height
                            )
                            .offset(
                                x: displayW * action.normRect.x,
                                y: displayH * action.normRect.y
                            )
                    }

                    if showTitleSafe, let title = spec.titleSafe {
                        Rectangle()
                            .stroke(Color.green.opacity(0.80), style: StrokeStyle(lineWidth: 1, dash: [3, 3]))
                            .frame(
                                width: displayW * title.normRect.width,
                                height: displayH * title.normRect.height
                            )
                            .offset(
                                x: displayW * title.normRect.x,
                                y: displayH * title.normRect.y
                            )
                    }

                    Text("\(spec.aspect)  ·  \(spec.width)×\(spec.height)")
                        .font(.caption2.weight(.semibold).monospacedDigit())
                        .foregroundStyle(.white)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(Color.black.opacity(0.68))
                        .clipShape(Capsule())
                        .offset(x: cropX + 8, y: cropY + 8)
                }
            }
            .overlay(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .strokeBorder(Color.white.opacity(0.12), lineWidth: 1)
                    .frame(width: displayW, height: displayH)
            )
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .center)
        }
    }
}
