// src/expense/static/js/ui.js

export function initClosableMessages() {
  const closeBtn = document.getElementById("msg-close-btn");
  if (!closeBtn) return;

  const msg1 = document.getElementById("success-msg");
  const msg2 = document.getElementById("failed-msg");

  closeBtn.addEventListener("click", () => {
    if (msg1) msg1.style.display = "none";
    if (msg2) msg2.style.display = "none";
  });
}

export function initExpenseForm() {
  const typeSelect = document.getElementById("expense-type");
  if (!typeSelect) return;

  const amountInput = document.getElementById("expense-amount");
  const memoInput = document.getElementById("expense-memo");

  const handleShortcutExpansion = (val) => {
    if (!val) return;
    const isShortcut = val.includes("/");

    if (isShortcut) {
      // ショートカットの場合は「/」で分割して各フィールドにセット
      // config.jsonで定義されたアイコンを除去
      const favoriteIcon = typeSelect.dataset.favoriteIcon;
      const frequentIcon = typeSelect.dataset.frequentIcon;
      const recentIcon = typeSelect.dataset.recentIcon;
      const icons = [favoriteIcon, frequentIcon, recentIcon].filter((i) => i);

      let cleanVal = val;
      for (const icon of icons) {
        if (val.startsWith(icon)) {
          cleanVal = val.slice(icon.length).trim();
          break;
        }
      }

      const parts = cleanVal.split("/");
      if (parts.length >= 2) {
        const type = parts[0].trim();
        // セレクトボックスの値を、ショートカットではない純粋な支出タイプに変更する
        // これにより、登録時に純粋なタイプ名が送信される
        for (let i = 0; i < typeSelect.options.length; i++) {
          if (typeSelect.options[i].value === type) {
            typeSelect.selectedIndex = i;
            break;
          }
        }

        if (parts.length === 3) {
          if (memoInput) memoInput.value = parts[1];
          if (amountInput) amountInput.value = parts[2].replace(/[^\d]/g, "");
        } else if (parts.length === 2) {
          if (memoInput) memoInput.value = "";
          if (amountInput) amountInput.value = parts[1].replace(/[^\d]/g, "");
        }
      }
    }
  };

  // ロード時の初期値に対しても適用
  handleShortcutExpansion(typeSelect.value);

  typeSelect.addEventListener("change", function () {
    handleShortcutExpansion(this.value);
  });
}

export function initRecurringExpenseDialog() {
  const dialog = document.getElementById("recurring-expense-dialog");
  const dismissButton = document.getElementById("recurring-expense-dismiss");
  if (!dialog || !dismissButton) return;

  const storageKey = "expense.dismissedRecurringExpenses";
  const today = dialog.dataset.today;
  const getRecommendationKey = (item) =>
    JSON.stringify([
      item.dataset.expenseType,
      item.dataset.expenseMemo,
      item.dataset.expenseAmount,
    ]);
  let dismissedKeys = new Set();
  try {
    const dismissed = JSON.parse(localStorage.getItem(storageKey) || "null");
    if (dismissed?.date === today && Array.isArray(dismissed.keys)) {
      dismissedKeys = new Set(dismissed.keys);
    }
  } catch {
    // Ignore unavailable or invalid local storage.
  }

  dialog.querySelectorAll(".recurring-expense-item").forEach((item) => {
    if (dismissedKeys.has(getRecommendationKey(item))) item.remove();
  });
  if (!dialog.querySelector(".recurring-expense-item")) return;

  dialog.addEventListener("click", (event) => {
    const bounds = dialog.getBoundingClientRect();
    if (
      event.clientX < bounds.left ||
      event.clientX > bounds.right ||
      event.clientY < bounds.top ||
      event.clientY > bounds.bottom
    ) {
      dialog.close();
    }
  });
  dismissButton.addEventListener("click", () => {
    dialog.querySelectorAll(".recurring-expense-item").forEach((item) => {
      dismissedKeys.add(getRecommendationKey(item));
    });
    try {
      localStorage.setItem(
        storageKey,
        JSON.stringify({ date: today, keys: [...dismissedKeys] }),
      );
    } catch {
      // Closing the dialog still works when storage is unavailable.
    }
    dialog.close();
  });
  dialog.showModal();
}

