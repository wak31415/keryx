import AppKit
import SwiftUI

/// The marks of the services Keryx connects to: the vendor's own file, unchanged, where its
/// rules let an app show it to name the service (read 2026-12-28). Nothing is fetched.
///
/// - `github.svg`: `GitHub_Invertocat_Black.svg` in https://brand.github.com/GitHub_Logos.zip.
///   Terms, https://brand.github.com/foundations/logo: to say that a project integrates with
///   GitHub, in black or white.
/// - `google.svg`: https://www.gstatic.com/images/branding/productlogos/googleg_gradient/v1/48px.svg.
///   Terms, https://partnermarketinghub.withgoogle.com/brands/google/branding-guidelines/how-to-show-googles-brand/:
///   to refer to Google, only this gradient version, in full colour on white or black, with
///   its own width clear around it.
/// - `google-drive.png`: https://www.gstatic.com/images/branding/productlogos/drive_2026/v2/web-64dp/logo_drive_2026_color_2x_web_64dp.png.
///   Terms, https://developers.google.com/workspace/drive/api/guides/branding: to show an
///   integration with Google Drive, with no approval needed; only its size may change.
///
/// Every other service has a neutral symbol, because its owner wants to approve each use of
/// its logo: Slack (which also forbids passing the file on), OpenAI, Anthropic, Twilio,
/// Cloudflare, and Google for its Gmail and Calendar icons.
enum Logo {
    private static let github = mark(PackageResources.github_svg)
    private static let google = mark(PackageResources.google_svg)
    private static let drive = mark(PackageResources.google_drive_png)

    static func image(_ id: String) -> NSImage? {
        switch id {
        case "github": github
        case "google": google
        case "google-drive": drive
        default: nil
        }
    }

    private static func mark(_ bytes: [UInt8]) -> NSImage? { NSImage(data: Data(bytes)) }
}

/// A service's tile: its own mark where there is one, else the symbol tile.
struct ServiceTile: View {
    let id: String
    let symbol: String
    let tint: Color
    var size: CGFloat = 28

    var body: some View {
        if let mark = Logo.image(id) {
            LogoTile(image: Image(nsImage: mark), size: size)
        } else {
            IconTile(symbol: symbol, tint: tint, size: size)
        }
    }
}

/// A service's own mark on a white rounded tile with a hairline edge, as the Mac shows an
/// app's icon: the same in light and dark, so a black mark is never recoloured.
struct LogoTile: View {
    let image: Image
    var size: CGFloat = 28

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: size * 0.24, style: .continuous)
        shape
            .fill(.white)
            .overlay { shape.strokeBorder(.black.opacity(0.12), lineWidth: 0.5) }
            .frame(width: size, height: size)
            .overlay {
                image
                    .resizable()
                    .interpolation(.high)
                    .scaledToFit()
                    .padding(size * 0.18)
            }
            .accessibilityHidden(true)
    }
}
