// src/expense/static/js/main.js
import { initializeCharts } from "./chart.js";
import { initializeTableFilter } from "./table.js";
import { initSimulator } from "./simulator.js";
import { initAssetGoal } from "./asset_goal.js";
import { initNotifications } from "./notifications.js";
import {
  initClosableMessages,
  initExpenseForm,
  initRecurringExpenseDialog,
  initFormLoaders,
  initThemeToggle,
  initScreenshotZoom,
  initOcrReload,
  initCollapsibleSections,
  initRecordEditor,
  initPwaInstall,
  initAssetMasking,
  initMemoAutocomplete,
  initChartReloadUI,
  initAssetAllocationLongPress,
  initCardReordering,
} from "./ui.js";

function onDOMContentLoaded() {
  initCardReordering();
  initNoSpendCalendar();
  initCollapsibleSections();
  initAssetGoal();
  initAssetAdvisor();
  initializeCharts();
  initChartReloadUI();
  initializeTableFilter();
  initClosableMessages();
  initExpenseForm();
  initRecurringExpenseDialog();
  initFormLoaders();
  initThemeToggle();
  initScreenshotZoom();
  initOcrReload();
  initRecordEditor();
  initPwaInstall();
  initAssetMasking();
  initMemoAutocomplete();
  initSimulator();
  initAssetAllocationLongPress();
  initNotifications().catch(() => {
    console.error("Web Push initialization failed");
  });
}