export function initFormLoaders() {
  const forms = document.querySelectorAll("form");
  const loader = document.getElementById("loader");
  if (forms.length === 0 || !loader) return;

  forms.forEach((form) => {
    if (form.hasAttribute("data-no-loader")) return;
    form.addEventListener("submit", () => {
      loader.style.display = "flex";
    });
  });
}

export function initThemeToggle() {
  const themeToggle = document.getElementById("theme-toggle");
  if (!themeToggle) return;

  themeToggle.addEventListener("click", () => {
    const isDark = document.documentElement.classList.toggle("dark");
    const newTheme = isDark ? "dark" : "light";
    localStorage.setItem("theme", newTheme);
    document.cookie = `theme=${newTheme};path=/;max-age=31536000`;
    location.reload();
  });
}

export function initScreenshotZoom() {
  const screenshot = document.getElementById("screenshot");
  const overlay = document.getElementById("img-overlay");
  if (!screenshot || !overlay) return;

  screenshot.addEventListener("click", () => {
    overlay.innerHTML = "";
    const zoomedImg = screenshot.cloneNode();
    overlay.appendChild(zoomedImg);
    requestAnimationFrame(() => {
      overlay.classList.add("show");
    });
  });

  overlay.addEventListener("click", () => {
    overlay.classList.remove("show");
    overlay.addEventListener(
      "transitionend",
      () => {
        if (!overlay.classList.contains("show")) {
          overlay.innerHTML = "";
        }
      },
      { once: true },
    );
  });
}

export function initOcrReload() {
  const reloadButton = document.getElementById("ocr-reload-btn");
  const screenshotName = document.getElementById("screenshot-name-text");
  const screenshot = document.getElementById("screenshot");
  const submitButton = document.getElementById("ocr-submit-btn");
  const submitLabel = document.getElementById("ocr-submit-label");
  const completeButton = document.getElementById("ocr-complete-btn");
  if (
    !reloadButton ||
    !screenshotName ||
    !screenshot ||
    !submitButton ||
    !submitLabel
  ) {
    return;
  }

  reloadButton.addEventListener("click", async () => {
    try {
      const response = await fetch("/api/ocr/latest");
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      if (!data.screenshot_name) return;

      screenshotName.textContent = `対象画像 : ${data.screenshot_name}`;
      screenshot.src = `data:image/png;base64,${data.screenshot_base64}`;
      screenshot.alt = data.screenshot_name;
      submitButton.disabled = data.disable_ocr;
      if (completeButton) completeButton.hidden = data.disable_ocr;
      submitLabel.textContent = data.disable_ocr ? "登録済" : "読取実行";
    } catch (error) {
      console.error("OCR画像のリロードに失敗しました。", error);
    }
  });
}

export function initCollapsibleSections() {
  const triggers = document.querySelectorAll(".collapsible-trigger");
  const onOpenCallbacks = {
    report: () =>
      requestAnimationFrame(() =>
        Plotly.Plots.resize(document.querySelectorAll(".plotly-graph-div")),
      ),
    "asset-report": () =>
      requestAnimationFrame(() =>
        Plotly.Plots.resize(document.querySelectorAll(".plotly-graph-div")),
      ),
  };

  triggers.forEach((trigger) => {
    const key = trigger.dataset.key;
    if (!key || trigger.dataset.collapsibleInitialized) return;
    trigger.dataset.collapsibleInitialized = "true";

    const container = trigger
      .closest(".card")
      ?.querySelector(".collapsible-content");
    const isCollapsed = localStorage.getItem(`${key}Collapsed`) === "true";
    const openClass = `${key}-open`;
    const collapsedClass = `${key}-collapsed`;
    const setCollapsed = (collapsed) => {
      document.documentElement.classList.toggle(collapsedClass, collapsed);
      document.documentElement.classList.toggle(openClass, !collapsed);
      container?.classList.toggle("is-open", !collapsed);
      trigger.setAttribute("aria-expanded", String(!collapsed));
    };

    setCollapsed(isCollapsed);

    trigger.addEventListener("click", () => {
      const collapsed =
        !document.documentElement.classList.contains(collapsedClass);
      setCollapsed(collapsed);
      localStorage.setItem(`${key}Collapsed`, String(collapsed));

      if (!collapsed && onOpenCallbacks[key]) {
        onOpenCallbacks[key]();
      }
    });
  });
}

