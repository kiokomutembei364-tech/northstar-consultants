/* NorthStar live enquiry assistant + human-agent handoff. */
(function () {
  "use strict";

  if (document.getElementById("ns-chat-launcher")) return;

  var history = [];

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function appendMessage(role, content, actions) {
    var messages = document.getElementById("ns-chat-messages");
    if (!messages) return;
    var wrap = el("div", "ns-chat-message ns-chat-message--" + role);
    var bubble = el("div", "ns-chat-bubble", content || "");
    wrap.appendChild(bubble);
    if (actions && actions.length) wrap.appendChild(renderActions(actions));
    messages.appendChild(wrap);
    messages.scrollTop = messages.scrollHeight;
    history.push({ role: role === "user" ? "user" : "bot", content: content || "" });
    if (history.length > 30) history = history.slice(-30);
  }

  function renderActions(actions) {
    var row = el("div", "ns-chat-actions");
    (actions || []).forEach(function (action) {
      if (!action) return;
      if (action.href) {
        var link = el("a", "ns-chat-action", action.label || "Open");
        link.href = action.href;
        if (/^https?:/.test(action.href)) {
          link.target = "_blank";
          link.rel = "noopener";
        }
        link.addEventListener("click", function () { if (link.getAttribute("href") === "/contact#book") closePanel(); });
        row.appendChild(link);
      } else if (action.action === "handoff" || action.type === "handoff") {
        var button = el("button", "ns-chat-action ns-chat-action--agent", action.label || "Talk to an agent");
        button.type = "button";
        button.addEventListener("click", openHandoff);
        row.appendChild(button);
      }
    });
    return row;
  }

  function closePanel() {
    var panel = document.getElementById("ns-chat-panel");
    var launcher = document.getElementById("ns-chat-launcher");
    if (panel) panel.hidden = true;
    if (launcher) launcher.setAttribute("aria-expanded", "false");
  }

  function openPanel() {
    var panel = document.getElementById("ns-chat-panel");
    var launcher = document.getElementById("ns-chat-launcher");
    if (panel) panel.hidden = false;
    if (launcher) launcher.setAttribute("aria-expanded", "true");
    var input = document.getElementById("ns-chat-input");
    if (input) input.focus();
  }

  function togglePanel() {
    var panel = document.getElementById("ns-chat-panel");
    if (panel && panel.hidden) openPanel(); else closePanel();
  }

  function openHandoff() {
    openPanel();
    var handoff = document.getElementById("ns-chat-handoff");
    if (!handoff) return;
    handoff.hidden = false;
    var message = document.getElementById("ns-chat-handoff-message");
    if (message && !message.value) {
      for (var i = history.length - 1; i >= 0; i--) {
        if (history[i].role === "user" && history[i].content.length >= 10) {
          message.value = history[i].content.slice(0, 2500);
          break;
        }
      }
    }
    var name = document.getElementById("ns-chat-handoff-name");
    if (name) name.focus();
  }

  function transcript() {
    return history.slice(-12).map(function (item) {
      return (item.role === "user" ? "Client" : "Bot") + ": " + item.content;
    }).join("\n").slice(-4000);
  }

  function serverError(json, fallback) {
    if (!json) return fallback;
    if (typeof json.detail === "string" && json.detail) return json.detail;
    if (Array.isArray(json.detail) && json.detail.length && json.detail[0].msg) return json.detail[0].msg;
    return fallback;
  }

  function buildPanel() {
    var launcher = el("button", "ns-chat-launcher", "Ask NorthStar");
    launcher.id = "ns-chat-launcher";
    launcher.type = "button";
    launcher.setAttribute("aria-expanded", "false");
    launcher.setAttribute("aria-controls", "ns-chat-panel");
    launcher.addEventListener("click", togglePanel);

    var panel = el("section", "ns-chat-panel");
    panel.id = "ns-chat-panel";
    panel.hidden = true;
    panel.setAttribute("aria-label", "NorthStar enquiry assistant");

    var header = el("div", "ns-chat-header");
    var titleWrap = el("div");
    titleWrap.appendChild(el("strong", "", "NorthStar enquiry assistant"));
    titleWrap.appendChild(el("span", "", "Live bot · human agent available"));
    var close = el("button", "ns-chat-close", "×");
    close.type = "button";
    close.setAttribute("aria-label", "Close chat");
    close.addEventListener("click", closePanel);
    header.appendChild(titleWrap);
    header.appendChild(close);

    var messages = el("div", "ns-chat-messages");
    messages.id = "ns-chat-messages";
    messages.setAttribute("role", "log");
    messages.setAttribute("aria-live", "polite");

    var quick = el("div", "ns-chat-actions");
    panel.appendChild(header);
    panel.appendChild(el("p", "ns-chat-disclosure", "I'm a bot, not a human. Ask any question; if you are not satisfied, I can send you to a NorthStar agent."));
    panel.appendChild(messages);

    var form = el("form", "ns-chat-form");
    form.id = "ns-chat-form";
    var label = el("label", "ns-chat-sr-only", "Ask a question or share an enquiry");
    label.setAttribute("for", "ns-chat-input");
    var input = el("textarea");
    input.id = "ns-chat-input";
    input.name = "message";
    input.required = true;
    input.maxLength = 1500;
    input.rows = 2;
    input.placeholder = "Ask any question or share an enquiry…";
    var send = el("button", "ns-chat-send", "Send");
    send.type = "submit";
    form.appendChild(label);
    form.appendChild(input);
    form.appendChild(send);

    form.addEventListener("submit", async function (event) {
      event.preventDefault();
      var message = input.value.trim();
      if (!message) return;
      appendMessage("user", message);
      input.value = "";
      send.disabled = true;
      try {
        var response = await fetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ message: message })
        });
        var json = {};
        try { json = await response.json(); } catch (_) {}
        if (response.ok) {
          appendMessage("bot", json.reply || "Tell me a little more.", json.actions || []);
        } else {
          appendMessage("bot", serverError(json, "I could not answer that just now. You can talk to an agent."), [{ label: "Talk to an agent", action: "handoff" }]);
        }
      } catch (_) {
        appendMessage("bot", "I could not reach NorthStar just now. You can talk to an agent or use the contact form.", [{ label: "Talk to an agent", action: "handoff" }, { label: "Book a consultation", href: "/contact#book" }]);
      } finally { send.disabled = false; }
    });

    var handoff = el("form", "ns-chat-handoff");
    handoff.id = "ns-chat-handoff";
    handoff.hidden = true;

    function field(id, name, labelText, type, placeholder) {
      var wrap = el("label", "ns-chat-field", labelText);
      var control;
      if (type === "textarea") {
        control = el("textarea");
        control.rows = 4;
        control.maxLength = 2500;
      } else {
        control = el("input");
        control.type = type || "text";
      }
      control.id = id;
      control.name = name;
      control.required = true;
      control.placeholder = placeholder || "";
      if (name === "name") control.minLength = 2;
      if (name === "message") control.minLength = 10;
      wrap.appendChild(control);
      return wrap;
    }

    handoff.appendChild(el("h3", "", "Send this enquiry to a NorthStar agent"));
    handoff.appendChild(el("p", "ns-chat-disclosure", "A staff member will review your message and follow up. We cannot promise a reply within a particular time here."));
    handoff.appendChild(field("ns-chat-handoff-name", "name", "Your name", "text", "Your name"));
    handoff.appendChild(field("ns-chat-handoff-email", "email", "Email address", "email", "you@example.com"));
    handoff.appendChild(field("ns-chat-handoff-message", "message", "What do you need?", "textarea", "Share your question or what was not satisfactory."));

    var consent = el("label", "ns-chat-consent");
    var consentInput = el("input");
    consentInput.type = "checkbox";
    consentInput.name = "consent";
    consentInput.required = true;
    consent.appendChild(consentInput);
    consent.appendChild(document.createTextNode(" I agree NorthStar can contact me about this enquiry, as described in the privacy policy."));
    handoff.appendChild(consent);

    var handoffSubmit = el("button", "ns-chat-send ns-chat-send--block", "Send to a NorthStar agent");
    handoffSubmit.type = "submit";
    handoff.appendChild(handoffSubmit);
    var handoffStatus = el("p", "ns-chat-status", "");
    handoffStatus.id = "ns-chat-handoff-status";
    handoffStatus.setAttribute("role", "status");
    handoffStatus.setAttribute("aria-live", "polite");
    handoff.appendChild(handoffStatus);

    handoff.addEventListener("submit", async function (event) {
      event.preventDefault();
      handoffStatus.textContent = "";
      handoffSubmit.disabled = true;
      var payload = {
        name: document.getElementById("ns-chat-handoff-name").value.trim(),
        email: document.getElementById("ns-chat-handoff-email").value.trim(),
        message: document.getElementById("ns-chat-handoff-message").value.trim(),
        consent: consentInput.checked,
        transcript: transcript()
      };
      try {
        var response = await fetch("/api/chat/handoff", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify(payload)
        });
        var json = {};
        try { json = await response.json(); } catch (_) {}
        if (response.ok) {
          appendMessage("bot", "Your request has been sent to a NorthStar agent. It is also in the staff enquiry register; NorthStar will follow up by email.");
          handoff.reset();
          handoff.hidden = true;
        } else {
          handoffStatus.textContent = serverError(json, "Could not send your request. Please try again or use the contact form.");
        }
      } catch (_) {
        handoffStatus.textContent = "Could not reach NorthStar. Please try again, or email northstarconsultantske@gmail.com.";
      } finally { handoffSubmit.disabled = false; }
    });

    panel.appendChild(form);
    panel.appendChild(handoff);
    panel.appendChild(quick);

    // Quick actions remain available even before the first message.
    var book = el("a", "ns-chat-action", "Book a consultation");
    book.href = "/contact#book";
    book.addEventListener("click", closePanel);
    var agent = el("button", "ns-chat-action ns-chat-action--agent", "Talk to an agent");
    agent.type = "button";
    agent.addEventListener("click", openHandoff);
    var satisfiedHelp = el("button", "ns-chat-action", "I am not satisfied");
    satisfiedHelp.type = "button";
    satisfiedHelp.addEventListener("click", function () {
      var messageInput = document.getElementById("ns-chat-input");
      if (messageInput) messageInput.value = "I am not satisfied. Can I talk to an agent?";
      openHandoff();
    });
    quick.appendChild(book);
    quick.appendChild(agent);
    quick.appendChild(satisfiedHelp);

    document.body.appendChild(launcher);
    document.body.appendChild(panel);

    appendMessage("bot", "Hi. Ask me anything about NorthStar, procurement, booking, contact details, or your enquiry. If my answer does not satisfy you, choose Talk to an agent.", [
      { label: "Book a consultation", href: "/contact#book" },
      { label: "Talk to an agent", action: "handoff" }
    ]);
  }

  if (document.body) buildPanel();
  else document.addEventListener("DOMContentLoaded", buildPanel);
})();
