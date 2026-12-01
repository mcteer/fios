import AppKit
import Foundation
import WebKit

final class ResearchCheck: NSObject, WKNavigationDelegate {
    var published = false
    let web: WKWebView = {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        return WKWebView(frame: NSRect(x: 0, y: 0, width: 720, height: 840), configuration: config)
    }()

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        let script = published ? """
        const deadline = performance.now() + 6000;
        const section = () => document.querySelector('[data-publication="approved"] ul[aria-label="Research sources"]');
        while (!section()) {
            if (performance.now() > deadline) throw Error("The published research report did not render");
            await new Promise((resolve) => setTimeout(resolve, 20));
        }
        const pages = Array.from(section().children).filter((item) =>
            item.querySelector("summary")?.textContent === "Read page passage");
        if (!pages.length || !section().closest("article").querySelector("pre").textContent.trim())
            throw Error("The published report did not contain a read page and an answer");
        for (const page of pages) {
            const link = page.querySelector("a");
            const excerpt = page.querySelector("blockquote");
            if (!link || !link.relList.contains("noopener") || !link.relList.contains("noreferrer") ||
                !excerpt || excerpt.children.length || !excerpt.textContent.trim())
                throw Error("The Mini did not render a safe citation");
        }
        return "published";
        """ : """
        const get = (id) => document.getElementById(id);
        async function until(stage, predicate) {
            const limit = performance.now() + 4500;
            while (!predicate()) {
                if (performance.now() > limit)
                    throw Error("Timed out at " + stage + " · " + get("status").textContent);
                await new Promise((resolve) => setTimeout(resolve, 20));
            }
        }
        function start(question) {
            get("prompt").value = question;
            get("composer").requestSubmit();
        }
        const labels = () => Array.from(get("research-sources").children, (item) => item.textContent);
        const stage = sessionStorage.getItem("research-webkit-stage");
        await until("availability", () => !get("research-option").hidden);
        if (!stage) {
            get("deep-research").click();
            await until("disclosure", () => get("research-disclosure").textContent.includes("Fixture upstream"));
            get("web-search").click();
            if (!get("send").disabled || !get("research-disclosure").textContent.includes("Turn on Web search"))
                throw Error("Research overrode the search preference");
            get("web-search").click();
            await until("Start", () => !get("send").disabled && get("send-label").textContent === "Start research");
            if (get("thinking-level").getAttribute("aria-valuetext") !== "High") throw Error("Missing research default");
            const privateDraft = "Check private example@fixture.invalid";
            start(privateDraft);
            await until("edit-topic", () => get("status").textContent.includes("remove private details"));
            if (get("prompt").value !== privateDraft || get("status").textContent.includes("example@fixture.invalid"))
                throw Error("Private draft leaked into status or could not be edited");
            get("thinking-level").value = "3";
            get("thinking-level").dispatchEvent(new Event("input"));
            start("Compare public fixture sources");
            await until("stale scope", () => get("status").textContent.includes("Research settings changed") &&
                get("research-disclosure").textContent.includes("Updated fixture upstream"));
            if (get("prompt").value !== "Compare public fixture sources")
                throw Error("Stale Start discarded the question");
            start("Compare public fixture sources");
            await until("source progress", () => labels().length === 3);
            const entries = labels();
            if (!entries.includes("Primary fixture · Evaluating") ||
                !entries.includes("Source 2 · Discarded") ||
                !entries.includes("Supporting fixture · Selected"))
                throw Error("Source state or checked-label fallback was absent");
            if (get("research-sources").querySelector("a, img, script"))
                throw Error("Progress contained active content");
            sessionStorage.setItem("research-webkit-stage", "reload");
            sessionStorage.setItem("research-webkit-progress", JSON.stringify(entries));
            return "reload";
        }
        await until("reconnected sources", () => labels().length === 3 && !get("stop").disabled);
        if (JSON.stringify(labels()) !== sessionStorage.getItem("research-webkit-progress"))
            throw Error("Reload changed the source progress");
        async function stop() {
            const started = performance.now();
            get("stop").click();
            await until("Stop", () => get("status").textContent === "Research stopped");
            const elapsed = performance.now() - started;
            await until("restart", () => !get("send").disabled);
            return elapsed;
        }
        const stops = [await stop()];
        for (const [question, phase] of [
            ["Plan public fixture search", "Planning research"],
            ["Read public fixture sources", "Retrieving sources"],
            ["Write public fixture report", "Writing the report"]
        ]) {
            start(question);
            await until(phase, () => get("status").textContent === phase && !get("stop").disabled);
            stops.push(await stop());
        }
        start("Summarize public fixture evidence");
        await until("report", () => Boolean(get("thread").querySelector('ul[aria-label="Research sources"]')));
        const link = get("thread").querySelector('a[href="https://example.org/result"]');
        const passage = get("thread").querySelector("blockquote");
        if (!link || !link.relList.contains("noopener") || !link.relList.contains("noreferrer") ||
            !passage || passage.children.length ||
            !get("thread").textContent.includes("Read page passage") ||
            !get("thread").textContent.includes("Published "))
            throw Error("The Mini chat did not display safe dated evidence");
        return Math.max(...stops);
        """
        webView.callAsyncJavaScript(script, arguments: [:], in: nil, in: .page) { result in
            switch result {
            case .success(let stage as String) where stage == "published":
                print("WebKit reopened and rendered the checked live research report.")
                exit(0)
            case .success(let stage as String) where stage == "reload":
                webView.reload()
            case .success(let elapsed as Double) where elapsed <= 2000:
                print("WebKit one-click research, source progress, reload, cited report and all four Stop phases within \(Int(elapsed)) ms")
                exit(0)
            default:
                fputs("WebKit research acceptance failed: \(result)\n", stderr)
                exit(1)
            }
        }
    }
}

guard (CommandLine.arguments.count == 2 ||
    (CommandLine.arguments.count == 3 && CommandLine.arguments[2] == "--published")),
    let url = URL(string: CommandLine.arguments[1]) else {
    fputs("Usage: check-research http://127.0.0.1:PORT/chat\n", stderr)
    exit(2)
}
let check = ResearchCheck()
check.published = CommandLine.arguments.count == 3
check.web.navigationDelegate = check
check.web.load(URLRequest(url: url))
DispatchQueue.main.asyncAfter(deadline: .now() + 30) { exit(1) }
NSApplication.shared.run()