export function initCardReordering() {
  const container = document.querySelector(".container");
  const cardContainer =
    container?.querySelector(
      ":scope > #home-content, :scope > #asset-content",
    ) ?? container;
  const cards = Array.from(
    cardContainer?.querySelectorAll(":scope > .card") ?? [],
  );
  if (!cardContainer || cards.length < 2) return;

  const pageKey = location.pathname === "/asset_management" ? "asset" : "home";
  const storageKey = `expense.cardOrder.${pageKey}`;
  const cardByKey = new Map(
    cards.map((card) => [card.dataset.cardKey, card]).filter(([key]) => key),
  );

  try {
    const savedKeys = JSON.parse(localStorage.getItem(storageKey) || "[]");
    if (Array.isArray(savedKeys)) {
      savedKeys
        .filter((key) => cardByKey.has(key))
        .forEach((key) => cardContainer.appendChild(cardByKey.get(key)));
    }
  } catch {
    localStorage.removeItem(storageKey);
  }

  const saveOrder = () => {
    const order = Array.from(cardContainer.querySelectorAll(":scope > .card"))
      .map((card) => card.dataset.cardKey)
      .filter(Boolean);
    localStorage.setItem(storageKey, JSON.stringify(order));
  };

  const collapseCardsForDrag = () => {
    const states = cards.map((card) => {
      const trigger = card.querySelector(".collapsible-trigger");
      const content = card.querySelector(".collapsible-content");
      const key = trigger?.dataset.key;
      const collapsed = trigger?.getAttribute("aria-expanded") !== "true";
      card.classList.add("is-drag-collapsed");
      trigger?.setAttribute("aria-expanded", "false");
      content?.classList.remove("is-open");
      if (key) {
        document.documentElement.classList.remove(`${key}-open`);
        document.documentElement.classList.add(`${key}-collapsed`);
      }
      return { card, trigger, content, key, collapsed };
    });

    return () => {
      states.forEach(({ card, trigger, content, key, collapsed }) => {
        card.classList.remove("is-drag-collapsed");
        trigger?.setAttribute("aria-expanded", String(!collapsed));
        content?.classList.toggle("is-open", !collapsed);
        if (key) {
          document.documentElement.classList.toggle(`${key}-open`, !collapsed);
          document.documentElement.classList.toggle(
            `${key}-collapsed`,
            collapsed,
          );
        }
      });
    };
  };

  let draggedCard = null;
  let restoreCollapsedCards = null;
  cards.forEach((card) => {
    const handle = card.querySelector(".collapsible-trigger");
    if (!handle) return;

    let touchStart = null;
    let touchDragging = false;
    let suppressClick = false;
    let touchPreview = null;
    let touchPlaceholder = null;
    let touchOffset = null;
    let touchOriginalStyle = null;
    let touchTimer = null;
    let touchPointerId = null;
    let touchLastY = null;
    let touchScrolling = false;

    const clearTouchDrag = (save) => {
      if (!touchDragging) return;
      if (touchPlaceholder?.parentNode) {
        touchPlaceholder.parentNode.insertBefore(card, touchPlaceholder);
        touchPlaceholder.remove();
      }
      if (touchOriginalStyle === null) {
        card.removeAttribute("style");
      } else {
        card.setAttribute("style", touchOriginalStyle);
      }
      touchPreview?.remove();
      if (save) saveOrder();
      restoreCollapsedCards?.();
      restoreCollapsedCards = null;
      card.classList.remove("is-dragging");
      draggedCard = null;
      touchPreview = null;
      touchPlaceholder = null;
      touchOffset = null;
      touchOriginalStyle = null;
      touchPointerId = null;
      touchDragging = false;
    };

    const startTouchDrag = (x, y) => {
      if (touchDragging) return;
      touchDragging = true;
      suppressClick = true;
      draggedCard = card;
      const initialRect = card.getBoundingClientRect();
      restoreCollapsedCards = collapseCardsForDrag();
      card.classList.add("is-dragging");
      const rect = card.getBoundingClientRect();
      touchOffset = {
        x: x - initialRect.left,
        y: y - initialRect.top,
      };
      touchPlaceholder = document.createElement("div");
      touchPlaceholder.className = "card-drop-placeholder";
      touchPlaceholder.style.height = `${rect.height}px`;
      touchPlaceholder.textContent = "ドラッグ＆ドロップで並び替え";
      touchOriginalStyle = card.getAttribute("style");
      cardContainer.insertBefore(touchPlaceholder, card);
      card.style.position = "fixed";
      card.style.left = "-10000px";
      card.style.top = "-10000px";
      card.style.pointerEvents = "none";
      touchPreview = card.cloneNode(true);
      touchPreview.classList.add("card-drag-preview");
      touchPreview.style.width = `${rect.width}px`;
      touchPreview.style.left = `${x - touchOffset.x}px`;
      touchPreview.style.top = `${y - touchOffset.y}px`;
      touchPreview.style.transform = "rotate(0deg)";
      document.body.appendChild(touchPreview);
      handle.setPointerCapture(touchPointerId);
    };

    handle.draggable = true;
    handle.classList.add("card-drag-handle");
    handle.addEventListener("dragstart", (event) => {
      draggedCard = card;
      restoreCollapsedCards = collapseCardsForDrag();
      card.classList.add("is-dragging");
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", card.dataset.cardKey || "");
    });
    handle.addEventListener("dragend", () => {
      restoreCollapsedCards?.();
      restoreCollapsedCards = null;
      card.classList.remove("is-dragging");
      draggedCard = null;
    });

    handle.addEventListener("pointerdown", (event) => {
      if (event.pointerType !== "touch") return;
      handle.draggable = false;
      touchStart = { x: event.clientX, y: event.clientY };
      touchLastY = event.clientY;
      touchScrolling = false;
      touchPointerId = event.pointerId;
      touchDragging = false;
      suppressClick = false;
      touchTimer = setTimeout(
        () => startTouchDrag(touchStart.x, touchStart.y),
        300,
      );
    });
    handle.addEventListener(
      "pointermove",
      (event) => {
        if (event.pointerType !== "touch" || !touchStart) return;
        const distance = Math.hypot(
          event.clientX - touchStart.x,
          event.clientY - touchStart.y,
        );
        if (!touchDragging) {
          if (distance >= 8) {
            clearTimeout(touchTimer);
            touchScrolling = true;
            suppressClick = true;
          }
          if (touchScrolling) {
            window.scrollBy(0, touchLastY - event.clientY);
            touchLastY = event.clientY;
          }
          return;
        }

        event.preventDefault();
        touchPreview.style.left = `${event.clientX - touchOffset.x}px`;
        touchPreview.style.top = `${event.clientY - touchOffset.y}px`;
        const tilt = Math.max(
          -4,
          Math.min(4, (event.clientX - touchStart.x) / 8),
        );
        touchPreview.style.transform = `rotate(${tilt}deg)`;
        const target = document
          .elementFromPoint(event.clientX, event.clientY)
          ?.closest(".card");
        if (
          !target ||
          !cardByKey.has(target.dataset.cardKey) ||
          target === card
        ) {
          return;
        }

        const rect = target.getBoundingClientRect();
        const insertBefore = event.clientY < rect.top + rect.height / 2;

        const previousPositions = new Map(
          cards.map((item) => [item, item.getBoundingClientRect()]),
        );
        cardContainer.insertBefore(
          touchPlaceholder,
          insertBefore ? target : target.nextSibling,
        );

        cards.forEach((item) => {
          const previous = previousPositions.get(item);
          const current = item.getBoundingClientRect();
          if (!previous) return;
          const offsetY = previous.top - current.top;
          if (offsetY === 0) return;
          item.getAnimations().forEach((animation) => animation.cancel());
          item.animate(
            [
              { transform: `translateY(${offsetY}px)` },
              { transform: "translateY(0)" },
            ],
            {
              duration: 180,
              easing: "ease-out",
            },
          );
        });
      },
      { passive: false },
    );
    handle.addEventListener("pointerup", (event) => {
      if (event.pointerType !== "touch") return;
      const hasCapture = handle.hasPointerCapture(event.pointerId);
      clearTimeout(touchTimer);
      clearTouchDrag(true);
      if (hasCapture) {
        handle.releasePointerCapture(event.pointerId);
      }
      handle.draggable = true;
      touchStart = null;
      touchLastY = null;
      touchScrolling = false;
    });
    handle.addEventListener("pointercancel", () => {
      clearTimeout(touchTimer);
      clearTouchDrag(false);
      handle.draggable = true;
      touchStart = null;
      touchLastY = null;
      touchScrolling = false;
    });
    handle.addEventListener("click", (event) => {
      if (!suppressClick) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      suppressClick = false;
    });
  });

  cards.forEach((card) => {
    card.addEventListener("dragover", (event) => {
      if (!draggedCard || draggedCard === card) return;
      event.preventDefault();
    });
    card.addEventListener("drop", (event) => {
      event.preventDefault();
      if (!draggedCard || draggedCard === card) return;
      const rect = card.getBoundingClientRect();
      const insertBefore = event.clientY < rect.top + rect.height / 2;
      cardContainer.insertBefore(
        draggedCard,
        insertBefore ? card : card.nextSibling,
      );
      saveOrder();
    });
  });
}

