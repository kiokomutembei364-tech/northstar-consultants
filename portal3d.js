/* NorthStar - customer portal 3D engagement orbit.
   Dependency-free canvas renderer: no external libraries, CSP-safe,
   and it respects prefers-reduced-motion. */
(function () {
  "use strict";

  var canvas = document.getElementById("portal3d-canvas");
  if (!canvas || !canvas.getContext) return;

  var stage = canvas.closest(".portal3d__stage") || canvas.parentElement;
  var ctx = canvas.getContext("2d");
  var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var finePointer = window.matchMedia("(pointer: fine)").matches;

  var STATUS = {
    new: { color: "#e8bd72", glow: "rgba(232,189,114,0.55)", label: "New enquiry" },
    contacted: { color: "#9cc2e0", glow: "rgba(156,194,224,0.5)", label: "In progress" },
    closed: { color: "#93a4b3", glow: "rgba(147,164,179,0.45)", label: "Closed" }
  };
  var IDLE_COLOR = "#e8c98f";

  var CAMERA = 4.3;
  var dpr = 1;
  var width = 0;
  var height = 0;
  var cx = 0;
  var cy = 0;
  var radius = 120;

  var yaw = -0.55;
  var pitch = 0.3;
  var yawTarget = yaw;
  var pitchTarget = pitch;
  var spin = reduceMotion ? 0 : 0.0016;
  var flick = 0;
  var dragging = false;
  var lastX = 0;
  var lastY = 0;

  var items = [];
  var counts = { total: 0, new: 0, contacted: 0, closed: 0 };
  var nodes = [];
  var hovered = -1;
  var visible = true;
  var frame = null;
  var elapsed = 0;
  var entrance = reduceMotion ? 1 : 0;

  var grid = [];
  var orbit = [];
  var stars = [];

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, value));
  }

  function hexToRgba(hex, alpha) {
    var value = parseInt(hex.replace("#", ""), 16);
    return (
      "rgba(" +
      ((value >> 16) & 255) +
      "," +
      ((value >> 8) & 255) +
      "," +
      (value & 255) +
      "," +
      alpha +
      ")"
    );
  }

  function roundRect(x, y, w, h, r) {
    ctx.beginPath();
    if (ctx.roundRect) {
      ctx.roundRect(x, y, w, h, r);
      return;
    }
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  function fibonacci(n) {
    var points = [];
    var offset = 2 / n;
    var increment = Math.PI * (3 - Math.sqrt(5));
    for (var i = 0; i < n; i++) {
      var y = i * offset - 1 + offset / 2;
      var r = Math.sqrt(Math.max(0, 1 - y * y));
      var phi = i * increment;
      points.push({ x: Math.cos(phi) * r, y: y, z: Math.sin(phi) * r });
    }
    return points;
  }

  function buildGeometry() {
    for (var i = 0; i < 130; i++) {
      stars.push({
        x: Math.random(),
        y: Math.random(),
        r: 0.4 + Math.random() * 1,
        a: 0.12 + Math.random() * 0.5,
        gold: Math.random() < 0.28,
        tw: Math.random() * Math.PI * 2
      });
    }

    [-60, -30, 0, 30, 60].forEach(function (deg) {
      var lat = (deg * Math.PI) / 180;
      var points = [];
      for (var a = 0; a <= 72; a++) {
        var t = (a / 72) * Math.PI * 2;
        points.push({
          x: Math.cos(t) * Math.cos(lat),
          y: Math.sin(lat),
          z: Math.sin(t) * Math.cos(lat)
        });
      }
      grid.push(points);
    });

    for (var lon = 0; lon < 180; lon += 30) {
      var l = (lon * Math.PI) / 180;
      var meridian = [];
      for (var b = 0; b <= 72; b++) {
        var p = (b / 72) * Math.PI * 2;
        meridian.push({
          x: Math.cos(p) * Math.cos(l),
          y: Math.sin(p),
          z: Math.cos(p) * Math.sin(l)
        });
      }
      grid.push(meridian);
    }

    for (var c = 0; c <= 96; c++) {
      var theta = (c / 96) * Math.PI * 2;
      orbit.push({ x: Math.cos(theta) * 1.32, y: 0.2, z: Math.sin(theta) * 1.32 });
    }
  }

  function project(point) {
    var cosYaw = Math.cos(yaw);
    var sinYaw = Math.sin(yaw);
    var x1 = point.x * cosYaw + point.z * sinYaw;
    var z1 = -point.x * sinYaw + point.z * cosYaw;
    var cosPitch = Math.cos(pitch);
    var sinPitch = Math.sin(pitch);
    var y1 = point.y * cosPitch - z1 * sinPitch;
    var z2 = point.y * sinPitch + z1 * cosPitch;
    var perspective = CAMERA / (CAMERA - z2);
    return {
      x: cx + x1 * radius * perspective,
      y: cy - y1 * radius * perspective,
      z: z2,
      s: perspective
    };
  }

  function buildNodes() {
    nodes = [];
    hovered = -1;
    var count = items.length;
    var idle = count === 0;
    var total = idle ? 6 : count;
    var points = fibonacci(total);

    for (var i = 0; i < total; i++) {
      var point = points[i];
      if (idle) {
        nodes.push({
          pos: { x: point.x * 1.06, y: point.y * 1.06, z: point.z * 1.06 },
          idle: true,
          color: IDLE_COLOR,
          glow: "rgba(232,201,143,0.18)",
          label: "Awaiting your first enquiry",
          service: "",
          pulse: Math.random() * Math.PI * 2
        });
        continue;
      }

      var item = items[i] || {};
      var key =
        item.status === "contacted" ? "contacted" : item.status === "closed" ? "closed" : "new";
      var meta = STATUS[key];
      nodes.push({
        pos: { x: point.x * 1.06, y: point.y * 1.06, z: point.z * 1.06 },
        idle: false,
        color: meta.color,
        glow: meta.glow,
        label: meta.label,
        service: item.service || "General enquiry",
        pulse: Math.random() * Math.PI * 2
      });
    }
  }

  function drawStars(alpha) {
    for (var i = 0; i < stars.length; i++) {
      var star = stars[i];
      var twinkle = 0.55 + 0.45 * Math.sin(elapsed * 0.0012 + star.tw);
      ctx.globalAlpha = alpha * star.a * twinkle;
      ctx.fillStyle = star.gold ? "#e8c98f" : "#dbe7f2";
      ctx.beginPath();
      ctx.arc(star.x * width, star.y * height, star.r, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  }

  function sphereLines(alpha) {
    for (var i = 0; i < grid.length; i++) {
      var points = grid[i];
      var projected = new Array(points.length);
      for (var j = 0; j < points.length; j++) projected[j] = project(points[j]);

      ctx.beginPath();
      for (var k = 0; k < points.length - 1; k++) {
        if ((projected[k].z + projected[k + 1].z) / 2 > 0) {
          ctx.moveTo(projected[k].x, projected[k].y);
          ctx.lineTo(projected[k + 1].x, projected[k + 1].y);
        }
      }
      ctx.strokeStyle = "rgba(211,162,77," + 0.24 * alpha + ")";
      ctx.lineWidth = 1;
      ctx.stroke();

      ctx.beginPath();
      for (var m = 0; m < points.length - 1; m++) {
        if ((projected[m].z + projected[m + 1].z) / 2 <= 0) {
          ctx.moveTo(projected[m].x, projected[m].y);
          ctx.lineTo(projected[m + 1].x, projected[m + 1].y);
        }
      }
      ctx.strokeStyle = "rgba(211,162,77," + 0.09 * alpha + ")";
      ctx.stroke();
    }
  }

  function drawOrbit(alpha) {
    var projected = new Array(orbit.length);
    for (var i = 0; i < orbit.length; i++) projected[i] = project(orbit[i]);

    ctx.beginPath();
    for (var j = 0; j < orbit.length - 1; j++) {
      if ((projected[j].z + projected[j + 1].z) / 2 <= 0.35) {
        ctx.moveTo(projected[j].x, projected[j].y);
        ctx.lineTo(projected[j + 1].x, projected[j + 1].y);
      }
    }
    ctx.strokeStyle = "rgba(232,201,143," + 0.16 * alpha + ")";
    ctx.lineWidth = 1;
    ctx.stroke();

    ctx.beginPath();
    for (var k = 0; k < orbit.length - 1; k++) {
      if ((projected[k].z + projected[k + 1].z) / 2 > 0.35) {
        ctx.moveTo(projected[k].x, projected[k].y);
        ctx.lineTo(projected[k + 1].x, projected[k + 1].y);
      }
    }
    ctx.strokeStyle = "rgba(232,201,143," + 0.42 * alpha + ")";
    ctx.stroke();
  }

  function drawNodes(alpha) {
    var sorted = nodes
      .map(function (node) {
        return { node: node, p: project(node.pos) };
      })
      .sort(function (a, b) {
        return a.p.z - b.p.z;
      });

    for (var i = 0; i < sorted.length; i++) {
      var node = sorted[i].node;
      var p = sorted[i].p;
      node.screen = p;

      var depth = (p.z + 1) / 2;
      var dim = 0.3 + depth * 0.7;
      if (node.idle) dim *= 0.75;

      if (p.z > 0) {
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.lineTo(p.x, p.y);
        ctx.strokeStyle = hexToRgba(node.color, (0.08 + depth * 0.1) * alpha);
        ctx.lineWidth = 1;
        ctx.stroke();
      }

      var core = 2.4 * p.s;
      var ring = (node.idle ? 5 : 6.2) * p.s;
      if (!node.idle && !reduceMotion) {
        ring += Math.sin(elapsed * 0.0016 + node.pulse) * 0.9 * p.s;
      }

      var glowRadius = core * 4.4;
      var glow = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, glowRadius);
      glow.addColorStop(0, node.glow);
      glow.addColorStop(1, "rgba(0,0,0,0)");
      ctx.globalAlpha = alpha * dim;
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(p.x, p.y, glowRadius, 0, Math.PI * 2);
      ctx.fill();

      ctx.globalAlpha = alpha * dim;
      ctx.beginPath();
      ctx.arc(p.x, p.y, ring, 0, Math.PI * 2);
      ctx.strokeStyle = hexToRgba(node.color, p.z > 0 ? 0.5 : 0.16);
      ctx.lineWidth = 1;
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(p.x, p.y, core, 0, Math.PI * 2);
      ctx.fillStyle = node.color;
      ctx.fill();

      node.hit = Math.max(10, core * 3);
    }

    ctx.globalAlpha = 1;
  }

  function drawStar(alpha) {
    var pulse = reduceMotion ? 1 : 1 + Math.sin(elapsed * 0.002) * 0.05;
    var outer = Math.max(9, radius * 0.085) * pulse;
    var inner = outer * 0.34;

    ctx.save();
    ctx.translate(cx, cy);
    ctx.globalAlpha = alpha;
    ctx.shadowColor = "rgba(232,201,143,0.85)";
    ctx.shadowBlur = radius * 0.24;
    ctx.beginPath();
    for (var i = 0; i < 8; i++) {
      var angle = (Math.PI / 4) * i - Math.PI / 2;
      var r = i % 2 === 0 ? outer : inner;
      var x = Math.cos(angle) * r;
      var y = Math.sin(angle) * r;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.closePath();
    var gradient = ctx.createRadialGradient(0, 0, 0, 0, 0, outer);
    gradient.addColorStop(0, "#fff7e6");
    gradient.addColorStop(0.45, "#e8c98f");
    gradient.addColorStop(1, "#c1974d");
    ctx.fillStyle = gradient;
    ctx.fill();
    ctx.restore();
  }

  function drawTooltip(node) {
    if (!node.screen) return;
    var p = node.screen;
    var service =
      node.service.length > 34 ? node.service.slice(0, 33).trim() + "\u2026" : node.service;

    ctx.font = "600 12px Inter, system-ui, sans-serif";
    var titleWidth = ctx.measureText(node.label).width;
    ctx.font = "400 11px Inter, system-ui, sans-serif";
    var serviceWidth = service ? ctx.measureText(service).width : 0;
    var boxWidth = Math.min(width - 16, Math.max(titleWidth, serviceWidth) + 24);
    var boxHeight = service ? 46 : 30;
    var x = clamp(p.x + 16, 8, width - boxWidth - 8);
    var y = clamp(p.y - boxHeight - 12, 8, height - boxHeight - 8);

    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.35)";
    ctx.shadowBlur = 16;
    roundRect(x, y, boxWidth, boxHeight, 9);
    ctx.fillStyle = "rgba(7,19,32,0.94)";
    ctx.fill();
    ctx.shadowBlur = 0;
    ctx.strokeStyle = "rgba(232,201,143,0.35)";
    ctx.lineWidth = 1;
    ctx.stroke();

    ctx.fillStyle = "#f4e9d5";
    ctx.font = "600 12px Inter, system-ui, sans-serif";
    ctx.textBaseline = "top";
    ctx.fillText(node.label, x + 12, y + 9);

    if (service) {
      ctx.fillStyle = "rgba(220,232,243,0.65)";
      ctx.font = "400 11px Inter, system-ui, sans-serif";
      ctx.fillText(service, x + 12, y + 26);
    }
    ctx.restore();
  }

  function draw(now) {
    elapsed = now;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    var backdrop = ctx.createRadialGradient(cx, cy, 0, cx, cy, Math.max(width, height) * 0.75);
    backdrop.addColorStop(0, "#12283f");
    backdrop.addColorStop(0.55, "#0a1a2b");
    backdrop.addColorStop(1, "#06111d");
    ctx.fillStyle = backdrop;
    ctx.fillRect(0, 0, width, height);

    if (entrance < 1) entrance = Math.min(1, entrance + 0.035);

    drawStars(entrance);
    sphereLines(entrance);
    drawNodes(entrance);
    drawStar(entrance);
    drawOrbit(entrance);

    if (hovered >= 0 && !dragging && nodes[hovered]) {
      drawTooltip(nodes[hovered]);
    }
  }

  function tick(now) {
    frame = null;
    if (!visible) return;

    if (!dragging) {
      yawTarget += spin + flick;
      pitchTarget += Math.sin(now * 0.00018) * 0.00012;
      flick *= 0.93;
      if (Math.abs(flick) < 0.00002) flick = 0;
    }

    yaw += (yawTarget - yaw) * 0.075;
    pitch += (pitchTarget - pitch) * 0.075;
    draw(now);
    schedule();
  }

  function schedule() {
    if (reduceMotion) {
      draw(performance.now());
      return;
    }
    if (frame === null) frame = requestAnimationFrame(tick);
  }

  function resize() {
    var rect = stage.getBoundingClientRect();
    width = Math.max(1, Math.round(rect.width));
    height = Math.max(1, Math.round(rect.height));
    dpr = Math.min(2, window.devicePixelRatio || 1);

    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    canvas.style.width = width + "px";
    canvas.style.height = height + "px";

    cx = width / 2;
    cy = height * 0.52;
    radius = Math.min(width * 0.3, height * 0.4, 205);
    schedule();
  }

  function hitTest(clientX, clientY) {
    var rect = canvas.getBoundingClientRect();
    var x = clientX - rect.left;
    var y = clientY - rect.top;
    var best = -1;
    var bestDistance = Infinity;

    for (var i = 0; i < nodes.length; i++) {
      var node = nodes[i];
      if (!node.screen || node.screen.z < -0.15) continue;
      var dx = node.screen.x - x;
      var dy = node.screen.y - y;
      var distance = Math.sqrt(dx * dx + dy * dy);
      if (distance <= (node.hit || 12) && distance < bestDistance) {
        best = i;
        bestDistance = distance;
      }
    }
    return best;
  }

  function updateHud() {
    var values = {
      new: counts.new || 0,
      contacted: counts.contacted || 0,
      closed: counts.closed || 0
    };
    var selectors = {
      new: "[data-3d-new]",
      contacted: "[data-3d-contact]",
      closed: "[data-3d-closed]"
    };

    Object.keys(values).forEach(function (key) {
      var el = document.querySelector(selectors[key]);
      if (el) el.textContent = values[key];
    });

    var total = typeof counts.total === "number" ? counts.total : items.length;
    var summary = document.querySelector("[data-3d-summary]");
    if (!summary) return;

    if (!items.length) {
      summary.textContent =
        "No enquiries yet. Your engagement orbit will appear here once you send your first enquiry.";
    } else {
      summary.textContent =
        "You have " +
        total +
        (total === 1 ? " enquiry" : " enquiries") +
        ": " +
        values.new +
        " new, " +
        values.contacted +
        " in progress and " +
        values.closed +
        " closed. Drag the sphere to rotate the view.";
    }
  }

  function setData(payload) {
    items = ((payload && payload.items) || []).slice(0, 12);
    counts = (payload && payload.counts) || {
      total: items.length,
      new: 0,
      contacted: 0,
      closed: 0
    };
    buildNodes();
    updateHud();
    schedule();
  }

  function initTilt() {
    if (!finePointer || reduceMotion) return;
    var elements = document.querySelectorAll("[data-tilt]");
    for (var i = 0; i < elements.length; i++) {
      (function (el) {
        var strength = el.hasAttribute("data-tilt-soft") ? 0.45 : 1;

        el.addEventListener("pointermove", function (event) {
          if (el.classList.contains("is-dragging")) return;
          var rect = el.getBoundingClientRect();
          var nx = (event.clientX - rect.left) / rect.width - 0.5;
          var ny = (event.clientY - rect.top) / rect.height - 0.5;
          el.style.setProperty("--ry", (nx * 6 * strength).toFixed(2) + "deg");
          el.style.setProperty("--rx", (-ny * 5 * strength).toFixed(2) + "deg");
          el.style.setProperty("--mx", ((nx + 0.5) * 100).toFixed(1) + "%");
          el.style.setProperty("--my", ((ny + 0.5) * 100).toFixed(1) + "%");
        });

        el.addEventListener("pointerleave", function () {
          el.style.setProperty("--rx", "0deg");
          el.style.setProperty("--ry", "0deg");
        });
      })(elements[i]);
    }
  }

  canvas.addEventListener("pointerdown", function (event) {
    dragging = true;
    hovered = -1;
    flick = 0;
    lastX = event.clientX;
    lastY = event.clientY;
    stage.classList.add("is-dragging");
    canvas.style.cursor = "grabbing";
    if (canvas.setPointerCapture) {
      try {
        canvas.setPointerCapture(event.pointerId);
      } catch (_) {
        /* ignore */
      }
    }
  });

  canvas.addEventListener("pointermove", function (event) {
    if (dragging) {
      var dx = event.clientX - lastX;
      var dy = event.clientY - lastY;
      lastX = event.clientX;
      lastY = event.clientY;

      yawTarget += dx * 0.006;
      pitchTarget = clamp(pitchTarget + dy * 0.004, -0.85, 0.85);
      flick = clamp(dx * 0.0012, -0.05, 0.05);

      if (reduceMotion) {
        yaw = yawTarget;
        pitch = pitchTarget;
        draw(performance.now());
      }
      return;
    }

    var hit = hitTest(event.clientX, event.clientY);
    if (hit !== hovered) {
      hovered = hit;
      canvas.style.cursor = hit >= 0 ? "pointer" : "grab";
      if (reduceMotion) draw(performance.now());
    }
  });

  function endDrag() {
    if (!dragging) return;
    dragging = false;
    stage.classList.remove("is-dragging");
    canvas.style.cursor = "grab";
  }

  canvas.addEventListener("pointerup", endDrag);
  canvas.addEventListener("pointercancel", endDrag);
  canvas.addEventListener("pointerleave", function () {
    if (!dragging) {
      hovered = -1;
      canvas.style.cursor = "grab";
    }
  });

  if ("IntersectionObserver" in window) {
    new IntersectionObserver(
      function (entries) {
        visible = entries[0].isIntersecting;
        if (visible) schedule();
      },
      { threshold: 0.05 }
    ).observe(stage);
  }

  if ("ResizeObserver" in window) {
    new ResizeObserver(resize).observe(stage);
  } else {
    window.addEventListener("resize", resize);
  }

  buildGeometry();
  buildNodes();
  updateHud();
  initTilt();
  resize();

  window.NorthStar3D = {
    setData: setData,
    refresh: schedule
  };
})();
