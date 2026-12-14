"use strict";

const ALLOWED_PRIORITIES = new Set(["urgent", "high", "medium", "low"]);
const ALLOWED_STATUSES = new Set(["routed", "escalated"]);
const ALLOWED_FILTERS = new Set(["all", "urgent", "high", "escalated"]);
const PRIORITY_RANK = { urgent: 0, high: 1, medium: 2, low: 3 };

function validateReport(payload) {
  if (!payload || typeof payload !== "object") {
    throw new Error("Report must be a JSON object.");
  }
  if (!payload.summary || !Array.isArray(payload.records)) {
    throw new Error("Report is missing summary or records array.");
  }
  return payload;
}

function createBadge(value, allowedSet, fallback) {
  const span = document.createElement("span");
  const normalized = allowedSet.has(value) ? value : fallback;
  span.className = `badge badge-${normalized}`;
  span.textContent = normalized;
  return span;
}

function createTextCell(text, className) {
  const td = document.createElement("td");
  if (className) {
    td.className = className;
  }
  td.textContent = String(text);
  return td;
}

function sortRecords(records) {
  return [...records].sort((a, b) => {
    const rankA = PRIORITY_RANK[a.priority] ?? 9;
    const rankB = PRIORITY_RANK[b.priority] ?? 9;
    if (rankA !== rankB) {
      return rankA - rankB;
    }
    return String(a.ticket_id).localeCompare(String(b.ticket_id));
  });
}

function filterRecords(records, filterKey) {
  if (filterKey === "all") {
    return records;
  }
  if (filterKey === "escalated") {
    return records.filter((rec) => rec.status === "escalated");
  }
  return records.filter((rec) => rec.priority === filterKey);
}

function formatConfidencePercent(value) {
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) {
    return 0;
  }
  return Math.max(0, Math.min(100, Math.round(numeric * 100)));
}

