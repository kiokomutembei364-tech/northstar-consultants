/* Secure customer password reset request + one-time token confirmation. */
(function () {
  "use strict";

  var requestForm = document.getElementById("request-reset-form");
  var confirmForm = document.getElementById("confirm-reset-form");
  var requestBtn = document.getElementById("request-reset-btn");
  var confirmBtn = document.getElementById("confirm-reset-btn");

  function setStatus(id, message, kind) {
    var el = document.getElementById(id);
    if (!el) return;
    el.textContent = message || "";
    el.classList.remove("is-visible", "is-ok", "is-error");
    if (message) el.classList.add("is-visible");
    if (kind === "ok") el.classList.add("is-ok");
    if (kind === "error") el.classList.add("is-error");
  }

  async function postJson(url, payload) {
    var response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Accept": "application/json" },
      body: JSON.stringify(payload)
    });
    var json = {};
    try { json = await response.json(); } catch (_) {}
    if (!response.ok) {
      var detail = json.detail;
      if (Array.isArray(detail) && detail.length && detail[0].msg) {
        detail = detail[0].msg;
      }
      throw new Error(typeof detail === "string" && detail ? detail : "Could not reset your password.");
    }
    return json;
  }

  var params = new URLSearchParams(window.location.search);
  var resetToken = (params.get("token") || "").trim();

  if (resetToken && confirmForm) {
    if (requestForm) requestForm.hidden = true;
    confirmForm.hidden = false;
    // Keep the secret out of the visible URL after reading it.
    if (window.history && window.history.replaceState) {
      window.history.replaceState({}, document.title, "/reset-password");
    }
    var passwordField = document.getElementById("new-password");
    if (passwordField) passwordField.focus();
  }

  if (requestForm) {
    requestForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      setStatus("request-reset-status", "", "");
      var emailField = document.getElementById("reset-email");
      var email = emailField ? emailField.value.trim() : "";
      if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        setStatus("request-reset-status", "Enter your email address.", "error");
        return;
      }
      if (requestBtn) requestBtn.disabled = true;
      try {
        var json = await postJson("/api/auth/password-reset/request", { email: email });
        setStatus(
          "request-reset-status",
          json.message || "If an account exists for that email address, we sent a password reset link.",
          "ok"
        );
      } catch (error) {
        setStatus("request-reset-status", error.message || "Unable to reach the server.", "error");
      } finally {
        if (requestBtn) requestBtn.disabled = false;
      }
    });
  }

  if (confirmForm) {
    confirmForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      setStatus("confirm-reset-status", "", "");
      var newPasswordField = document.getElementById("new-password");
      var confirmPasswordField = document.getElementById("confirm-password");
      var newPassword = newPasswordField ? newPasswordField.value : "";
      var confirmPassword = confirmPasswordField ? confirmPasswordField.value : "";

      if (newPassword.length < 6) {
        setStatus("confirm-reset-status", "Password must be at least 6 characters.", "error");
        return;
      }
      if (newPassword !== confirmPassword) {
        setStatus("confirm-reset-status", "The two passwords do not match.", "error");
        return;
      }
      if (!resetToken) {
        setStatus("confirm-reset-status", "This reset link is invalid. Request a new one.", "error");
        return;
      }
      if (confirmBtn) confirmBtn.disabled = true;
      try {
        var json = await postJson("/api/auth/password-reset/confirm", {
          token: resetToken,
          new_password: newPassword
        });
        resetToken = "";
        if (newPasswordField) newPasswordField.value = "";
        if (confirmPasswordField) confirmPasswordField.value = "";
        if (requestForm) requestForm.hidden = true;
        setStatus(
          "confirm-reset-status",
          json.message || "Your password has been reset.",
          "ok"
        );
      } catch (error) {
        setStatus("confirm-reset-status", error.message || "Unable to reach the server.", "error");
      } finally {
        if (confirmBtn) confirmBtn.disabled = false;
      }
    });
  }
})();
