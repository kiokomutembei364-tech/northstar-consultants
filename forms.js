/* NorthStar - customer and employee sign-in / registration forms */
(function () {
  "use strict";

  var NS = window.NorthStarAuth;
  var OTP_VERIFY = "/api/auth/otp/verify";
  var OTP_RESEND = "/api/auth/otp/resend";
  var RESEND_SECONDS = 60;

  function formEndpoint(form, portal, action) {
    if (form && form.dataset.endpoint) return form.dataset.endpoint;
    if (portal === "employee") return "/api/auth/employee/" + action;
    if (portal === "admin") return "/api/auth/admin/" + action;
    return "/api/auth/" + action;
  }

  function formPortal(form) {
    return (form && form.dataset.portal) || "customer";
  }

  function loginPath(portal) {
    if (portal === "employee") return "/employee/login";
    if (portal === "admin") return "/admin/login";
    return "/login";
  }

  function dashboardPath(role, fallback) {
    if (role === "admin") return "/admin";
    return "/dashboard/" + (role || fallback || "customer");
  }

  function safeNext(value, fallback) {
    if (
      value &&
      value.charAt(0) === "/" &&
      value.charAt(1) !== "/" &&
      value.charAt(1) !== "\\" &&
      value.indexOf("\\") === -1 &&
      !/[\u0000-\u001f\u007f]/.test(value)
    ) {
      return value;
    }
    return fallback;
  }

  function nextFromQuery(fallback) {
    return safeNext(
      new URLSearchParams(window.location.search).get("next"),
      fallback
    );
  }

  var loginForm = document.getElementById("login-form");
  var registerForm = document.getElementById("register-form");

  if (loginForm) {
    var loginBtn = document.getElementById("login-btn");
    var loginPortal = formPortal(loginForm);
    var loginEndpoint = formEndpoint(loginForm, loginPortal, "login");
    var loginStep = document.getElementById("login-step");
    var otpStep = document.getElementById("otp-step");
    var otpCode = document.getElementById("otp-code");
    var otpMessage = document.getElementById("otp-message");
    var otpVerifyBtn = document.getElementById("otp-verify-btn");
    var otpResendBtn = document.getElementById("otp-resend-btn");
    var otpBackBtn = document.getElementById("otp-back-btn");
    var challenge = null;
    var resendTimer = null;

    function startResendCooldown(seconds) {
      if (!otpResendBtn) return;
      clearInterval(resendTimer);
      var remaining = seconds;
      otpResendBtn.disabled = true;
      otpResendBtn.textContent = "Resend code in " + remaining + "s";
      resendTimer = setInterval(function () {
        remaining -= 1;
        if (remaining <= 0) {
          clearInterval(resendTimer);
          otpResendBtn.disabled = false;
          otpResendBtn.textContent = "Resend code";
          return;
        }
        otpResendBtn.textContent = "Resend code in " + remaining + "s";
      }, 1000);
    }

    function showOtpStep(data) {
      challenge = data.challenge;
      if (otpMessage) {
        otpMessage.textContent =
          data.message ||
          "We sent a 6-digit code to the contact address on your account.";
      }
      if (loginStep) loginStep.hidden = true;
      if (otpStep) otpStep.hidden = false;
      NS.clearFormStatus("login");
      if (otpCode) {
        otpCode.value = "";
        otpCode.focus();
      }
      startResendCooldown(RESEND_SECONDS);
    }

    function resetLoginStep() {
      challenge = null;
      clearInterval(resendTimer);
      if (otpStep) otpStep.hidden = true;
      if (loginStep) loginStep.hidden = false;
      NS.clearFormStatus("login");
      if (otpResendBtn) {
        otpResendBtn.disabled = false;
        otpResendBtn.textContent = "Resend code";
      }
      if (otpCode) otpCode.value = "";
    }

    async function passwordLogin() {
      NS.clearFormStatus("login");

      var identifierRaw = document
        .getElementById("login-identifier")
        .value.trim();
      var passwordField = document.getElementById("login-password");
      var rememberField = document.getElementById("login-remember");

      if (!identifierRaw) {
        NS.showFormStatus(
          "login",
          "Enter your username or email address.",
          "error"
        );
        return;
      }
      if (identifierRaw.length < 3) {
        NS.showFormStatus(
          "login",
          "Enter your username or email address.",
          "error"
        );
        return;
      }
      if (!passwordField.value) {
        NS.showFormStatus("login", "Enter your password.", "error");
        return;
      }
      var invitationCodeField = document.getElementById(
        "login-invitation-code"
      );
      if (
        (loginPortal === "employee" || loginPortal === "admin") &&
        !invitationCodeField
      ) {
        NS.showFormStatus(
          "login",
          "Enter your invitation code.",
          "error"
        );
        return;
      }
      if (
        (loginPortal === "employee" || loginPortal === "admin") &&
        !invitationCodeField.value.trim()
      ) {
        NS.showFormStatus(
          "login",
          loginPortal === "admin"
            ? "Enter the administrator invitation code."
            : "Enter the employee invitation code.",
          "error"
        );
        return;
      }

      var identifier = identifierRaw;

      NS.setBtnBusy(loginBtn, true);

      try {
        var res = await fetch(loginEndpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            identifier: identifier,
            password: passwordField.value,
            invitation_code: invitationCodeField
              ? invitationCodeField.value.trim()
              : "",
            remember: rememberField ? rememberField.checked : false,
          }),
        });
        var json = await res.json();
        if (res.ok && json.otp_required) {
          showOtpStep(json);
        } else if (res.ok) {
          NS.showFormStatus(
            "login",
            "Signed in. Redirecting...",
            "ok"
          );
          var target = nextFromQuery(
            dashboardPath(json.user && json.user.role, loginPortal)
          );
          setTimeout(function () {
            window.location.href = target;
          }, 500);
        } else {
          NS.showFormStatus(
            "login",
            NS.errorText(json, "Sign in failed."),
            "error"
          );
        }
      } catch (_) {
        NS.showFormStatus("login", "Unable to reach the server.", "error");
      } finally {
        NS.setBtnBusy(loginBtn, false);
      }
    }

    async function verifyOtp() {
      NS.clearFormStatus("login");
      var code = (otpCode ? otpCode.value : "").replace(/\s+/g, "");
      if (!/^\d{6}$/.test(code)) {
        NS.showFormStatus(
          "login",
          "Enter the 6-digit verification code.",
          "error"
        );
        return;
      }

      var rememberField = document.getElementById("login-remember");
      NS.setBtnBusy(otpVerifyBtn, true);

      try {
        var res = await fetch(OTP_VERIFY, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            challenge: challenge,
            code: code,
            remember: rememberField ? rememberField.checked : false,
          }),
        });
        var json = await res.json();
        if (res.ok) {
          challenge = null;
          NS.showFormStatus(
            "login",
            "Verified. Redirecting...",
            "ok"
          );
          var target = nextFromQuery(
            dashboardPath(json.user && json.user.role, loginPortal)
          );
          setTimeout(function () {
            window.location.href = target;
          }, 500);
        } else {
          NS.showFormStatus(
            "login",
            NS.errorText(json, "Verification failed."),
            "error"
          );
        }
      } catch (_) {
        NS.showFormStatus("login", "Unable to reach the server.", "error");
      } finally {
        NS.setBtnBusy(otpVerifyBtn, false);
      }
    }

    loginForm.addEventListener("submit", function (event) {
      event.preventDefault();
      if (challenge) {
        verifyOtp();
      } else {
        passwordLogin();
      }
    });

    if (otpResendBtn) {
      otpResendBtn.addEventListener("click", async function () {
        if (!challenge) {
          resetLoginStep();
          return;
        }
        NS.clearFormStatus("login");
        otpResendBtn.disabled = true;
        try {
          var res = await fetch(OTP_RESEND, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ challenge: challenge }),
          });
          var json = await res.json();
          if (res.ok) {
            challenge = json.challenge;
            if (otpMessage) {
              otpMessage.textContent =
                json.message || "A new code is on its way.";
            }
            if (otpCode) {
              otpCode.value = "";
              otpCode.focus();
            }
            NS.showFormStatus("login", "A new code was sent.", "ok");
            startResendCooldown(RESEND_SECONDS);
          } else {
            NS.showFormStatus(
              "login",
              NS.errorText(json, "Could not resend the code."),
              "error"
            );
            var match = String(json.detail || "").match(/(\d+)\s*second/i);
            startResendCooldown(match ? parseInt(match[1], 10) : 30);
          }
        } catch (_) {
          NS.showFormStatus(
            "login",
            "Unable to reach the server.",
            "error"
          );
          otpResendBtn.disabled = false;
        }
      });
    }

    if (otpBackBtn) {
      otpBackBtn.addEventListener("click", function () {
        resetLoginStep();
        var identifier = document.getElementById("login-identifier");
        if (identifier) identifier.focus();
      });
    }
  }

  if (registerForm) {
    var registerBtn = document.getElementById("register-btn");
    var registerPortal = formPortal(registerForm);
    var registerEndpoint = formEndpoint(registerForm, registerPortal, "register");
    var roleSelect = document.getElementById("register-role");
    var employeeCodeField = document.getElementById(
      "register-employee-code-field"
    );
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

    function showRegisterError(json, usernameInput) {
      NS.showFormStatus(
        "register",
        NS.errorText(json, "Registration failed."),
        "error"
      );
      var statusEl = document.getElementById("register-status");
      if (!statusEl) return;

      var suggestions = (json && json.suggestions) || [];
      if (suggestions.length) {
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
            "background:transparent;color:inherit;font:inherit;" +
            "cursor:pointer;";
          chip.addEventListener("click", function () {
            if (usernameInput) {
              usernameInput.value = name;
              usernameInput.focus();
            }
            NS.showFormStatus(
              "register",
              "Username changed to " + name + ". Submit again to create your account.",
              "ok"
            );
          });
          wrap.appendChild(chip);
        });
        statusEl.appendChild(wrap);
      } else if (json && json.field === "email") {
        var signIn = document.createElement("p");
        signIn.style.margin = "0.5rem 0 0";
        var link = document.createElement("a");
        link.href = loginPath(registerPortal);
        link.textContent = "Sign in to your existing account \u2192";
        signIn.appendChild(link);
        statusEl.appendChild(signIn);
      }
    }

    registerForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      NS.clearFormStatus("register");

      var usernameFieldId =
        registerPortal === "employee"
          ? "register-employee-username"
          : "register-username";
      var usernameInput = document.getElementById(usernameFieldId);
      var username = ((usernameInput || document.getElementById("register-username")).value || "").trim();
      var emailInput = document.getElementById("register-email");
      var email = emailInput ? emailInput.value.trim() : "";
      var ccSelect = document.getElementById("register-cc");
      var cc = ccSelect ? ccSelect.value : "";
      var phoneInput = document.getElementById("register-phone");
      var phoneRaw = phoneInput ? phoneInput.value.trim() : "";
      var phone = phoneRaw ? cc + phoneRaw.replace(/^\+/, "") : null;
      var password = document.getElementById("register-password").value;

      if (!username) {
        NS.showFormStatus(
          "register",
          "Choose a username of 3â€“30 characters.",
          "error"
        );
        return;
      }
      if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        NS.showFormStatus(
          "register",
          "Enter your email address. It is required to create an account.",
          "error"
        );
        if (emailInput) emailInput.focus();
        return;
      }
      if (password.length < 8) {
        NS.showFormStatus(
          "register",
          "Password must be at least 8 characters.",
          "error"
        );
        return;
      }
      if (
        registerPortal === "employee" &&
        (!employeeCodeInput || !employeeCodeInput.value.trim())
      ) {
        NS.showFormStatus(
          "register",
          "Enter the employee invitation code.",
          "error"
        );
        if (employeeCodeInput) employeeCodeInput.focus();
        return;
      }
      if (!document.getElementById("register-terms").checked) {
        NS.showFormStatus(
          "register",
          "Accept the Terms and Conditions and Privacy Policy to create an account.",
          "error"
        );
        return;
      }

      NS.setBtnBusy(registerBtn, true);

      try {
        var payload = {
          username: username,
          email: email,
          phone: phone,
          country_code: phone ? cc : null,
          password: password,
          role: registerPortal,
          terms: document.getElementById("register-terms").checked,
        };
        if (employeeCodeInput && employeeCodeInput.value.trim()) {
          payload.employee_code = employeeCodeInput.value.trim();
        } else if (registerPortal === "employee") {
          payload.employee_code = "";
        }

        var res = await fetch(registerEndpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        var json = await res.json();
        if (res.ok) {
          NS.showFormStatus(
            "register",
            "Account created. Redirecting to sign in...",
            "ok"
          );
          setTimeout(function () {
            window.location.href = loginPath(registerPortal);
          }, 900);
        } else {
          showRegisterError(json, usernameInput);
        }
      } catch (_) {
        NS.showFormStatus("register", "Unable to reach the server.", "error");
      } finally {
        NS.setBtnBusy(registerBtn, false);
      }
    });
  }
})();
