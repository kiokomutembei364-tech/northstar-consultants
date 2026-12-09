/* NorthStar - administrator self-registration, gated by the invitation code. */
(function () {
  "use strict";

  var NS = window.NorthStarAuth;
  var form = document.getElementById("admin-register-form");
  if (!form || !NS) return;

  var statusId = "admin-register";
  var btn = document.getElementById("admin-register-btn");
  var codeInput = document.getElementById("admin-register-code");
  var usernameInput = document.getElementById("admin-register-username");
  var emailInput = document.getElementById("admin-register-email");
  var passwordInput = document.getElementById("admin-register-password");
  var termsInput = document.getElementById("admin-register-terms");

  function valueOf(input) {
    return input ? input.value.trim() : "";
  }

  function showSuggestions(json) {
    var statusEl = document.getElementById(statusId + "-status");
    var suggestions = (json && json.suggestions) || [];
    if (!statusEl || !suggestions.length) return;

    var wrap = document.createElement("div");
    wrap.style.marginTop = "0.6rem";
    var label = document.createElement("span");
    label.textContent = "Available usernames: ";
    wrap.appendChild(label);

    suggestions.forEach(function (name) {
      var chip = document.createElement("button");
      chip.type = "button";
      chip.textContent = name;
      chip.style.cssText =
        "margin:0 0.35rem 0.35rem 0;padding:0.25rem 0.65rem;" +
        "border:1px solid currentColor;border-radius:999px;" +
        "background:transparent;color:inherit;font:inherit;cursor:pointer;";
      chip.addEventListener("click", function () {
        if (usernameInput) {
          usernameInput.value = name;
          usernameInput.focus();
        }
        NS.showFormStatus(
          statusId,
          "Username changed to " + name + ". Submit again to create your account.",
          "ok"
        );
      });
      wrap.appendChild(chip);
    });
    statusEl.appendChild(wrap);
  }

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    NS.clearFormStatus(statusId);

    var code = valueOf(codeInput);
    var username = valueOf(usernameInput);
    var email = valueOf(emailInput);
    var password = passwordInput ? passwordInput.value : "";

    if (!code) {
      NS.showFormStatus(statusId, "Enter the administrator invitation code.", "error");
      if (codeInput) codeInput.focus();
      return;
    }
    if (username.length < 3 || username.length > 30) {
      NS.showFormStatus(statusId, "Choose a username of 3 to 30 characters.", "error");
      if (usernameInput) usernameInput.focus();
      return;
    }
    if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      NS.showFormStatus(statusId, "Enter a valid email address.", "error");
      if (emailInput) emailInput.focus();
      return;
    }
    if (password.length < 8) {
      NS.showFormStatus(statusId, "The password must be at least 8 characters.", "error");
      if (passwordInput) passwordInput.focus();
      return;
    }
    if (!termsInput || !termsInput.checked) {
      NS.showFormStatus(
        statusId,
        "Accept the Terms and Conditions and Privacy Policy to create an account.",
        "error"
      );
      return;
    }

    NS.setBtnBusy(btn, true);
    try {
      var response = await fetch("/api/auth/admin/register", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Accept": "application/json"
        },
        body: JSON.stringify({
          username: username,
          email: email,
          password: password,
          invitation_code: code,
          terms: true
        })
      });
      var json = {};
      try {
        json = await response.json();
      } catch (_) {
        json = {};
      }

      if (response.ok) {
        NS.showFormStatus(
          statusId,
          "Administrator account created. Redirecting to sign in...",
          "ok"
        );
        window.setTimeout(function () {
          window.location.href = "/admin/login";
        }, 1000);
      } else {
        NS.showFormStatus(
          statusId,
          NS.errorText(json, "Registration failed."),
          "error"
        );
        showSuggestions(json);
      }
    } catch (_) {
      NS.showFormStatus(statusId, "Unable to reach the server.", "error");
    } finally {
      NS.setBtnBusy(btn, false);
    }
  });
})();
