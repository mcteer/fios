import AppKit
import Foundation
import WebKit

final class ProjectAcceptance: NSObject, WKNavigationDelegate {
    let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 390, height: 800))
    var step = 0
    var benchmarkProject = ""

    func fail(_ message: String) -> Never {
        FileHandle.standardError.write(Data((message + "\n").utf8))
        exit(1)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        exercise()
    }

    func exercise() {
        // Use the page's actual forms and buttons through the browser.
        let script = """
        (() => {
          const field = (id) => document.getElementById(id);
          switch (\(step)) {
            case 0:
              if (field("sidebar-new-project").getClientRects().length === 0) {
                document.querySelector(".shell-menu").click();
              }
              const folder = [...field("chat-projects").querySelectorAll("details")].find(
                node => node.querySelector("summary").textContent === "Benchmark");
              if (!folder) return false;
              const summary = folder.querySelector("summary");
              if (!folder.open) {
                if (!getComputedStyle(summary, "::before").maskImage.includes("#folder")) throw Error("Closed folder icon");
                // Opening a chat and its folder can briefly fill the native bridge.
                const original = window.fetch;
                window.fetch = (url, options) => {
                  if (url !== "/api/v1/chat/project-chats") return original(url, options);
                  window.fetch = original;
                  return Promise.resolve(Response.json({reason:"busy"}, {status:503}));
                };
                summary.click();
                return false;
              }
              if (!folder.querySelector('[aria-label="Project chats"] li button')) return false;
              if (!getComputedStyle(summary, "::before").maskImage.includes("#opened")) throw Error("Open folder icon");
              const address = location.href;
              field("sidebar-project-toggle").click();
              if (!field("sidebar-folders").hidden || location.href !== address) throw Error("Project disclosure navigated");
              field("sidebar-project-toggle").click();
              field("sidebar-new-project").click();
              if (!field("project-dialog").open) throw Error("Project dialog missing");
              const selectors = [...field("create").querySelectorAll("select")];
              if (selectors.length !== 1 || selectors[0].id !== "new-memory") throw Error("Unexpected project selector");
              const labels = [...selectors[0].options].map(option => option.textContent);
              if (labels.join("|") !== "Project-Only Memory|Default Memory") throw Error("Memory labels");
              field("new-memory").value = "default";
              field("new-memory").dispatchEvent(new Event("change"));
              field("new-title").focus();
              if (document.activeElement !== field("new-title")) return false;
              field("new-title").value = "Travel planning";
              field("create").requestSubmit();
              return true;
            case 1:
              if (field("workspace").hidden) return false;
              field("entry-kind").value = "handout";
              field("entry-title").value = "Invitation";
              field("entry-body").value = "Meet at the quay.";
              field("edit").requestSubmit();
              return true;
            case 2:
              if (field("handout").hidden) return false;
              field("review-handout").click();
              return true;
            case 3:
              if (field("approve-handout").hidden) return false;
              if (field("handout-text").textContent !== "Invitation\\n\\nMeet at the quay.\\n") return false;
              field("approve-handout").click();
              return true;
            case 4:
              if (field("player-preview").hidden) return false;
              field("player-preview").click();
              return true;
            default:
              return !field("player-view").hidden && getComputedStyle(document.querySelector("main")).display === "none" &&
                field("player-text").textContent.includes("Meet at the quay.");
          }
        })()
        """
        web.evaluateJavaScript(script) { reply, error in
            if let error { self.fail("Project WebKit check failed: \(error)") }
            if reply as? Bool == true { self.step += 1 }
            if self.step == 6 {
                self.benchmark()
                return
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { self.exercise() }
        }
    }

    func benchmark() {
        let script = """
        const results = {};
        for (const action of ["entries", "search"]) {
          const readings = [];
          for (let iteration = 0; iteration <= 30; iteration++) {
            const args = { project, before: null };
            if (action === "search") args.query = "Brine Quay";
            const start = performance.now();
            const response = await fetch("/api/v1/chat/project-" + action, {
              method: "POST",
              headers: { "Content-Type": "application/json",
                         "X-Chat-CSRF": document.querySelector('meta[name="chat-csrf"]').content },
              body: JSON.stringify(args),
            });
            const page = await response.json();
            if (!response.ok || page.items.length !== 25) throw Error("Project benchmark request failed");
            const list = document.createElement("ul");
            for (const item of page.items) {
              const row = document.createElement("li");
              row.textContent = item.title;
              list.append(row);
            }
            document.getElementById("player-view").append(list);
            void list.offsetHeight;
            list.remove();
            if (iteration > 0) readings.push(performance.now() - start);
          }
          readings.sort((a, b) => a - b);
          results[action] = readings[28];
        }
        return results;
        """
        web.callAsyncJavaScript(script, arguments: ["project": benchmarkProject], in: nil, in: .page) { result in
            switch result {
            case .success(let value):
                guard let times = value as? [String: Double],
                      let entries = times["entries"], let search = times["search"],
                      entries < 1000, search < 1000 else { self.fail("Project benchmark exceeded one second.") }
                print("WebKit passed Project creation, editing, preview and approval. p95 ms entries=\(entries), search=\(search).")
                exit(0)
            case .failure(let error):
                self.fail("Project benchmark failed: \(error)")
            }
        }
    }

}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
guard CommandLine.arguments.count == 3, let url = URL(string: CommandLine.arguments[1]) else { exit(2) }
let test = ProjectAcceptance()
test.web.navigationDelegate = test
test.benchmarkProject = CommandLine.arguments[2]
DispatchQueue.main.asyncAfter(deadline: .now() + 23) { test.fail("Stopped at Project browser step \(test.step).") }
test.web.load(URLRequest(url: url))
app.run()
