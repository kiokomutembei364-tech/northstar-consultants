document.documentElement.classList.add("js");

(function () {
  "use strict";

  var current = document.currentScript;
  var bootSrc = current ? current.src : "";
  var chatSrc = bootSrc
    ? bootSrc.replace(/boot\.js(?:\?.*)?$/, "chat.js")
    : "assets/js/chat.js";

  if (document.querySelector('script[src*="chat.js"]')) return;
  var script = document.createElement("script");
  script.src = chatSrc || (/\/boot\.js$/.test(bootSrc) ? "/chat.js" : "assets/js/chat.js");
  script.defer = true;
  document.head.appendChild(script);
})();
