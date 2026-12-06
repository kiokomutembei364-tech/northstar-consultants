/* NorthStar — customer and employee sign-in / registration forms */
(function () {
  "use strict";

  var NS = window.NorthStarAuth;

  function formEndpoint(form, portal, action) {
    if (form && form.dataset.endpoint) return form.dataset.endpoint;
    if (portal === "employee") return "/api/auth/employee/" + action;
    return "/api/auth/" + action;
  }

  function formPortal(form) {
    return (form && form.dataset.portal) || "customer";
  }

  var loginForm = document.getElementById("login-form");
  var registerForm = document.getElementById("register-form");

  if (loginForm) {
    var loginBtn = document.getElementById("login-btn");
    var loginPortal = formPortal(loginForm);
    var loginEndpoint = formEndpoint(loginForm, loginPortal, "login");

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
        var res = await fetch(loginEndpoint, {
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
          var next = new URLSearchParams(window.location.search).get("next") || "/dashboard/" + (json.user && json.user.role || loginPortal);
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
    var registerPortal = formPortal(registerForm);
    var registerEndpoint = formEndpoint(registerForm, registerPortal, "register");
    var registerLoginEndpoint = formEndpoint(registerForm, registerPortal, "login");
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

      var email = document.getElementById("register-email").value.trim();
      var cc = document.getElementById("register-cc").value;
      var phoneRaw = document.getElementById("register-phone").value.trim();
      var phone = phoneRaw ? (cc + phoneRaw.replace(/^\+/, "")) : null;

      if (!email && !phone) {
        NS.showFormStatus("register", "Enter an email address or a phone number.", "error");
        return;
      }

      NS.setBtnBusy(registerBtn, true);

      try {
        var payload = {
          email: email || null,
          phone: phone,
          country_code: phone ? cc : null,
          password: document.getElementById("register-password").value,
          role: registerPortal,
          terms: document.getElementById("register-terms").checked,
        };
        if (employeeCodeInput && employeeCodeInput.value.trim()) {
          payload.employee_code = employeeCodeInput.value.trim();
        }

        var res = await fetch(registerEndpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        var json = await res.json();
        if (res.ok) {
          NS.showFormStatus("register", "Account created. Signing in&hellip;", "ok");
          // Auto-login after registration
          var loginRes = await fetch(registerLoginEndpoint, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              identifier: email || phone,
              password: document.getElementById("register-password").value,
              remember: false,
            }),
          });
          if (loginRes.ok) {
            setTimeout(function () {
              window.location.href = "/dashboard/" + (json.user && json.user.role || registerPortal);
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
