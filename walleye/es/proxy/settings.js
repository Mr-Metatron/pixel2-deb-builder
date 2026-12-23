"use strict";

const byId = (id) => document.getElementById(id);
const coreButtons = [...document.querySelectorAll("[data-core]")];
const applyButton = byId("import").querySelector("button");
const dashboardButton = byId("dashboard");
const names = { mihomo: "Mihomo", "sing-box": "sing-box", off: "stopped" };
const states = { active: "running", inactive: "standby", failed: "failed", activating: "starting", deactivating: "stopping" };
let status;
let busy = false;

function message(text, error = false) {
  byId("message").textContent = text;
  byId("message").classList.toggle("error", error);
}

async function request(path, options = {}) {
  const headers = {};
  if (options.auth && byId("token").value) headers.Authorization = "Bearer " + byId("token").value;
  if (options.body) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    headers,
    method: options.body ? "POST" : "GET",
    body: options.body ? JSON.stringify(options.body) : undefined,
    cache: "no-store",
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

function updateButtons() {
  for (const button of coreButtons) {
    button.disabled = busy || !status;
    button.setAttribute("aria-pressed", String(status?.active_core === button.dataset.core));
  }
  applyButton.disabled = busy || !status;
  byId("refresh").disabled = busy;
  dashboardButton.disabled = busy || status?.active_core !== "mihomo" || !status?.management.dashboard_local;
}

async function refresh() {
  status = await request("/api/status");
  byId("authentication").hidden = !status.management.token_required;
  const active = status.active_core !== "off";
  const badge = byId("status");
  badge.textContent = active ? "● Active · " + names[status.active_core] : "● Stopped";
  badge.classList.toggle("active", active);
  byId("controller").textContent = "Control " + status.control.address + " · SOCKS/HTTP :7890";
  byId("controller").title = status.control.listening ? "Controller listening" : "Controller offline";
  byId("services").replaceChildren(...["mihomo", "sing-box"].map((core) => {
    const service = status.services[core];
    const item = document.createElement("span");
    const version = service.version.replace(/-[^-]+$/, "");
    item.textContent = names[core] + " " + version + " · " + (states[service.state] || service.state);
    return item;
  }));
  byId("selection").textContent = status.selected_core === status.active_core
    ? "" : "Saved selection · " + names[status.selected_core];
  byId("access").textContent = status.management.dashboard_local
    ? "Localhost only · SSH tunnel supported" : "Private LAN · Management token required";
  byId("dashboard-hint").textContent = !status.management.dashboard_local
    ? "Forward ports 9090 and 9091 over SSH to open the dashboard on your computer."
    : status.active_core === "sing-box" ? "Zashboard requires Mihomo." : "";
  updateButtons();
}

async function change(action, success) {
  if (busy) return;
  busy = true;
  updateButtons();
  message("Working…");
  try {
    await action();
    await refresh();
    message(success);
  } catch (error) {
    message(error.message, true);
  } finally {
    busy = false;
    updateButtons();
  }
}

for (const button of coreButtons) {
  button.addEventListener("click", () => {
    const core = button.dataset.core;
    change(() => request("/api/switch", {auth: true, body: {core}}), "Selected core · " + names[core]);
  });
}

byId("import").addEventListener("submit", (event) => {
  event.preventDefault();
  const core = byId("config-core").value;
  const config = byId("config").value;
  change(async () => {
    await request("/api/config", {auth: true, body: {core, config}});
    byId("config").value = "";
    byId("config-file").value = "";
  }, "Configuration validated and saved.");
});

byId("config-file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  if (file.size > 1024 * 1024) {
    message("Choose a file of 1 MiB or smaller.", true);
    return;
  }
  try {
    byId("config").value = await file.text();
    byId("config-core").value = file.name.toLowerCase().endsWith(".json") ? "sing-box" : "mihomo";
  } catch (error) {
    message(error.message, true);
  }
});

byId("refresh-logs").addEventListener("click", async () => {
  try {
    const logs = await request("/api/logs", {auth: true});
    byId("log-output").textContent = Object.entries(logs).map(([core, tail]) =>
      names[core] + "\n" + (tail.trim() || "No recent logs")
    ).join("\n\n");
  } catch (error) {
    message(error.message, true);
  }
});

byId("refresh").addEventListener("click", () => change(async () => {}, ""));

dashboardButton.addEventListener("click", async () => {
  try {
    const {url} = await request("/api/dashboard", {auth: true, body: {}});
    window.location.assign(url);
  } catch (error) {
    message(error.message, true);
  }
});

refresh().then(() => message("")).catch((error) => message(error.message, true));
