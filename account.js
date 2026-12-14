/* NorthStar - change password */
(function () {
  "use strict";

  var NS = window.NorthStarAuth;
  var form = document.getElementById("password-form");
  if (!form) return;

  var btn = document.getElementById("password-btn");
  var currentInput = document.getElementById("current-password");
  var newInput = document.getElementById("new-password");
  var confirmInput = document.getElementById("confirm-password");
  var greetingEl = document.getElementById("user-greeting");
  var backLink = document.getElementById("back-link");
  var portalLink = document.getElementById("portal-link");

  NS.api("/auth/me")
    .then(function (res) {
      return res.json();
    })
    .then(function (json) {
      if (!json || !json.ok || !json.user) {
        window.location.href = "/login?next=/account/password";
        return;
      }
      var user = json.user;
      var displayName = user.username || user.email || user.phone || "there";
      if (greetingEl) {
        greetingEl.textContent = "Hi, " + displayName;
        greetingEl.title = user.email || "";
      }
      var dashboard =
        user.role === "admin"
          ? "/admin"
          : "/dashboard/" + (user.role || "customer");
      if (backLink) backLink.href = dashboard;
      if (portalLink) portalLink.href = dashboard;
    })
    .catch(function () {
      window.location.href = "/login?next=/account/password";
    });

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    NS.clearFormStatus("password");

    var current = currentInput ? currentInput.value : "";
    var next = newInput ? newInput.value : "";
    var confirm = confirmInput ? confirmInput.value : "";

    if (!current) {
      NS.showFormStatus("password", "Enter your current password.", "error");
      if (currentInput) currentInput.focus();
      return;
    }
    if (next.length < 8) {
      NS.showFormStatus(
        "password",
        "Your new password must be at least 8 characters.",
        "error"
      );
      if (newInput) newInput.focus();
      return;
    }
    if (next !== confirm) {
      NS.showFormStatus(
        "password",
        "The two new passwords do not match.",
        "error"
      );
      if (confirmInput) confirmInput.focus();
      return;
    }
    if (next === current) {
      NS.showFormStatus(
        "password",
        "Choose a new password that is different from your current one.",
        "error"
      );
      return;
    }

    NS.setBtnBusy(btn, true);
    try {
      var res = await NS.api("/auth/password", {
        method: "POST",
        body: JSON.stringify({
          current_password: current,
          new_password: next,
        }),
      });
      var json = await res.json();
      if (res.ok) {
        form.reset();
        NS.showFormStatus(
          "password",
          json.message || "Your password has been updated.",
          "ok"
        );
        if (currentInput) currentInput.focus();
      } else {
        NS.showFormStatus(
          "password",
          NS.errorText(json, "Password could not be updated."),
          "error"
        );
      }
    } catch (_) {
      NS.showFormStatus("password", "Unable to reach the server.", "error");
    } finally {
      NS.setBtnBusy(btn, false);
    }
  });
})();