export function initRecordEditor() {
  const overlay = document.getElementById("confirmation-overlay");
  if (!(overlay instanceof HTMLDialogElement)) return;

  const dialog = document.getElementById("confirmation-dialog");
  const closeBtn = document.getElementById("confirmation-close-btn");
  const syncSection = document.getElementById("record-sync-section");
  const syncIndicator = document.getElementById(
    "selected-record-sync-indicator",
  );
  const syncStatus = document.getElementById("selected-record-sync-status");
  const interruptSyncButton = document.getElementById(
    "interrupt-selected-sync",
  );
  const retrySyncButton = document.getElementById("retry-selected-sync");
  const syncError = document.getElementById("selected-record-sync-error");

  const fields = {
    delete: ["date", "type", "amount", "memo"],
    target: ["date", "type", "amount", "memo"],
    new: ["date", "type", "amount", "memo"],
  };
  const elements = {};
  for (const group in fields) {
    elements[group] = {};
    for (const field of fields[group]) {
      elements[group][field] = document.getElementById(
        `${group === "new" ? "new-expense" : group + "-record"}-${field}`,
      );
    }
  }

  let selectedRow;

  function closeOverlay() {
    overlay.close();
    selectedRow = null;
  }

  function updateSyncControls(row) {
    if (
      !syncSection ||
      !syncIndicator ||
      !syncStatus ||
      !interruptSyncButton ||
      !retrySyncButton
    ) {
      return;
    }
    const state = row.dataset.syncStatus || "synced";
    const labels = {
      pending: "同期待ち",
      syncing: "同期中",
      retrying: "失敗・自動再試行中",
      interrupted: "中断中。後続の同期も保留中",
      synced: "同期済み",
    };
    const ariaLabels = {
      pending: "Sheets同期待ち",
      syncing: "Sheets同期中",
      retrying: "Sheets同期に失敗し再試行中",
      interrupted: "Sheets同期を中断中",
      synced: "Sheets同期済み",
    };
    const label = labels[state] || "同期状態不明";
    syncSection.dataset.syncStatus = state;
    syncStatus.textContent = label;
    syncIndicator.setAttribute(
      "aria-label",
      ariaLabels[state] || "Sheets同期状態不明",
    );
    interruptSyncButton.hidden = state !== "retrying";
    retrySyncButton.hidden = state !== "retrying" && state !== "interrupted";
    retrySyncButton.textContent =
      state === "interrupted" ? "中断分を再同期" : "今すぐ再試行";
  }

  function showOverlay(row) {
    const [date, type, amount, memo] = Array.from(row.children).map(
      (cell) => cell.textContent,
    );

    elements.delete.date.value = date;
    elements.delete.type.value = type;
    elements.delete.amount.value = amount;
    elements.delete.memo.value = memo;

    elements.target.date.value = date;
    elements.target.type.value = type;
    elements.target.amount.value = amount;
    elements.target.memo.value = memo;

    elements.new.date.value = date.replace(/\([月火水木金土日]\)/, "");
    elements.new.type.value = type;
    elements.new.amount.value = amount;
    elements.new.memo.value = memo;

    selectedRow = row;
    if (syncError) syncError.hidden = true;
    updateSyncControls(row);
    overlay.showModal();
  }

  async function runRecordSyncAction(action, button) {
    const row = selectedRow;
    if (!row || !(button instanceof HTMLButtonElement)) return;
    const recordId = row.dataset.recordId;
    if (!recordId) return;

    button.disabled = true;
    if (syncError) syncError.hidden = true;
    try {
      const response = await fetch(
        `/api/sync/records/${encodeURIComponent(recordId)}/${action}`,
        { method: "POST" },
      );
      if (!response.ok) throw new Error("同期状態を更新できませんでした。");
      const result = await response.json();
      if (action === "interrupt" && result.interrupted) {
        row.dataset.syncStatus = "interrupted";
      } else if (action === "retry" && result.retried) {
        row.dataset.syncStatus = "pending";
      }
      if (selectedRow === row) updateSyncControls(row);
      window.dispatchEvent(new Event("expense:sync-status-refresh"));
    } catch {
      if (syncError && selectedRow === row) {
        syncError.textContent =
          "同期状態を更新できませんでした。再度お試しください。";
        syncError.hidden = false;
      }
    } finally {
      button.disabled = false;
    }
  }

  interruptSyncButton?.addEventListener("click", () =>
    runRecordSyncAction("interrupt", interruptSyncButton),
  );
  retrySyncButton?.addEventListener("click", () =>
    runRecordSyncAction("retry", retrySyncButton),
  );

  window.addEventListener("expense:sync-status-updated", (event) => {
    if (!selectedRow || !event.detail?.records) return;
    const state = event.detail.records[selectedRow.dataset.recordId];
    if (!state) return;
    selectedRow.dataset.syncStatus = state.status;
    updateSyncControls(selectedRow);
  });

  let pressTimer;
  const longPressTime = 400;
  document.querySelectorAll("tbody tr").forEach((row) => {
    row.addEventListener("contextmenu", (e) => e.preventDefault());
    row.addEventListener("mousedown", () => {
      pressTimer = setTimeout(() => showOverlay(row), longPressTime);
    });
    row.addEventListener("mouseup", () => clearTimeout(pressTimer));
    row.addEventListener("mouseleave", () => clearTimeout(pressTimer));
    row.addEventListener(
      "touchstart",
      () => {
        pressTimer = setTimeout(() => showOverlay(row), longPressTime);
      },
      { passive: true },
    );
    row.addEventListener("touchend", () => clearTimeout(pressTimer));
    row.addEventListener("touchmove", () => clearTimeout(pressTimer));
  });

  if (closeBtn) {
    closeBtn.addEventListener("click", closeOverlay);
  }

  overlay.addEventListener("click", (event) => {
    if (!dialog || !dialog.contains(event.target)) closeOverlay();
  });
  overlay.addEventListener("close", () => {
    selectedRow = null;
  });
}