function initNoSpendCalendar() {
  const calendar = document.getElementById("no-spend-calendar");
  const monthLabel = document.getElementById("no-spend-month");
  const summary = document.getElementById("no-spend-summary");
  const previousButton = document.getElementById("no-spend-previous");
  const nextButton = document.getElementById("no-spend-next");
  const detailDialog = document.getElementById("no-spend-detail-dialog");
  const detailDate = document.getElementById("no-spend-detail-date");
  const detailStatus = document.getElementById("no-spend-detail-status");
  const detailList = document.getElementById("no-spend-detail-list");
  const detailTotal = document.getElementById("no-spend-detail-total");
  const detailClose = document.getElementById("no-spend-detail-close");
  const detailDismiss = document.getElementById("no-spend-detail-dismiss");
  const configuredTypeOrder = document.getElementById(
    "configured-record-type-order",
  );
  if (
    !calendar ||
    !monthLabel ||
    !summary ||
    !previousButton ||
    !nextButton ||
    !(detailDialog instanceof HTMLDialogElement) ||
    !detailDate ||
    !detailStatus ||
    !detailList ||
    !detailTotal ||
    !detailClose ||
    !detailDismiss
  ) {
    return;
  }

  const today = new Date();
  const currentMonth = new Date(today.getFullYear(), today.getMonth(), 1);
  const selectedMonth = new Date(currentMonth);
  let requestID = 0;
  let swipeStart = null;
  let detailSwipeStart = null;
  let detailRequestID = 0;
  let selectedDetailDate = null;
  let selectedDetailMonth = null;
  const getConfiguredTypes = (groupName) =>
    new Set(
      Array.from(
        configuredTypeOrder?.querySelectorAll(
          `[data-type-group="${groupName}"] [data-type]`,
        ) ?? [],
        (type) => type.dataset.type,
      ),
    );
  const fixedTypes = getConfiguredTypes("固定費");
  const variableTypes = getConfiguredTypes("変動費");

  const getDetailContentHeight = () => {
    const style = window.getComputedStyle(detailDialog);
    return (
      detailDialog.getBoundingClientRect().height -
      parseFloat(style.paddingTop) -
      parseFloat(style.paddingBottom) -
      parseFloat(style.borderTopWidth) -
      parseFloat(style.borderBottomWidth)
    );
  };

  const resizeDetailDialog = (update) => {
    const wasOpen = detailDialog.open;
    const startHeight = wasOpen ? getDetailContentHeight() : 0;
    if (wasOpen) {
      detailDialog.getAnimations().forEach((animation) => animation.cancel());
    }
    update();
    if (
      !wasOpen ||
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      return;
    }

    const endHeight = getDetailContentHeight();
    if (Math.abs(endHeight - startHeight) < 1) return;
    detailDialog.animate(
      [{ height: `${startHeight}px` }, { height: `${endHeight}px` }],
      {
        duration: 240,
        easing: "cubic-bezier(0.2, 0.8, 0.2, 1)",
      },
    );
  };

  const formatDayTitle = (date) =>
    date.toLocaleDateString("ja-JP", {
      year: "numeric",
      month: "long",
      day: "numeric",
      weekday: "short",
    });

  const showExpenses = async (
    url,
    title,
    selectedDate,
    emptyMessage,
    monthForSwipe = null,
  ) => {
    const activeRequestID = ++detailRequestID;
    selectedDetailDate = selectedDate;
    selectedDetailMonth = monthForSwipe;
    const loadingHeight = detailDialog.open
      ? `${getDetailContentHeight()}px`
      : "";
    resizeDetailDialog(() => {
      detailDialog.style.minHeight = loadingHeight;
      detailDialog.classList.toggle("is-month-detail", Boolean(monthForSwipe));
      detailDialog.classList.add("is-empty-state");
      detailDate.textContent = title;
      detailStatus.textContent = "読み込み中...";
      detailList.replaceChildren();
      detailTotal.hidden = true;
    });
    if (!detailDialog.open) detailDialog.showModal();

    try {
      const response = await fetch(url, { cache: "no-store" });
      if (!response.ok) throw new Error("支出履歴を読み込めませんでした。");
      const { expenses } = await response.json();
      if (activeRequestID !== detailRequestID) return;
      if (!expenses.length) {
        resizeDetailDialog(() => {
          detailDialog.style.minHeight = "";
          detailStatus.textContent = emptyMessage;
        });
        return;
      }

      const expensesByDateAndType = new Map();
      const totalsByDate = new Map();
      let total = 0;
      for (const expense of expenses) {
        const amount = Number(expense.expense_amount);
        if (expense.date) {
          totalsByDate.set(
            expense.date,
            (totalsByDate.get(expense.date) ?? 0) + amount,
          );
        }
        const groupKey = expense.date
          ? `${expense.date}\u0000${expense.expense_type}`
          : expense.expense_type;
        let group = expensesByDateAndType.get(groupKey);
        if (!group) {
          group = {
            date: expense.date || "",
            expenseType: expense.expense_type,
            expenses: [],
            subtotal: 0,
          };
          expensesByDateAndType.set(groupKey, group);
        }
        group.expenses.push({ expense, amount });
        group.subtotal += amount;
        total += amount;
      }

      const fragment = document.createDocumentFragment();
      const expenseTypePriority = (expenseType) =>
        fixedTypes.has(expenseType)
          ? 0
          : variableTypes.has(expenseType)
            ? 1
            : 2;
      const orderedExpenses = Array.from(expensesByDateAndType).sort(
        ([, left], [, right]) =>
          left.date.localeCompare(right.date) ||
          expenseTypePriority(left.expenseType) -
            expenseTypePriority(right.expenseType),
      );
      let renderedDate = null;
      for (const [, group] of orderedExpenses) {
        if (group.date && group.date !== renderedDate) {
          const dayHeader = document.createElement("li");
          const day = document.createElement("strong");
          const dayTotal = document.createElement("strong");
          dayHeader.className = "no-spend-detail-day-header";
          day.textContent = new Date(
            `${group.date}T00:00:00`,
          ).toLocaleDateString("ja-JP", {
            month: "numeric",
            day: "numeric",
            weekday: "short",
          });
          dayTotal.textContent = `¥${totalsByDate
            .get(group.date)
            .toLocaleString("ja-JP")}`;
          dayHeader.append(day, dayTotal);
          fragment.append(dayHeader);
          renderedDate = group.date;
        }

        const item = document.createElement("li");
        if (fixedTypes.has(group.expenseType)) item.classList.add("is-fixed");
        else if (variableTypes.has(group.expenseType)) {
          item.classList.add("is-variable");
        }
        const header = document.createElement("div");
        const type = document.createElement("strong");
        const subtotal = document.createElement("strong");
        const details = document.createElement("div");
        header.className = "no-spend-detail-group-header";
        details.className = "no-spend-detail-expenses";
        type.textContent = group.expenseType;
        subtotal.textContent = `¥${group.subtotal.toLocaleString("ja-JP")}`;
        header.append(type, subtotal);

        for (const { expense, amount } of group.expenses) {
          const detail = document.createElement("div");
          const memo = document.createElement("span");
          const detailAmount = document.createElement("span");
          detail.className = "no-spend-detail-expense";
          detailAmount.className = "no-spend-detail-amount";
          memo.textContent = expense.expense_memo || "";
          detail.append(memo);
          detailAmount.textContent = `¥${amount.toLocaleString("ja-JP")}`;
          detail.append(detailAmount);
          details.append(detail);
        }

        item.append(header, details);
        fragment.append(item);
      }
      resizeDetailDialog(() => {
        detailDialog.style.minHeight = "";
        detailDialog.classList.remove("is-empty-state");
        detailList.replaceChildren(fragment);
        detailStatus.textContent = `${expenses.length}件の支出記録`;
        detailTotal.textContent = `合計 ¥${total.toLocaleString("ja-JP")}`;
        detailTotal.hidden = false;
      });
    } catch (error) {
      if (activeRequestID === detailRequestID) {
        resizeDetailDialog(() => {
          detailDialog.style.minHeight = "";
          detailStatus.textContent = error.message;
        });
      }
    }
  };

  const showMonthExpenses = (monthDate) => {
    const year = monthDate.getFullYear();
    const monthIndex = monthDate.getMonth();
    const month = `${year}-${String(monthIndex + 1).padStart(2, "0")}`;
    showExpenses(
      `/api/no_spend_days/month_expenses?month=${encodeURIComponent(month)}`,
      `${year}年${monthIndex + 1}月`,
      null,
      "この月に支出記録はありません",
      new Date(year, monthIndex, 1),
    );
  };

  detailClose.addEventListener("click", () => detailDialog.close());
  detailDismiss.addEventListener("click", () => detailDialog.close());
  detailDialog.addEventListener("click", (event) => {
    if (event.target === detailDialog) detailDialog.close();
  });
  const handleDetailSwipe = (deltaX, deltaY) => {
    if (
      Math.abs(deltaX) < 48 ||
      Math.abs(deltaX) < Math.abs(deltaY) * 1.25 ||
      (!selectedDetailDate && !selectedDetailMonth)
    ) {
      return;
    }

    if (selectedDetailMonth) {
      const offset = deltaX < 0 ? 1 : -1;
      const nextMonth = new Date(
        selectedDetailMonth.getFullYear(),
        selectedDetailMonth.getMonth() + offset,
        1,
      );
      if (nextMonth > currentMonth) return;
      selectedMonth.setTime(nextMonth.getTime());
      renderMonth();
      showMonthExpenses(nextMonth);
      return;
    }

    const nextDate = new Date(selectedDetailDate);
    nextDate.setDate(nextDate.getDate() + (deltaX < 0 ? 1 : -1));
    if (nextDate > today) return;

    const date = `${nextDate.getFullYear()}-${String(
      nextDate.getMonth() + 1,
    ).padStart(2, "0")}-${String(nextDate.getDate()).padStart(2, "0")}`;
    showExpenses(
      `/api/no_spend_days/expenses?date=${encodeURIComponent(date)}`,
      formatDayTitle(nextDate),
      nextDate,
      "この日はノーマネーデーです💯",
    );
  };
  detailDialog.addEventListener(
    "touchstart",
    (event) => {
      if (event.touches.length !== 1) {
        detailSwipeStart = null;
        return;
      }
      const touch = event.touches[0];
      detailSwipeStart = {
        identifier: touch.identifier,
        x: touch.clientX,
        y: touch.clientY,
      };
    },
    { passive: true },
  );
  detailDialog.addEventListener(
    "touchend",
    (event) => {
      if (!detailSwipeStart) return;
      const touch = Array.from(event.changedTouches).find(
        (item) => item.identifier === detailSwipeStart.identifier,
      );
      if (!touch) return;
      const deltaX = touch.clientX - detailSwipeStart.x;
      const deltaY = touch.clientY - detailSwipeStart.y;
      detailSwipeStart = null;
      handleDetailSwipe(deltaX, deltaY);
    },
    { passive: true },
  );
  detailDialog.addEventListener("touchcancel", () => {
    detailSwipeStart = null;
  });

  const renderMonth = async () => {
    const activeRequestID = ++requestID;
    const year = selectedMonth.getFullYear();
    const monthIndex = selectedMonth.getMonth();
    const month = `${year}-${String(monthIndex + 1).padStart(2, "0")}`;
    const daysInMonth = new Date(year, monthIndex + 1, 0).getDate();
    monthLabel.textContent = `${year}年${monthIndex + 1}月`;
    monthLabel.setAttribute(
      "aria-label",
      `${year}年${monthIndex + 1}月の支出明細を表示`,
    );
    nextButton.disabled = selectedMonth >= currentMonth;
    calendar.replaceChildren();
    summary.textContent = "読み込み中...";

    try {
      const response = await fetch(
        `/api/no_spend_days?month=${encodeURIComponent(month)}`,
        { cache: "no-store" },
      );
      if (!response.ok) throw new Error("カレンダーを読み込めませんでした。");
      const {
        expense_dates: variableExpenseDates,
        fixed_expense_dates: fixedExpenseDates,
      } = await response.json();
      if (activeRequestID !== requestID) return;
      const variableDays = new Set(
        variableExpenseDates.map((date) => Number(date.slice(-2))),
      );
      const fixedDays = new Set(
        fixedExpenseDates.map((date) => Number(date.slice(-2))),
      );
      const firstWeekday = new Date(year, monthIndex, 1).getDay();
      const fragment = document.createDocumentFragment();
      for (let blank = 0; blank < firstWeekday; blank += 1) {
        const spacer = document.createElement("span");
        spacer.className = "no-spend-empty";
        spacer.setAttribute("aria-hidden", "true");
        fragment.append(spacer);
      }

      const isCurrentMonth = selectedMonth.getTime() === currentMonth.getTime();
      const countedThrough = isCurrentMonth ? today.getDate() : daysInMonth;
      let noSpendCount = 0;
      for (let day = 1; day <= daysInMonth; day += 1) {
        const date = new Date(year, monthIndex, day);
        const future = date > today;
        const hasVariableExpense = variableDays.has(day);
        const hasFixedExpense = fixedDays.has(day);
        const noSpend = !hasVariableExpense && !hasFixedExpense && !future;
        if (noSpend && day <= countedThrough) noSpendCount += 1;

        const cell = document.createElement("button");
        cell.type = "button";
        cell.className = "no-spend-day";
        cell.style.setProperty("--day-index", String(day - 1));
        cell.textContent = String(day);
        cell.disabled = future;
        if (noSpend) cell.classList.add("is-free");
        if (hasVariableExpense) cell.classList.add("is-variable");
        if (hasFixedExpense) cell.classList.add("is-fixed");
        if (day === today.getDate() && isCurrentMonth) {
          cell.classList.add("is-today");
        }
        const state = future
          ? "これから"
          : noSpend
            ? "ノーマネーデー"
            : [
                hasVariableExpense && "変動費あり",
                hasFixedExpense && "固定費あり",
              ]
                .filter(Boolean)
                .join("・");
        cell.setAttribute(
          "aria-label",
          `${month}-${String(day).padStart(2, "0")}、${state}`,
        );
        if (!future) {
          cell.addEventListener("click", () => {
            const date = `${month}-${String(day).padStart(2, "0")}`;
            const selectedDate = new Date(year, monthIndex, day);
            showExpenses(
              `/api/no_spend_days/expenses?date=${encodeURIComponent(date)}`,
              formatDayTitle(selectedDate),
              selectedDate,
              "この日はノーマネーデーです💯",
            );
          });
        }
        fragment.append(cell);
      }
      calendar.replaceChildren(fragment);

      let streak = 0;
      for (
        let day = countedThrough;
        day > 0 && !variableDays.has(day) && !fixedDays.has(day);
        day -= 1
      ) {
        streak += 1;
      }
      summary.textContent = `ノーマネーデー ${noSpendCount}日 · 連続 ${streak}日`;
    } catch (error) {
      if (activeRequestID === requestID) summary.textContent = error.message;
    }
  };

  const changeMonth = (offset) => {
    const nextMonth = new Date(
      selectedMonth.getFullYear(),
      selectedMonth.getMonth() + offset,
      1,
    );
    if (nextMonth > currentMonth) return;
    selectedMonth.setTime(nextMonth.getTime());
    renderMonth();
  };

  previousButton.addEventListener("click", () => changeMonth(-1));
  nextButton.addEventListener("click", () => changeMonth(1));
  monthLabel.addEventListener("click", () => {
    showMonthExpenses(selectedMonth);
  });
  calendar.addEventListener("pointerdown", (event) => {
    if (event.pointerType !== "touch" || !event.isPrimary) return;
    swipeStart = {
      pointerId: event.pointerId,
      x: event.clientX,
      y: event.clientY,
    };
  });
  calendar.addEventListener("pointerup", (event) => {
    if (!swipeStart || event.pointerId !== swipeStart.pointerId) return;
    const deltaX = event.clientX - swipeStart.x;
    const deltaY = event.clientY - swipeStart.y;
    swipeStart = null;
    if (Math.abs(deltaX) < 48 || Math.abs(deltaX) < Math.abs(deltaY) * 1.25) {
      return;
    }
    changeMonth(deltaX > 0 ? -1 : 1);
  });
  calendar.addEventListener("pointercancel", () => {
    swipeStart = null;
  });
  renderMonth();
}

