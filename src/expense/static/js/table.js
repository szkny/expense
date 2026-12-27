// src/expense/static/js/table.js

const HIRAGANA_START = "ぁ".charCodeAt(0);
const KATAKANA_START = "ァ".charCodeAt(0);
const KATAKANA_END = "ヶ".charCodeAt(0);
const OFFSET = KATAKANA_START - HIRAGANA_START;

function katakanaToHiragana(str) {
  return str
    .split("")
    .map((ch) => {
      const code = ch.charCodeAt(0);
      if (code >= KATAKANA_START && code <= KATAKANA_END) {
        return String.fromCharCode(code - OFFSET);
      }
      return ch;
    })
    .join("");
}

function fuzzyMatch(pattern, text) {
  pattern = katakanaToHiragana(pattern.toLowerCase());
  text = katakanaToHiragana(text.toLowerCase());
  let patternIdx = 0;
  let textIdx = 0;
  let score = 0;
  while (patternIdx < pattern.length && textIdx < text.length) {
    if (pattern[patternIdx] === text[textIdx]) {
      score += 1;
      patternIdx++;
    }
    textIdx++;
  }
  return patternIdx === pattern.length ? score : 0;
}

function updateMemoSuggestions() {
  const memoInput = document.getElementById("expense-memo");
  const typeInput = document.getElementById("expense-type");
  const amountInput = document.getElementById("expense-amount");
  const table = document.querySelector("table tbody");
  const suggestionList = document.getElementById("memo-suggestions");
  if (!memoInput || !typeInput || !amountInput || !suggestionList || !table) {
    return;
  }
  if (document.activeElement !== memoInput) {
    hideMemoSuggestions(suggestionList);
    return;
  }

  const type = typeInput.value.trim();
  const amount = amountInput.value.trim();
  const input = memoInput.value.trim().toLowerCase();
  const memoCounts = new Map();

  for (const row of table.getElementsByTagName("tr")) {
    const cells = row.getElementsByTagName("td");
    if (cells.length < 4) continue;

    const rowType = cells[1].textContent.trim();
    const rowAmount = cells[2].textContent.replace(/[^\d-]/g, "");
    const memo = cells[3].textContent.trim();
    if (type && rowType === type && memo) {
      const current = memoCounts.get(memo) || {
        count: 0,
        amountMatches: false,
      };
      current.count += 1;
      current.amountMatches ||= !amount || rowAmount === amount;
      memoCounts.set(memo, current);
    }
  }

  const suggestions = Array.from(memoCounts)
    .filter(([memo]) => memo.toLowerCase().startsWith(input))
    .sort(([, dataA], [, dataB]) => {
      if (dataA.amountMatches !== dataB.amountMatches) {
        return dataB.amountMatches - dataA.amountMatches;
      }
      return dataB.count - dataA.count;
    })
    .map(([memo]) => memo);

  suggestionList.replaceChildren(
    ...suggestions.map((memo) => {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = memo;
      button.addEventListener("mousedown", (event) => event.preventDefault());
      button.addEventListener("click", () => {
        memoInput.value = memo;
        hideMemoSuggestions(suggestionList);
      });
      item.appendChild(button);
      return item;
    }),
  );

  if (suggestions.length > 0) {
    const rect = memoInput.getBoundingClientRect();
    suggestionList.style.left = `${rect.left}px`;
    suggestionList.style.bottom = `${window.innerHeight - rect.top + 4}px`;
    suggestionList.style.width = `${rect.width}px`;
    suggestionList.hidden = false;
  } else {
    hideMemoSuggestions(suggestionList);
  }
}

function hideMemoSuggestions(suggestionList) {
  suggestionList.hidden = true;
}

function updateRecordTableStriping(tableBody) {
  let visibleRowIndex = 0;
  for (const row of tableBody.rows) {
    const isVisible = row.style.display !== "none";
    row.classList.toggle(
      "record-row-striped",
      isVisible && visibleRowIndex % 2 === 1,
    );
    if (isVisible) visibleRowIndex += 1;
  }
}