function initDashboard() {
  const state = {
    report: null,
    filter: "all",
    selectedId: null,
    resolvedIds: new Set(),
  };

  const banner = document.getElementById("status-banner");
  const fileInput = document.getElementById("report-file");
  const filterButtons = Array.from(document.querySelectorAll(".seg-btn"));
  const tbody = document.getElementById("ticket-rows");
  const inspectorEmpty = document.getElementById("inspector-empty");
  const inspectorContent = document.getElementById("inspector-content");
  const copyReplyBtn = document.getElementById("btn-copy-reply");
  const copyJsonBtn = document.getElementById("btn-copy-json");
  const resolveBtn = document.getElementById("btn-resolve");

  function setBanner(message) {
    if (!message) {
      banner.hidden = true;
      banner.textContent = "";
      return;
    }
    banner.hidden = false;
    banner.textContent = message;
  }

  function getSelectedRecord() {
    if (!state.report || !state.selectedId) {
      return null;
    }
    return state.report.records.find((rec) => rec.ticket_id === state.selectedId) || null;
  }

  function renderSummary(summary, records) {
    const total = Number(summary.total_tickets ?? records.length);
    const routed = Number(summary.routed_count ?? 0);
    const escalated = Number(summary.escalated_count ?? 0);
    const minutes = Number(summary.estimated_minutes_saved ?? 0);
    const routedPct = total > 0 ? Math.round((routed / total) * 100) : 0;

    document.getElementById("domain-title").textContent = summary.domain_name || "Ops Triage Desk";
    document.getElementById("kpi-total").textContent = String(total);
    document.getElementById("kpi-routed").textContent = `${routed} (${routedPct}%)`;
    document.getElementById("kpi-escalated").textContent = String(escalated);
    document.getElementById("kpi-minutes").textContent = `${minutes} min`;

    const urgentCount = records.filter((rec) => rec.priority === "urgent").length;
    const highCount = records.filter((rec) => rec.priority === "high").length;
    document.getElementById("count-all").textContent = String(records.length);
    document.getElementById("count-urgent").textContent = String(urgentCount);
    document.getElementById("count-high").textContent = String(highCount);
    document.getElementById("count-escalated").textContent = String(escalated);
  }

  function renderInspector(record) {
    if (!record) {
      inspectorEmpty.hidden = false;
      inspectorContent.hidden = true;
      return;
    }
    inspectorEmpty.hidden = true;
    inspectorContent.hidden = false;

    const confPct = formatConfidencePercent(record.confidence);
    document.getElementById("ins-id").textContent = String(record.ticket_id);
    document.getElementById("ins-priority-slot").replaceChildren(
      createBadge(record.priority, ALLOWED_PRIORITIES, "medium")
    );
    document.getElementById("ins-status-slot").replaceChildren(
      createBadge(record.status, ALLOWED_STATUSES, "escalated")
    );
    document.getElementById("ins-subject").textContent = String(record.subject);
    document.getElementById("ins-queue").textContent = String(record.queue);
    document.getElementById("ins-sender").textContent = `${record.sender_name} · ${record.channel}`;
    document.getElementById("ins-reason").textContent = String(record.reason);
    document.getElementById("ins-reply").textContent = String(record.draft_reply);
    document.getElementById("ins-provider").textContent = String(record.provider);
    document.getElementById("ins-conf-text").textContent = `${confPct}%`;
    document.getElementById("ins-conf-bar").style.width = `${confPct}%`;
    document.getElementById("ins-processed").textContent = String(record.processed_at);
    document.getElementById("ins-category").textContent = String(record.category);
    document.getElementById("ins-channel").textContent = String(record.channel);

    const isResolved = state.resolvedIds.has(record.ticket_id);
    resolveBtn.textContent = isResolved ? "Resolved" : "Resolve";
    resolveBtn.classList.toggle("is-done", isResolved);
  }

  function renderQueue() {
    if (!state.report) {
      return;
    }
    const sorted = sortRecords(state.report.records);
    const visible = filterRecords(sorted, state.filter);

    if (!visible.some((rec) => rec.ticket_id === state.selectedId)) {
      state.selectedId = visible.length > 0 ? visible[0].ticket_id : null;
    }

    const rows = visible.map((rec) => {
      const tr = document.createElement("tr");
      tr.dataset.ticketId = String(rec.ticket_id);
      if (rec.ticket_id === state.selectedId) {
        tr.classList.add("is-selected");
      }
      if (state.resolvedIds.has(rec.ticket_id)) {
        tr.classList.add("is-resolved");
      }

      tr.appendChild(createTextCell(rec.ticket_id, "cell-id"));

      const priorityTd = document.createElement("td");
      priorityTd.appendChild(createBadge(rec.priority, ALLOWED_PRIORITIES, "medium"));
      tr.appendChild(priorityTd);

      tr.appendChild(createTextCell(rec.queue, "cell-queue"));
      tr.appendChild(createTextCell(rec.subject, "cell-subject"));

      const statusTd = document.createElement("td");
      statusTd.appendChild(createBadge(rec.status, ALLOWED_STATUSES, "escalated"));
      tr.appendChild(statusTd);

      tr.appendChild(createTextCell(`${formatConfidencePercent(rec.confidence)}%`, "cell-conf"));

      tr.addEventListener("click", () => {
        state.selectedId = rec.ticket_id;
        renderQueue();
      });
      return tr;
    });

    tbody.replaceChildren(...rows);
    renderInspector(getSelectedRecord());
  }

  function applyReport(rawReport, sourceLabel) {
    const validated = validateReport(rawReport);
    state.report = validated;
    const sorted = sortRecords(validated.records);
    state.selectedId = sorted.length > 0 ? sorted[0].ticket_id : null;
    renderSummary(validated.summary, validated.records);
    renderQueue();
    setBanner(sourceLabel ? "" : "");
  }

  filterButtons.forEach((button) => {
    button.addEventListener("click", () => {
      const nextFilter = button.dataset.filter;
      if (!ALLOWED_FILTERS.has(nextFilter)) {
        return;
      }
      state.filter = nextFilter;
      filterButtons.forEach((btn) => {
        const active = btn === button;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-selected", String(active));
      });
      renderQueue();
    });
  });

  copyReplyBtn.addEventListener("click", async () => {
    const record = getSelectedRecord();
    if (!record || !navigator.clipboard) {
      return;
    }
    try {
      await navigator.clipboard.writeText(String(record.draft_reply));
      copyReplyBtn.textContent = "Copied";
      window.setTimeout(() => {
        copyReplyBtn.textContent = "Copy Reply";
      }, 1400);
    } catch (err) {
      if (!(err instanceof DOMException)) {
        throw err;
      }
      copyReplyBtn.textContent = "Copy blocked";
    }
  });

  copyJsonBtn.addEventListener("click", async () => {
    const record = getSelectedRecord();
    if (!record || !navigator.clipboard) {
      return;
    }
    try {
      await navigator.clipboard.writeText(JSON.stringify(record, null, 2));
      copyJsonBtn.textContent = "Copied";
      window.setTimeout(() => {
        copyJsonBtn.textContent = "Copy JSON";
      }, 1400);
    } catch (err) {
      if (!(err instanceof DOMException)) {
        throw err;
      }
      copyJsonBtn.textContent = "Copy blocked";
    }
  });

  resolveBtn.addEventListener("click", () => {
    const record = getSelectedRecord();
    if (!record) {
      return;
    }
    if (state.resolvedIds.has(record.ticket_id)) {
      state.resolvedIds.delete(record.ticket_id);
    } else {
      state.resolvedIds.add(record.ticket_id);
    }
    renderQueue();
  });

  fileInput.addEventListener("change", async (event) => {
    const file = event.target.files && event.target.files[0];
    if (!file) {
      return;
    }
    try {
      const text = await file.text();
      applyReport(JSON.parse(text), file.name);
      document.getElementById("config-label").textContent = file.name;
    } catch (err) {
      setBanner(`Could not load ${file.name}: ${err.message}`);
    }
  });

  fetch("../outputs/report.json")
    .then((res) => {
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      return res.json();
    })
    .then((data) => applyReport(data, "../outputs/report.json"))
    .catch(() => {
      setBanner("Serve this folder with `python -m http.server 8000` or click 'Load report.json' to inspect outputs/report.json.");
    });
}

document.addEventListener("DOMContentLoaded", initDashboard);