function initAssetAdviceChat(adviceContent) {
  const chat = document.getElementById("asset-advice-chat");
  const messagesContainer = document.getElementById(
    "asset-advice-chat-messages",
  );
  const status = document.getElementById("asset-advice-chat-status");
  const form = document.getElementById("asset-advice-chat-form");
  const input = document.getElementById("asset-advice-chat-input");
  const sendButton = document.getElementById("asset-advice-chat-send");
  const resetButton = document.getElementById("asset-advice-chat-reset");
  const openButton = document.getElementById("asset-advice-chat-open");
  if (
    !chat ||
    !messagesContainer ||
    !status ||
    !form ||
    !input ||
    !sendButton ||
    !resetButton ||
    !openButton
  ) {
    return { resetForAdviceReload: () => {}, setReady: () => {} };
  }

  const storageKey = "expense.assetAdviceChat.v1";
  const history = [];
  const maxMessages = 20;
  let ready = false;
  let sending = false;

  const clearStoredHistory = () => {
    try {
      sessionStorage.removeItem(storageKey);
    } catch {
      // Chat remains usable when browser storage is unavailable.
    }
  };
  const saveHistory = () => {
    try {
      sessionStorage.setItem(
        storageKey,
        JSON.stringify({
          advice: adviceContent.innerText || adviceContent.textContent || "",
          messages: history,
        }),
      );
    } catch {
      // Chat remains usable when browser storage is unavailable or full.
    }
  };
  const restoreReplyHtml = (html) => {
    const template = document.createElement("template");
    template.innerHTML = html;
    const allowedTags = new Set([
      "A",
      "BLOCKQUOTE",
      "BR",
      "CODE",
      "DEL",
      "EM",
      "H1",
      "H2",
      "H3",
      "H4",
      "H5",
      "H6",
      "HR",
      "LI",
      "OL",
      "P",
      "PRE",
      "S",
      "STRONG",
      "SUB",
      "SUP",
      "TABLE",
      "TBODY",
      "TD",
      "TH",
      "THEAD",
      "TR",
      "UL",
    ]);
    const copyNode = (node) => {
      if (node.nodeType === Node.TEXT_NODE)
        return document.createTextNode(node.textContent || "");
      if (node.nodeType !== Node.ELEMENT_NODE)
        return document.createDocumentFragment();

      if (!allowedTags.has(node.tagName)) {
        const fragment = document.createDocumentFragment();
        for (const child of node.childNodes) fragment.append(copyNode(child));
        return fragment;
      }
      const element = document.createElement(node.tagName.toLowerCase());
      for (const child of node.childNodes) element.append(copyNode(child));
      if (node.tagName === "A") {
        try {
          const url = new URL(node.getAttribute("href"), window.location.href);
          if (!["http:", "https:"].includes(url.protocol))
            return document.createDocumentFragment();
          element.href = url.href;
          element.target = "_blank";
          element.rel = "noopener noreferrer";
        } catch {
          return document.createDocumentFragment();
        }
      }
      return element;
    };
    const fragment = document.createDocumentFragment();
    for (const child of template.content.childNodes)
      fragment.append(copyNode(child));
    return fragment;
  };
  const restoreHistory = () => {
    try {
      const stored = JSON.parse(sessionStorage.getItem(storageKey) || "null");
      const advice = adviceContent.innerText || adviceContent.textContent || "";
      if (
        stored?.advice !== advice ||
        !Array.isArray(stored.messages) ||
        stored.messages.length > maxMessages ||
        stored.messages.length % 2 !== 0
      ) {
        clearStoredHistory();
        return;
      }
      const validMessages = stored.messages.every((message, index) => {
        const expectedRole = index % 2 === 0 ? "user" : "assistant";
        const maxLength = expectedRole === "user" ? 1500 : 6000;
        return (
          message?.role === expectedRole &&
          typeof message.content === "string" &&
          message.content.trim().length > 0 &&
          message.content.length <= maxLength &&
          (message.timestamp === undefined ||
            (typeof message.timestamp === "string" &&
              Number.isFinite(Date.parse(message.timestamp)))) &&
          (expectedRole === "user" ||
            (typeof message.html === "string" && message.html.length <= 50000))
        );
      });
      if (!validMessages) {
        clearStoredHistory();
        return;
      }

      history.push(...stored.messages);
      for (const message of history) {
        if (message.role === "user") {
          const bubble = appendMessage("user", message.content);
          appendMessageTime(bubble, message.timestamp);
        } else {
          const bubble = appendMessage("assistant", "");
          bubble.append(restoreReplyHtml(message.html));
          appendMessageTime(bubble, message.timestamp);
        }
      }
      messagesContainer.scrollTop = messagesContainer.scrollHeight;
      status.textContent = `${history.length / 2}/10往復`;
    } catch {
      clearStoredHistory();
    }
  };

  const updateControls = () => {
    sendButton.disabled =
      !ready || sending || !input.value.trim() || history.length >= maxMessages;
    input.disabled = !ready || sending;
    resetButton.disabled = sending;
  };
  const appendMessage = (role, text, html = null, pending = false) => {
    const message = document.createElement("div");
    message.className = `asset-advice-chat-message ${role}`;
    if (pending) message.classList.add("pending");
    if (html !== null) message.innerHTML = html;
    else message.textContent = text;
    messagesContainer.append(message);
    messagesContainer.scrollTop = messagesContainer.scrollHeight;
    return message;
  };
  const appendMessageTime = (message, timestamp) => {
    if (typeof timestamp !== "string") return;
    const date = new Date(timestamp);
    if (Number.isNaN(date.getTime())) return;
    const time = document.createElement("time");
    time.className = "asset-advice-chat-time";
    time.dateTime = date.toISOString();
    time.textContent = new Intl.DateTimeFormat("ja-JP", {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(date);
    message.append(time);
  };
  const appendSources = (message, sources) => {
    if (!Array.isArray(sources)) return;
    const links = sources.flatMap((source) => {
      if (typeof source?.title !== "string" || typeof source?.url !== "string")
        return [];
      try {
        const url = new URL(source.url);
        return url.protocol === "https:" ? [{ title: source.title, url }] : [];
      } catch {
        return [];
      }
    });
    if (links.length === 0) return;

    const section = document.createElement("div");
    section.className = "asset-advice-chat-sources";
    const heading = document.createElement("p");
    heading.textContent = "参照したWeb情報";
    section.append(heading);
    const list = document.createElement("ul");
    for (const source of links) {
      const item = document.createElement("li");
      const link = document.createElement("a");
      link.href = source.url.href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = source.title || source.url.hostname;
      item.append(link);
      list.append(item);
    }
    section.append(list);
    message.append(section);
    messagesContainer.scrollTop = messagesContainer.scrollHeight;
  };
  const reset = (hide) => {
    history.length = 0;
    clearStoredHistory();
    messagesContainer.replaceChildren();
    status.textContent = "";
    input.value = "";
    chat.hidden = hide;
    updateControls();
  };
  const setReady = (value) => {
    ready = value;
    chat.hidden = !ready;
    openButton.hidden = !ready;
    if (ready && history.length === 0) restoreHistory();
    updateControls();
  };

  input.addEventListener("input", updateControls);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  resetButton.addEventListener("click", () => reset(false));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const question = input.value.trim();
    if (!question || sending || !ready) return;
    if (history.length >= maxMessages) {
      status.textContent = "会話は10往復までです。リセットして続けてください。";
      return;
    }

    const userMessage = {
      role: "user",
      content: question,
      timestamp: new Date().toISOString(),
    };
    const userBubble = appendMessage("user", question);
    appendMessageTime(userBubble, userMessage.timestamp);
    const pendingBubble = appendMessage(
      "assistant",
      "AIが回答を生成中",
      null,
      true,
    );
    pendingBubble.setAttribute("role", "status");
    const typingIndicator = document.createElement("span");
    typingIndicator.className = "asset-advice-typing-indicator";
    typingIndicator.setAttribute("aria-hidden", "true");
    for (let index = 0; index < 3; index += 1) {
      typingIndicator.append(document.createElement("span"));
    }
    pendingBubble.append(typingIndicator);
    sending = true;
    status.textContent = "";
    input.value = "";
    updateControls();
    try {
      const response = await fetch("/api/asset_advice/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          advice: adviceContent.innerText || adviceContent.textContent,
          messages: [
            ...history.map(({ role, content }) => ({ role, content })),
            { role: userMessage.role, content: userMessage.content },
          ],
        }),
      });
      if (!response.ok) {
        const result = await response.json();
        throw new Error(result.error || `HTTP ${response.status}`);
      }
      if (!response.body) throw new Error("応答を受信できません。");

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let replyMarkdown = "";
      let replyHtml = "";
      let replyTimestamp = "";
      let completed = false;
      while (!completed) {
        const { value, done } = await reader.read();
        buffer += decoder.decode(value || new Uint8Array(), {
          stream: !done,
        });
        const events = buffer.split("\n\n");
        buffer = events.pop() || "";
        for (const eventText of events) {
          const dataLine = eventText
            .split("\n")
            .find((line) => line.startsWith("data: "));
          if (!dataLine) continue;
          const result = JSON.parse(dataLine.slice(6));
          if (result.error) throw new Error(result.error);
          if (typeof result.reply_html === "string") {
            if (result.reply_html.trim()) {
              pendingBubble.innerHTML = result.reply_html;
              pendingBubble.classList.remove("pending");
              pendingBubble.removeAttribute("role");
              messagesContainer.scrollTop = messagesContainer.scrollHeight;
            }
          }
          if (result.done) {
            if (typeof result.reply_markdown !== "string")
              throw new Error("返答を取得できませんでした。");
            replyMarkdown = result.reply_markdown;
            appendSources(pendingBubble, result.sources);
            replyHtml = pendingBubble.innerHTML;
            replyTimestamp = new Date().toISOString();
            appendMessageTime(pendingBubble, replyTimestamp);
            completed = true;
            break;
          }
        }
        if (done) break;
      }
      if (!completed) throw new Error("応答が途中で終了しました。");

      history.push(userMessage, {
        role: "assistant",
        content: replyMarkdown,
        html: replyHtml,
        timestamp: replyTimestamp,
      });
      saveHistory();
      status.textContent =
        history.length >= maxMessages
          ? "10/10往復に達しました。リセットして続けてください。"
          : `${history.length / 2}/10往復`;
    } catch (error) {
      userBubble.remove();
      pendingBubble.remove();
      input.value = question;
      status.textContent = error.message;
    } finally {
      sending = false;
      updateControls();
    }
  });

  return {
    resetForAdviceReload: () => {
      setReady(false);
      reset(true);
    },
    setReady,
  };
}

