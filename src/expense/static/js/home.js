const container = document.getElementById("home-content");
const registerTrigger = document.querySelector(
  '.collapsible-trigger[data-key="register"]',
);
let syncStatusTimer;

if (registerTrigger) {
  const registerContainer = document.getElementById("register-container");
  registerTrigger.dataset.collapsibleInitialized = "true";
  registerTrigger.setAttribute(
    "aria-expanded",
    String(document.documentElement.classList.contains("register-open")),
  );
  registerTrigger.addEventListener("click", () => {
    const collapsed =
      !document.documentElement.classList.contains("register-collapsed");
    document.documentElement.classList.toggle("register-collapsed", collapsed);
    document.documentElement.classList.toggle("register-open", !collapsed);
    registerContainer?.classList.toggle("is-open", !collapsed);
    registerTrigger.setAttribute("aria-expanded", String(!collapsed));
    try {
      localStorage.setItem("registerCollapsed", String(collapsed));
    } catch {
      // The input section remains usable when storage is unavailable.
    }
  });
}

async function loadHomeContent() {
  try {
    const response = await fetch("/api/home");
    if (!response.ok) throw new Error("家計簿データを取得できませんでした。");

    const html = await response.text();
    const documentFragment = new DOMParser().parseFromString(html, "text/html");
    const content = documentFragment.getElementById("home-content");
    if (!container || !content) throw new Error("家計簿画面を表示できません。");

    const currentTypeSelect = document.getElementById("expense-type");
    const loadedTypeSelect = documentFragment.getElementById("expense-type");
    if (currentTypeSelect && loadedTypeSelect) {
      const selectedType = currentTypeSelect.value;
      const wasFocused = document.activeElement === currentTypeSelect;
      currentTypeSelect.replaceChildren(
        ...Array.from(loadedTypeSelect.options, (option) =>
          option.cloneNode(true),
        ),
      );
      if (
        Array.from(currentTypeSelect.options).some(
          (option) => option.value === selectedType,
        )
      ) {
        currentTypeSelect.value = selectedType;
      }
      if (wasFocused) currentTypeSelect.focus({ preventScroll: true });
    }

    const registerCard = container.querySelector('[data-card-key="register"]');
    const loadedCards = Array.from(content.children).filter(
      (card) => card.dataset.cardKey !== "register",
    );
    container.replaceChildren(registerCard, ...loadedCards);
    try {
      await import("./main.js");
    } catch (error) {
      console.error("Failed to initialize the home page:", error);
    }
    loadSpreadsheetUrl();
    startSyncStatusPolling();
  } catch (error) {
    if (container) {
      const card = document.createElement("div");
      card.className = "card";
      const message = document.createElement("p");
      message.textContent = error.message;
      const reloadButton = document.createElement("button");
      reloadButton.type = "button";
      reloadButton.className = "btn";
      reloadButton.textContent = "再読み込み";
      reloadButton.addEventListener("click", () => location.reload());
      card.append(message, reloadButton);
      const registerCard = container.querySelector(
        '[data-card-key="register"]',
      );
      if (registerCard) {
        container.replaceChildren(registerCard, card);
      } else {
        container.replaceChildren(card);
      }
    }
  }
}

