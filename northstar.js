/* Real Northstar Business OS dashboard; safe DOM rendering; no fake actions. */
(function () {
  "use strict";

  var PIPELINE = ["New Lead", "Researching", "Qualified", "Approved for Contact", "Contacted", "Interested", "Proposal", "Negotiation", "Won", "Lost"];

  function byId(id) { return document.getElementById(id); }
  function el(tag, className, textValue) { var n = document.createElement(tag); if (className) n.className = className; if (textValue != null) n.textContent = String(textValue); return n; }
  function clear(node) { if (node) node.replaceChildren(); }
  function lines(value) { return String(value || "").split("\n").map(function (x) { return x.trim(); }).filter(Boolean); }
  function money(value, currency) { return (Number(value || 0) / 100).toFixed(2) + " " + (currency || "USD"); }
  function short(value, max) { var text = String(value == null ? "" : value); return text.length > (max || 180) ? text.slice(0, max || 180) + "…" : text; }
  function status(message, type) { var el = byId("os-status"); if (el) { el.textContent = message || ""; el.className = type === "error" ? "os-error" : type === "ok" ? "os-ok" : "os-muted"; } }
  function error(message) { var el = byId("os-error"); if (el) el.textContent = message || ""; status(message || "", "error"); }
  function clearError() { error(""); }

  async function api(path, options) {
    options = options || {};
    options.headers = options.headers || {};
    if (options.body && typeof options.body !== "string") options.body = JSON.stringify(options.body);
    if (options.body && !options.headers["Content-Type"]) options.headers["Content-Type"] = "application/json";
    options.headers["Accept"] = "application/json";
    var response = await fetch("/api" + path, options);
    var json = {};
    try { json = await response.json(); } catch (_) {}
    if (response.status === 401) {
      window.location.href = "/admin/login?next=/northstar";
      throw new Error("Administrator sign-in required.");
    }
    if (response.status === 403) {
      error("You do not have permission for this action.");
      throw new Error("You do not have permission for this action.");
    }
    if (!response.ok) {
      var detail = typeof json.detail === "string" ? json.detail : json.detail ? JSON.stringify(json.detail) : "Request failed.";
      throw new Error(detail);
    }
    return json;
  }

  function formValues(form) { return Object.fromEntries(new FormData(form).entries()); }
  function count(key, value) { var el = document.querySelector('[data-count-for="' + key + '"]'); if (el) el.textContent = value == null ? "-" : String(value); }

  function renderServices(items) {
    var target = byId("service-list"); clear(target); if (!target) return;
    if (!items.length) { target.appendChild(el("li", "os-muted", "No services recorded. Nothing unverified is advertised.")); return; }
    items.forEach(function (service) {
      var li = el("li");
      var title = el("strong", "", service.name); li.appendChild(title);
      var meta = el("div", "os-muted", [
        service.category || "Uncategorised",
        service.is_active ? "active" : "inactive",
        service.delivery_capability_verified ? "delivery verified" : "capability not verified",
        service.price_minor == null ? "price not verified" : money(service.price_minor, service.currency),
        service.pricing_model || "custom",
      ].join(" · "));
      li.appendChild(meta); li.appendChild(el("p", "", short(service.verified_description, 250)));
      var actions = el("div", "os-inline");
      if (service.is_active) {
        var deactivate = el("button", "btn btn--ghost", "Deactivate"); deactivate.type = "button";
        deactivate.addEventListener("click", async function () { try { await api("/services/" + service.id + "/deactivate", { method: "POST" }); await loadAll(); } catch (e) { error(e.message); } });
        actions.appendChild(deactivate);
      }
      li.appendChild(actions); target.appendChild(li);
    });
  }

  function renderProspects(items) {
    var target = byId("prospect-rows"); clear(target); if (!target) return;
    if (!items.length) {
      var tr = el("tr"); var td = el("td", "os-muted", "No real sourced prospects. Nothing invented."); td.colSpan = 7; tr.appendChild(td); target.appendChild(tr); return;
    }
    items.forEach(function (prospect) {
      var tr = el("tr");
      var name = el("td"); name.appendChild(el("strong", "", prospect.company_name)); name.appendChild(el("div", "os-muted", short(prospect.website, 80))); tr.appendChild(name);
      tr.appendChild(el("td", "", [prospect.country, prospect.industry].filter(Boolean).join(" · ") || "-"));
      var source = el("td", "os-muted", short(prospect.source_reference, 100)); source.title = prospect.source_reference || ""; tr.appendChild(source);
      tr.appendChild(el("td", "", prospect.lead_score || 0));
      var stageCell = el("td"); stageCell.appendChild(el("span", "os-badge", prospect.lead_stage || "New Lead")); tr.appendChild(stageCell);
      var matchText = (prospect.service_matches || []).map(function (m) { return m.name; }).filter(Boolean).join(", ");
      tr.appendChild(el("td", "", matchText || "No verified match"));
      var next = el("td", "", prospect.recommended_next_action || prospect.next_action || "Research verified source");
      var actions = el("div", "os-inline"); actions.style.marginTop = "0.35rem";
      [["research", "Research"], ["qualify", "Qualify"], ["match-services", "Match"]].forEach(function (pair) {
        var button = el("button", "btn btn--ghost", pair[1]); button.type = "button"; button.style.padding = ".25rem .45rem";
        button.addEventListener("click", async function () { try { await api("/prospects/" + prospect.id + "/" + pair[0], { method: "POST" }); await loadAll(); } catch (e) { error(e.message); } }); actions.appendChild(button);
      });
      next.appendChild(actions); tr.appendChild(next); target.appendChild(tr);
    });
  }

  function renderPipeline(items) {
    var target = byId("pipeline-list"); clear(target); if (!target) return;
    (items || []).forEach(function (item) { var li = el("li"); li.appendChild(el("span", "os-badge", item.stage)); li.appendChild(document.createTextNode(" " + item.count)); target.appendChild(li); });
  }

  function renderProposals(items) {
    var target = byId("proposal-list"); clear(target); if (!target) return;
    if (!items.length) { target.appendChild(el("li", "os-muted", "No proposals. No sent or won claims.")); return; }
    items.forEach(function (proposal) {
      var li = el("li"); li.appendChild(el("strong", "", proposal.title + " v" + proposal.version));
      li.appendChild(el("div", "os-muted", [proposal.status, proposal.amount_minor == null ? "price not verified" : money(proposal.amount_minor, proposal.currency), proposal.valid_until ? "valid until " + proposal.valid_until : "validity not set"].join(" · ")));
      li.appendChild(el("p", "", short(proposal.scope, 250)));
      var actions = el("div", "os-inline");
      var review = el("button", "btn btn--ghost", "Request exact-payload approval"); review.type = "button";
      review.addEventListener("click", async function () { try { await api("/proposals/" + proposal.id + "/approval-request", { method: "POST" }); await loadAll(); } catch (e) { error(e.message); } }); actions.appendChild(review);
      if (proposal.document_id) {
        var doc = el("button", "btn btn--ghost", "View document"); doc.type = "button"; doc.addEventListener("click", async function () { try { var result = await api("/documents/" + proposal.document_id); alert(result.item.content); } catch (e) { error(e.message); } }); actions.appendChild(doc);
      }
      li.appendChild(actions); target.appendChild(li);
    });
  }

  function renderApprovals(items) {
    var target = byId("approval-list"); clear(target); if (!target) return;
    var pending = items.filter(function (item) { return item.status === "pending"; });
    if (!pending.length) { target.appendChild(el("li", "os-muted", "No pending approvals.")); return; }
    pending.forEach(function (approval) {
      var li = el("li"); li.appendChild(el("strong", "", approval.action_type + " · " + (approval.recipient_or_target || "unspecified target"))); li.appendChild(el("div", "os-muted", [approval.agent, money(approval.cost_minor, approval.currency), approval.risk, approval.jurisdiction, approval.expires_at].filter(Boolean).join(" · "))); li.appendChild(el("pre", "", short(JSON.stringify(approval.exact_payload, null, 2), 1200)));
      var actions = el("div", "os-inline");
      var approve = el("button", "btn", "Approve exact payload only"); approve.type = "button"; approve.addEventListener("click", async function () { try { await api("/approvals/" + approval.id + "/approve", { method: "POST", body: { approved_by: "user", approval_scope: "Exact displayed payload only; no additional commitments." } }); await loadAll(); } catch (e) { error(e.message); } }); actions.appendChild(approve);
      var reject = el("button", "btn btn--ghost", "Reject"); reject.type = "button"; reject.addEventListener("click", async function () { try { await api("/approvals/" + approval.id + "/reject", { method: "POST", body: { rejected_by: "user", reason: "Rejected in dashboard" } }); await loadAll(); } catch (e) { error(e.message); } }); actions.appendChild(reject); li.appendChild(actions); target.appendChild(li);
    });
  }

  function renderProjects(items) { var target = byId("project-list"); clear(target); if (!target) return; if (!items.length) { target.appendChild(el("li", "os-muted", "No projects.")); return; } items.forEach(function (project) { var li = el("li"); li.appendChild(el("strong", "", project.name)); li.appendChild(el("div", "os-muted", [project.status, "progress " + (project.progress || 0) + "%", project.progress_verified ? "verified" : "progress unverified", project.owner, project.end_date].filter(Boolean).join(" · "))); target.appendChild(li); }); }

  function renderFinance(item) {
    var target = byId("finance-report"); clear(target); if (!target || !item) return;
    var rows = [
      ["Money actually received", money(item.money_actually_received_minor, item.currency), "Verified payments less verified refunds."],
      ["Invoiced", money(item.invoiced_minor, item.currency), "Verified invoices."],
      ["Outstanding invoices", money(item.outstanding_minor, item.currency), "Not money received."],
      ["Verified expenses", money(item.verified_expenses_minor, item.currency), "Verified expense records."],
      ["Net profit", money(item.net_profit_minor, item.currency), "Actual received minus verified expenses."],
      ["Projected pipeline", money(item.projected_pipeline_minor, item.currency), "Not revenue / not received."],
    ];
    rows.forEach(function (row) { var p = el("p"); p.appendChild(el("strong", "", row[0] + ": ")); p.appendChild(document.createTextNode(row[1])); p.appendChild(el("span", "os-muted", " — " + row[2])); target.appendChild(p); });
  }

  function renderJobs(items) { var target = byId("job-list"); clear(target); if (!target) return; if (!items.length) { target.appendChild(el("li", "os-muted", "No scheduled safe jobs.")); return; } items.slice(0, 30).forEach(function (job) { var li = el("li"); li.appendChild(el("strong", "", job.job_type)); li.appendChild(el("div", "os-muted", [job.status, job.next_run_at, "attempts " + job.attempts, job.last_error ? short(job.last_error, 120) : ""].filter(Boolean).join(" · "))); target.appendChild(li); }); }

  function renderAgents(items) {
    var target = byId("agent-list"); clear(target); if (!target) return;
    items.forEach(function (agent) {
      var li = el("li"); li.appendChild(el("strong", "", agent.name)); li.appendChild(el("div", "os-muted", [agent.implementation, agent.enabled ? "enabled" : "disabled", agent.paused ? "paused" : "", agent.stopped ? "stopped" : "", agent.restricted ? "restricted" : ""].filter(Boolean).join(" · "))); li.appendChild(el("p", "", agent.purpose));
      var actions = el("div", "os-inline");
      ["pause", "resume", "stop"].forEach(function (action) { var b = el("button", "btn btn--ghost", action); b.type = "button"; b.style.padding = ".25rem .45rem"; b.addEventListener("click", async function () { try { await api("/agents/" + encodeURIComponent(agent.name) + "/" + action, { method: "POST" }); await loadAll(); } catch (e) { error(e.message); } }); actions.appendChild(b); }); li.appendChild(actions); target.appendChild(li);
    });
  }

  function renderNotifications(items) { var target = byId("notification-list"); clear(target); if (!target) return; if (!items.length) { target.appendChild(el("li", "os-muted", "No notifications.")); return; } items.slice(0, 30).forEach(function (item) { var li = el("li"); li.appendChild(el("strong", "", item.title)); li.appendChild(el("div", "os-muted", [item.type, item.verified ? "verified" : "unverified", item.created_at].join(" · "))); li.appendChild(el("p", "", short(item.message, 300))); target.appendChild(li); }); }

  function renderVoiceCalls(items, statusInfo) {
    var target = byId("voice-call-list"); clear(target); if (target) { if (!items.length) target.appendChild(el("li", "os-muted", "No phone calls.")); else items.slice(0, 20).forEach(function (call) { var li = el("li", "", call.call_type + " · " + call.status + " · " + call.scheduled_at); target.appendChild(li); }); }
    var statusEl = byId("voice-phone-status"); if (statusEl) statusEl.textContent = JSON.stringify({ phone_calls_enabled: statusInfo.phone_calls_enabled, kill_switch_active: statusInfo.kill_switch_active, provider: statusInfo.voice_provider, paid_provider_added: statusInfo.paid_provider_added, incoming_customer_calls: statusInfo.incoming_customer_calls }, null, 2);
  }

  async function loadAll() {
    clearError(); status("Loading verified records…");
    try {
      var results = await Promise.all([
        api("/prospects?limit=200"), api("/prospects?limit=200"), api("/services?include_inactive=true"), api("/proposals?limit=100"), api("/approvals?limit=100"), api("/projects?limit=100"), api("/finance/report"), api("/automation/jobs?limit=100"), api("/notifications?limit=50"), api("/voice/status"), api("/voice/calls?limit=50"), api("/agents"),
      ]);
      // Reuse prospects response; independent dashboard aggregate not a paid remote call.
      var prospects = results[0].items || [];
      var services = results[2].items || [];
      var proposals = results[3].items || [];
      var approvals = results[4].items || [];
      var projects = results[5].items || [];
      var finance = results[6].item || {};
      var jobs = results[7].items || [];
      var notifications = results[8].items || [];
      var voiceStatus = results[9] || {};
      var voiceCalls = results[10].items || [];
      var agents = results[11].agents || [];

      renderServices(services); renderProspects(prospects); renderProposals(proposals); renderApprovals(approvals); renderProjects(projects); renderFinance(finance); renderJobs(jobs); renderNotifications(notifications); renderAgents(agents); renderVoiceCalls(voiceCalls, voiceStatus);

      var pipelineResults = await Promise.all(PIPELINE.map(function (stage) { return api("/prospects?lead_stage=" + encodeURIComponent(stage) + "&limit=1").then(function (r) { return { stage: stage, count: r.items ? (r.total || r.items.length || 0) : 0 }; }); }));
      // API returns filtered items but not total; derive counts from all sourced prospects returned in full (limit=200) + actual query when available.
      var counts = {}; PIPELINE.forEach(function (stage) { counts[stage] = prospects.filter(function (p) { return p.lead_stage === stage; }).length; });
      renderPipeline(PIPELINE.map(function (stage) { return { stage: stage, count: counts[stage] }; }));
      void pipelineResults;

      count("new_leads", prospects.filter(function (p) { return p.lead_stage === "New Lead" || p.lead_stage === "Researching"; }).length);
      count("qualified_prospects", counts.Qualified || 0); count("contacted_companies", counts.Contacted || 0); count("interested", counts.Interested || 0); count("active_proposals", proposals.filter(function (p) { return ["draft", "internal_review", "approved_to_send", "sent", "interested", "negotiation"].indexOf(p.status) >= 0; }).length); count("pending_approvals", approvals.filter(function (a) { return a.status === "pending"; }).length); count("contracts_won", counts.Won || 0); count("money_actually_received", money(finance.money_actually_received_minor, finance.currency)); count("outstanding_payments", money(finance.outstanding_minor, finance.currency)); count("projected_pipeline", money(finance.projected_pipeline_minor, finance.currency)); count("project_progress", (finance.project_progress || 0) + "%"); count("agent_activity", agents.length + jobs.length);

      // Populate pipeline stage filter without injecting HTML.
      var stageFilter = byId("prospect-stage"); if (stageFilter && stageFilter.options.length === 1) { PIPELINE.forEach(function (stage) { var option = document.createElement("option"); option.value = stage; option.textContent = stage; stageFilter.appendChild(option); }); }
      status("Loaded verified local records. No external action taken.", "ok");
    } catch (e) { error("Could not load Northstar data: " + e.message); status("Load failed.", "error"); }
  }

  function initForms() {
    var serviceForm = byId("service-form"); if (serviceForm) serviceForm.addEventListener("submit", async function (event) { event.preventDefault(); var data = formValues(serviceForm); var payload = { name: data.name, verified_description: data.verified_description, category: data.category || "", scope: data.scope || "", deliverables: lines(data.deliverables), exclusions: lines(data.exclusions), pricing_model: data.pricing_model || "custom", price_minor: data.price_minor === "" ? null : Number(data.price_minor), currency: (data.currency || "USD").toUpperCase(), source_type: data.source_type || "", source_reference: data.source_reference || "", delivery_capability_verified: Boolean(serviceForm.elements.delivery_capability_verified.checked), is_active: Boolean(serviceForm.elements.is_active.checked), approval_required: Boolean(serviceForm.elements.approval_required.checked) }; try { await api("/services", { method: "POST", body: payload }); serviceForm.reset(); serviceForm.elements.approval_required.checked = true; await loadAll(); } catch (e) { error(e.message); } });

    var prospectForm = byId("prospect-form"); if (prospectForm) prospectForm.addEventListener("submit", async function (event) { event.preventDefault(); var data = formValues(prospectForm); var payload = { company_name: data.company_name, industry: data.industry || "", country: data.country || "", website: data.website || "", contact_details: data.contact_details || "", public_contact_channel: data.public_contact_channel || "", potential_service_requirements: data.potential_service_requirements || "", lead_source: data.lead_source, source_type: data.source_type, source_reference: data.source_reference, source_url: data.source_url || "", source_excerpt: data.source_excerpt || "", evidence: lines(data.evidence), verification_status: data.verification_status || "unverified", contact_permission_status: data.contact_permission_status || "not_checked" }; try { var result = await api("/prospects", { method: "POST", body: payload }); if (result.duplicate) error("Duplicate prospect; existing verified record retained."); prospectForm.reset(); await loadAll(); } catch (e) { error(e.message); } });

    var proposalForm = byId("proposal-form"); if (proposalForm) proposalForm.addEventListener("submit", async function (event) { event.preventDefault(); var data = formValues(proposalForm); var verifiedPricing = {}; if (data.verified_pricing_json) { try { verifiedPricing = JSON.parse(data.verified_pricing_json); } catch (_) { error("Verified pricing JSON is invalid."); return; } } var payload = { prospect_id: data.prospect_id, title: data.title, service_id: data.service_id || null, scope: data.scope || "", amount_minor: data.amount_minor === "" ? null : Number(data.amount_minor), currency: (data.currency || "USD").toUpperCase(), verified_pricing: verifiedPricing, evidence: lines(data.evidence), source_references: lines(data.source_references) }; try { await api("/proposals", { method: "POST", body: payload }); proposalForm.reset(); await loadAll(); } catch (e) { error(e.message); } });

    var projectForm = byId("project-form"); if (projectForm) projectForm.addEventListener("submit", async function (event) { event.preventDefault(); var data = formValues(projectForm); try { await api("/projects", { method: "POST", body: { name: data.name, customer: data.customer || "", owner: data.owner || "", description: data.description || "", budget_minor: Number(data.budget_minor || 0), currency: (data.currency || "USD").toUpperCase() } }); projectForm.reset(); await loadAll(); } catch (e) { error(e.message); } });

    var invoiceForm = byId("invoice-form"); if (invoiceForm) invoiceForm.addEventListener("submit", async function (event) { event.preventDefault(); var data = formValues(invoiceForm); try { await api("/invoices", { method: "POST", body: { invoice_number: data.invoice_number, amount_minor: Number(data.amount_minor), currency: (data.currency || "USD").toUpperCase(), source: data.source, verification_reference: data.verification_reference || "", verified_invoice: Boolean(invoiceForm.elements.verified_invoice.checked), status: Boolean(invoiceForm.elements.verified_invoice.checked) ? "invoiced" : "draft" } }); invoiceForm.reset(); await loadAll(); } catch (e) { error(e.message); } });

    var refresh = byId("prospect-refresh"); if (refresh) refresh.addEventListener("click", async function () { try { var query = (byId("prospect-search").value || "").trim(); var stage = byId("prospect-stage").value || ""; var result = await api("/prospects?query=" + encodeURIComponent(query) + "&lead_stage=" + encodeURIComponent(stage)); renderProspects(result.items || []); } catch (e) { error(e.message); } });

    var schedule = byId("schedule-summary"); if (schedule) schedule.addEventListener("click", async function () { try { await api("/automation/jobs", { method: "POST", body: { job_type: "daily_summary", run_at: new Date(Date.now() + 60_000).toISOString(), repeat_seconds: 86400, idempotency_key: "daily-summary-safe-internal" } }); await loadAll(); } catch (e) { error(e.message); } });
    var runDue = byId("run-due"); if (runDue) runDue.addEventListener("click", async function () { try { await api("/automation/run-due", { method: "POST" }); await loadAll(); } catch (e) { error(e.message); } });
    var stop = byId("automation-stop"); if (stop) stop.addEventListener("click", async function () { try { await api("/automation/stop", { method: "POST" }); await loadAll(); } catch (e) { error(e.message); } });
  }

  if (document.body) { initForms(); loadAll(); } else document.addEventListener("DOMContentLoaded", function () { initForms(); loadAll(); });
})();
