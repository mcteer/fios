import AppKit
import Foundation
import WebKit

final class CodeAcceptance: NSObject, WKNavigationDelegate, WKUIDelegate {
    let web: WKWebView
    let native: Bool
    var step = 0

    init(width: Double, native: Bool) {
        self.web = WKWebView(frame: NSRect(x: 0, y: 0, width: width, height: 820))
        self.native = native
    }

    func fail(_ message: String) -> Never {
        FileHandle.standardError.write(Data((message + "\n").utf8))
        exit(1)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        exercise()
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        completionHandler(message.hasPrefix("Delete this Project"))
    }

    func exercise() {
        let script = """
        (() => {
          const field = (id) => document.getElementById(id);
          const native = \(String(native));
          const sourceExcerpt = native ? "return scheme != 'https'" : "value = 2";
          const testExcerpt = native ? "assert callable(accepted_scheme)" : "assert value == 2";
          switch (\(step)) {
            case 0: {
              const button = [...field("entries").querySelectorAll("button")]
                .find(button => button.textContent === "Source module");
              if (!button) return false;
              button.focus();
              if (document.activeElement !== button) throw Error("Cannot focus source");
              button.click();
              return true;
            }
            case 1:
              if (field("code-review-preview").hidden) return false;
              field("code-review-preview").requestSubmit();
              return true;
            case 2:
              if (field("code-confirm").hidden) return false;
              if (!field("code-source-preview").textContent.includes(sourceExcerpt) ||
                  !field("code-test-source").hidden) throw Error("Review shows the wrong source");
              field("code-start").click();
              return true;
            case 3:
              if (native && /^(Partial review|Review withheld|Review failed|Run interrupted)/.test(field("code-status").textContent))
                throw Error("Review ended with " + field("code-status").textContent);
              if (field("code-status").textContent !== "Review complete") return false;
              const findings = field("code-findings");
              if (native) return findings.querySelector("li") !== null;
              if (findings.querySelectorAll("strong").length !== 1 ||
                  !findings.textContent.includes("<strong>Fixture observation</strong>")) throw Error("Finding was not literal text");
              return true;
            case 4:
              if (field("code-test-preview").hidden) return false;
              field("code-test-preview").requestSubmit();
              return true;
            case 5:
              if (field("code-confirm").hidden) return false;
              if (!field("code-source-preview").textContent.includes(sourceExcerpt) ||
                  !field("code-test-source-preview").textContent.includes(testExcerpt) ||
                  document.activeElement !== field("code-start")) throw Error("Wrong preview or focus");
              field("code-start").click();
              return true;
            case 6:
              if (native) {
                if (/^(Tests failed|No tests discovered|Tests timed out|Test service failed|Run interrupted)/.test(field("code-status").textContent))
                  throw Error("Test ended with " + field("code-status").textContent);
                return field("code-status").textContent === "Tests passed" && field("code-stop").hidden;
              }
              if (field("code-stop").hidden || field("code-status").textContent !== "Waiting for a Studio")
                return false;
              field("code-stop").click();
              return true;
            case 7: {
              if (field("code-status").textContent !== (native ? "Tests passed" : "Run cancelled") ||
                  field("code-stop").hidden === false ||
                  field("code-history").hidden) return false;
              field("code-history").open = true;
              const review = [...field("code-history-list").querySelectorAll("button")]
                .find(button => button.textContent.startsWith("Review"));
              if (!review) return false;
              review.click();
              return true;
            }
            case 8:
              if (field("code-status").textContent !== "Review complete") return false;
              if (native) return field("code-findings").querySelector("li") !== null;
              [...field("entries").querySelectorAll("button")]
                .find(button => button.textContent === "Source module").click();
              return true;
            case 9:
              if (field("code-availability").textContent !== "Offline test runs are unavailable." ||
                  !field("code-test-preview").hidden || field("code-review-preview").hidden) return false;
              field("delete-project").closest("details").open = true;
              return true;
            case 10:
              field("delete-project").focus();
              if (document.activeElement !== field("delete-project")) throw Error("Cannot focus delete");
              field("delete-project").click();
              return true;
            default:
              return field("status").textContent === "Project deleted." && field("workspace").hidden;
          }
        })()
        """
        web.evaluateJavaScript(script) { value, error in
            if let error { self.fail("Code browser check failed: \(error)") }
            if value as? Bool == true { self.step += 1 }
            if self.step == (self.native ? 9 : 12) {
                print(self.native
                      ? "WebKit published a native Studio review, ran an offline test and reopened the review."
                      : "WebKit passed review, test start and cancellation, reopening, unavailable tests and deletion.")
                exit(0)
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { self.exercise() }
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let native = CommandLine.arguments.count == 4 && CommandLine.arguments[3] == "--native"
guard CommandLine.arguments.count == 3 || native, let url = URL(string: CommandLine.arguments[1]),
      let width = Double(CommandLine.arguments[2]) else { exit(2) }
let test = CodeAcceptance(width: width, native: native)
test.web.navigationDelegate = test
test.web.uiDelegate = test
DispatchQueue.main.asyncAfter(deadline: .now() + (native ? 180 : 24)) {
    test.fail("Stopped at code browser step \(test.step).")
}
test.web.load(URLRequest(url: url))
app.run()
