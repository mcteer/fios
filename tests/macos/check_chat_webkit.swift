import AppKit
import Foundation
import WebKit

final class Acceptance: NSObject, WKNavigationDelegate, WKUIDelegate {
    let window: NSWindow
    let web: WKWebView
    var width = 320
    var checks = 0
    var interaction = 0
    var navigationStep = 0
    var navigationStyle: String?
    let navigationOnly: Bool

    init(navigationOnly: Bool) {
        self.navigationOnly = navigationOnly
        let frame = NSRect(x: 0, y: 0, width: width, height: 760)
        self.window = NSWindow(contentRect: frame, styleMask: [.borderless], backing: .buffered, defer: false)
        self.web = WKWebView(frame: frame)
        super.init()
        window.contentView = web
        web.navigationDelegate = self
        web.uiDelegate = self
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if CommandLine.arguments.last == "--user-outage" {
            let script = """
            (() => {
              if (document.querySelector("#inventory, #chat-tool-settings, a[href='/cluster']") ||
                  chatIntent("Show the cluster status").inventory) throw Error("Inventory exposed");
              select("chat-plus").click();
              select("chat-plus").click();
              catalog = {aliases: {"general-chat": {available: false}}};
              controls();
              if (!select("chat-capacity").hidden) throw Error("Idle outage alert");
              promptBox.value = "Hello";
              promptBox.dispatchEvent(new Event("input"));
              const notice = select("chat-capacity");
              if (notice.hidden || !notice.textContent.includes("try again") ||
                  /Mini|Studio|worker|profile/i.test(notice.textContent) ||
                  !select("send").disabled || promptBox.value !== "Hello") throw Error("Outage state");
              catalog.aliases["general-chat"].available = true;
              controls();
              if (!notice.hidden || select("send").disabled) throw Error("Recovery");
              return true;
            })()
            """
            web.evaluateJavaScript(script) { result, error in
                if let error { self.fail("Regular-user composer: \(error)") }
                exit(result as? Bool == true ? 0 : 1)
            }
        } else if checks == 3 {
            checkNavigation()
        } else {
            check()
        }
    }

