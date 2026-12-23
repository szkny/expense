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

function filterTable() {
  const inputElement = document.getElementById("search-input");
  const input = inputElement?.value.trim() || "";
  const dateFrom = document.getElementById("date-from")?.value || "";
  const dateTo = document.getElementById("date-to")?.value || "";
  const table = document.querySelector("table tbody");
  if (!table) return;
  const rows = table.getElementsByTagName("tr");
  let total = 0;
  let n_match = 0;

  const headers = Array.from(document.querySelectorAll("thead th")).map(
    (th) => th.textContent,
  );
  const isAssetTable = headers.includes("銘柄");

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
    if ((!input || score > 0) && (isAssetTable || matchesDate)) {
      rows[i].style.display = "";
      if (!isAssetTable) {
        const amountText = cells[2].textContent.replace(/[^\d]/g, "");
        total += parseInt(amountText, 10) || 0;
        n_match += 1;
      }
    } else {
      rows[i].style.display = "none";
    }
  }

  if (!isAssetTable) {
    const totalAmount = document.getElementById("total-amount");
    if (totalAmount) {
      if (input || dateFrom || dateTo) {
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
  const clearDateButton = document.getElementById("clear-date-filter");
  if (clearDateButton) {
    clearDateButton.hidden = !dateFrom && !dateTo;
  }
}

export function initializeTableFilter() {
  initializeMemoSuggestions();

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
}