export function initAssetAllocationLongPress() {
  const overlay = document.getElementById("allocation-tickers-overlay");
  const dialog = document.getElementById("allocation-tickers-dialog");
  const list = document.getElementById("allocation-tickers-list");
  const closeBtn = document.getElementById("allocation-tickers-close-btn");
  const rows = document.querySelectorAll(
    "#asset-allocation-container tbody tr",
  );
  if (!overlay || !dialog || !list || !closeBtn || !rows.length) return;

  let pressTimer;
  const close = () => {
    overlay.style.display = "none";
  };
  const show = (row) => {
    let tickers;
    try {
      tickers = JSON.parse(row.dataset.tickers || "null");
    } catch {
      return;
    }
    if (!Array.isArray(tickers) || !tickers.length) return;

    list.replaceChildren(
      ...tickers.map((ticker) => {
        const item = document.createElement("li");
        item.textContent = ticker;
        return item;
      }),
    );
    overlay.style.display = "flex";
  };
  const cancel = () => clearTimeout(pressTimer);
  const start = (row) => {
    cancel();
    pressTimer = setTimeout(() => show(row), 500);
  };

  rows.forEach((row) => {
    row.addEventListener("contextmenu", (event) => event.preventDefault());
    row.addEventListener("mousedown", () => start(row));
    row.addEventListener("mouseup", cancel);
    row.addEventListener("mouseleave", cancel);
    row.addEventListener("touchstart", () => start(row), { passive: true });
    row.addEventListener("touchend", cancel);
    row.addEventListener("touchmove", cancel);
  });

  closeBtn.addEventListener("click", close);
  overlay.addEventListener("click", (event) => {
    if (!dialog.contains(event.target)) close();
  });
}

