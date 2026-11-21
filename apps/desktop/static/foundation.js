"use strict";
// Foundation page: live values only (window.eiDesktop and the proxied local API).
(function () {
  const api = window.eiDesktop;
  const $ = (id) => document.getElementById(id);
  const gib = (bytes) => (bytes / 1024 ** 3).toFixed(1) + " GiB";

  function text(el, value, cls) {
    el.textContent = value;
    el.className = cls || "";
  }

  async function render() {
    const info = await api.appInfo();
    text($("version"), `Versiya ${info.version} · Electron ${info.electron}`, "muted");

    const stack = await api.stackStatus();
    const body = $("services").tBodies[0];
    body.replaceChildren();
    if (!stack.available) {
      const row = body.insertRow();
      row.insertCell().textContent =
        stack.error === "stack_not_configured" ? "Stack jildi sozlanmagan" : `Docker: ${stack.error}`;
      row.className = "bad";
    }
    for (const s of stack.services) {
      const row = body.insertRow();
      row.insertCell().textContent = s.service;
      const state = row.insertCell();
      state.textContent = s.health ? `${s.state} (${s.health})` : s.state;
      state.className = s.state === "running" && s.health !== "unhealthy" ? "ok" : "bad";
    }

    try {
      const response = await fetch("/api/v1/desktop/status", { credentials: "same-origin" });
      if (response.status === 401) text($("api"), "Ulanish bor — kirish talab qilinadi", "ok");
      else if (response.ok) text($("api"), "Ulanish bor — tizimga kirilgan", "ok");
      else {
        const body = await response.json().catch(() => ({}));
        text($("api"), (body.error && body.error.message) || `HTTP ${response.status}`, "bad");
      }
    } catch {
      text($("api"), "Ulanib bo‘lmadi", "bad");
    }

    const host = await api.hostMetrics();
    const parts = [
      `${host.cpuCount} ta CPU oqimi`,
      host.cpuUsage === null ? "CPU o‘lchanmoqda…" : `CPU ${(host.cpuUsage * 100).toFixed(0)}%`,
      `Bo‘sh RAM ${gib(host.memoryFreeBytes)} / ${gib(host.memoryTotalBytes)}`,
    ];
    if (host.disk) parts.push(`Bo‘sh disk ${gib(host.disk.freeBytes)} / ${gib(host.disk.totalBytes)}`);
    text($("host"), parts.join(" · "), "");
  }

  function loop() {
    if (document.visibilityState === "visible") render().catch(() => undefined);
  }
  loop();
  setInterval(loop, 15000);
  document.addEventListener("visibilitychange", loop);
})();