function initializeMemoSuggestions() {
  const memoInput = document.getElementById("expense-memo");
  const suggestionList = document.getElementById("memo-suggestions");
  if (!memoInput || !suggestionList) return;

  memoInput.addEventListener("focus", updateMemoSuggestions);
  memoInput.addEventListener("input", updateMemoSuggestions);
  memoInput.addEventListener("blur", () => {
    setTimeout(() => hideMemoSuggestions(suggestionList), 0);
  });
  document
    .getElementById("expense-type")
    ?.addEventListener("change", updateMemoSuggestions);
  document
    .getElementById("expense-amount")
    ?.addEventListener("input", updateMemoSuggestions);
}

function updateClearAllButton() {
  const button = document.getElementById("clear-record-filters");
  const container = button?.closest(".record-clear-all-container");
  if (!button || !container) return;

  const hasSearch = Boolean(
    document.getElementById("search-input")?.value.trim(),
  );
  const hasDateFilter = Boolean(
    document.getElementById("date-from")?.value ||
    document.getElementById("date-to")?.value,
  );
  const hasTypeFilter = Boolean(
    document.querySelector(
      "#record-type-options .record-type-option input[type='checkbox']:checked",
    ),
  );
  const amountSortButton = document.getElementById("record-amount-sort");
  const hasAmountSort = Boolean(
    amountSortButton && amountSortButton.dataset.sortState !== "none",
  );

  container.hidden =
    !hasSearch && !hasDateFilter && !hasTypeFilter && !hasAmountSort;
}

function filterTable() {
  const inputElement = document.getElementById("search-input");
  const input = inputElement?.value.trim() || "";
  const dateFrom = document.getElementById("date-from")?.value || "";
  const dateTo = document.getElementById("date-to")?.value || "";
  const selectedTypes = new Set(
    Array.from(
      document.querySelectorAll(
        "#record-type-options .record-type-option input[type='checkbox']:checked",
      ),
    ).map((checkbox) => checkbox.value),
  );
  const table = inputElement
    ?.closest(".collapsible-content")
    ?.querySelector("table tbody");
  if (!table) return;
  const rows = table.getElementsByTagName("tr");
  let total = 0;
  let n_match = 0;

  const headers = Array.from(
    table.closest("table")?.querySelectorAll("thead th") || [],
  ).map((th) => th.textContent);
  const isAssetTable = headers.includes("銘柄");
  const reduceMotion =
    window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
  let animatedRows = 0;

  for (let i = 0; i < rows.length; i++) {
    const cells = rows[i].getElementsByTagName("td");
    let text = "";
    if (isAssetTable) {
      if (cells.length > 0) {
        text = cells[0].textContent || "";
      }
    } else {
      if (cells.length < 4) continue;
      const date = cells[0].textContent || "";
      const expenseType = cells[1].textContent || "";
      const memo = cells[3].textContent || "";
      text = date + " " + expenseType + " " + memo;
    }

    const score = fuzzyMatch(input, text);
    const recordDate = rows[i].dataset.recordDate || "";
    const matchesDate =
      (!dateFrom || recordDate >= dateFrom) &&
      (!dateTo || recordDate <= dateTo);
    const matchesType =
      selectedTypes.size === 0 ||
      selectedTypes.has(cells[1]?.textContent.trim());
    if (
      (!input || score > 0) &&
      (isAssetTable || (matchesDate && matchesType))
    ) {
      const wasHidden = rows[i].style.display === "none";
      rows[i].style.display = "";
      if (
        wasHidden &&
        !reduceMotion &&
        animatedRows < 12 &&
        typeof rows[i].animate === "function"
      ) {
        const animation = rows[i].animate(
          [
            { opacity: 0, transform: "translateY(5px)" },
            { opacity: 1, transform: "translateY(0)" },
          ],
          {
            duration: 220,
            delay: animatedRows * 24,
            easing: "ease-out",
            fill: "both",
          },
        );
        animation.addEventListener("finish", () => animation.cancel(), {
          once: true,
        });
        animatedRows += 1;
      }
      if (!isAssetTable) {
        const amountText = cells[2].textContent.replace(/[^\d]/g, "");
        total += parseInt(amountText, 10) || 0;
        n_match += 1;
      }
    } else {
      if (typeof rows[i].getAnimations === "function") {
        rows[i].getAnimations().forEach((animation) => animation.cancel());
      }
      rows[i].style.display = "none";
    }
  }

  if (!isAssetTable) updateRecordTableStriping(table);

  if (!isAssetTable) {
    const totalAmount = document.getElementById("total-amount");
    if (totalAmount) {
      if (input || dateFrom || dateTo || selectedTypes.size > 0) {
        totalAmount.textContent = `合計: ¥${total.toLocaleString()}  (${n_match}件)`;
        totalAmount.style.display = "block";
      } else {
        totalAmount.textContent = "";
        totalAmount.style.display = "none";
      }
    }
  }

  const clearButton = document.getElementById("clear-search");
  if (clearButton) {
    clearButton.style.display = input ? "block" : "none";
  }
  const dateFilterButton = document.getElementById("record-date-filter-button");
  if (dateFilterButton) {
    const isActive = Boolean(dateFrom || dateTo);
    dateFilterButton.setAttribute("aria-pressed", String(isActive));
    dateFilterButton.dataset.active = String(isActive);
  }
  const typeFilterButton = document.getElementById("record-type-filter-button");
  if (typeFilterButton) {
    typeFilterButton.textContent =
      selectedTypes.size === 0 ? "タイプ" : `タイプ (${selectedTypes.size})`;
    typeFilterButton.setAttribute(
      "aria-pressed",
      String(selectedTypes.size > 0),
    );
    typeFilterButton.dataset.active = String(selectedTypes.size > 0);
  }
  updateClearAllButton();
}