function initAssetAdvisor() {
  const card = document.querySelector('[data-card-key="asset-advice"]');
  const trigger = card?.querySelector(".collapsible-trigger");
  const status = document.getElementById("asset-advice-status");
  const content = document.getElementById("asset-advice-content");
  const dialog = document.getElementById("asset-advice-dialog");
  const dialogContent = document.getElementById("asset-advice-dialog-content");
  const chatElement = document.getElementById("asset-advice-chat");
  const chatOpenButton = document.getElementById("asset-advice-chat-open");
  const retryButton = document.getElementById("asset-advice-retry");
  if (
    !card ||
    !trigger ||
    !status ||
    !content ||
    !dialog ||
    !dialogContent ||
    !chatElement ||
    !chatOpenButton ||
    !retryButton
  ) {
    return;
  }

  const chat = initAssetAdviceChat(content);
  let closingAdviceDialog = false;
  const clearAdviceDialog = () => {
    dialog?.classList.remove("is-chat");
    dialogContent?.replaceChildren(chatElement);
  };
  const closeAdviceDialog = () => {
    if (!dialog?.open || closingAdviceDialog) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      dialog.close();
      return;
    }
    if (!dialog.classList.contains("is-visible")) {
      dialog.close();
      return;
    }

    closingAdviceDialog = true;
    dialog.classList.remove("is-visible");
    const finishClosing = () => {
      if (!closingAdviceDialog) return;
      closingAdviceDialog = false;
      dialog.close();
    };
    const onTransitionEnd = (event) => {
      if (event.target !== dialog || event.propertyName !== "opacity") return;
      dialog.removeEventListener("transitionend", onTransitionEnd);
      window.clearTimeout(closeTimeout);
      finishClosing();
    };
    dialog.addEventListener("transitionend", onTransitionEnd);
    const closeTimeout = window.setTimeout(() => {
      dialog.removeEventListener("transitionend", onTransitionEnd);
      finishClosing();
    }, 550);
  };

  const openAdviceDialog = (showChat = false) => {
    if (!dialog || !dialogContent || dialog.open) return;
    if (showChat) {
      if (!chatElement || chatElement.hidden) return;
      dialogContent.replaceChildren(chatElement);
    } else {
      if (content.hidden) return;
      dialogContent.replaceChildren(
        ...Array.from(content.childNodes, (node) => node.cloneNode(true)),
      );
    }
    dialog.classList.toggle("is-chat", showChat);
    dialog.showModal();
    requestAnimationFrame(() => {
      if (dialog.open && !closingAdviceDialog) {
        dialog.classList.add("is-visible");
      }
    });
  };
  content.addEventListener("click", (event) => {
    if (event.target.closest("a")) return;
    openAdviceDialog();
  });
  content.addEventListener("keydown", (event) => {
    if (event.target !== content || !["Enter", " "].includes(event.key)) return;
    event.preventDefault();
    openAdviceDialog();
  });
  dialog.addEventListener("click", (event) => {
    const chatArea = event.target.closest(".asset-advice-chat");
    const chatControl = event.target.closest(
      ".asset-advice-chat-form, .asset-advice-chat-reset",
    );
    if (
      !dialog.classList.contains("is-chat") ||
      event.target === dialog ||
      (chatArea && !chatControl)
    ) {
      closeAdviceDialog();
    }
  });
  dialog?.addEventListener("close", clearAdviceDialog);
  dialog?.addEventListener("cancel", (event) => {
    event.preventDefault();
    closeAdviceDialog();
  });

  chatOpenButton.addEventListener("click", () => openAdviceDialog(true));
  let loading = false;
  const formatGeneratedAt = (generatedAt) => {
    const date = new Date(generatedAt);
    if (Number.isNaN(date.getTime())) return "";
    const pad = (value) => String(value).padStart(2, "0");
    return `${date.getFullYear()}年${pad(date.getMonth() + 1)}月${pad(
      date.getDate(),
    )}日 ${pad(date.getHours())}:${pad(date.getMinutes())}時点`;
  };
  const loadAdvice = async (force = false) => {
    if (loading) return;
    loading = true;
    const previousAdvice = force
      ? { html: content.innerHTML, hidden: content.hidden }
      : null;
    if (force) chat.resetForAdviceReload();
    retryButton.hidden = true;
    status.textContent = "資産データをもとに分析中...";
    try {
      const endpoint = force
        ? "/api/asset_advice/stream?force=true"
        : "/api/asset_advice/stream";
      const response = await fetch(endpoint, { method: "POST" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      if (!response.body) throw new Error("ストリームを受信できません。");
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let completed = false;
      while (!completed) {
        const { value, done } = await reader.read();
        buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
        const events = buffer.split("\n\n");
        buffer = events.pop() || "";
        for (const eventText of events) {
          const dataLine = eventText
            .split("\n")
            .find((line) => line.startsWith("data: "));
          if (!dataLine) continue;
          const result = JSON.parse(dataLine.slice(6));
          if (result.error) throw new Error(result.error);
          content.innerHTML = result.advice_html;
          content.hidden = false;
          status.textContent = result.done
            ? formatGeneratedAt(result.generated_at) || "生成日時不明"
            : "資産データをもとに分析中...";
          completed = result.done;
        }
        if (done) break;
      }
      if (!completed) throw new Error("分析結果の受信が途中で終了しました。");
      retryButton.hidden = false;
      chat.setReady(true);
    } catch (error) {
      if (previousAdvice && !previousAdvice.hidden)
        content.innerHTML = previousAdvice.html;
      status.textContent = error.message;
      retryButton.hidden = false;
      const chatReady = Boolean(previousAdvice && !previousAdvice.hidden);
      chat.setReady(chatReady);
    } finally {
      loading = false;
    }
  };

  retryButton.addEventListener("click", () => loadAdvice(true));
  let cardVisible = false;
  let observer = null;
  const loadWhenOpenAndVisible = () => {
    if (cardVisible && trigger.getAttribute("aria-expanded") === "true") {
      observer?.disconnect();
      loadAdvice();
    }
  };
  trigger.addEventListener("click", loadWhenOpenAndVisible);

  if ("IntersectionObserver" in window) {
    observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return;
        cardVisible = true;
        loadWhenOpenAndVisible();
      },
      { rootMargin: "160px" },
    );
    observer.observe(card);
  } else {
    window.setTimeout(() => {
      cardVisible = true;
      loadWhenOpenAndVisible();
    }, 0);
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", onDOMContentLoaded);
} else {
  onDOMContentLoaded();
}
