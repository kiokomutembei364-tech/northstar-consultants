/* NorthStar — admin dashboard */
(function () {
  "use strict";

  var tbody = document.getElementById("admin-rows");
  var empty = document.getElementById("admin-empty");
  var errorBox = document.getElementById("admin-error");
  var filterButtons = Array.from(document.querySelectorAll(".filter-btn"));
  var refreshBtn = document.getElementById("refresh-btn");
  var exportBtn = document.getElementById("export-btn");
  var greetingEl = document.getElementById("user-greeting");
  var logoutBtn = document.getElementById("logout-btn");

  var state = { filter: "all", items: [], total: 0 };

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
    ["total", "new", "contacted", "closed"].forEach(function (key) {
      var el = document.querySelector('[data-count-for="' + key + '"]');
      if (el) el.textContent = summary && typeof summary[key] === "number" ? summary[key] : "—";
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

  function renderRow(item) {
    var tr = document.createElement("tr");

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
    var shortText = item.message.length > 90 ? item.message.slice(0, 90).trim() + "…" : item.message;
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

    tr.appendChild(who);
    tr.appendChild(email);
    tr.appendChild(service);
    tr.appendChild(messageCell);
    tr.appendChild(statusCell);
    tr.appendChild(date);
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
      loadSummary();
    } catch (_) {
      showError("Could not update the status. Please refresh and try again.");
    } finally {
      select.disabled = false;
    }
  }

  async function loadSummary() {
    try {
      var response = await fetch("/api/summary");
      if (!response.ok) return;
      setCounts(await response.json());
    } catch (_) {}
  }

  async function load() {
    clearError();
    if (refreshBtn) refreshBtn.disabled = true;
    try {
      var url = "/api/enquiries?limit=200";
      if (state.filter !== "all") url += "&status=" + encodeURIComponent(state.filter);
      var response = await fetch(url);
      if (!response.ok) throw new Error("HTTP " + response.status);
      var data = await response.json();
      state.items = data.items || [];
      state.total = data.total || 0;
      render();
      await loadSummary();
    } catch (_) {
      showError("Could not load enquiries. Refresh the page and sign in again if prompted.");
    } finally {
      if (refreshBtn) refreshBtn.disabled = false;
    }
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
      var header = ["ID", "Name", "Email", "Organisation", "Service", "Message", "Status", "Received"];
      var quote = function (value) {
        return '"' + String(value == null ? "" : value).replace(/"/g, '""') + '"';
      };
      var lines = [header.map(quote).join(",")].concat(
        state.items.map(function (item) {
          return [
            item.id, item.name, item.email, item.organisation || "",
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
        window.location.href = "/employee/login?next=/admin";
        return false;
      }
      var data = await response.json();
      if (data.user && data.user.role === "customer") {
        window.location.href = "/dashboard/customer";
        return false;
      }
      if (!data.user || data.user.role !== "employee") {
        window.location.href = "/employee/login?next=/admin";
        return false;
      }
      if (greetingEl && data.user) {
        var displayName =
          data.user.username || data.user.email || data.user.phone || "there";
        greetingEl.textContent = "Hi, " + displayName;
        greetingEl.title = data.user.email || "";
      }
      return true;
    } catch (_) {
      window.location.href = "/employee/login?next=/admin";
      return false;
    }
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
      window.location.href = "/employee/login";
    });
  }

  initSession().then(function (authenticated) {
    if (authenticated) load();
  });
})();
