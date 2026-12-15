import SwiftUI
import WebKit

enum MarkdownMode: String { case summary, pack }

/// Renders markdown with the same marked + markdown.js bundle the web app uses.
struct MarkdownView: UIViewRepresentable {
    let markdown: String
    var mode: MarkdownMode = .summary
    var onPage: (Int) -> Void = { _ in }

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeUIView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .nonPersistent()
        let ucc = WKUserContentController()
        for src in [Self.markedJS, Self.markdownJS] {
            if let src { ucc.addUserScript(WKUserScript(source: src, injectionTime: .atDocumentStart, forMainFrameOnly: true)) }
        }
        ucc.add(context.coordinator, name: "page")
        cfg.userContentController = ucc
        let wv = WKWebView(frame: .zero, configuration: cfg)
        wv.isOpaque = false
        wv.scrollView.isScrollEnabled = true
        wv.scrollView.contentInsetAdjustmentBehavior = .automatic
        wv.backgroundColor = .clear
        wv.scrollView.backgroundColor = .clear
        wv.navigationDelegate = context.coordinator
        context.coordinator.webView = wv
        context.coordinator.pending = (mode, markdown)
        context.coordinator.onPage = onPage
        if let url = Coordinator.readerURL { wv.loadFileURL(url, allowingReadAccessTo: url.deletingLastPathComponent()) }
        return wv
    }

    func updateUIView(_ wv: WKWebView, context: Context) {
        context.coordinator.onPage = onPage
        context.coordinator.render(mode, markdown)
    }

    static func dismantleUIView(_ wv: WKWebView, coordinator: Coordinator) {
        wv.configuration.userContentController.removeScriptMessageHandler(forName: "page")
    }

    private static let markedJS: String? = read("marked.min")

    /// markdown.js is an ES module; file:// modules are blocked, so run it as a classic script.
    /// Assumes only `export const|function` declarations (checked below); `export {..}` / `export default`
    /// are stripped defensively, and any leftover `export` trips an assertion in DEBUG.
    private static let markdownJS: String? = {
        guard var s = read("markdown") else { return nil }
        s = s.replacingOccurrences(of: "(?m)^export default\\s+", with: "", options: .regularExpression)
        s = s.replacingOccurrences(of: "(?m)^export\\s*\\{[^}]*\\};?", with: "", options: .regularExpression)
        s = s.replacingOccurrences(of: "(?m)^export\\s+", with: "", options: .regularExpression)
        assert(s.range(of: "(?m)^\\s*export\\b", options: .regularExpression) == nil, "markdown.js has unsupported export")
        return s
    }()

    private static func read(_ name: String) -> String? {
        Bundle.main.url(forResource: name, withExtension: "js").flatMap { try? String(contentsOf: $0, encoding: .utf8) }
    }

    @MainActor
    final class Coordinator: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
        weak var webView: WKWebView?
        var pending: (MarkdownMode, String)?
        var onPage: (Int) -> Void = { _ in }
        private var loaded = false
        private var last: (MarkdownMode, String)?

        func render(_ mode: MarkdownMode, _ md: String) {
            pending = (mode, md)
            flush()
        }

        private func flush() {
            guard loaded, let (mode, md) = pending, let wv = webView else { return }
            if let l = last, l.0 == mode, l.1 == md { return }
            last = (mode, md)
            guard let data = try? JSONEncoder().encode(md), let lit = String(data: data, encoding: .utf8) else { return }
            wv.evaluateJavaScript("showMarkdown('\(mode.rawValue)', \(lit))")
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { loaded = true; flush() }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
            // Only the initial load of the bundled reader.html is allowed; everything else (links) is cancelled.
            guard !loaded, action.request.url == Self.readerURL else { return .cancel }
            return .allow
        }

        static let readerURL = Bundle.main.url(forResource: "reader", withExtension: "html")

        func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
            if let n = message.body as? Int { onPage(n) } else if let d = message.body as? Double { onPage(Int(d)) }
        }
    }
}
