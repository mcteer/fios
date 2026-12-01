import AppKit
import Foundation
import WebKit

final class SearchCheck: NSObject, WKNavigationDelegate {
    let web: WKWebView = {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        return WKWebView(frame: NSRect(x: 0, y: 0, width: 600, height: 800), configuration: config)
    }()

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        let script = """
        const get = (id) => document.getElementById(id);
        async function until(stage, predicate) {
            const limit = performance.now() + 3000;
            while (!predicate()) {
                if (performance.now() > limit) throw Error("Timed out at " + stage + " · " + get("status").textContent);
                await new Promise((resolve) => setTimeout(resolve, 20));
            }
        }
        await until("catalog", () => !get("search-option").hidden && !get("send").disabled);
        if (!sessionStorage.getItem("search-reloaded")) {
            get("prompt").value = "Look up the latest fixture release";
            get("prompt").dispatchEvent(new Event("input"));
            if (get("web-search").getAttribute("role") !== "switch" || !get("web-search").checked || get("send-label").textContent !== "Review web search")
                throw Error("Search did not default on");
            get("web-search").click();
            sessionStorage.setItem("search-reloaded", "yes");
            return "reload";
        }
        if (get("web-search").checked || get("send-label").textContent !== "Send")
            throw Error("Opt-out did not survive reload");
        await until("history", () => Boolean(get("history").querySelector("button")));
        get("history").querySelector("button").click();
        await until("citation", () => Boolean(get("thread").querySelector("blockquote")));
        const excerpt = get("thread").querySelector("blockquote");
        const citation = get("thread").querySelector('a[href="https://example.org/result"]');
        if (excerpt.textContent !== "A <strong>literal</strong> excerpt." || excerpt.children.length ||
            !citation || !citation.relList.contains("noreferrer") || !citation.relList.contains("noopener"))
            throw Error("Citation was not rendered safely");
        get("new").click();
        get("web-search").click();
        get("prompt").value = "Search the web for Offline canary";
        get("prompt").dispatchEvent(new Event("input"));
        get("composer").requestSubmit();
        await until("compose", () => !get("search-preview").hidden);
        if (document.activeElement !== get("search-query")) throw Error("Query focus failed");
        get("search-query").value = "Offline canary";
        get("search-preview").requestSubmit();
        await until("preview", () => !get("search-confirm").disabled &&
                          get("search-recipient").textContent.includes("Fixture upstream"));
        get("search-preview").requestSubmit();
        await until("confirm", () => !get("stop").disabled && get("status").textContent === "Searching");
        const started = performance.now();
        get("stop").click();
        await until("stop", () => get("status").textContent === "Stopped");
        return performance.now() - started;
        """
        webView.callAsyncJavaScript(script, arguments: [:], in: nil, in: .page) { result in
            switch result {
            case .success(let stage as String) where stage == "reload":
                webView.reload()
            case .success(let elapsed as Double) where elapsed <= 2000:
                print("WebKit default-on, opt-out, preview and confirmed Stop: \(Int(elapsed)) ms")
                exit(0)
            default:
                fputs("WebKit search acceptance failed: \(result)\n", stderr)
                exit(1)
            }
        }
    }
}

let check = SearchCheck()
check.web.navigationDelegate = check
check.web.load(URLRequest(url: URL(string: CommandLine.arguments[1])!))
DispatchQueue.main.asyncAfter(deadline: .now() + 20) { exit(1) }
NSApplication.shared.run()