function closeDialogOnOutsideClick(dialog) {
  dialog.addEventListener("click", (event) => {
    const bounds = dialog.getBoundingClientRect();
    if (
      event.target === dialog &&
      (event.clientX < bounds.left ||
        event.clientX > bounds.right ||
        event.clientY < bounds.top ||
        event.clientY > bounds.bottom)
    ) {
      dialog.close();
    }
  });
}

function initializeRecordDateFilter() {
  const dialog = document.getElementById("record-date-filter-dialog");
  const openButton = document.getElementById("record-date-filter-button");
  if (!dialog || !openButton) return;

  openButton.addEventListener("click", () => dialog.showModal());
  closeDialogOnOutsideClick(dialog);
  document
    .getElementById("close-record-date-filter")
    ?.addEventListener("click", () => dialog.close());

  const formatDate = (date) =>
    [date.getFullYear(), date.getMonth() + 1, date.getDate()]
      .map((part, index) => String(part).padStart(index === 0 ? 4 : 2, "0"))
      .join("-");
  dialog.querySelectorAll("[data-date-range]").forEach((button) => {
    button.addEventListener("click", () => {
      const today = new Date();
      const year = today.getFullYear();
      const month = today.getMonth();
      let start;
      let end;

      switch (button.dataset.dateRange) {
        case "current-month":
          start = new Date(year, month, 1);
          end = new Date(year, month + 1, 0);
          break;
        case "previous-month":
          start = new Date(year, month - 1, 1);
          end = new Date(year, month, 0);
          break;
        case "current-fiscal-year": {
          const fiscalYear = year - Number(month < 3);
          start = new Date(fiscalYear, 3, 1);
          end = new Date(fiscalYear + 1, 2, 31);
          break;
        }
        default:
          return;
      }

      document.getElementById("date-from").value = formatDate(start);
      document.getElementById("date-to").value = formatDate(end);
      filterTable();
    });
  });
}

