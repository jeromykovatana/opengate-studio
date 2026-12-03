import AppKit
import OpenGateStudioCore
import SwiftUI

public struct LegalNoticeSheetView: View {
    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    public init() {}

    public var body: some View {
        VStack(spacing: 0) {
            header
            Divider()

            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    StudioCallout(
                        icon: "exclamationmark.triangle.fill",
                        color: .orange,
                        title: "Read Before Using Live USB Controls",
                        detail: "OpenGate Studio is experimental open-source software provided AS-IS at your sole risk. Please review these terms before connecting a camera."
                    )

                    noticeCard(
                        icon: "building.2.fill",
                        color: .blue,
                        title: "1. Independent Project — Not Affiliated with Sony",
                        body: "OpenGate Studio is an independent open-source project and is not affiliated with, endorsed by, sponsored by, or authorized by Sony Group Corporation. Sony, Alpha, Cinema Line, ILCE, ILME, FX3, FX3A, a7S, a7C, ZV-E1, ZV-E10, BIONZ XR, and XAVC are trademarks of Sony Group Corporation, used solely to identify compatible hardware."
                    )

                    noticeCard(
                        icon: "memorychip",
                        color: .green,
                        title: "2. Volatile RAM Only · Zero Firmware Redistribution",
                        body: "Patches execute from volatile camera RAM (/tmp/jiritsu/). No settings, bootloader, or firmware file is written; the only flash write is one transient helper file that is deleted and verified gone. Pulling the camera battery for >= 10 seconds restores factory RAM state. Zero Sony firmware files or decryption keys are distributed, and zero paid Sony licenses/DRM are touched."
                    )

                    noticeCard(
                        icon: "shield.lefthalf.filled.trianglebadge.exclamationmark",
                        color: .red,
                        title: "3. No Warranty · Manufacturer Warranty & Production Risk",
                        body: "THIS SOFTWARE IS PROVIDED \"AS IS\" WITHOUT WARRANTY OR LIABILITY OF ANY KIND. Entering USB service mode is not authorized by Sony and may affect your manufacturer warranty coverage. On supported 12.1MP bodies, shoot only at 24p (23.98p), 25p (PAL), or 30p (29.97p) while active (50p/60p/120p exceeds sensor timing). Always test on non-critical shoots before production use."
                    )

                    noticeCard(
                        icon: "doc.text.fill",
                        color: .secondary,
                        title: "4. Open-Source Licenses (GPL-3.0-or-later & MIT)",
                        body: "Licensed under GNU GPL-3.0-or-later. Includes MIT-licensed USB protocol components from ma1co/Sony-PMCA-RE. Complete corresponding source code, LICENSE, and THIRD_PARTY_NOTICES.md are available at https://github.com/jeromykovatana/opengate-studio."
                    )
                }
                .padding(20)
            }

            Divider()
            footer
        }
        .frame(minWidth: 580, idealWidth: 620, minHeight: 500, idealHeight: 560)
    }

    private var header: some View {
        HStack(spacing: 10) {
            Image(systemName: "checkmark.shield.fill")
                .font(.title3)
                .foregroundStyle(.blue)
            VStack(alignment: .leading, spacing: 2) {
                Text("Legal, Warranty & Open-Source Notices")
                    .font(.headline)
                Text("Independent software · Volatile RAM only · GPL-3.0-or-later")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Spacer()
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 14)
        .background(.bar)
    }

    private func noticeCard(icon: String, color: Color, title: String, body: String) -> some View {
        StudioSurface(padding: 13) {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: icon)
                    .font(.callout.weight(.semibold))
                    .foregroundStyle(color)
                    .frame(width: 20, alignment: .center)
                    .padding(.top, 1)

                VStack(alignment: .leading, spacing: 4) {
                    Text(title)
                        .font(.callout.weight(.semibold))
                    Text(body)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                        .textSelection(.enabled)
                }
            }
        }
    }

    private var footer: some View {
        HStack(spacing: 10) {
            if let sourceURL = URL(string: "https://github.com/jeromykovatana/opengate-studio") {
                Link("Source & Notices on GitHub", destination: sourceURL)
                    .font(.caption.weight(.medium))
            }

            Spacer()

            if appState.hasAcceptedLegalNotice {
                Button("Done") {
                    dismiss()
                }
                .buttonStyle(.borderedProminent)
                .keyboardShortcut(.defaultAction)
            } else {
                Button("Cancel") {
                    dismiss()
                }
                .buttonStyle(.bordered)
                .keyboardShortcut(.cancelAction)

                Button("I Understand & Accept Risk") {
                    appState.acceptLegalNotice()
                    dismiss()
                }
                .buttonStyle(.borderedProminent)
                .keyboardShortcut(.defaultAction)
            }
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 13)
        .background(.bar)
    }
}
