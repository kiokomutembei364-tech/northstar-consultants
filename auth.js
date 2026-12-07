/* NorthStar — shared auth helpers */
(function () {
  "use strict";

  var API = "/api";
  var SESSION_COOKIE = "ns_session";

  function getCookie(name) {
    var value = "; " + document.cookie;
    var parts = value.split("; " + name + "=");
    if (parts.length === 2) return parts.pop().split(";").shift();
    return null;
  }

  function setAuthHeaders(headers) {
    // Cookie is sent automatically; this is for fetch clarity
    return headers;
  }

  function api(path, options) {
    options = options || {};
    options.headers = options.headers || {};
    // Always ensure JSON bodies get the proper content type
    if (options.body && typeof options.body === "string") {
      if (!options.headers["Content-Type"]) {
        options.headers["Content-Type"] = "application/json";
      }
    } else if (options.body && typeof options.body !== "string" && !(options.body instanceof FormData)) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(options.body);
    }
    options.headers["Accept"] = "application/json";
    return fetch(API + path, options);
  }

  function errorText(json, fallback) {
    var detail = json && json.detail;
    if (typeof detail === "string" && detail) return detail;
    if (Array.isArray(detail) && detail.length && detail[0] && detail[0].msg) {
      return detail[0].msg;
    }
    return fallback;
  }

  function showFormStatus(formId, message, type) {
    var el = document.getElementById(formId + "-status");
    if (!el) return;
    el.textContent = message;
    el.className = "form-status is-visible form-status--" + type;
  }

  function clearFormStatus(formId) {
    var el = document.getElementById(formId + "-status");
    if (!el) return;
    el.className = "form-status";
    el.textContent = "";
  }

  function setBtnBusy(btn, busy) {
    if (!btn) return;
    if (busy) {
      // Keep the normal label (e.g. "Sign in") visible; just prevent repeats.
      if (!btn.dataset.originalLabel) btn.dataset.originalLabel = btn.innerHTML;
      btn.disabled = true;
    } else {
      btn.disabled = false;
      if (btn.dataset.originalLabel) btn.innerHTML = btn.dataset.originalLabel;
    }
  }

  window.NorthStarAuth = {
    api: api,
    errorText: errorText,
    getCookie: getCookie,
    showFormStatus: showFormStatus,
    clearFormStatus: clearFormStatus,
    setBtnBusy: setBtnBusy,
  };
})();
