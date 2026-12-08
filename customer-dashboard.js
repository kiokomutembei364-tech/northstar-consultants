/* NorthStar - customer dashboard */
(function () {
  "use strict";

  var NS = window.NorthStarAuth;
  var rowsEl = document.getElementById("customer-rows");
  var emptyEl = document.getElementById("customer-empty");
  var greetingEl = document.getElementById("user-greeting");
  var logoutBtn = document.getElementById("logout-btn");
  var refreshBtn = document.getElementById("refresh-btn");
  var errorEl = document.getElementById("dashboard-error");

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

  function badgeHtml(status) {
    var color =
      status === "new" ? "var(--gold-deep)" :
      status === "contacted" ? "var(--ink-2)" : "var(--gold-deep)";
    var label =
      status === "new" ? "New" :
      status === "contacted" ? "In progress" : "Closed";
    return (
      '<span class="badge" style="color:' +
      color +
      ';">' +
      label +
      "</span>"
    );
  }

  async function load() {
    clearError();
    try {
      var me = await NS.api("/auth/me");
      var json = await me.json();
      if (!json.ok) {
        window.location.href = "/login?next=/dashboard/customer";
        return;
      }
      var user = json.user;
      var displayName = user.username || user.email || user.phone || "there";
      greetingEl.textContent = "Hi, " + displayName;
      greetingEl.title = user.email || "";

      var list = await NS.api("/enquiries");
      var data = await list.json();
      var items = data.items || [];

      var counts = { total: items.length, new: 0, contacted: 0, closed: 0 };
      items.forEach(function (item) {
        if (typeof counts[item.status] === "number") counts[item.status] += 1;
      });
      try {
        var summary = await NS.api("/summary");
        if (summary.ok) counts = await summary.json();
      } catch (_) {
        /* keep the counts derived from the list */
      }

      render(items);
      setCounts(counts);
      if (window.NorthStar3D) {
        window.NorthStar3D.setData({ items: items, counts: counts });
      }
    } catch (_) {
      showError("Could not load your enquiries. Please sign in again.");
    }
  }

  function setCounts(data) {
    ["total", "new", "contacted", "closed"].forEach(function (key) {
      var el = document.querySelector('[data-count-for="' + key + '"]');
      if (el) el.textContent = data && typeof data[key] === "number" ? data[key] : "-";
    });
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
      statusCell.innerHTML = badgeHtml(item.status);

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

  logoutBtn.addEventListener("click", async function () {
    try {
      await NS.api("/auth/logout", { method: "POST" });
    } catch (_) {}
    window.location.href = "/login";
  });

  if (refreshBtn) {
    refreshBtn.addEventListener("click", load);
  }

  load();
})();
