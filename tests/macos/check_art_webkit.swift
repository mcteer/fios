import AppKit
import WebKit

final class ArtPreview: NSObject, WKNavigationDelegate {
    let web: WKWebView
    var step = 0
    let nativeGarden: Bool
    let handout: Bool
    var hostWindow: NSWindow?

    init(width: Double, nativeGarden: Bool = false, handout: Bool = false) {
        self.handout = handout
        self.nativeGarden = nativeGarden
        web = WKWebView(frame: NSRect(x: 0, y: 0, width: width, height: 820))
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if handout { inspectPlayerHandout() } else { exercise() }
    }

    func exercise() {
        if nativeGarden {
            renderGarden()
            return
        }
        let javascript = """
        (() => {
          const field = (id) => document.getElementById(id);
          switch (\(step)) {
            case 0:
              if (field("campaign-art").hidden) return false;
              if (location.pathname === "/image") return field("campaign-art").open;
              field("open-art-studio").click();
              return true;
            case 1:
              if (!/unavailable|Ready to generate/.test(field("art-status").textContent)) return false;
              if (field("open-art-studio").textContent !== "Back to Project" ||
                  getComputedStyle(field("search")).display !== "none" ||
                  field("art-primary").textContent !== "Generate" ||
                  field("art-character-panel").open || field("art-sharing-panel").open ||
                  field("art-empty").hidden || getComputedStyle(field("art-result")).display !== "none" ||
                  document.documentElement.scrollWidth > innerWidth + 1)
                throw Error("Image studio did not open in its focused layout");
              const controls = [...field("art-form").elements].filter(item => item.getClientRects().length);
              if (controls.map(item => item.id).join(",") !== "art-brief,art-size,art-aspect,art-primary" ||
                  field("art-size").value !== "medium" || field("art-aspect").value !== "1:1" ||
                  ![...field("art-aspect").options].some(item => item.value === "16:9") ||
                  field("swap-panel").getClientRects().length)
                throw Error("The basic view exposes more than a prompt and size");
              field("art-size").value = "high";
              field("art-size").dispatchEvent(new Event("change"));
              field("art-aspect").value = "16:9";
              field("art-brief").value = "A quiet market under a mountain.";
              field("art-form").requestSubmit();
              return true;
            case 2:
              if (!/Your prompt is still here|Artwork failed/.test(field("art-status").textContent)) return false;
              if (field("art-brief").value !== "A quiet market under a mountain." ||
                  field("art-preview").getClientRects().length)
                throw Error("The generator lost the prompt or showed an intermediate review");
              if (location.pathname !== "/image") field("open-art-studio").click();
              return true;
            case 3:
              if (field("open-art-tools").hidden) return false;
              field("open-art-tools").click();
              field("art-character-panel").open = true;
              field("art-edition").value = "5.2.1";
              field("art-edition").dispatchEvent(new Event("change"));
              return true;
            case 4:
              if ([...field("art-species").options].some(option => option.value === "half-orc")) return false;
              if (![...field("art-species").options].some(option => option.value === "shadar-kai"))
                throw Error("Shadar-kai is missing");
              field("art-species").value = "shadar-kai";
              field("art-species").dispatchEvent(new Event("change"));
              if (field("art-figure").disabled) throw Error("Adult figure reference is unavailable");
              field("art-figure").value = "adult-female";
              if (field("art-build").disabled) throw Error("Muscle mass control is unavailable");
              field("art-build").value = "athletic";
              field("art-setting").value = "steampunk";
              field("art-ratio").value = "16:9";
              field("art-resolution").value = "high";
              field("art-resolution").dispatchEvent(new Event("change"));
              if (field("art-ratio").value !== "16:9" ||
                  !field("art-ratio").selectedOptions[0].textContent.includes("1536 × 864"))
                throw Error("High resolution did not update the dimensions");

              field("art-name").value = "Mira";
              field("art-appearance").value = "One silver eyebrow";
              field("art-add-subject").click();
              if (!field("art-subjects").textContent.includes("Mira")) throw Error("Character was lost");
              field("art-species").value = "human";
              field("art-species").dispatchEvent(new Event("change"));
              field("art-name").value = "Sorrel";
              field("art-brief").focus();
              if (document.activeElement !== field("art-brief")) throw Error("Cannot focus brief");
              field("art-brief").value = "A clothed scholar studying a library map.";
              field("art-player-description").value = "A scholar reads a map.";
              field("art-form").requestSubmit();
              return true;
            case 5:
              if (field("art-preview").hidden || !field("art-effective").open) return false;
              const brief = field("art-preview").textContent;
              if (!brief.includes("Individual features for Mira: One silver eyebrow") || !brief.includes("Sorrel (human)") ||
                  !brief.includes("A scholar reads a map.") || !brief.includes("Pale ash-gray") ||
                  !brief.includes("Adult female figure") || !brief.includes("Athletic build") ||
                  !brief.includes("patinated brass fittings"))
                throw Error("Projection changed the brief or omitted species cues");
              return true;
            case 6: {
              if (field("art-reference-form").hidden) {
                if (!field("art-reference-panel").hidden) throw Error("Unqualified portrait editor is visible");
                return true;
              }
              field("art-reference-panel").open = true;
              const bytes = Uint8Array.from(atob("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMQUDAAAACkAGE0Zn1yAAAAAElFTkSuQmCC"),
                (byte) => byte.charCodeAt(0));
              const transfer = new DataTransfer();
              transfer.items.add(new File([bytes], "reference.png", {type: "image/png"}));
              field("art-photo").files = transfer.files;
              field("art-photo-permission").checked = true;
              field("art-reference-form").requestSubmit();
              return true;
            }
            case 7: {
              if (field("art-reference-panel").hidden) return true;
              const note = field("art-reference-status").textContent;
              if (note.includes("failed") || note.includes("Could not")) throw Error(note);
              return field("art-reference-form").dataset.reference?.length === 32 &&
                     field("art-reference-form").dataset.digest?.length === 64 &&
                     field("art-photo").files.length === 0;
            }
            case 8: {
              field("swap-panel").open = true;
              if (!field("swap-submit").disabled || field("swap-consent").checked)
                throw Error("Unqualified edit or implicit permission");
              const boxes = field("swap-images").querySelectorAll("fieldset");
              if (boxes.length !== 2) throw Error("Two sources required");
              const canvas = document.createElement("canvas");
              canvas.width = canvas.height = 80;
              canvas.getContext("2d").fillRect(0, 0, 80, 80);
              const bytes = Uint8Array.from(atob(canvas.toDataURL("image/png").split(",")[1]), b => b.charCodeAt(0));
              boxes.forEach((box, i) => {
                const input = box.querySelector('input[type="file"]');
                const transfer = new DataTransfer();
                transfer.items.add(new File([bytes], "sample" + i + ".png", {type: "image/png"}));
                input.files = transfer.files;
                input.dispatchEvent(new Event("change"));
              });
              return true;
            }
            default: {
              const boxes = [...field("swap-images").querySelectorAll("fieldset")];
              if (!boxes.every(box => box.querySelector("img").naturalWidth)) return false;
              boxes.forEach(box => {
                const frame = box.querySelector(".swap-frame");
                const rect = frame.querySelector("img").getBoundingClientRect();
                if (!rect.width) throw Error("Missing source preview");
                for (const factor of [0.2, 0.8]) frame.dispatchEvent(new MouseEvent("click", {
                  clientX: rect.left + rect.width * factor, clientY: rect.top + rect.height * factor
                }));
                const values = [...box.querySelectorAll('input[type="number"]')].map(field => +field.value);
                if (values[0] >= values[2] || values[1] >= values[3]) throw Error("Invalid region");
              });
              field("swap-mode").value = "head";
              field("swap-consent").checked = true;
              if (!field("swap-submit").disabled || field("swap-mode").value !== "head")
                throw Error("Mode or qualification changed unexpectedly");
              return true;
            }
          }
        })()
        """
        web.evaluateJavaScript(javascript) { value, error in
            if let error {
                print(error)
                exit(1)
            }
            if value as? Bool == true { self.step += 1 }
            if self.step == 3 && self.web.url?.path == "/image" {
                print("WebKit direct image page and Generate action verified")
                exit(0)
            }
            if self.step == 10 {
                print("WebKit basic creation, separate artwork tools, and portrait staging verified")
                exit(0)
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { self.exercise() }
        }
    }

    func inspectPlayerHandout() {
        let script = """
        (() => {
          const active = e => e && e.getClientRects().length && !e.disabled;
          const keyTarget = e => {
            if (!active(e)) return "wait";
            e.focus();
            return e === document.activeElement ? "press" : "focus-failed";
          };
          if (\(step) === 0) return keyTarget([...document.querySelectorAll("#entries button")]
            .find(b => b.textContent === "Écho du quai"));
          if (\(step) === 1) return keyTarget(document.getElementById("player-preview"));
          const image = document.getElementById("player-illustration");
          if (!active(image) || !image.complete || !image.naturalWidth) return "wait";
          const download = document.getElementById("download-player-illustration");
          return image.naturalWidth === 1600 && image.naturalHeight === 1200 &&
            image.alt === "Lavender blooms in a quiet garden." && active(download) &&
            document.getElementById("player-text").textContent.includes("Rendez-vous au marché à minuit.")
            ? "passed" : "invalid-handout";
        })()
        """
        web.evaluateJavaScript(script) { value, error in
            if let error { print(error); exit(1) }
            switch value as? String {
            case "press":
                guard let window = self.hostWindow else { exit(1) }
                for kind in [NSEvent.EventType.keyDown, .keyUp] {
                    guard let event = NSEvent.keyEvent(with: kind, location: .zero, modifierFlags: [],
                        timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                        context: nil, characters: "\r", charactersIgnoringModifiers: "\r",
                        isARepeat: false, keyCode: 36) else { exit(1) }
                    window.sendEvent(event)
                }
                self.step += 1
            case "passed":
                print("The approved PNG, accented clue and download control reopened in WebKit.")
                exit(0)
            case "wait": break
            default: print("Unexpected player preview state", value ?? "unknown"); exit(1)
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { self.inspectPlayerHandout() }
        }
    }

    func renderGarden() {
        let script = """
        (() => {
          const note = document.getElementById("art-status")?.textContent || "";
          const result = document.getElementById("art-result");
          if (result?.naturalWidth && !result.hidden)
            return result.naturalWidth === 512 && result.naturalHeight === 512 ? "passed" : "invalid dimensions";
          if (/failed|illicit content|stale/i.test(note)) return note;
          if (!window.fiosNativeGardenSubmitted && note === "Ready to generate.") {
            window.fiosNativeGardenSubmitted = true;
            document.getElementById("art-brief").value = "A summer garden full of lavender in the morning light.";
            const size = document.getElementById("art-size");
            size.value = "low";
            size.dispatchEvent(new Event("change"));
            document.getElementById("art-aspect").value = "1:1";
            document.getElementById("art-primary").click();
          }
          return "";
        })()
        """
        web.evaluateJavaScript(script) { value, error in
            if let error {
                print(error)
                exit(1)
            }
            if let value = value as? String, !value.isEmpty {
                print("Native browser render: \(value)")
                exit(value == "passed" ? 0 : 1)
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.renderGarden() }
        }
    }

}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let nativeGarden = CommandLine.arguments.count == 4 && CommandLine.arguments[3] == "native-garden"
let playerHandout = CommandLine.arguments.count == 4 && CommandLine.arguments[3] == "player-handout"
guard CommandLine.arguments.count == 3 || nativeGarden || playerHandout, let url = URL(string: CommandLine.arguments[1]),
      let width = Double(CommandLine.arguments[2]) else { exit(2) }
let check = ArtPreview(width: width, nativeGarden: nativeGarden, handout: playerHandout)
if playerHandout {
    let window = NSWindow(contentRect: check.web.frame, styleMask: [.titled], backing: .buffered, defer: false)
    window.contentView = check.web
    window.setFrameOrigin(NSPoint(x: -10000, y: 0))
    window.makeKeyAndOrderFront(nil)
    window.makeFirstResponder(check.web)
    check.hostWindow = window
}
check.web.navigationDelegate = check
check.web.load(URLRequest(url: url))
DispatchQueue.main.asyncAfter(deadline: .now() + (nativeGarden ? 300 : 12)) {
    print("Stopped at art preview step \(check.step)")
    exit(1)
}
app.run()
