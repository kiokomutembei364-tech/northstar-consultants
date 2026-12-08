/* NorthStar - employee dashboard */
(function () {
  "use strict";

  var NS = window.NorthStarAuth;
  var rowsEl = document.getElementById("employee-rows");
  var emptyEl = document.getElementById("employee-empty");
  var greetingEl = document.getElementById("user-greeting");
  var logoutBtn = document.getElementById("logout-btn");
  var refreshBtn = document.getElementById("refresh-btn");
  var errorEl = document.getElementById("dashboard-error");
  var filterBtns = Array.from(document.querySelectorAll(".filter-btn"));
  var adminLink = document.getElementById("admin-link");
  var roleNote = document.getElementById("role-note");
  var searchInput = document.getElementById("enquiry-search");
  var searchClear = document.getElementById("search-clear");
  var searchSummary = document.getElementById("search-summary");
  var searchTimer = null;

  var state = { filter: "all", items: [], query: "" };

  function clearError() {
    if (errorEl) {
      errorEl.textContent = "";
      errorEl.style.display = "none";
    }
  }

  function showError(msg) {
    if (errorEl) {
      errorEl.textContent = msg;
      errorEl.style.display = "block";
    }
  }

  function badgeClass(status) {
    return "badge badge--" + (["new", "contacted", "closed"].indexOf(status) >= 0 ? status : "new");
  }

  function labelFor(status) {
    return status === "new" ? "New" : status === "contacted" ? "In progress" : "Closed";
  }

  async function load() {
    clearError();
    try {
      var me = await NS.api("/auth/me");
      var json = await me.json();
      if (!json.ok) {
        window.location.href = "/employee/login?next=/dashboard/employee";
        return;
      }
      var user = json.user;
      if (user.role === "customer") {
        window.location.href = "/dashboard/customer";
        return;
      }
      if (user.role !== "employee" && user.role !== "admin") {
        window.location.href = "/employee/login?next=/dashboard/employee";
        return;
      }
      if (user.role === "admin") {
        if (adminLink) adminLink.style.display = "";
        if (roleNote) {
          roleNote.style.display = "block";
          roleNote.textContent =
            "You are signed in as an administrator. This is the employee workspace; use the admin portal for account management and monitoring.";
        }
      }
      var displayName = user.username || user.email || user.phone || "there";
      greetingEl.textContent = "Hi, " + displayName;
      greetingEl.title = user.email || "";

      var url = "/enquiries?limit=200";
      if (state.filter !== "all") url += "&status=" + encodeURIComponent(state.filter);
      if (state.query) url += "&q=" + encodeURIComponent(state.query);
      var list = await NS.api(url);
      var data = await list.json();
      state.items = data.items || [];
      render(state.items);
      updateSearchSummary(data);

      var counts = { total: state.items.length, new: 0, contacted: 0, closed: 0 };
      state.items.forEach(function (item) {
        if (typeof counts[item.status] === "number") counts[item.status] += 1;
      });
      try {
        var summary = await NS.api("/summary");
        if (summary.ok) counts = await summary.json();
      } catch (_) {
        /* keep the counts derived from the list */
      }
      setCounts(counts);
    } catch (_) {
      showError("Could not load enquiries. Please sign in again.");
    }
  }

  function setCounts(data) {
    ["total", "new", "contacted", "closed"].forEach(function (key) {
      var el = document.querySelector('[data-count-for="' + key + '"]');
      if (el) el.textContent = data && typeof data[key] === "number" ? data[key] : "-";
    });
  }

  function updateSearchSummary(data) {
    if (!searchSummary) return;
    if (!state.query) {
      searchSummary.hidden = true;
      searchSummary.textContent = "";
      return;
    }
    var shown = state.items.length;
    var total = data && typeof data.total === "number" ? data.total : shown;
    searchSummary.hidden = false;
    searchSummary.textContent = shown === 0
      ? 'No enquiries match "' + state.query + '". Try a different code, name, email or word.'
      : "Showing " + shown + " of " + total + ' matching enquiries for "' + state.query + '".';
  }

  function render(items) {
    if (!rowsEl) return;
    rowsEl.innerHTML = "";
    if (!items || items.length === 0) {
      if (emptyEl) emptyEl.style.display = "block";
      return;
    }
    if (emptyEl) emptyEl.style.display = "none";
    items.forEach(function (item) {
      var tr = document.createElement("tr");

      var codeCell = document.createElement("td");
      var code = document.createElement("span");
      code.className = "enquiry-code";
      code.textContent = item.code || "-";
      code.title = "Enquiry reference code";
      codeCell.appendChild(code);

      var from = document.createElement("td");
      from.className = "cell-name";
      from.textContent = item.name;

      var email = document.createElement("td");
      email.className = "cell-email";
      var a = document.createElement("a");
      a.href = "mailto:" + item.email;
      a.textContent = item.email;
      email.appendChild(a);

      var service = document.createElement("td");
      service.textContent = item.service || "General enquiry";
      service.style.fontSize = "0.82rem";

      var messageCell = document.createElement("td");
      messageCell.className = "cell-message";
      var short = item.message.length > 90 ? item.message.slice(0, 90).trim() + "…" : item.message;
      var details = document.createElement("details");
      var summary = document.createElement("summary");
      summary.textContent = short;
      var full = document.createElement("p");
      full.textContent = item.message;
      details.appendChild(summary);
      details.appendChild(full);
      messageCell.appendChild(details);

      var statusCell = document.createElement("td");
      var badge = document.createElement("span");
      badge.className = badgeClass(item.status);
      badge.textContent = labelFor(item.status);

      var select = document.createElement("select");
      select.className = "status-select";
      select.setAttribute("aria-label", "Status for enquiry from " + item.name);
      ["new", "contacted", "closed"].forEach(function (value) {
        var option = document.createElement("option");
        option.value = value;
        option.textContent = labelFor(value);
        if (value === item.status) option.selected = true;
        select.appendChild(option);
      });
      select.addEventListener("change", function () {
        updateStatus(item.id, select.value, badge);
      });

      var wrap = document.createElement("div");
      wrap.style.display = "flex";
      wrap.style.flexDirection = "column";
      wrap.style.gap = "0.45rem";
      wrap.appendChild(badge);
      wrap.appendChild(select);
      statusCell.appendChild(wrap);

      var date = document.createElement("td");
      date.className = "cell-date";
      date.textContent = new Date(item.created_at).toLocaleString("en-GB", {
        day: "2-digit", month: "short", year: "numeric",
        hour: "2-digit", minute: "2-digit",
      });

      tr.appendChild(codeCell);
      tr.appendChild(from);
      tr.appendChild(email);
      tr.appendChild(service);
      tr.appendChild(messageCell);
      tr.appendChild(statusCell);
      tr.appendChild(date);
      rowsEl.appendChild(tr);
    });
  }

  async function updateStatus(id, newStatus, badgeEl) {
    try {
      var res = await NS.api("/enquiries/" + id, {
        method: "PATCH",
        body: JSON.stringify({ status: newStatus }),
      });
      if (!res.ok) throw new Error("HTTP " + res.status);
      var item = state.items.find(function (it) { return it.id === id; });
      if (item) item.status = newStatus;
      badgeEl.className = badgeClass(newStatus);
      badgeEl.textContent = labelFor(newStatus);
      load();
    } catch (_) {
      showError("Could not update status. Please try again.");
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

  filterBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      state.filter = btn.getAttribute("data-status") || "all";
      filterBtns.forEach(function (b) {
        b.classList.toggle("is-active", b === btn);
      });
      load();
    });
  });

  if (refreshBtn) {
    refreshBtn.addEventListener("click", load);
  }

  logoutBtn.addEventListener("click", async function () {
    try {
      await NS.api("/auth/logout", { method: "POST" });
    } catch (_) {}
    window.location.href = "/employee/login";
  });

  load();
})();
