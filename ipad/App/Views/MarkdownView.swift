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
        for name in ["marked.min", "markdown"] {
            if let src = Self.script(name) { ucc.addUserScript(WKUserScript(source: src, injectionTime: .atDocumentStart, forMainFrameOnly: true)) }
        }
        ucc.add(context.coordinator, name: "page")
        cfg.userContentController = ucc
        let wv = WKWebView(frame: .zero, configuration: cfg)
        wv.isOpaque = false
        wv.backgroundColor = .clear
        wv.scrollView.backgroundColor = .clear
        wv.navigationDelegate = context.coordinator
        context.coordinator.webView = wv
        context.coordinator.pending = (mode, markdown)
        context.coordinator.onPage = onPage
        if let url = Bundle.main.url(forResource: "reader", withExtension: "html"),
           let html = try? String(contentsOf: url, encoding: .utf8) {
            wv.loadHTMLString(html, baseURL: nil)
        }
        return wv
    }

    func updateUIView(_ wv: WKWebView, context: Context) {
        context.coordinator.onPage = onPage
        context.coordinator.render(mode, markdown)
    }

    static func dismantleUIView(_ wv: WKWebView, coordinator: Coordinator) {
        wv.configuration.userContentController.removeScriptMessageHandler(forName: "page")
    }

    /// markdown.js is an ES module; strip `export` so it runs as a classic script (file:// modules are blocked).
    private static func script(_ name: String) -> String? {
        guard let url = Bundle.main.url(forResource: name, withExtension: "js"),
              var s = try? String(contentsOf: url, encoding: .utf8) else { return nil }
        if name == "markdown" {
            s = s.replacingOccurrences(of: "(?m)^export ", with: "", options: .regularExpression)
        }
        return s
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
            // Only the initial about:blank document load is allowed; links never navigate.
            action.navigationType == .other ? .allow : .cancel
        }

        func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
            if let n = message.body as? Int { onPage(n) } else if let d = message.body as? Double { onPage(Int(d)) }
        }
    }
}