    func check() {
        let script = """
        (() => {
          const prompt = document.getElementById("prompt");
          const send = document.getElementById("send");
          const stream = typeof TextDecoderStream === "function";
          if (!prompt || !send || send.disabled || !stream) return null;
          if (document.getElementById("status").textContent === "Chat is temporarily unavailable.")
            throw Error("The available composer reported a chat outage at startup");
          const bar = document.querySelector(".message-bar");
          const plus = document.getElementById("chat-plus");
          const bounds = bar.getBoundingClientRect();
          if (bounds.height > 58 || parseFloat(getComputedStyle(bar).borderRadius) < 24
              || plus.getBoundingClientRect().right > prompt.getBoundingClientRect().left
              || prompt.getBoundingClientRect().right > send.getBoundingClientRect().left)
            throw Error("Compact composer layout: " + JSON.stringify({
              width: innerWidth, bar: bounds.toJSON(), plus: plus.getBoundingClientRect().toJSON(),
              prompt: prompt.getBoundingClientRect().toJSON(), send: send.getBoundingClientRect().toJSON(),
              expanded: bar.classList.contains("multiline"), scrollHeight: prompt.scrollHeight}));
          plus.click();
          const rows = [...document.querySelectorAll("#chat-tools > .tool-row")]
            .filter(row => row.getClientRects().length);
          if (rows.length < 4 || rows.some((row, i) => i &&
              row.getBoundingClientRect().top < rows[i - 1].getBoundingClientRect().bottom)
              || document.getElementById("inventory").getClientRects().length
              || document.getElementById("alias"))
            throw Error("Chat tools should open as a vertical action list with settings collapsed");
          plus.click();
          const level = document.getElementById("thinking-level");
          const trigger = document.getElementById("thinking-trigger");
          trigger.click();
          if (trigger.textContent !== "Thinking Effort" || level.type !== "range" ||
              level.min !== "0" || level.max !== "3" || level.step !== "1" ||
              document.activeElement !== level || level.getAttribute("aria-valuetext") !== "Low")
            throw Error("Thinking Effort panel state or keyboard focus");
          const menu = document.getElementById("thinking-panel").getBoundingClientRect();
          if (menu.left < 0 || menu.right > innerWidth) throw Error("Thinking panel overflows");
          level.dispatchEvent(new KeyboardEvent("keydown", {key:"Escape", bubbles:true}));
          if (trigger.textContent !== "Low" || document.activeElement !== trigger)
            throw Error("Thinking Effort did not dismiss and restore focus");
          const warning = document.getElementById("thinking-status");
          for (const choice of ["0", "2", "3"]) {
            level.value = choice;
            level.dispatchEvent(new Event("input"));
            if (!warning.hidden || warning.textContent) throw Error("Empty draft showed a thinking warning");
          }
          level.value = "0";
          level.dispatchEvent(new Event("input"));
          prompt.value = "Hello there";
          prompt.dispatchEvent(new Event("input"));
          if (!warning.hidden || send.disabled) throw Error("Low blocked ordinary chat");
          prompt.value = "";
          preferredThinking = null;
          controls();
          const appearance = id => getComputedStyle(document.getElementById(id));
          for (const id of ["chat-art-ratio", "chat-art-resolution"]) {
            if (appearance(id).borderRadius !== appearance("thinking-trigger").borderRadius ||
                appearance(id).backgroundImage !== appearance("thinking-trigger").backgroundImage)
              throw Error("Image settings do not share the composer dropdown style");
          }
          const originalPrompt = prompt.value;
          prompt.value = "Terraform configuration ".repeat(16);
          resizeComposer();
          if (!bar.classList.contains("multiline")
              || prompt.getBoundingClientRect().top >= plus.getBoundingClientRect().top)
            throw Error("A wrapped prompt should move above the toolbar");
          prompt.value = originalPrompt;
          resizeComposer();
          if (matchMedia("(max-width: 48rem)").matches) {
            const toggle = document.getElementById("chat-navigation");
            const links = [...document.querySelectorAll(".workspace-links .nav-primary")];
            toggle.click();
            const sidebar = document.getElementById("chat-sidebar").getBoundingClientRect();
            const admin = links[2]?.getBoundingClientRect();
            const visible = links.length === 3 && links.every(link => link.getBoundingClientRect().height >= 44)
              && Math.abs(sidebar.bottom - admin.bottom - 16) < 2;
            toggle.click();
            if (!visible) throw Error("Mobile drawer navigation");
          }
          prompt.focus();
          return { focus: document.activeElement === prompt,
                   width: document.documentElement.clientWidth,
                   overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth };
        })()
        """
        web.evaluateJavaScript(script) { result, error in
            if let failure = error {
                self.fail("WebKit evaluation failed: \(failure)")
            }
            guard let value = result as? [String: Any] else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { self.check() }
                return
            }
            guard value["focus"] as? Bool == true, value["overflow"] as? Bool == false,
                  value["width"] as? Int == self.width else {
                self.fail("Chat layout or keyboard focus failed at \(self.width) CSS pixels.")
            }
            self.checks += 1
            if self.checks == 3 {
                self.checkNavigation()
                return
            }
            self.width = self.checks == 1 ? 390 : 1440
            self.window.setContentSize(NSSize(width: self.width, height: 760))
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) { self.check() }
        }
    }

    func checkNavigation() {
        let script = """
        (() => {
          const links = [...document.querySelectorAll(".workspace-links .nav-primary")];
          const labels = links.map(link => link.textContent.trim());
          if (labels.join("|") !== "New Chat|Projects|Admin") throw Error("Workspace navigation labels");
          const current = links.find(link => link.getAttribute("aria-current") === "page");
          const history = document.querySelector(".workspace-history");
          // Fill the history without reading or modifying the user's conversations.
          const overflow = document.createElement("div");
          overflow.style.height = "200vh";
          history?.append(overflow);
          const sidebar = document.querySelector(".workspace-sidebar").getBoundingClientRect();
          const admin = links[2].getBoundingClientRect();
          const historyScrolls = !history || (history.scrollHeight > history.clientHeight
            && history.getBoundingClientRect().bottom < admin.top);
          overflow.remove();
          if (!historyScrolls || Math.abs(sidebar.bottom - admin.bottom - 16) > 2
            || admin.top < links[1].getBoundingClientRect().bottom)
            throw Error("Admin should be at the bottom of the sidebar");
          const steps = ["", "Admin", "", ""];
          const projectToggle = document.getElementById("sidebar-project-toggle");
          const locationBefore = location.href;
          projectToggle.click();
          if (!document.getElementById("sidebar-folders").hidden || location.href !== locationBefore)
            throw Error("Projects should collapse in place");
          projectToggle.click();
          document.getElementById("sidebar-new-project").click();
          const dialog = document.getElementById("project-dialog");
          if (!dialog.open || document.activeElement.id !== "new-title") throw Error("New Project dialog");
          dialog.close();
          if ((current?.textContent ?? "") !== steps[\(navigationStep)]) throw Error("Current workspace link");
          if (\(navigationStep) === 3 && document.getElementById("send").disabled) return null;
          const properties = ["fontFamily", "fontSize", "fontWeight", "lineHeight", "padding", "color"];
          const styles = links.map(link => {
            const style = getComputedStyle(link);
            return properties.map(property => style[property]);
          });
          if (document.documentElement.scrollWidth > document.documentElement.clientWidth)
            throw Error("Workspace navigation caused horizontal overflow");
          return JSON.stringify(styles);
        })()
        """
        web.evaluateJavaScript(script) { result, error in
            if error == nil && (result == nil || result is NSNull) && self.navigationStep == 3 {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { self.checkNavigation() }
                return
            }
            guard error == nil, let style = result as? String else {
                self.fail("Workspace navigation failed on page \(self.navigationStep): \(String(describing: error))")
            }
            if let original = self.navigationStyle, style != original {
                self.fail("Workspace navigation changed typography or spacing on page \(self.navigationStep).")
            }
            self.navigationStyle = style
            if self.navigationStep == 3 {
                self.checkComposerInputs()
                return
            }
            let link = [2, 1, 0][self.navigationStep]
            self.navigationStep += 1
            if link == 1 {
                self.web.evaluateJavaScript("location.assign('/projects')")
            } else {
                self.web.evaluateJavaScript("document.querySelectorAll('.workspace-links .nav-primary')[\(link)].click()")
            }
        }
    }

    func checkComposerInputs() {
        let script = """
        const get = id => document.getElementById(id);
        const prompt = get("prompt");
        const draft = "My draft";
        prompt.value = draft;
        prompt.dispatchEvent(new Event("input"));
        get("chat-plus").click();
        for (const [selector, label] of [["#attach-text","Attach File"],["#chat-create-image","Create Image"],
          ["#search-option .tool-label","Web Search"],["#chat-tool-settings summary","Chat Settings"]]) {
          const node = document.querySelector(selector).cloneNode(true);
          node.querySelector("[aria-hidden]")?.remove();
          if (node.textContent.trim() !== label) throw Error("Unexpected tool label: " + node.textContent);
        }
        get("chat-create-image").click();
        for (const [id, value, label] of [["chat-art-ratio",4,"16:9"],["chat-art-resolution",2,"High"]]) {
          const trigger = get(id);
          const slider = get(id + "-level");
          trigger.dispatchEvent(new PointerEvent("pointerdown",{bubbles:true}));
          trigger.click();
          if (getComputedStyle(slider).outlineStyle !== "none" ||
              getComputedStyle(trigger).outlineStyle !== "none") throw Error("Image picker showed a pointer focus ring");
          if (document.activeElement !== slider || trigger.getAttribute("aria-expanded") !== "true")
            throw Error("Image picker did not focus its slider");
          slider.value = String(value);
          slider.dispatchEvent(new Event("input"));
          slider.dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",bubbles:true}));
          if (document.activeElement !== trigger || trigger.value !== label || !get(id + "-panel").hidden)
            throw Error("Image picker selection or focus was lost");
        }
        get("chat-plus").click();
        get("chat-create-image").click();
        if (prompt.value !== draft || !get("chat-art-settings").hidden) throw Error("Lost draft on mode change");
        function drop(file) {
          const transfer = new DataTransfer();
          transfer.items.add(file);
          transfer.setData("text/uri-list", "file:///example/" + file.name);
          if (prompt.dispatchEvent(new DragEvent("drop",{dataTransfer:transfer,bubbles:true,cancelable:true})))
            throw Error("Drop would insert a file path");
        }
        async function until(check) {
          const end = performance.now() + 2000;
          while (!check()) {
            if (performance.now() > end) throw Error("Attachment preview timed out: " + get("status").textContent);
            await new Promise(resolve => setTimeout(resolve,15));
          }
        }
        drop(new File(["print(42)"],"example.py",{type:"text/plain"}));
        await until(() => get("attachment-name").textContent === "example.py");
        if (get("attachment-mini").textContent !== "print(42)" || get("send").disabled)
          throw Error("Source thumbnail missing or unusable");
        const canvas = document.createElement("canvas");
        canvas.width = 4; canvas.height = 4;
        const png = await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
        drop(new File([png],"scene.png",{type:"image/png"}));
        const photo = get("attachment-photo");
        await until(() => !photo.hidden && photo.naturalWidth === 4);
        if (prompt.value !== draft || !get("send").disabled || !photo.src.startsWith("blob:"))
          throw Error("Photo leaked into prompt or submission");
        get("attachment-remove").click();
        if (!get("attachment-preview").hidden || photo.hasAttribute("src") || prompt.value !== draft)
          throw Error("Removing attachment did not release the preview");
        prompt.value = "";
        prompt.dispatchEvent(new Event("input"));
        return true;
        """
        web.callAsyncJavaScript(script, arguments: [:], in: nil, in: .page) { result in
            if case .failure(let error) = result { self.fail("Composer input check failed: "+String(describing:error)) }
            if self.navigationOnly {
                print("WebKit verified navigation, composer pickers and file thumbnails.")
                exit(0)
            }
            self.exercise()
        }
    }

    func exercise() {
        let script = """
        (() => {
          const control = (id) => document.getElementById(id);
          switch (\(interaction)) {
            case 0: {
              const settings = ["inventory", "web-search", "deep-research", "copy-project", "delete"];
              if (settings.some(id => control(id).getClientRects().length) ||
                  !control("stop").hidden ||
                  control("send-label").textContent.trim() !== "Send")
                throw Error("The main composer exposes optional controls");
              control("chat-plus").click();
              if (control("chat-tools").hidden || document.activeElement !== control("attach-text"))
                throw Error("Tools did not open with keyboard focus");
              document.activeElement.dispatchEvent(new KeyboardEvent("keydown", {key: "ArrowDown", bubbles: true}));
              if (document.activeElement !== control("chat-create-image")) throw Error("Tools keyboard order");
              control("chat-create-image").click();
              if (control("chat-art-settings").hidden || control("send-label").textContent !== "Generate"
                  || control("send").getAttribute("aria-label") !== "Generate image"
                  || !control("send").querySelector(".send-arrow").getClientRects().length
                  || control("send").offsetWidth !== control("send").offsetHeight)
                throw Error("Image mode did not expose generation and size");
              control("chat-plus").click();
              control("chat-create-image").click();
              if (!control("chat-art-settings").hidden) throw Error("Create Image did not toggle off");
              control("chat-plus").click();
              control("chat-tools").dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}));
              if (!control("chat-tools").hidden || document.activeElement !== control("chat-plus"))
                throw Error("Tools did not restore focus");
              if (!wantsImage("Draw a map of the harbor") || !wantsImage("Generate an image of an Orc in armor")
                  || wantsImage("How do I draw a map?")
                  || wantsImage("Do not draw a map")) throw Error("Image intent");
              const previousCatalog = catalog;
              try {
                catalog = {aliases: {
                  "general-chat": {available: true, search: true},
                  "coding": {available: true, search: true, thinking: ["low", "medium", "high", "extra-high"]}
                }};
                if (chatIntent("Hello there").search || chatIntent("Hello there").route !== "general-chat" ||
                    chatIntent("Write a Python function").route !== "coding" ||
                    !chatIntent("Find the latest Swift release").search ||
                    !chatIntent("Show the fios cluster status").inventory ||
                    !chatIntent("I need you to research various options for solving a mathematical equation").research ||
                    !chatIntent("Deep research on renewable energy").research)
                  throw Error("Plain text route selection did not match the message");
                control("thinking-level").value = "2";
                control("thinking-level").dispatchEvent(new Event("input"));
                const plan = chatIntent("Help plan my next D&D session.");
                if (plan.route !== "coding" || thinkingFor(plan, {}).level !== "high")
                  throw Error("High thinking was not forwarded to the Studio route");
                control("thinking-level").value = "0";
                control("thinking-level").dispatchEvent(new Event("input"));
                const low = chatIntent("Write the final brief.");
                if (low.route !== "general-chat" || thinkingFor(low, {}).unavailable ||
                    thinkingFor(low, {}).level !== null)
                  throw Error("Changing thinking did not change the next message");
              } finally {
                control("thinking-level").value = "1";
                control("thinking-level").dispatchEvent(new Event("input"));
                catalog = previousCatalog;
              }
              const codeFixture = document.createElement("div");
              const fence = String.fromCharCode(96).repeat(3);
              const line = String.fromCharCode(10);
              const sample = 'terraform { required_version = "1.6" }' + line;
              appendReply(codeFixture, [fence + "hcl", sample + fence, fence + "bash", "echo test", fence,
                          fence + "json", '{"example": "<script>"}', fence].join(line));
              const cards = [...codeFixture.querySelectorAll(".code-card")];
              if (cards.map(card => card.querySelector(".code-card-header > span").textContent).join("|") !== "HCL|Bash|JSON"
                  || cards[0].querySelector("code").textContent !== sample
                  || cards[0].querySelector("button").getAttribute("aria-label") !== "Copy HCL code"
                  || codeFixture.querySelector("script")) throw Error("Unsafe or incomplete code cards");
              Object.defineProperty(navigator, "clipboard", {configurable: true, value: {
                async writeText(text) { document.body.dataset.copyPassed = String(text === sample); }
              }});
              cards[0].querySelector("button").click();
              if (document.body.dataset.copyPassed !== "true") throw Error("Copy changed the code");
              control("thinking-level").value = "0";
              control("thinking-level").dispatchEvent(new Event("input"));
              control("prompt").value = "WebKit disposable turn";
              control("prompt").dispatchEvent(new Event("input"));
              const prompt = control("prompt");
              const composing = new KeyboardEvent("keydown", {key: "Enter", isComposing: true,
                                                               bubbles: true, cancelable: true});
              if (!prompt.dispatchEvent(composing)) throw Error("IME Enter intercepted");
              const newline = new KeyboardEvent("keydown", {key: "Enter", shiftKey: true,
                                                             bubbles: true, cancelable: true});
              if (!prompt.dispatchEvent(newline)) throw Error("Shift+Enter intercepted");
              const submit = new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true});
              if (prompt.dispatchEvent(submit)) throw Error("Enter did not dispatch the chat");
              return true;
            }
            case 1:
              if (control("stop").disabled || !control("history").querySelector("button")) return false;
              control("stop").click();
              return true;
            case 2:
              if (!control("status").textContent.startsWith("Stopped")) return false;
              control("new").click();
              control("history").querySelector("button").click();
              return true;
            case 3:
              if (!control("thread").textContent.includes("WebKit disposable turn")) return false;
              control("delete").click();
              return true;
            default:
              return !control("history").querySelector("button") && !control("thread").textContent;
          }
        })()
        """
        web.evaluateJavaScript(script) { result, error in
            if let failure = error {
                self.fail("Chat interaction failed: \(failure)")
            }
            if result as? Bool == true {
                self.interaction += 1
            }
            if self.interaction == 5 {
                print("WebKit passed shared navigation, layout, focus, compose, stop, reopen and delete.")
                exit(0)
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { self.exercise() }
        }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        completionHandler(message.hasPrefix("Delete"))
    }

    func fail(_ reason: String) -> Never {
        FileHandle.standardError.write(Data((reason + "\n").utf8))
        exit(1)
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let arguments = Array(CommandLine.arguments.dropFirst())
guard [1, 2].contains(arguments.count), let first = arguments.first, let url = URL(string: first),
      arguments.count == 1 || ["--navigation-only", "--user-outage"].contains(arguments.last ?? "") else {
    exit(2)
}
let acceptance = Acceptance(navigationOnly: arguments.count == 2)
DispatchQueue.main.asyncAfter(deadline: .now() + 16) {
    acceptance.fail("Timed out during chat interaction \(acceptance.interaction).")
}
acceptance.web.load(URLRequest(url: url))
app.run()
