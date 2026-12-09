/* NorthStar - administrator dashboard */
(function () {
  "use strict";

  var NS = window.NorthStarAuth;
  var tbody = document.getElementById("admin-rows");
  var empty = document.getElementById("admin-empty");
  var errorBox = document.getElementById("admin-error");
  var filterButtons = Array.from(document.querySelectorAll(".filter-btn"));
  var refreshBtn = document.getElementById("refresh-btn");
  var exportBtn = document.getElementById("export-btn");
  var greetingEl = document.getElementById("user-greeting");
  var logoutBtn = document.getElementById("logout-btn");
  var searchInput = document.getElementById("enquiry-search");
  var searchClear = document.getElementById("search-clear");
  var searchSummary = document.getElementById("admin-search-summary");
  var searchTimer = null;

  var state = { filter: "all", items: [], total: 0, query: "" };
  var currentUser = null;

  function showError(message) {
    if (!errorBox) return;
    errorBox.textContent = message;
    errorBox.classList.add("is-visible");
  }

  function clearError() {
    if (!errorBox) return;
    errorBox.textContent = "";
    errorBox.classList.remove("is-visible");
  }

  function setCounts(summary) {
    [
      "total", "new", "contacted", "closed",
      "customers", "employees", "admins", "total_users",
      "active_customers", "active_employees", "active_admins",
      "registered_today", "customers_registered_today",
      "employees_registered_today", "active_today",
      "customers_with_enquiries", "enquiries_today",
      "chat_messages", "chat_handoffs"
    ].forEach(function (key) {
      var el = document.querySelector('[data-count-for="' + key + '"]');
      if (el) el.textContent = summary && typeof summary[key] === "number" ? summary[key] : "-";
    });
  }

  function formatDate(value) {
    var date = new Date(value);
    if (isNaN(date.getTime())) return value || "";
    return date.toLocaleString("en-GB", {
      day: "2-digit", month: "short", year: "numeric",
      hour: "2-digit", minute: "2-digit"
    });
  }

  function badgeClass(status) {
    return "badge badge--" + (["new", "contacted", "closed"].indexOf(status) >= 0 ? status : "new");
  }

  function labelFor(status) {
    return status === "new" ? "New" : status === "contacted" ? "In progress" : "Closed";
  }

  function renderRow(item) {
    var tr = document.createElement("tr");

    var codeCell = document.createElement("td");
    var code = document.createElement("span");
    code.className = "enquiry-code";
    code.textContent = item.code || "-";
    code.title = "Enquiry reference code";
    codeCell.appendChild(code);

    var who = document.createElement("td");
    var name = document.createElement("div");
    name.className = "cell-name";
    name.textContent = item.name;
    who.appendChild(name);
    if (item.organisation) {
      var org = document.createElement("div");
      org.style.fontSize = "0.8rem";
      org.style.color = "var(--muted)";
      org.textContent = item.organisation;
      who.appendChild(org);
    }

    var email = document.createElement("td");
    email.className = "cell-email";
    var link = document.createElement("a");
    link.href = "mailto:" + item.email;
    link.textContent = item.email;
    email.appendChild(link);

    var service = document.createElement("td");
    service.textContent = item.service || "General enquiry";
    service.style.fontSize = "0.82rem";

    var messageCell = document.createElement("td");
    messageCell.className = "cell-message";
    var details = document.createElement("details");
    var summary = document.createElement("summary");
    var shortText = item.message.length > 90 ? item.message.slice(0, 90).trim() + "\u2026" : item.message;
    summary.textContent = shortText;
    var full = document.createElement("p");
    full.textContent = item.message;
    details.appendChild(summary);
    details.appendChild(full);
    messageCell.appendChild(details);

    var statusCell = document.createElement("td");
    var badge = document.createElement("span");
    badge.className = badgeClass(item.status);
    badge.textContent = item.status;
    var select = document.createElement("select");
    select.className = "status-select";
    select.setAttribute("aria-label", "Status for enquiry from " + item.name);
    ["new", "contacted", "closed"].forEach(function (value) {
      var option = document.createElement("option");
      option.value = value;
      option.textContent = value.charAt(0).toUpperCase() + value.slice(1);
      if (value === item.status) option.selected = true;
      select.appendChild(option);
    });
    select.addEventListener("change", function () {
      updateStatus(item.id, select.value, badge, select);
    });

    var statusWrap = document.createElement("div");
    statusWrap.style.display = "flex";
    statusWrap.style.flexDirection = "column";
    statusWrap.style.gap = "0.45rem";
    statusWrap.appendChild(badge);
    statusWrap.appendChild(select);
    statusCell.appendChild(statusWrap);

    var date = document.createElement("td");
    date.className = "cell-date";
    date.textContent = formatDate(item.created_at);

    var actions = document.createElement("td");
    var deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "btn btn--ghost";
    deleteBtn.textContent = "Delete";
    deleteBtn.addEventListener("click", function () {
      deleteEnquiry(item);
    });
    actions.appendChild(deleteBtn);

    tr.appendChild(codeCell);
    tr.appendChild(who);
    tr.appendChild(email);
    tr.appendChild(service);
    tr.appendChild(messageCell);
    tr.appendChild(statusCell);
    tr.appendChild(date);
    tr.appendChild(actions);
    return tr;
  }

  function render() {
    if (!tbody) return;
    tbody.innerHTML = "";
    state.items.forEach(function (item) {
      tbody.appendChild(renderRow(item));
    });
    if (empty) empty.style.display = state.items.length ? "none" : "block";
    if (exportBtn) exportBtn.disabled = state.items.length === 0;
    updateSearchSummary();
  }

  function updateSearchSummary() {
    if (!searchSummary) return;
    if (!state.query) {
      searchSummary.hidden = true;
      searchSummary.textContent = "";
      return;
    }
    var shown = state.items.length;
    searchSummary.hidden = false;
    searchSummary.textContent = shown === 0
      ? 'No enquiries match "' + state.query + '". Try a different code, client, email or word.'
      : "Showing " + shown + " of " + state.total + ' matching enquiries for "' + state.query + '".';
  }

  function textCell(value, className) {
    var td = document.createElement("td");
    td.textContent = value == null || value === "" ? "-" : String(value);
    if (className) td.className = className;
    return td;
  }

  function when(value, fallback) {
    return value ? formatDate(value) : (fallback || "Never");
  }

  function emailCell(value) {
    var td = document.createElement("td");
    td.className = "cell-email";
    if (!value) { td.textContent = "-"; return td; }
    var link = document.createElement("a");
    link.href = "mailto:" + value;
    link.textContent = value;
    td.appendChild(link);
    return td;
  }

  function accountCell(item, nameFallback) {
    var td = document.createElement("td");
    var name = document.createElement("div");
    name.className = "cell-name";
    name.textContent = item.username || item.email || item.phone || nameFallback || "User";
    if (currentUser && currentUser.id === item.id) {
      name.textContent += " (you)";
    }
    td.appendChild(name);
    if (item.role) {
      var role = document.createElement("div");
      role.style.fontSize = "0.8rem";
      role.style.color = "var(--muted)";
      role.textContent = item.role;
      td.appendChild(role);
    }
    return td;
  }

  function controlsFor(item) {
    var td = document.createElement("td");
    var wrap = document.createElement("div");
    wrap.style.cssText = "display:flex;flex-wrap:wrap;gap:0.35rem;align-items:center;";
    var isSelf = currentUser && currentUser.id === item.id;

    var roleSelect = document.createElement("select");
    roleSelect.className = "status-select";
    roleSelect.setAttribute(
      "aria-label",
      "Role for " + (item.username || item.email || "account")
    );
    [
      ["customer", "Customer"],
      ["employee", "Employee"],
      ["admin", "Administrator"]
    ].forEach(function (pair) {
      var option = document.createElement("option");
      option.value = pair[0];
      option.textContent = pair[1];
      if (pair[0] === item.role) option.selected = true;
      roleSelect.appendChild(option);
    });
    roleSelect.disabled = isSelf;
    roleSelect.addEventListener("change", function () {
      updateUser(item, { role: roleSelect.value }, roleSelect);
    });
    wrap.appendChild(roleSelect);

    var activeBtn = document.createElement("button");
    activeBtn.type = "button";
    activeBtn.className = "btn btn--ghost";
    activeBtn.textContent = item.is_active ? "Deactivate" : "Activate";
    activeBtn.disabled = isSelf;
    activeBtn.addEventListener("click", function () {
      updateUser(
        item,
        { is_active: !item.is_active },
        activeBtn
      );
    });
    wrap.appendChild(activeBtn);

    var deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "btn btn--ghost";
    deleteBtn.textContent = "Delete";
    deleteBtn.addEventListener("click", function () {
      deleteUser(item);
    });
    wrap.appendChild(deleteBtn);

    td.appendChild(wrap);
    return td;
  }

  function renderCustomers(items) {
    var target = document.getElementById("admin-customer-rows");
    var emptyState = document.getElementById("admin-customer-empty");
    if (!target) return;
    target.innerHTML = "";
    items = items || [];
    if (emptyState) emptyState.style.display = items.length ? "none" : "block";
    items.forEach(function (item) {
      var tr = document.createElement("tr");
      tr.appendChild(accountCell(item, "Customer"));
      tr.appendChild(emailCell(item.email));
      tr.appendChild(textCell(item.is_active ? "Active" : "Inactive"));
      tr.appendChild(textCell(when(item.created_at, "Unknown"), "cell-date"));
      tr.appendChild(textCell(when(item.last_login, "Never"), "cell-date"));
      tr.appendChild(textCell(Number(item.enquiries_count || 0)));
      tr.appendChild(textCell(when(item.last_enquiry_at, "None"), "cell-date"));
      tr.appendChild(textCell(when(item.last_activity_at, "No activity"), "cell-date"));
      tr.appendChild(controlsFor(item));
      target.appendChild(tr);
    });
  }

  function renderEmployees(items) {
    var target = document.getElementById("admin-employee-rows");
    var emptyState = document.getElementById("admin-employee-empty");
    if (!target) return;
    target.innerHTML = "";
    items = items || [];
    if (emptyState) emptyState.style.display = items.length ? "none" : "block";
    items.forEach(function (item) {
      var tr = document.createElement("tr");
      tr.appendChild(accountCell(item, "Employee"));
      tr.appendChild(emailCell(item.email));
      tr.appendChild(textCell(item.is_active ? "Active" : "Inactive"));
      tr.appendChild(textCell(when(item.created_at, "Unknown"), "cell-date"));
      tr.appendChild(textCell(when(item.last_login, "Never"), "cell-date"));
      tr.appendChild(textCell(when(item.last_activity_at, "No activity"), "cell-date"));
      tr.appendChild(controlsFor(item));
      target.appendChild(tr);
    });
  }

  function renderAdmins(items) {
    var target = document.getElementById("admin-admin-rows");
    var emptyState = document.getElementById("admin-admin-empty");
    if (!target) return;
    target.innerHTML = "";
    items = items || [];
    if (emptyState) emptyState.style.display = items.length ? "none" : "block";
    items.forEach(function (item) {
      var tr = document.createElement("tr");
      tr.appendChild(accountCell(item, "Administrator"));
      tr.appendChild(emailCell(item.email));
      tr.appendChild(textCell(item.is_active ? "Active" : "Inactive"));
      tr.appendChild(textCell(when(item.created_at, "Unknown"), "cell-date"));
      tr.appendChild(textCell(when(item.last_login, "Never"), "cell-date"));
      tr.appendChild(textCell(when(item.last_activity_at, "No activity"), "cell-date"));
      tr.appendChild(controlsFor(item));
      target.appendChild(tr);
    });
  }

  function eventLabel(value) {
    var labels = {
      registration: "Registration",
      login: "Signed in",
      logout: "Signed out",
      password_change: "Password changed",
      consultation_submitted: "Consultation / enquiry submitted",
      status_updated: "Enquiry status changed",
      chat_message: "Live bot chat inquiry",
      chat_handoff: "Human agent requested",
      user_updated: "Account updated",
      user_deleted: "Account deleted",
      enquiry_deleted: "Enquiry deleted"
    };
    return labels[value] || (value || "Activity").replace(/_/g, " ");
  }

  function portalLabel(value) {
    if (value === "employee") return "Employee";
    if (value === "admin") return "Administrator";
    if (value === "customer") return "Customer";
    return value || "Customer";
  }

  function renderActivity(items) {
    var target = document.getElementById("admin-activity");
    if (!target) return;
    target.innerHTML = "";
    items = items || [];
    if (!items.length) {
      var emptyTr = document.createElement("tr");
      var emptyTd = document.createElement("td");
      emptyTd.colSpan = 5;
      emptyTd.textContent = "No recorded activity yet.";
      emptyTr.appendChild(emptyTd);
      target.appendChild(emptyTr);
      return;
    }
    items.forEach(function (item) {
      var tr = document.createElement("tr");
      tr.appendChild(textCell(when(item.created_at, ""), "cell-date"));
      tr.appendChild(textCell(portalLabel(item.portal)));
      tr.appendChild(textCell(item.actor || "Anonymous"));
      tr.appendChild(textCell(eventLabel(item.event_type)));
      tr.appendChild(textCell(item.summary));
      target.appendChild(tr);
    });
  }

  function redirectToLogin() {
    window.location.href = "/admin/login?next=/admin";
  }

  async function loadOverview() {
    try {
      var response = await fetch("/api/admin/overview", { headers: { Accept: "application/json" } });
      if (response.status === 401 || response.status === 403) {
        redirectToLogin();
        return;
      }
      if (!response.ok) throw new Error("HTTP " + response.status);
      var data = await response.json();
      renderCustomers(data.customers || []);
      renderEmployees(data.employees || []);
      renderAdmins(data.admins || []);
      renderActivity(data.recent_activity || []);
      setCounts(data.stats || {});
      var lastUpdated = document.getElementById("admin-last-updated");
      if (lastUpdated) lastUpdated.textContent = "Updated " + formatDate(data.generated_at);
    } catch (_) {
      showError("Could not load admin overview. Refresh and try again.");
    }
  }

  async function updateStatus(id, status, badge, select) {
    select.disabled = true;
    try {
      var response = await fetch("/api/enquiries/" + id, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: status })
      });
      if (!response.ok) throw new Error("HTTP " + response.status);
      badge.className = badgeClass(status);
      badge.textContent = status;
      var item = state.items.find(function (row) { return row.id === id; });
      if (item) item.status = status;
      loadOverview();
    } catch (_) {
      showError("Could not update the status. Please refresh and try again.");
    } finally {
      select.disabled = false;
    }
  }

  async function updateUser(item, changes, control) {
    var label = item.username || item.email || "this account";
    var detail = changes.role
      ? "Change " + label + " to " + changes.role + "?"
      : changes.is_active
        ? "Activate " + label + "?"
        : "Deactivate " + label + "? They will be signed out immediately.";
    if (!window.confirm(detail)) {
      if (control && control.tagName === "SELECT") control.value = item.role;
      return;
    }
    control.disabled = true;
    clearError();
    try {
      var response = await fetch("/api/admin/users/" + item.id, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(changes)
      });
      var data = {};
      try { data = await response.json(); } catch (_) {}
      if (!response.ok) {
        throw new Error(
          NS && NS.errorText ? NS.errorText(data, "Could not update the account.") : "Could not update the account."
        );
      }
      await load();
    } catch (error) {
      showError(error.message || "Could not update the account.");
      control.disabled = false;
    }
  }

  async function deleteUser(item) {
    var label = item.username || item.email || "this account";
    if (!window.confirm("Delete " + label + " permanently? Their enquiries are kept, but the account is removed.")) {
      return;
    }
    clearError();
    try {
      var response = await fetch("/api/admin/users/" + item.id, { method: "DELETE" });
      var data = {};
      try { data = await response.json(); } catch (_) {}
      if (!response.ok) {
        throw new Error(
          NS && NS.errorText ? NS.errorText(data, "Could not delete the account.") : "Could not delete the account."
        );
      }
      if (currentUser && item.id === currentUser.id) {
        try { await fetch("/api/auth/logout", { method: "POST" }); } catch (_) {}
        window.location.href = "/admin/login";
        return;
      }
      await load();
    } catch (error) {
      showError(error.message || "Could not delete the account.");
    }
  }

  async function deleteEnquiry(item) {
    if (!window.confirm("Delete enquiry #" + item.id + " from " + item.name + " permanently?")) {
      return;
    }
    clearError();
    try {
      var response = await fetch("/api/enquiries/" + item.id, { method: "DELETE" });
      var data = {};
      try { data = await response.json(); } catch (_) {}
      if (!response.ok) {
        throw new Error(
          NS && NS.errorText ? NS.errorText(data, "Could not delete the enquiry.") : "Could not delete the enquiry."
        );
      }
      await load();
    } catch (error) {
      showError(error.message || "Could not delete the enquiry.");
    }
  }

  async function load() {
    clearError();
    if (refreshBtn) refreshBtn.disabled = true;
    try {
      var url = "/api/enquiries?limit=200";
      if (state.filter !== "all") url += "&status=" + encodeURIComponent(state.filter);
      if (state.query) url += "&q=" + encodeURIComponent(state.query);
      var response = await fetch(url);
      if (response.status === 401 || response.status === 403) {
        redirectToLogin();
        return;
      }
      if (!response.ok) throw new Error("HTTP " + response.status);
      var data = await response.json();
      state.items = data.items || [];
      state.total = data.total || 0;
      render();
      await loadOverview();
    } catch (_) {
      showError("Could not load enquiries. Refresh the page and sign in again if prompted.");
    } finally {
      if (refreshBtn) refreshBtn.disabled = false;
    }
  }

  function syncClearButton() {
    if (searchClear) searchClear.hidden = !state.query;
  }

  if (searchInput) {
    searchInput.addEventListener("input", function () {
      state.query = searchInput.value.trim();
      syncClearButton();
      if (searchTimer) window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(load, 300);
    });
    searchInput.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        searchInput.value = "";
        state.query = "";
        syncClearButton();
        load();
      }
    });
  }

  if (searchClear) {
    searchClear.addEventListener("click", function () {
      if (searchInput) {
        searchInput.value = "";
        searchInput.focus();
      }
      state.query = "";
      syncClearButton();
      load();
    });
  }

  filterButtons.forEach(function (button) {
    button.addEventListener("click", function () {
      state.filter = button.getAttribute("data-status") || "all";
      filterButtons.forEach(function (other) {
        other.classList.toggle("is-active", other === button);
      });
      load();
    });
  });

  if (refreshBtn) refreshBtn.addEventListener("click", load);

  if (exportBtn) {
    exportBtn.addEventListener("click", function () {
      var header = ["Code", "ID", "Name", "Email", "Organisation", "Service", "Message", "Status", "Received"];
      var quote = function (value) {
        return '"' + String(value == null ? "" : value).replace(/"/g, '""') + '"';
      };
      var lines = [header.map(quote).join(",")].concat(
        state.items.map(function (item) {
          return [
            item.code || "", item.id, item.name, item.email, item.organisation || "",
            item.service || "", item.message, item.status, item.created_at
          ].map(quote).join(",");
        })
      );
      var blob = new Blob([lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
      var url = URL.createObjectURL(blob);
      var a = document.createElement("a");
      a.href = url;
      a.download = "northstar-enquiries-" + new Date().toISOString().slice(0, 10) + ".csv";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    });
  }

  async function initSession() {
    try {
      var response = await fetch("/api/auth/me", {
        headers: { Accept: "application/json" }
      });
      if (!response.ok) {
        redirectToLogin();
        return false;
      }
      var data = await response.json();
      if (!data.user || data.user.role !== "admin") {
        if (data.user && data.user.role === "employee") {
          window.location.href = "/dashboard/employee";
        } else if (data.user && data.user.role === "customer") {
          window.location.href = "/dashboard/customer";
        } else {
          redirectToLogin();
        }
        return false;
      }
      currentUser = data.user;
      if (greetingEl) {
        var displayName =
          data.user.username || data.user.email || data.user.phone || "there";
        greetingEl.textContent = "Hi, " + displayName;
        greetingEl.title = data.user.email || "";
      }
      return true;
    } catch (_) {
      redirectToLogin();
      return false;
    }
  }

  var invitationCodesForm = document.getElementById("invitation-codes-form");
  var employeeInvitationInput = document.getElementById("employee-invitation-code");
  var adminInvitationInput = document.getElementById("admin-invitation-code");
  var invitationCodesBtn = document.getElementById("invitation-codes-btn");
  var invitationCodeStatus = document.getElementById("invitation-code-status");

  if (invitationCodesForm) {
    invitationCodesForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      if (invitationCodeStatus) {
        invitationCodeStatus.textContent = "";
        invitationCodeStatus.classList.remove("is-visible", "is-ok", "is-error");
      }
      clearError();

      var payload = {};
      if (employeeInvitationInput && employeeInvitationInput.value.trim()) {
        payload.employee_code = employeeInvitationInput.value.trim();
      }
      if (adminInvitationInput && adminInvitationInput.value.trim()) {
        payload.admin_code = adminInvitationInput.value.trim();
      }
      if (!payload.employee_code && !payload.admin_code) {
        if (invitationCodeStatus) {
          invitationCodeStatus.textContent = "Enter at least one new invitation code.";
        }
        return;
      }

      if (invitationCodesBtn) invitationCodesBtn.disabled = true;
      try {
        var response = await fetch("/api/admin/invitation-codes", {
          method: "PATCH",
          headers: {
            "Content-Type": "application/json",
            "Accept": "application/json"
          },
          body: JSON.stringify(payload)
        });
        var data = {};
        try { data = await response.json(); } catch (_) {}
        if (!response.ok) {
          throw new Error(
            NS && NS.errorText
              ? NS.errorText(data, "Could not update invitation codes.")
              : "Could not update invitation codes."
          );
        }
        if (employeeInvitationInput) employeeInvitationInput.value = "";
        if (adminInvitationInput) adminInvitationInput.value = "";
        if (invitationCodeStatus) {
          invitationCodeStatus.textContent =
            "Invitation codes updated. Use the new code on the next sign-in.";
        }
      } catch (error) {
        if (invitationCodeStatus) {
          invitationCodeStatus.textContent =
            error.message || "Could not update invitation codes.";
        }
      } finally {
        if (invitationCodesBtn) invitationCodesBtn.disabled = false;
      }
    });
  }

  var createAccountForm = document.getElementById("create-account-form");
  var createAccountRole = document.getElementById("create-account-role");
  var createAccountUsername = document.getElementById("create-account-username");
  var createAccountEmail = document.getElementById("create-account-email");
  var createAccountPassword = document.getElementById("create-account-password");
  var createAccountBtn = document.getElementById("create-account-btn");
  var createAccountStatus = document.getElementById("create-account-status");

  function setCreateAccountStatus(message, state) {
    if (!createAccountStatus) return;
    createAccountStatus.textContent = message;
    createAccountStatus.classList.remove("is-visible", "form-status--ok", "form-status--error");
    if (message) {
      createAccountStatus.classList.add("is-visible");
      if (state === "ok") createAccountStatus.classList.add("form-status--ok");
      if (state === "error") createAccountStatus.classList.add("form-status--error");
    }
  }

  if (createAccountForm) {
    createAccountForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      setCreateAccountStatus("", "");
      clearError();

      var role = createAccountRole ? createAccountRole.value : "employee";
      var username = createAccountUsername ? createAccountUsername.value.trim() : "";
      var email = createAccountEmail ? createAccountEmail.value.trim() : "";
      var password = createAccountPassword ? createAccountPassword.value : "";

      if (!username || !email || !password) {
        setCreateAccountStatus("Enter a username, email address and password.", "error");
        return;
      }
      if (password.length < 8) {
        setCreateAccountStatus("The password must be at least 8 characters.", "error");
        return;
      }

      var originalLabel = createAccountBtn ? createAccountBtn.textContent : "Create account";
      if (createAccountBtn) {
        createAccountBtn.disabled = true;
        createAccountBtn.textContent = "Creating...";
      }
      try {
        var response = await fetch("/api/admin/users", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "Accept": "application/json"
          },
          body: JSON.stringify({
            username: username,
            email: email,
            password: password,
            role: role
          })
        });
        var data = {};
        try { data = await response.json(); } catch (_) {}
        if (!response.ok) {
          var message = NS && NS.errorText
            ? NS.errorText(data, "Could not create the account.")
            : "Could not create the account.";
          if (data && data.field === "username") message = "That username is already taken. Choose another one.";
          if (data && data.field === "email") message = "That email address is already registered.";
          throw new Error(message);
        }
        if (createAccountUsername) createAccountUsername.value = "";
        if (createAccountEmail) createAccountEmail.value = "";
        if (createAccountPassword) createAccountPassword.value = "";
        setCreateAccountStatus(
          role === "admin"
            ? "Administrator account created. They can now sign in at /admin/login with the administrator invitation code."
            : "Employee account created. They can now sign in at /employee/login with the employee invitation code.",
          "ok"
        );
        await load();
      } catch (error) {
        setCreateAccountStatus(
          error.message || "Could not create the account.",
          "error"
        );
      } finally {
        if (createAccountBtn) {
          createAccountBtn.disabled = false;
          createAccountBtn.textContent = originalLabel;
        }
      }
    });
  }

  if (logoutBtn) {
    logoutBtn.addEventListener("click", async function () {
      try {
        await fetch("/api/auth/logout", {
          method: "POST",
          headers: { Accept: "application/json" }
        });
      } catch (_) {
        /* ignore network errors while signing out */
      }
      window.location.href = "/admin/login";
    });
  }

  initSession().then(function (authenticated) {
    if (!authenticated) return;
    load();
    window.setInterval(function () {
      if (document.hidden || (refreshBtn && refreshBtn.disabled)) return;
      load();
    }, 15000);
  });
})();
