import AppKit
import SwiftUI

/// The marks of the services Keryx connects to. Only GitHub's ships, because only GitHub
/// lets its file be redistributed: brand.github.com permits one "to inform others that your
/// project integrates with GitHub", in black, unchanged. GitHub and the Invertocat logo are
/// trademarks of GitHub, Inc.
///
/// The others (Slack and Twilio forbid redistribution; Google, Anthropic and OpenAI ask for
/// approval or do not let permission pass to a fork) are read from the vendor's own site
/// when a card is shown (`url`), so nothing of theirs is in the repository.
enum Logo {
    /// Each vendor's own icon: Google's product icons on its CDN, Slack's and Anthropic's
    /// site icons, and OpenAI's through Google's site-icon service, since openai.com refuses
    /// a request that is not a browser's.
    static func url(_ id: String) -> URL? {
        let address: String? = switch id {
        case "google": "https://www.gstatic.com/images/branding/product/2x/googleg_48dp.png"
        case "gmail": "https://www.gstatic.com/images/branding/product/2x/gmail_2020q4_48dp.png"
        case "slack": "https://slack.com/favicon.ico"
        case "openai-admin": "https://www.google.com/s2/favicons?domain=openai.com&sz=128"
        case "anthropic-admin": "https://www.anthropic.com/favicon.ico"
        default: nil
        }
        return address.flatMap(URL.init(string:))
    }

    static let github = image(##"""
<svg width="98" height="96" viewBox="0 0 98 96" fill="none" xmlns="http://www.w3.org/2000/svg">
<g clip-path="url(#clip0_730_27126)">
<path d="M41.4395 69.3848C28.8066 67.8535 19.9062 58.7617 19.9062 46.9902C19.9062 42.2051 21.6289 37.0371 24.5 33.5918C23.2559 30.4336 23.4473 23.7344 24.8828 20.959C28.7109 20.4805 33.8789 22.4902 36.9414 25.2656C40.5781 24.1172 44.4062 23.543 49.0957 23.543C53.7852 23.543 57.6133 24.1172 61.0586 25.1699C64.0254 22.4902 69.2891 20.4805 73.1172 20.959C74.457 23.543 74.6484 30.2422 73.4043 33.4961C76.4668 37.1328 78.0937 42.0137 78.0937 46.9902C78.0937 58.7617 69.1934 67.6621 56.3691 69.2891C59.623 71.3945 61.8242 75.9883 61.8242 81.252L61.8242 91.2051C61.8242 94.0762 64.2168 95.7031 67.0879 94.5547C84.4102 87.9512 98 70.6289 98 49.1914C98 22.1074 75.9883 6.69539e-07 48.9043 4.309e-07C21.8203 1.92261e-07 -1.9479e-07 22.1074 -4.3343e-07 49.1914C-6.20631e-07 70.4375 13.4941 88.0469 31.6777 94.6504C34.2617 95.6074 36.75 93.8848 36.75 91.3008L36.75 83.6445C35.4102 84.2188 33.6875 84.6016 32.1562 84.6016C25.8398 84.6016 22.1074 81.1563 19.4277 74.7441C18.375 72.1602 17.2266 70.6289 15.0254 70.3418C13.877 70.2461 13.4941 69.7676 13.4941 69.1934C13.4941 68.0449 15.4082 67.1836 17.3223 67.1836C20.0977 67.1836 22.4902 68.9063 24.9785 72.4473C26.8926 75.2227 28.9023 76.4668 31.2949 76.4668C33.6875 76.4668 35.2187 75.6055 37.4199 73.4043C39.0469 71.7773 40.291 70.3418 41.4395 69.3848Z" fill="black"/>
</g>
<defs>
<clipPath id="clip0_730_27126">
<rect width="98" height="96" fill="white"/>
</clipPath>
</defs>
</svg>
"""##)

    /// An SVG drawn by AppKit, which reads SVG data natively from macOS 14.
    private static func image(_ svg: String) -> NSImage {
        NSImage(data: Data(svg.utf8)) ?? NSImage()
    }
}

/// A service's tile: its own mark where there is one (GitHub's shipped, the others read from
/// the vendor while shown), else, or until it arrives, the symbol tile.
struct ServiceTile: View {
    let id: String
    let symbol: String
    let tint: Color
    var size: CGFloat = 28

    @Environment(\.loadsRemoteLogos) private var loadsRemoteLogos
    @State private var remote: NSImage?

    var body: some View {
        if id == "github" {
            LogoTile(image: Image(nsImage: Logo.github), size: size)
        } else if let remote {
            LogoTile(image: Image(nsImage: remote), size: size)
        } else {
            IconTile(symbol: symbol, tint: tint, size: size)
                .task(id: id) {
                    guard loadsRemoteLogos, let url = Logo.url(id) else { return }
                    remote = await LogoFetch.image(url)
                }
        }
    }
}

/// Reads a vendor's mark: no cookies kept or sent, and each kept in a disk cache of the
/// app's own, so a vendor sees one request per mark rather than one per card shown.
private enum LogoFetch {
    static let session: URLSession = {
        let config = URLSessionConfiguration.default
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.requestCachePolicy = .returnCacheDataElseLoad
        let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first
        config.urlCache = URLCache(memoryCapacity: 1 << 20, diskCapacity: 4 << 20,
                                   directory: caches?.appendingPathComponent("Logos"))
        return URLSession(configuration: config)
    }()

    static func image(_ url: URL) async -> NSImage? {
        guard let (data, response) = try? await session.data(from: url),
              (response as? HTTPURLResponse)?.statusCode == 200 else { return nil }
        return NSImage(data: data)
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
                    .scaledToFit()
                    .padding(size * 0.18)
            }
            .accessibilityHidden(true)
    }
}

private struct LoadsRemoteLogosKey: EnvironmentKey {
    static let defaultValue = true
}

extension EnvironmentValues {
    /// Whether a service tile reads its mark from the vendor; false in the snapshots and the
    /// tests, which never reach the network.
    package var loadsRemoteLogos: Bool {
        get { self[LoadsRemoteLogosKey.self] }
        set { self[LoadsRemoteLogosKey.self] = newValue }
    }
}