function initializeRecordTypeFilter() {
  const dialog = document.getElementById("record-type-filter-dialog");
  const options = document.getElementById("record-type-options");
  const openButton = document.getElementById("record-type-filter-button");
  if (!dialog || !options || !openButton) return;

  const table = document.querySelector("table tbody");
  const configuredGroups = Array.from(
    document.querySelectorAll(
      "#configured-record-type-order [data-type-group]",
    ),
    (group) => ({
      name: group.dataset.typeGroup,
      types: Array.from(
        group.querySelectorAll("[data-type]"),
        (element) => element.dataset.type,
      ),
    }),
  );
  const types = new Set();
  configuredGroups.forEach((group) =>
    group.types.forEach((type) => types.add(type)),
  );
  for (const row of table?.getElementsByTagName("tr") || []) {
    const type = row.getElementsByTagName("td")[1]?.textContent.trim();
    if (type) types.add(type);
  }

  const sortedTypes = Array.from(types);
  const assignedTypes = new Set();
  const groups = configuredGroups.map((group) => {
    const groupTypes = group.types.filter((type) => {
      if (!types.has(type) || assignedTypes.has(type)) return false;
      assignedTypes.add(type);
      return true;
    });
    return { ...group, types: groupTypes };
  });
  const ungroupedTypes = sortedTypes.filter((type) => !assignedTypes.has(type));
  if (ungroupedTypes.length > 0) {
    groups.push({ name: "その他", types: ungroupedTypes });
  }

  let typeIndex = 0;
  options.replaceChildren(
    ...groups.flatMap((group) => {
      const heading = document.createElement("label");
      heading.className = "record-type-group-option";

      const groupCheckbox = document.createElement("input");
      groupCheckbox.type = "checkbox";
      groupCheckbox.className = "record-type-group-checkbox";
      groupCheckbox.setAttribute("aria-label", `${group.name}をまとめて選択`);

      const headingText = document.createElement("span");
      headingText.textContent = group.name;
      heading.append(groupCheckbox, headingText);

      const typeCheckboxes = [];
      const typeOptions = group.types.map((type) => {
        const label = document.createElement("label");
        label.className = "record-type-option";

        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.value = type;
        checkbox.id = `record-type-option-${typeIndex++}`;
        checkbox.addEventListener("change", () => {
          updateRecordTypeGroupCheckbox(groupCheckbox, typeCheckboxes);
          filterTable();
        });
        typeCheckboxes.push(checkbox);

        const name = document.createElement("span");
        name.textContent = type;
        label.append(checkbox, name);
        return label;
      });

      groupCheckbox.disabled = typeCheckboxes.length === 0;
      groupCheckbox.addEventListener("change", () => {
        typeCheckboxes.forEach((checkbox) => {
          checkbox.checked = groupCheckbox.checked;
        });
        updateRecordTypeGroupCheckbox(groupCheckbox, typeCheckboxes);
        filterTable();
      });

      return [heading, ...typeOptions];
    }),
  );
  openButton.disabled = sortedTypes.length === 0;

  openButton.addEventListener("click", () => dialog.showModal());
  closeDialogOnOutsideClick(dialog);
  document
    .getElementById("close-record-type-filter")
    ?.addEventListener("click", () => dialog.close());
  document
    .getElementById("clear-record-type-filter")
    ?.addEventListener("click", () => {
      options
        .querySelectorAll(".record-type-option input[type='checkbox']:checked")
        .forEach((checkbox) => {
          checkbox.checked = false;
        });
      options
        .querySelectorAll(".record-type-group-checkbox")
        .forEach((checkbox) => {
          checkbox.checked = false;
          checkbox.indeterminate = false;
        });
      filterTable();
    });
}

