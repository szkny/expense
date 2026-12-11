const container = document.getElementById("asset-content");
const ASSET_SUMMARY_CACHE_KEY = "expense:asset-summary:v1";
const ASSET_SUMMARY_CACHE_TTL = 30 * 24 * 60 * 60 * 1000;

function setAssetSummaryStatus(card, status) {
  const indicator = card.querySelector(".asset-summary-sync-indicator");
  if (!indicator) return;

  const labels = {
    loading: "資産サマリ更新中",
    ready: "資産サマリ更新済み",
    error: "資産サマリ更新失敗。保存済みの値を表示中",
  };
  indicator.dataset.status = status;
  indicator.setAttribute("aria-label", labels[status]);
  indicator.title = labels[status];
}

function getAssetSummaryCard(root) {
  const card = root.querySelector('.card[data-card-key="asset-report"]');
  return card?.querySelector("#total-asset-amount") ? card : null;
}

function restoreCachedAssetSummary() {
  if (!container) return false;

  try {
    const cached = JSON.parse(
      localStorage.getItem(ASSET_SUMMARY_CACHE_KEY) || "null",
    );
    const age = Date.now() - cached?.savedAt;
    if (
      !cached ||
      !Number.isFinite(age) ||
      age < 0 ||
      age > ASSET_SUMMARY_CACHE_TTL ||
      typeof cached.html !== "string"
    ) {
      return false;
    }

    const cachedDocument = new DOMParser().parseFromString(
      cached.html,
      "text/html",
    );
    const card = getAssetSummaryCard(cachedDocument);
    if (!card) return false;

    setAssetSummaryStatus(card, "loading");
    container.replaceChildren(card);
    return true;
  } catch {
    return false;
  }
}

function saveAssetSummaryCache(card) {
  try {
    localStorage.setItem(
      ASSET_SUMMARY_CACHE_KEY,
      JSON.stringify({ html: card.outerHTML, savedAt: Date.now() }),
    );
  } catch {
    // Keep rendering when browser storage is unavailable or full.
  }
}

async function loadAssetContent() {
  const hasCachedSummary = restoreCachedAssetSummary();
  try {
    const response = await fetch("/api/asset_management/content");
    if (!response.ok) throw new Error("資産データを取得できませんでした。");

    const html = await response.text();
    const documentFragment = new DOMParser().parseFromString(html, "text/html");
    const content = documentFragment.getElementById("asset-content");
    if (!container || !content)
      throw new Error("資産管理画面を表示できません。");

    const summaryCard = getAssetSummaryCard(content);
    if (summaryCard) {
      setAssetSummaryStatus(summaryCard, "ready");
      saveAssetSummaryCache(summaryCard);
    }
    container.innerHTML = content.innerHTML;
    try {
      await import("./main.js");
    } catch (error) {
      console.error("Failed to initialize the asset management page:", error);
    }
    loadSpreadsheetUrl();
  } catch (error) {
    if (!container) return;
    if (hasCachedSummary) {
      const summaryCard = getAssetSummaryCard(container);
      if (summaryCard) setAssetSummaryStatus(summaryCard, "error");
      return;
    }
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
    container.replaceChildren(card);
  }
}

async function loadSpreadsheetUrl() {
  try {
    const response = await fetch("/api/asset_spreadsheet_url");
    if (!response.ok) return;
    const { url } = await response.json();
    const link = document.getElementById("asset-spreadsheet-link");
    if (link && typeof url === "string" && url) {
      link.href = url;
      link.hidden = false;
    }
  } catch {
    // Spreadsheet navigation is optional for rendering the page.
  }
}

loadAssetContent();