export function initMemoAutocomplete() {
  const memoInputs = [document.getElementById("new-expense-memo")];

  memoInputs.forEach((input) => {
    if (!input) return;

    let isComposing = false;

    const updateList = (el) => {
      if (isComposing) return;
      if (el.value.length >= 2) {
        if (el.getAttribute("list") !== "memo-list") {
          el.setAttribute("list", "memo-list");
        }
      } else {
        if (el.hasAttribute("list")) {
          el.removeAttribute("list");
        }
      }
    };

    input.addEventListener("compositionstart", () => {
      isComposing = true;
    });

    input.addEventListener("compositionend", function () {
      isComposing = false;
      updateList(this);
    });

    input.addEventListener("input", function () {
      updateList(this);
    });
  });
}

export function initPwaInstall() {
  const installBtn = document.getElementById("install-btn");
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker
      .register("/service-worker.js")
      .catch((error) =>
        console.error("Service Worker registration failed", error),
      );
  }
  if (!installBtn) return;

  let deferredPrompt;
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredPrompt = e;
    installBtn.style.display = "block";
  });

  installBtn.addEventListener("click", async () => {
    if (!deferredPrompt) return;
    deferredPrompt.prompt();
    await deferredPrompt.userChoice;
    deferredPrompt = null;
  });
}

