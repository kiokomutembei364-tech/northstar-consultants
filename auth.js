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
    options.headers["Accept"] = "application/json";
    if (options.body && typeof options.body !== "string" && !(options.body instanceof FormData)) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(options.body);
    }
    return fetch(API + path, options);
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
    btn.disabled = busy;
    btn.innerHTML = busy ? "Working&hellip;" : btn.dataset.originalLabel || btn.innerHTML;
    if (!btn.dataset.originalLabel) btn.dataset.originalLabel = btn.innerHTML;
  }

  window.NorthStarAuth = {
    api: api,
    getCookie: getCookie,
    showFormStatus: showFormStatus,
    clearFormStatus: clearFormStatus,
    setBtnBusy: setBtnBusy,
  };
})();