function initializeRecordAmountSort() {
  const button = document.getElementById("record-amount-sort");
  const table = button?.closest("table");
  const body = table?.querySelector("tbody");
  const header = button?.closest("th");
  if (!button || !body || !header) return () => {};

  const originalRows = Array.from(body.rows);
  const originalIndex = new Map(originalRows.map((row, index) => [row, index]));
  let sortState = "none";

  const setSortState = (nextSortState) => {
    sortState = nextSortState;
    button.dataset.sortState = sortState;

    if (sortState === "none") {
      body.append(...originalRows);
      updateRecordTableStriping(body);
      header.setAttribute("aria-sort", "none");
      button.setAttribute("aria-label", "金額で降順に並べ替え");
      updateClearAllButton();
      return;
    }

    const direction = sortState === "descending" ? -1 : 1;
    const sortedRows = [...originalRows].sort((rowA, rowB) => {
      const amountA = Number(rowA.cells[2].textContent.replace(/[^\d-]/g, ""));
      const amountB = Number(rowB.cells[2].textContent.replace(/[^\d-]/g, ""));
      return (
        (amountA - amountB) * direction ||
        originalIndex.get(rowA) - originalIndex.get(rowB)
      );
    });
    body.append(...sortedRows);
    updateRecordTableStriping(body);
    header.setAttribute("aria-sort", sortState);
    button.setAttribute(
      "aria-label",
      sortState === "descending"
        ? "金額で降順に並べ替え済み。昇順に並べ替える"
        : "金額で昇順に並べ替え済み。並べ替えを解除する",
    );
    updateClearAllButton();
  };

  button.addEventListener("click", () => {
    setSortState(
      sortState === "none"
        ? "descending"
        : sortState === "descending"
          ? "ascending"
          : "none",
    );
  });

  return () => {
    if (sortState !== "none") setSortState("none");
  };
}

function updateRecordTypeGroupCheckbox(groupCheckbox, typeCheckboxes) {
  const selectedCount = typeCheckboxes.filter(
    (checkbox) => checkbox.checked,
  ).length;
  groupCheckbox.checked =
    typeCheckboxes.length > 0 && selectedCount === typeCheckboxes.length;
  groupCheckbox.indeterminate =
    selectedCount > 0 && selectedCount < typeCheckboxes.length;
}

export function initializeTableFilter() {
  initializeMemoSuggestions();
  initializeRecordDateFilter();
  initializeRecordTypeFilter();
  const clearAmountSort = initializeRecordAmountSort();

  const searchInput = document.getElementById("search-input");
  if (searchInput) {
    searchInput.addEventListener("input", filterTable);
    // Initial filter on page load in case of back/forward navigation
    filterTable();
  }

  document.getElementById("date-from")?.addEventListener("change", filterTable);
  document.getElementById("date-to")?.addEventListener("change", filterTable);

  const clearButton = document.getElementById("clear-search");
  if (clearButton) {
    clearButton.addEventListener("click", () => {
      const input = document.getElementById("search-input");
      if (input) {
        input.value = "";
        filterTable();
      }
    });
  }

  document
    .getElementById("clear-date-filter")
    ?.addEventListener("click", () => {
      const dateFrom = document.getElementById("date-from");
      const dateTo = document.getElementById("date-to");
      if (dateFrom) dateFrom.value = "";
      if (dateTo) dateTo.value = "";
      filterTable();
    });

  document
    .getElementById("clear-record-filters")
    ?.addEventListener("click", () => {
      const searchInput = document.getElementById("search-input");
      const dateFrom = document.getElementById("date-from");
      const dateTo = document.getElementById("date-to");
      if (searchInput) searchInput.value = "";
      if (dateFrom) dateFrom.value = "";
      if (dateTo) dateTo.value = "";
      document
        .querySelectorAll(
          "#record-type-options .record-type-option input[type='checkbox']",
        )
        .forEach((checkbox) => {
          checkbox.checked = false;
        });
      document
        .querySelectorAll("#record-type-options .record-type-group-checkbox")
        .forEach((checkbox) => {
          checkbox.checked = false;
          checkbox.indeterminate = false;
        });
      clearAmountSort();
      filterTable();
    });
}