function startSyncStatusPolling() {
  if (syncStatusTimer) return;
  const retryButton = document.getElementById("retry-sheets-sync");
  const label = document.getElementById("sheets-sync-label");
  const interruptDialog = document.getElementById(
    "interrupt-sheets-sync-dialog",
  );
  const confirmInterruptButton = document.getElementById(
    "confirm-interrupt-sheets-sync",
  );
  const closeInterruptButton = document.getElementById(
    "close-interrupt-sheets-sync",
  );

  const openInterruptDialog = () => {
    if (
      document.getElementById("sheets-sync-status")?.dataset.state ===
        "retrying" &&
      interruptDialog instanceof HTMLDialogElement &&
      !interruptDialog.open
    ) {
      const error = document.getElementById("interrupt-sheets-sync-error");
      if (error) error.hidden = true;
      interruptDialog.showModal();
    }
  };

  let longPressTimer;
  label?.addEventListener("pointerdown", (event) => {
    if (
      !event.isPrimary ||
      event.button !== 0 ||
      document.getElementById("sheets-sync-status")?.dataset.state !==
        "retrying"
    ) {
      return;
    }
    longPressTimer = setTimeout(openInterruptDialog, 600);
  });
  for (const eventName of ["pointerup", "pointerleave", "pointercancel"]) {
    label?.addEventListener(eventName, () => clearTimeout(longPressTimer));
  }
  label?.addEventListener("contextmenu", (event) => {
    event.preventDefault();
    openInterruptDialog();
  });
  label?.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      openInterruptDialog();
    }
  });

  closeInterruptButton?.addEventListener("click", () =>
    interruptDialog?.close(),
  );
  confirmInterruptButton?.addEventListener("click", async () => {
    if (!(confirmInterruptButton instanceof HTMLButtonElement)) return;
    confirmInterruptButton.disabled = true;
    try {
      const response = await fetch("/api/sync/interrupt", {
        method: "POST",
      });
      if (!response.ok) throw new Error("自動再試行を中断できませんでした。");
      interruptDialog?.close();
      await refreshSyncStatus();
    } catch {
      const error = document.getElementById("interrupt-sheets-sync-error");
      if (error) error.hidden = false;
    } finally {
      confirmInterruptButton.disabled = false;
    }
  });

  retryButton?.addEventListener("click", async () => {
    retryButton.disabled = true;
    try {
      await fetch("/api/sync/retry", { method: "POST" });
      await refreshSyncStatus();
    } finally {
      retryButton.disabled = false;
    }
  });
  window.addEventListener("expense:sync-status-refresh", refreshSyncStatus);
  refreshSyncStatus();
  syncStatusTimer = setInterval(refreshSyncStatus, 3000);
}

async function refreshSyncStatus() {
  try {
    const response = await fetch("/api/sync/status", { cache: "no-store" });
    if (!response.ok) return;
    const overview = await response.json();
    const counts = overview.counts || {};
    const retrying = counts.retrying || 0;
    const syncing = counts.syncing || 0;
    const pending = counts.pending || 0;
    const interrupted = counts.interrupted || 0;
    const summary = document.getElementById("sheets-sync-status");
    const label = document.getElementById("sheets-sync-label");
    const retryButton = document.getElementById("retry-sheets-sync");

    if (retrying) {
      if (label)
        label.textContent = `Sheets同期に失敗しました。自動で再試行します（${retrying}件）`;
      if (summary) summary.dataset.state = "retrying";
    } else if (syncing) {
      if (label) label.textContent = `Sheets同期中（${syncing}件）`;
      if (summary) summary.dataset.state = "syncing";
    } else if (interrupted) {
      if (label)
        label.textContent = `Sheets同期を中断しました（${interrupted}件）`;
      if (summary) summary.dataset.state = "interrupted";
    } else if (pending) {
      if (label) label.textContent = `Sheets同期待ち（${pending}件）`;
      if (summary) summary.dataset.state = "pending";
    } else {
      if (label) label.textContent = "Sheets同期済み";
      if (summary) summary.dataset.state = "synced";
    }
    if (retryButton) {
      retryButton.hidden = retrying === 0 && interrupted === 0;
      retryButton.textContent = interrupted ? "中断分を再開" : "同期を再試行";
    }

    for (const row of document.querySelectorAll("tr[data-record-id]")) {
      const state = overview.records?.[row.dataset.recordId];
      if (!state) continue;
      row.dataset.syncStatus = state.status;
      const indicator = row.querySelector(".sync-indicator");
      if (!indicator) continue;
      const stateLabel =
        {
          pending: "Sheets同期待ち",
          syncing: "Sheets同期中",
          retrying: "Sheets同期に失敗し再試行中",
          interrupted: "Sheets同期を中断中",
          synced: "Sheets同期済み",
        }[state.status] || "Sheets同期状態不明";
      indicator.setAttribute("aria-label", stateLabel);
      indicator.title = stateLabel;
    }
    window.dispatchEvent(
      new CustomEvent("expense:sync-status-updated", { detail: overview }),
    );
  } catch {
    // The page remains usable if the sync status endpoint is unavailable.
  }
}

async function loadSpreadsheetUrl() {
  try {
    const response = await fetch("/api/spreadsheet_url");
    if (!response.ok) return;
    const { url } = await response.json();
    const link = document.getElementById("spreadsheet-link");
    if (link && typeof url === "string" && url) {
      link.href = url;
      link.hidden = false;
    }
  } catch {
    // Spreadsheet navigation is optional for rendering the page.
  }
}

loadHomeContent();
