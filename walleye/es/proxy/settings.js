"use strict";

const byId = (id) => document.getElementById(id);
const coreButtons = [...document.querySelectorAll("[data-core]")];
const applyButton = byId("import").querySelector("button");
const dashboardButton = byId("dashboard");
const editor = byId("config");
const picker = byId("config-file");
const target = byId("config-core");
const protocols = { mixed: "HTTP/SOCKS", socks: "SOCKS", http: "HTTP", https: "HTTPS" };
const names = { mihomo: "Mihomo", "sing-box": "sing-box", off: "stopped" };
const states = { active: "running", inactive: "standby", failed: "failed", activating: "starting", deactivating: "stopping" };
let status;
let busy = false;

function message(text, error = false, id = "message") {
  const output = byId(id);
  output.textContent = text;
  output.classList.toggle("error", error);
  if (text) output.scrollIntoView({block: "nearest"});
}

function importMessage(text, error = false) {
  message(text, error, "import-message");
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
  picker.disabled = busy || !status;
  editor.readOnly = busy;
  target.disabled = busy;
  applyButton.disabled = busy || !status || !editor.value.trim();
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
  byId("controller").textContent = active ? "Control " + status.control.address : "";
  const ports = status.ports.map(({type, port}) =>
    protocols[type] + " " + (port && port !== "0" ? port : "dynamic"));
  byId("ports").textContent = !active ? "" : ports.length
    ? "Configured · " + ports.join(" · ") : "No HTTP or SOCKS ports configured";
  byId("file-limit").textContent = "· up to " + status.max_config_bytes / 2**20 + " MiB";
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
    ? "Use SSH to forward the controller port and port 9091 to your computer."
    : status.active_core === "sing-box" ? "Zashboard requires Mihomo." : "";
  updateButtons();
}

async function change(action, success, report = message) {
  if (busy) return;
  busy = true;
  updateButtons();
  report("Working…");
  try {
    await action();
    await refresh();
    report(success);
  } catch (error) {
    report(error.message, true);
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
  const core = target.value;
  const config = editor.value;
  if (applyButton.disabled) return;
  change(async () => {
    await request("/api/config", {auth: true, body: {core, config}});
    editor.value = "";
    picker.value = "";
  }, names[core] + " configuration validated and saved.", importMessage);
});

editor.addEventListener("input", () => {
  picker.value = "";
  importMessage("");
  updateButtons();
});

picker.addEventListener("change", async () => {
  const file = picker.files[0];
  if (!file) return;
  editor.value = "";
  importMessage("");
  if (!file.size || file.size > status.max_config_bytes) {
    picker.value = "";
    updateButtons();
    importMessage("Choose a nonempty file up to " + status.max_config_bytes / 2**20 + " MiB.", true);
    return;
  }
  busy = true;
  updateButtons();
  try {
    editor.value = await file.text();
    target.value = file.name.toLowerCase().endsWith(".json") ? "sing-box" : "mihomo";
  } catch (error) {
    picker.value = "";
    importMessage(error.message, true);
  } finally {
    busy = false;
    updateButtons();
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