export function initAssetMasking() {
  const amountEl = document.getElementById("total-asset-amount");
  if (!amountEl) return;

  const isMasked = localStorage.getItem("isAssetMasked") === "true";
  const renderValues = (isMasked) => {
    document.querySelectorAll("[data-maskable-asset-value]").forEach((el) => {
      const originalValue = el.dataset.originalValue;
      if (!originalValue) return;
      const formattedValue = originalValue.replace(/\d/g, (digit) => {
        const value = isMasked ? "*" : digit;
        return `<span class="digit-span">${value}</span>`;
      });
      el.innerHTML = formattedValue;
    });
  };
  renderValues(isMasked);

  // 初期ロード時のちらつき防止用クラスを削除
  if (isMasked) {
    document.documentElement.classList.remove("asset-masked");
  }

  document.querySelectorAll("[data-maskable-asset-value]").forEach((el) => {
    if (el.dataset.maskToggleInitialized) return;
    el.dataset.maskToggleInitialized = "true";
    el.addEventListener("click", () => {
      const isMasked = localStorage.getItem("isAssetMasked") !== "true";
      localStorage.setItem("isAssetMasked", String(isMasked));
      renderValues(isMasked);
    });
  });
}

export function initChartReloadUI() {
  // Chart reload UI initialization hook
}
