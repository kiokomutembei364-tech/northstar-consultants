/* NorthStar — login / register forms */
(function () {
  "use strict";

  var NS = window.NorthStarAuth;

  var loginForm = document.getElementById("login-form");
  var registerForm = document.getElementById("register-form");

  if (loginForm) {
    var loginBtn = document.getElementById("login-btn");
    loginForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      NS.clearFormStatus("login");
      NS.setBtnBusy(loginBtn, true);

      var cc = document.getElementById("login-cc").value;
      var identifierRaw = document.getElementById("login-identifier").value.trim();
      var identifier = identifierRaw;
      if (identifierRaw && identifierRaw.indexOf("@") === -1 && !identifierRaw.startsWith("+")) {
        identifier = cc + identifierRaw.replace(/^\+/, "");
      }

      try {
        var res = await fetch("/api/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            identifier: identifier,
            password: document.getElementById("login-password").value,
            remember: document.getElementById("login-remember").checked,
          }),
        });
        var json = await res.json();
        if (res.ok) {
          NS.showFormStatus("login", "Signed in. Redirecting&hellip;", "ok");
          var next = new URLSearchParams(window.location.search).get("next") || "/dashboard/" + (json.user && json.user.role || "customer");
          setTimeout(function () { window.location.href = next; }, 600);
        } else {
          NS.showFormStatus("login", NS.errorText(json, "Sign in failed."), "error");
        }
      } catch (_) {
        NS.showFormStatus("login", "Unable to reach the server.", "error");
      } finally {
        NS.setBtnBusy(loginBtn, false);
      }
    });
  }

  if (registerForm) {
    var registerBtn = document.getElementById("register-btn");
    var roleSelect = document.getElementById("register-role");
    var employeeCodeField = document.getElementById("register-employee-code-field");
    var employeeCodeInput = document.getElementById("register-employee-code");

    function syncEmployeeCode() {
      if (!roleSelect || !employeeCodeField) return;
      var isEmployee = roleSelect.value === "employee";
      employeeCodeField.hidden = !isEmployee;
      if (employeeCodeInput) employeeCodeInput.required = isEmployee;
    }
    if (roleSelect) {
      roleSelect.addEventListener("change", syncEmployeeCode);
      syncEmployeeCode();
    }

    registerForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      NS.clearFormStatus("register");
      NS.setBtnBusy(registerBtn, true);

      var cc = document.getElementById("register-cc").value;
      var phoneRaw = document.getElementById("register-phone").value.trim();
      var phone = phoneRaw ? (cc + phoneRaw.replace(/^\+/, "")) : null;

      try {
        var res = await fetch("/api/auth/register", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: document.getElementById("register-email").value.trim() || null,
            phone: phone,
            country_code: phone ? cc : null,
            password: document.getElementById("register-password").value,
            role: roleSelect.value,
            employee_code: employeeCodeInput ? employeeCodeInput.value.trim() || null : null,
            terms: document.getElementById("register-terms").checked,
          }),
        });
        var json = await res.json();
        if (res.ok) {
          NS.showFormStatus("register", "Account created. Signing in&hellip;", "ok");
          // Auto-login after registration
          var loginRes = await fetch("/api/auth/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              identifier: (document.getElementById("register-email").value.trim() || phone),
              password: document.getElementById("register-password").value,
              remember: false,
            }),
          });
          if (loginRes.ok) {
            setTimeout(function () {
              window.location.href = "/dashboard/" + (json.user && json.user.role || "customer");
            }, 600);
          } else {
            NS.showFormStatus("register", "Account created. Please sign in.", "ok");
          }
        } else {
          NS.showFormStatus("register", NS.errorText(json, "Registration failed."), "error");
        }
      } catch (_) {
        NS.showFormStatus("register", "Unable to reach the server.", "error");
      } finally {
        NS.setBtnBusy(registerBtn, false);
      }
    });
  }
})();
