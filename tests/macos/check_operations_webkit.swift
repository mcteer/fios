import AppKit
import Foundation
import WebKit

final class OperationsAcceptance: NSObject, WKNavigationDelegate, WKUIDelegate {
    let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1000, height: 700))
    var submitted = false
    var reloaded = false
    var release: String?
    var releaseStep = 0

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        completionHandler(message.hasPrefix("Confirm "))
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        check()
    }

    func check() {
        if let release {
            checkRelease(release)
            return
        }
        let script = """
        (() => {
          const host = document.querySelector('[data-host="studio-a"]');
          const drain = host?.querySelector('[data-action="drain"]');
          const status = document.getElementById('operations-feedback');
          if (status?.textContent.includes('edge-a · drained')) return 'complete';
          if (!host || host.disabled || !drain || drain.disabled) return 'wait';
          const capacity = host.querySelector('[data-status]').textContent;
          if (!capacity.includes('Capacity stale') || !capacity.includes('Dispatch unavailable')) return 'wait';
          const metrics = document.getElementById('operations-metrics').textContent;
          if (!metrics.includes('Input tokens10 measured · 0 estimated · 0 attempts unknown')) return 'wait';
          if (!metrics.includes('Output tokens0 measured · 4 estimated · 0 attempts unknown')) return 'wait';
          if (!metrics.includes('Measured cost1 attempts with unpriced tokens')) return 'wait';
          drain.focus();
          if (document.activeElement !== drain) return 'focus failed';
          drain.click();
          return 'submitted';
        })()
        """
        web.evaluateJavaScript(submitted ? """
            /edge-a · drained · Operation [a-f0-9]{32}/.test(
              document.getElementById('operations-feedback').textContent)
            ? 'complete' : 'wait'
            """ : script) { value, error in
            if let error {
                FileHandle.standardError.write(Data("\(error)\n".utf8))
                exit(1)
            }
            switch value as? String {
            case "complete":
                if self.reloaded {
                    print("WebKit displayed stale capacity and deduplicated paired usage, then recovered drain status after reload.")
                    exit(0)
                }
                self.reloaded = true
                self.web.reload()
                return
            case "submitted":
                self.submitted = true
            case "focus failed":
                exit(1)
            default:
                break
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { self.check() }
        }
    }

    func checkRelease(_ digest: String) {
        let script = """
        (() => {
          const step = \(releaseStep);
          const release = document.querySelector('#operations-releases');
          const host = document.querySelector('[data-host="fios-core"]');
          const select = document.querySelector('#release-selection');
          const status = document.querySelector('#operations-feedback').textContent;
          if (!release || release.hidden || release.disabled) return 'wait';
          if (step === 3) return status.includes('release activated') ? 'complete' : 'wait';
          let button;
          if (step === 0) {
            const index = [...select.options].findIndex(option => option.value.startsWith('\(digest)'));
            if (index < 0) return 'wait';
            select.selectedIndex = index;
            button = release.querySelector('[data-action="stage"]');
          } else if (step === 1 && status.includes('release staged')) {
            button = host.querySelector('[data-action="drain"]');
          } else if (step === 2 && status.includes('core · drained')) {
            button = release.querySelector('[data-action="apply"]');
          }
          if (!button || button.disabled) return 'wait';
          button.focus();
          if (document.activeElement !== button) return 'focus failed';
          button.click();
          return 'advance';
        })()
        """
        web.evaluateJavaScript(script) { value, error in
            if let error {
                FileHandle.standardError.write(Data("\(error)\n".utf8))
                exit(1)
            }
            switch value as? String {
            case "complete":
                print("WebKit selected, staged and activated an exact signed management release.")
                exit(0)
            case "advance":
                self.releaseStep += 1
            case "focus failed":
                exit(1)
            default:
                break
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { self.check() }
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
guard (2...3).contains(CommandLine.arguments.count),
      let url = URL(string: CommandLine.arguments[1]),
      url.host == "127.0.0.1" else { exit(2) }
let test = OperationsAcceptance()
if CommandLine.arguments.count == 3 {
    let digest = CommandLine.arguments[2]
    guard digest.range(of: "^[a-f0-9]{12}$", options: .regularExpression) != nil else { exit(2) }
    test.release = digest
}
test.web.navigationDelegate = test
test.web.uiDelegate = test
DispatchQueue.main.asyncAfter(deadline: .now() + (test.release == nil ? 20 : 45)) {
    test.web.evaluateJavaScript("""
        [document.getElementById('operations-feedback')?.textContent,
         document.querySelector('[data-host="fios-core"] [data-status]')?.textContent,
         document.getElementById('release-selection')?.options.length].join(' | ')
        """) { result, _ in
        FileHandle.standardError.write(Data("WebKit operations timed out at release step \(test.releaseStep). \(result ?? "No page status")\n".utf8))
        exit(1)
    }
}
test.web.load(URLRequest(url: url))
app.run()
