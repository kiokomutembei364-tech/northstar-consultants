/* NorthStar - contact form -> POST /api/enquiries */
(function () {
  "use strict";

  var form = document.getElementById("contact-form");
  if (!form) return;

  var statusEl = document.getElementById("contact-status");
  var submitBtn = form.querySelector('button[type="submit"]');
  var originalLabel = submitBtn ? submitBtn.innerHTML : "";

  function showStatus(message, type) {
    if (!statusEl) return;
    statusEl.textContent = message;
    statusEl.className = "form-status is-visible form-status--" + type;
  }

  function clearStatus() {
    if (!statusEl) return;
    statusEl.className = "form-status";
    statusEl.textContent = "";
  }

  function setBusy(busy) {
    if (!submitBtn) return;
    submitBtn.disabled = busy;
    submitBtn.innerHTML = busy
      ? "Sending&hellip;"
      : originalLabel;
  }

  form.addEventListener("input", clearStatus);

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    clearStatus();

    if (!form.checkValidity()) {
      form.reportValidity();
      return;
    }

    var data = new FormData(form);
    var payload = {
      name: String(data.get("name") || "").trim(),
      email: String(data.get("email") || "").trim(),
      organisation: String(data.get("organisation") || "").trim() || null,
      service: String(data.get("service") || "").trim() || null,
      message: String(data.get("message") || "").trim(),
      consent: Boolean(form.elements.consent && form.elements.consent.checked),
      website: String(data.get("website") || "")
    };

    setBusy(true);

    try {
      var response = await fetch("/api/enquiries", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });

      var body = {};
      try { body = await response.json(); } catch (_) {}

      if (response.ok) {
        var code = body && body.code ? String(body.code) : "";
        showStatus(
          code
            ? "Thank you - your enquiry has been received. Your reference code is " + code + ". Quote it when you contact us. We aim to reply within two working days."
            : "Thank you - your enquiry has been received. We aim to reply within two working days.",
          "ok"
        );
        form.reset();
      } else if (response.status === 429) {
        showStatus(body.detail || "Too many enquiries. Please try again in a few minutes.", "error");
      } else if (response.status === 422 && Array.isArray(body.detail)) {
        var first = body.detail[0];
        showStatus("Please check the form: " + (first && first.msg ? first.msg : "some fields are invalid."), "error");
      } else {
        showStatus(body.detail || "Something went wrong. Please email northstarconsultantske@gmail.com instead.", "error");
      }
    } catch (_) {
      showStatus("We could not reach the server. Please check your connection or email northstarconsultantske@gmail.com.", "error");
    } finally {
      setBusy(false);
    }
  });
})();
