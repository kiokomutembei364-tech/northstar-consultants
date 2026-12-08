/* Header session state: shows sign-in links or the signed-in account area. */
(function () {
  "use strict";

  var guest = document.getElementById("nav-auth-guest");
  var userBlock = document.getElementById("nav-auth-user");
  var nameEl = document.getElementById("nav-user-name");
  var logoutBtn = document.getElementById("nav-logout");

  if (!guest && !userBlock) return;

  function showGuest() {
    if (guest) guest.style.display = "flex";
    if (userBlock) userBlock.style.display = "none";
  }

  function showUser(user) {
    if (guest) guest.style.display = "none";
    if (userBlock) userBlock.style.display = "flex";
    if (nameEl) {
      var displayName = user.username || user.email || user.phone || "there";
      nameEl.textContent = "Hi, " + displayName;
      nameEl.title = user.email || "";
    }
    var portalLink = userBlock
      ? userBlock.querySelector('a[href^="/dashboard/"]')
      : null;
    if (portalLink) {
      portalLink.href =
        user.role === "admin" ? "/admin" : "/dashboard/" + (user.role || "customer");
      if (user.role === "admin") portalLink.textContent = "Admin portal";
    }
  }

  if (logoutBtn) {
    logoutBtn.addEventListener("click", function () {
      fetch("/api/auth/logout", { method: "POST" }).then(function () {
        window.location.href = "/";
      });
    });
  }

  fetch("/api/auth/me")
    .then(function (res) {
      return res.json();
    })
    .then(function (json) {
      if (json && json.ok && json.user) {
        showUser(json.user);
      } else {
        showGuest();
      }
    })
    .catch(showGuest);
})();
