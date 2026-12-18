/* 寻物芯 1:1 小程序高保真运行端逻辑（含在线 API 调用与 30 秒内离线备份切换） */

const OFFLINE_BUNDLE_KEY = "xwx_offline_bundle";
const OFFLINE_PUBLISH_QUEUE_KEY = "xwx_offline_publish_queue";
const OFFLINE_MATCH_UPLOAD_HINT = "离线仅支持预置样例排序/列表浏览，上传新图匹配需联网";

const state = {
  offlineMode: false,
  offlineBundle: null,
  syncingDrafts: false,
  currentTab: "search",
  searchPostType: "",
  selectedItemId: null,
  pubSampleImage: null,
  pubImageBase64: null,
  matchSampleImage: null,
  matchImageBase64: null,
  matchLocalFileName: "",
};

const $ = (id) => document.getElementById(id);

function nowClock() {
  const d = new Date();
  return d.toTimeString().slice(0, 8);
}

function addLog(msg, level = "ok") {
  const box = $("telemetry-log");
  const line = document.createElement("div");
  line.className = "log-line";
  const cls = level === "err" ? "log-err" : "log-ok";
  line.innerHTML = `<span class="log-time">[${nowClock()}]</span><span class="${cls}">${escapeHtml(msg)}</span>`;
  box.prepend(line);
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function pulseLayers(layerIds, details = {}) {
  ["L1", "L2", "L3", "L4", "L5"].forEach((id) => {
    const el = $(`layer-${id}`);
    if (el) el.classList.remove("active-hit");
  });
  layerIds.forEach((id) => {
    const el = $(`layer-${id}`);
    if (el) el.classList.add("active-hit");
    if (details[id] && $(`${id}-detail`)) {
      $(`${id}-detail`).textContent = details[id];
    }
  });
}

function statusBadgeClass(status) {
  if (status === "已认领") return "status-claimed";
  if (status === "沟通中") return "status-talking";
  return "status-pending";
}

window.switchTab = function switchTab(tab) {
  state.currentTab = tab;
  document.querySelectorAll(".wx-page").forEach((p) => p.classList.remove("active"));
  document.querySelectorAll(".tab-item").forEach((b) => b.classList.remove("active"));
  $(`page-${tab}`).classList.add("active");
  document.querySelector(`.tab-item[data-tab="${tab}"]`).classList.add("active");

  const titles = {
    search: "寻物芯 · 多维检索",
    publish: "寻物芯 · 带图发布",
    match: "寻物芯 · 相似推荐",
    claim: "寻物芯 · 认领闭环",
  };
  $("wx-page-title").textContent = titles[tab] || "寻物芯";
  pulseLayers(["L1"], { L1: `当前页面：${titles[tab]}（4 页闭环就绪）` });

  if (tab === "search") loadSearchItems();
  if (tab === "claim") renderClaimPage();
}

/* ==================== 离线备份模式（30 秒内切换兜底 + 草稿队列同步） ==================== */
function loadOfflinePublishQueue() {
  try {
    const raw = localStorage.getItem(OFFLINE_PUBLISH_QUEUE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch (_) {
    return [];
  }
}

function saveOfflinePublishQueue(queue) {
  if (!queue || queue.length === 0) {
    localStorage.removeItem(OFFLINE_PUBLISH_QUEUE_KEY);
    return;
  }
  localStorage.setItem(OFFLINE_PUBLISH_QUEUE_KEY, JSON.stringify(queue));
}

async function flushOfflinePublishQueue() {
  if (state.offlineMode || state.syncingDrafts) return { synced: 0, failed: 0 };
  const queue = loadOfflinePublishQueue();
  if (!queue.length) return { synced: 0, failed: 0 };

  state.syncingDrafts = true;
  addLog(`[离线草稿同步] 检测到 ${queue.length} 条本地待同步草稿，开始逐条提交 /api/items...`, "ok");

  const failedDrafts = [];
  const errorMessages = [];
  let successCount = 0;

  try {
    for (const draft of queue) {
      const payload = draft && draft.payload ? draft.payload : null;
      const draftTitle = (payload && payload.title) || "未命名草稿";
      if (!payload) continue;

      try {
        const res = await fetch("/api/items", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (res.ok && data.ok) {
          successCount += 1;
          state.selectedItemId = data.item.id;
          addLog(
            `[离线草稿同步成功] 「${draftTitle}」已入库 [${data.item.id}]，脱敏=${data.item.contact_masked}`,
            "ok"
          );
        } else {
          const reason = (data && data.error) || `HTTP ${res.status}`;
          failedDrafts.push({ ...draft, last_error: reason });
          errorMessages.push(`「${draftTitle}」：${reason}`);
          addLog(`[离线草稿同步失败] 「${draftTitle}」：${reason}（已保留在本地队列）`, "err");
        }
      } catch (err) {
        const reason = err && err.message ? err.message : "网络请求失败";
        failedDrafts.push({ ...draft, last_error: reason });
        errorMessages.push(`「${draftTitle}」：${reason}`);
        addLog(`[离线草稿同步异常] 「${draftTitle}」：${reason}（已保留在本地队列）`, "err");
      }
    }

    saveOfflinePublishQueue(failedDrafts);

    if (successCount > 0) {
      await syncOfflineBundle();
      await loadNotifications();
      await loadSearchItems();
    }

    if (failedDrafts.length === 0) {
      showAlert("pub-alert", `离线草稿队列同步完成：已成功提交 ${successCount} 条记录，本地队列已清空。`, "success");
    } else {
      showAlert(
        "pub-alert",
        `离线草稿同步结果：成功 ${successCount} 条，失败 ${failedDrafts.length} 条（失败项已保留在本地队列）。原因：${errorMessages.join("；")}`,
        "error"
      );
    }
    return { synced: successCount, failed: failedDrafts.length };
  } finally {
    state.syncingDrafts = false;
  }
}

function updateMatchOfflineControls() {
  const btnUpload = $("btn-match-local-upload");
  const fileInput = $("match-file-input");
  const uploadBox = $("match-upload-box");
  const fileNameLabel = $("match-file-name");

  if (state.offlineMode) {
    if (btnUpload) {
      btnUpload.disabled = true;
      btnUpload.classList.add("disabled-chip");
      btnUpload.title = OFFLINE_MATCH_UPLOAD_HINT;
    }
    if (fileInput) fileInput.disabled = true;
    if (uploadBox) {
      uploadBox.classList.add("disabled-box");
      uploadBox.title = OFFLINE_MATCH_UPLOAD_HINT;
    }
    if (fileNameLabel && !state.matchSampleImage) {
      fileNameLabel.textContent = OFFLINE_MATCH_UPLOAD_HINT;
    }
  } else {
    if (btnUpload) {
      btnUpload.disabled = false;
      btnUpload.classList.remove("disabled-chip");
      btnUpload.title = "";
    }
    if (fileInput) fileInput.disabled = false;
    if (uploadBox) {
      uploadBox.classList.remove("disabled-box");
      uploadBox.title = "点击从本地选取图片";
    }
    if (fileNameLabel) {
      if (state.matchSampleImage) {
        fileNameLabel.textContent = `已选样例：${state.matchSampleImage}`;
      } else if (state.matchImageBase64 && state.matchLocalFileName) {
        fileNameLabel.textContent = `本地图片：${state.matchLocalFileName}`;
      } else {
        fileNameLabel.textContent = "支持 JPG / PNG / WEBP 本地图片实时匹配";
      }
    }
  }
}

async function syncOfflineBundle() {
  try {
    const res = await fetch("/api/offline-bundle");
    const data = await res.json();
    if (data.ok) {
      state.offlineBundle = data;
      try { localStorage.setItem(OFFLINE_BUNDLE_KEY, JSON.stringify(data)); } catch (_) {}
    }
  } catch (_) {
    try {
      const cached = localStorage.getItem(OFFLINE_BUNDLE_KEY);
      if (cached) state.offlineBundle = JSON.parse(cached);
    } catch (_) {}
  }
}

async function toggleOfflineMode(forceState = null) {
  const t0 = performance.now();
  state.offlineMode = forceState !== null ? forceState : !state.offlineMode;
  const badge = $("network-badge");
  const label = $("network-label");
  const btn = $("toggle-offline-btn");
  const banner = $("offline-banner");
  const phoneNet = $("phone-net-text");

  updateMatchOfflineControls();

  if (state.offlineMode) {
    badge.className = "status-pill offline";
    label.textContent = "离线备份模式 · 本地缓存接管";
    btn.textContent = "恢复在线云服务";
    banner.classList.remove("hidden");
    phoneNet.textContent = "离线 · 本地库";
    const dt = (performance.now() - t0).toFixed(1);
    const pendingDrafts = loadOfflinePublishQueue().length;
    addLog(`⚡ 模拟断网触发！已在 ${dt}ms 内切换至本地离线备份数据包（待同步发布草稿 ${pendingDrafts} 条）`, "ok");
    pulseLayers(["L1", "L2", "L3"], {
      L1: "已启用离线备份视图：支持列表硬筛、预置样例排序与发布草稿暂存",
      L2: `本地离线缓存接管（共 ${(state.offlineBundle?.items || []).length} 条记录，待同步草稿 ${pendingDrafts} 条）`,
      L3: "离线仅支持预置样例向量排序，上传新图匹配需联网",
    });
    if (state.currentTab === "search") await loadSearchItems();
  } else {
    badge.className = "status-pill online";
    label.textContent = "在线云服务模式 · API 正常";
    btn.textContent = "切换离线备份模式";
    banner.classList.add("hidden");
    phoneNet.textContent = "5G · 100%";
    addLog("已恢复在线云服务模式，实时同步 SQLite 后端与本地存储", "ok");
    await flushOfflinePublishQueue();
    if (state.currentTab === "search") await loadSearchItems();
    if (state.currentTab === "claim") await renderClaimPage();
  }
}

/* ==================== 页面 1：多维检索 ==================== */
async function loadSearchItems() {
  const category = $("filter-category").value;
  const location = $("filter-location").value;
  const dateFrom = $("filter-date").value;
  const keyword = $("filter-keyword").value.trim();
  const postType = state.searchPostType;

  let items = [];
  let elapsed = 0;

  if (state.offlineMode) {
    const t0 = performance.now();
    const pool = (state.offlineBundle && state.offlineBundle.items) || [];
    items = pool.filter((it) => {
      if (postType && it.post_type !== postType) return false;
      if (category !== "全部" && it.category !== category) return false;
      if (location !== "全部" && it.location !== location) return false;
      if (dateFrom && it.event_date < dateFrom) return false;
      if (keyword && !(`${it.title} ${it.description} ${it.location}`.includes(keyword))) return false;
      return true;
    });
    elapsed = +(performance.now() - t0).toFixed(2);
    addLog(`[离线模式] 本地三维硬筛完成：类别=${category} 地点=${location} 命中 ${items.length} 条 (${elapsed}ms)`);
  } else {
    const params = new URLSearchParams();
    if (postType) params.set("post_type", postType);
    if (category !== "全部") params.set("category", category);
    if (location !== "全部") params.set("location", location);
    if (dateFrom) params.set("date_from", dateFrom);
    if (keyword) params.set("keyword", keyword);

    const res = await fetch(`/api/items?${params.toString()}`);
    const data = await res.json();
    items = data.items || [];
    elapsed = data.elapsed_ms || 0;
    addLog(`GET /api/items 三维索引查询命中 ${items.length} 条记录 (${elapsed}ms)`);
  }

  $("last-latency").textContent = `耗时 ${elapsed} ms`;
  $("search-count-text").textContent = `共检索到 ${items.length} 条记录`;
  if (!postType && category === "全部" && location === "全部" && !dateFrom && !keyword) {
    $("metric-total-items").textContent = `库内 ${items.length} 件`;
  }
  pulseLayers(["L1", "L2"], {
    L1: `多维检索页 · 当前筛选命中 ${items.length} 条`,
    L2: `SQLite 三维复合索引 (类别/地点/日期) 耗时 ${elapsed}ms`,
  });

  renderItemList($("search-results-list"), items, false);
}

function renderItemList(container, items, showSim) {
  container.innerHTML = "";
  if (!items.length) {
    container.innerHTML = `
      <div class="empty-card">
        <div class="empty-icon">🔎</div>
        <div class="empty-title">暂无匹配的校园失物记录</div>
        <div class="empty-desc">已触发空数据兜底保护：可放宽时间/地点条件，或前往「相似推荐」用图片查找。</div>
        <button class="btn-primary-sm" type="button" onclick="resetSearchFilters()">一键重置筛选条件</button>
      </div>
    `;
    return;
  }

  items.forEach((it) => {
    const card = document.createElement("div");
    card.className = "item-card";
    card.dataset.itemId = it.id;

    const simHtml = showSim
      ? `
        <div class="sim-box">
          <div class="sim-main">
            <span>综合相似度排序得分</span>
            <span>${it.similarity_pct}%</span>
          </div>
          <div class="sim-bars">
            <div>
              <div>颜色直方图 ${it.color_score_pct}%</div>
              <div class="bar-track"><div class="bar-fill" style="width:${it.color_score_pct}%"></div></div>
            </div>
            <div>
              <div>视觉结构 ${it.visual_score_pct}%</div>
              <div class="bar-track"><div class="bar-fill visual" style="width:${it.visual_score_pct}%"></div></div>
            </div>
          </div>
        </div>
      `
      : "";

    card.innerHTML = `
      <img src="${escapeHtml(it.image_url)}" alt="${escapeHtml(it.title)}" />
      <div class="item-body">
        <div>
          <div class="item-top">
            <div class="item-title">${escapeHtml(it.title)}</div>
            <span class="badge ${statusBadgeClass(it.status)}">${escapeHtml(it.status)}</span>
          </div>
          <div class="item-meta">
            <span class="badge ${it.post_type}">${it.post_type === "found" ? "拾获" : "寻物"}</span>
            <span class="mini-tag">${escapeHtml(it.category)}</span>
            <span class="mini-tag">📍 ${escapeHtml(it.location)}</span>
            <span class="mini-tag">${escapeHtml(it.event_date)}</span>
          </div>
        </div>
        ${simHtml}
        <div class="item-bottom">
          <span>${escapeHtml(it.publisher_name)} · ${escapeHtml(it.contact_masked)}</span>
          <span style="color:var(--teal);font-weight:600;">查看认领 ›</span>
        </div>
      </div>
    `;
    card.addEventListener("click", () => openClaimDetail(it.id));
    container.appendChild(card);
  });
}

window.resetSearchFilters = function () {
  $("filter-category").value = "全部";
  $("filter-location").value = "全部";
  $("filter-date").value = "";
  $("filter-keyword").value = "";
  state.searchPostType = "";
  document.querySelectorAll("#search-type-tabs .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.type === "");
  });
  loadSearchItems();
};

/* ==================== 页面 2：带图发布 ==================== */
function showAlert(id, msg, type = "error") {
  const el = $(id);
  el.textContent = msg;
  el.className = `alert-box ${type}`;
  el.classList.remove("hidden");
}

function hideAlert(id) {
  $(id).classList.add("hidden");
}

function selectPublishSample(filename) {
  state.pubSampleImage = filename;
  state.pubImageBase64 = null;
  $("pub-preview-img").src = `/uploads/${filename}`;
  $("pub-preview-img").classList.remove("hidden");
  $("pub-upload-placeholder").classList.add("hidden");
  hideAlert("pub-alert");
}

async function handlePublishSubmit(e) {
  e.preventDefault();
  hideAlert("pub-alert");

  const postType = document.querySelector('input[name="post_type"]:checked').value;
  const title = $("pub-title").value.trim();
  const category = $("pub-category").value;
  const location = $("pub-location").value;
  const eventDate = $("pub-date").value;
  const publisherName = $("pub-name").value.trim();
  const contact = $("pub-contact").value.trim();
  const description = $("pub-desc").value.trim();

  if (!state.pubImageBase64 && !state.pubSampleImage) {
    showAlert("pub-alert", "校验拦截：请先上传或载入一张物品实物照片！");
    addLog("L1 前端异常输入拦截：未上传图片，阻止无效提交", "err");
    return;
  }
  if (title.length < 2 || title.length > 40) {
    showAlert("pub-alert", "校验拦截：物品标题长度需在 2 至 40 个字符之间！");
    addLog("L1 前端异常输入拦截：物品标题长度不合法", "err");
    return;
  }
  if (!/^\d{4}-\d{2}-\d{2}$/.test(eventDate)) {
    showAlert("pub-alert", "校验拦截：请选择合法的发现/遗失日期（YYYY-MM-DD）！");
    addLog("L1 前端异常输入拦截：日期格式无效", "err");
    return;
  }
  if (!contact) {
    showAlert("pub-alert", "校验拦截：请填写联系方式（系统将自动脱敏展示）！");
    addLog("L1 前端异常输入拦截：联系方式缺失", "err");
    return;
  }
  if (description.length < 4) {
    showAlert("pub-alert", "校验拦截：请补充至少 4 个字的物品特征描述！");
    addLog("L1 前端异常输入拦截：特征描述不足 4 字", "err");
    return;
  }

  if (state.offlineMode) {
    const queue = loadOfflinePublishQueue();
    queue.push({
      draft_id: `DRAFT-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      queued_at: nowClock(),
      payload: {
        post_type: postType,
        title,
        category,
        location,
        event_date: eventDate,
        publisher_name: publisherName,
        contact,
        description,
        image_base64: state.pubImageBase64,
        sample_image: state.pubSampleImage,
      },
    });
    try {
      saveOfflinePublishQueue(queue);
      showAlert(
        "pub-alert",
        `当前为离线备份模式：记录「${title}」已存入本地草稿队列（待同步 ${queue.length} 条），切回在线模式后将自动逐条提交。`,
        "success"
      );
      addLog(`[离线模式] 发布草稿已写入 localStorage 队列，当前待同步 ${queue.length} 条`, "ok");
    } catch (err) {
      showAlert(
        "pub-alert",
        "离线暂存失败：图片数据超出浏览器本地存储上限，请换较小图片或恢复在线后发布。",
        "error"
      );
      addLog(`[离线模式] 草稿写入 localStorage 失败：${err && err.message ? err.message : "容量超限"}`, "err");
    }
    return;
  }

  const res = await fetch("/api/items", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      post_type: postType,
      title,
      category,
      location,
      event_date: eventDate,
      publisher_name: publisherName,
      contact,
      description,
      image_base64: state.pubImageBase64,
      sample_image: state.pubSampleImage,
    }),
  });
  const data = await res.json();
  if (!data.ok) {
    showAlert("pub-alert", `服务端校验拦截：${data.error}`);
    addLog(`POST /api/items 异常拦截：${data.error}`, "err");
    return;
  }

  $("last-latency").textContent = `耗时 ${data.elapsed_ms} ms`;
  showAlert("pub-alert", `发布成功！编号 ${data.item.id}，联系方式已脱敏为 ${data.item.contact_masked}，256 维图像特征已入库。`, "success");
  addLog(`POST /api/items 同事务入库成功 [${data.item.id}]，脱敏=${data.item.contact_masked} (${data.elapsed_ms}ms)`);
  pulseLayers(["L1", "L2", "L3", "L5"], {
    L1: `发布成功：${data.item.title}`,
    L2: `图片落盘 + SQLite 事务提交成功 (${data.item.id})`,
    L3: "已自动提取 128D HSV 颜色 + 128D 视觉梯度特征向量",
    L5: `已触发订阅消息：${data.notification.summary}`,
  });

  await syncOfflineBundle();
  await loadNotifications();
  state.selectedItemId = data.item.id;
}

/* ==================== 页面 3：相似图片匹配 ==================== */
function selectMatchSample(filename) {
  state.matchSampleImage = filename;
  state.matchImageBase64 = null;
  state.matchLocalFileName = "";
  $("match-query-img").src = `/uploads/${filename}`;
  $("match-query-img").classList.remove("hidden");
  $("match-thumb-empty").classList.add("hidden");
  if ($("match-file-name")) $("match-file-name").textContent = `已选样例：${filename}`;
  hideAlert("match-alert");
}

function handleMatchLocalFile(file) {
  if (state.offlineMode) {
    showAlert("match-alert", OFFLINE_MATCH_UPLOAD_HINT, "error");
    addLog(`[离线限制] ${OFFLINE_MATCH_UPLOAD_HINT}`, "err");
    return;
  }
  if (!file) return;
  if (!/^image\/(png|jpeg|webp)$/i.test(file.type)) {
    showAlert("match-alert", "仅支持 JPG / PNG / WEBP 格式的本地图片！");
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    state.matchImageBase64 = reader.result;
    state.matchSampleImage = null;
    state.matchLocalFileName = file.name;
    $("match-query-img").src = reader.result;
    $("match-query-img").classList.remove("hidden");
    $("match-thumb-empty").classList.add("hidden");
    if ($("match-file-name")) $("match-file-name").textContent = `本地图片：${file.name}`;
    hideAlert("match-alert");
    addLog(`L1 相似推荐已加载本地图片：${file.name} (${Math.round(file.size / 1024)} KB)`);
  };
  reader.readAsDataURL(file);
}

function cosineSimJs(a, b) {
  let dot = 0, na = 0, nb = 0;
  for (let i = 0; i < a.length; i++) {
    dot += a[i] * b[i];
    na += a[i] * a[i];
    nb += b[i] * b[i];
  }
  const denom = Math.sqrt(na) * Math.sqrt(nb);
  return denom > 1e-8 ? Math.max(0, Math.min(1, dot / denom)) : 0;
}

async function runSimilarityMatch() {
  hideAlert("match-alert");
  if (state.offlineMode) {
    if (state.matchImageBase64 || !state.matchSampleImage) {
      showAlert("match-alert", OFFLINE_MATCH_UPLOAD_HINT, "error");
      addLog(`[离线限制] ${OFFLINE_MATCH_UPLOAD_HINT}`, "err");
      return;
    }
    const queryFeat =
      state.offlineBundle &&
      state.offlineBundle.query_samples &&
      state.offlineBundle.query_samples[state.matchSampleImage];
    if (!queryFeat) {
      showAlert("match-alert", "离线缓存尚未同步预置样例特征向量，请先在联网状态下初始化后再试。", "error");
      addLog("[离线限制] 缺少预置样例离线特征缓存，已拒绝执行未校验排序", "err");
      return;
    }

    const category = $("match-category").value;
    const location = $("match-location").value;
    const t0 = performance.now();
    const pool = ((state.offlineBundle && state.offlineBundle.items) || []).filter((it) => {
      if (category !== "全部" && it.category !== category) return false;
      if (location !== "全部" && it.location !== location) return false;
      return true;
    });
    const ranked = pool
      .filter((it) => Boolean(it.features))
      .map((it) => {
        const cSim = cosineSimJs(queryFeat.color_vec, it.features.color_vec);
        const vSim = cosineSimJs(queryFeat.visual_vec, it.features.visual_vec);
        const total = 0.55 * cSim + 0.45 * vSim;
        return {
          ...it,
          similarity: total,
          similarity_pct: +(total * 100).toFixed(1),
          color_score_pct: +(cSim * 100).toFixed(1),
          visual_score_pct: +(vSim * 100).toFixed(1),
        };
      })
      .sort((a, b) => b.similarity - a.similarity);

    const elapsed = +(performance.now() - t0).toFixed(2);
    $("last-latency").textContent = `耗时 ${elapsed} ms`;
    $("match-summary").textContent = `[离线预置样例排序] 硬筛候选 ${ranked.length} 件，Top1 相似度 ${ranked[0]?.similarity_pct ?? 0}%`;
    $("match-summary").classList.remove("hidden");
    renderItemList($("match-results-list"), ranked, true);
    addLog(`[离线模式] 预置样例 (${state.matchSampleImage}) 余弦排序完成，候选 ${ranked.length} 件 (${elapsed}ms)`);
    return;
  }

  if (!state.matchSampleImage && !state.matchImageBase64) {
    showAlert("match-alert", "请先选择一张待匹配的校园失物照片！");
    addLog("L3 匹配拦截：未提供查询图片", "err");
    return;
  }

  const category = $("match-category").value;
  const location = $("match-location").value;

  const res = await fetch("/api/match", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      category,
      location,
      sample_image: state.matchSampleImage,
      image_base64: state.matchImageBase64,
    }),
  });
  const data = await res.json();
  if (!data.ok) {
    showAlert("match-alert", data.error);
    addLog(`POST /api/match 失败：${data.error}`, "err");
    return;
  }

  $("last-latency").textContent = `耗时 ${data.elapsed_ms} ms`;
  const top1 = data.results[0];
  $("match-summary").textContent =
    `硬筛候选 ${data.filtered_count} 件 · 双通道(256D)排序耗时 ${data.elapsed_ms}ms` +
    (top1 ? ` · Top1 匹配度 ${top1.similarity_pct}%` : "");
  $("match-summary").classList.remove("hidden");

  renderItemList($("match-results-list"), data.results, true);
  addLog(`POST /api/match 完成：硬筛 ${data.filtered_count} 件，Top1=${top1 ? top1.title + "(" + top1.similarity_pct + "%)" : "无"} (${data.elapsed_ms}ms)`);
  pulseLayers(["L1", "L2", "L3"], {
    L1: "相似推荐页 · 按综合相似度降序展示候选列表",
    L2: `先硬筛缩小范围：类别=${category} 地点=${location} -> ${data.filtered_count} 件`,
    L3: `256 维双通道余弦相似度排序完成，耗时 ${data.elapsed_ms}ms`,
  });
}

/* ==================== 页面 4：线上认领与留言闭环 ==================== */
async function openClaimDetail(itemId) {
  state.selectedItemId = itemId;
  switchTab("claim");
}

async function renderClaimPage() {
  hideAlert("claim-status-alert");
  if (!state.selectedItemId) {
    $("claim-empty-hint").classList.remove("hidden");
    $("claim-content").classList.add("hidden");
    return;
  }

  let item = null;
  if (state.offlineMode) {
    item = ((state.offlineBundle && state.offlineBundle.items) || []).find((x) => x.id === state.selectedItemId);
    if (item && !item.messages) item.messages = [];
  } else {
    const res = await fetch(`/api/items/${state.selectedItemId}`);
    const data = await res.json();
    if (data.ok) item = data.item;
  }

  if (!item) {
    $("claim-empty-hint").classList.remove("hidden");
    $("claim-content").classList.add("hidden");
    return;
  }

  $("claim-empty-hint").classList.add("hidden");
  $("claim-content").classList.remove("hidden");

  $("claim-img").src = item.image_url;
  $("claim-type-badge").className = `badge ${item.post_type}`;
  $("claim-type-badge").textContent = item.post_type === "found" ? "拾获招领" : "失主寻物";
  $("claim-status-badge").className = `badge ${statusBadgeClass(item.status)}`;
  $("claim-status-badge").textContent = item.status;

  $("claim-title").textContent = item.title;
  $("claim-id-tag").textContent = item.id;
  $("claim-meta-tags").innerHTML = `
    <span class="mini-tag">${escapeHtml(item.category)}</span>
    <span class="mini-tag">📍 ${escapeHtml(item.location)}</span>
    <span class="mini-tag">📅 ${escapeHtml(item.event_date)}</span>
  `;
  $("claim-desc").textContent = item.description;
  $("claim-publisher").textContent = item.publisher_name;
  $("claim-contact").textContent = item.contact_masked;

  // 状态机步骤条
  const order = { 待认领: 1, 沟通中: 2, 已认领: 3 };
  const curIdx = order[item.status] || 1;
  document.querySelectorAll("#claim-stepper .step").forEach((el) => {
    const s = el.dataset.step;
    el.classList.toggle("done", order[s] <= curIdx);
  });

  // 留言列表
  const list = $("claim-msg-list");
  list.innerHTML = "";
  const msgs = item.messages || [];
  if (!msgs.length) {
    list.innerHTML = `<div style="font-size:12px;color:var(--muted);padding:6px 0;">暂无核验留言，发送首条留言将自动推进至「沟通中」。</div>`;
  } else {
    msgs.forEach((m) => {
      const div = document.createElement("div");
      div.className = "msg-bubble";
      div.innerHTML = `
        <div class="msg-meta">
          <strong>${escapeHtml(m.sender_role)} · ${escapeHtml(m.sender_name)}</strong>
          <span>${escapeHtml(m.created_at)}</span>
        </div>
        <div>${escapeHtml(m.content)}</div>
      `;
      list.appendChild(div);
    });
    list.scrollTop = list.scrollHeight;
  }
}

async function sendClaimMessage() {
  hideAlert("claim-status-alert");
  const content = $("claim-msg-input").value.trim();
  if (content.length < 2) {
    showAlert("claim-status-alert", "留言内容至少需要 2 个字符！");
    return;
  }
  if (state.offlineMode) {
    showAlert("claim-status-alert", "离线模式暂不支持发送核验留言与推送通知，请恢复在线后操作。", "error");
    addLog("[离线限制] 已拦截离线留言：离线模式不支持发送核验留言，需联网提交", "err");
    return;
  }

  const res = await fetch(`/api/items/${state.selectedItemId}/messages`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ sender_role: "失主", sender_name: "李同学", content, auto_advance: true }),
  });
  const data = await res.json();
  if (!data.ok) {
    showAlert("claim-status-alert", data.error);
    addLog(`留言失败：${data.error}`, "err");
    return;
  }

  $("claim-msg-input").value = "";
  addLog(`POST /api/items/${state.selectedItemId}/messages 留言入库，状态=${data.item.status}，已推送订阅消息`);
  pulseLayers(["L1", "L4", "L5"], {
    L1: "认领页 · 新增线上核验留言",
    L4: `状态流转：当前处于「${data.item.status}」`,
    L5: data.notification.summary,
  });
  await renderClaimPage();
  await loadNotifications();
  await syncOfflineBundle();
}

async function changeClaimStatus(targetStatus) {
  hideAlert("claim-status-alert");
  if (state.offlineMode) {
    showAlert(
      "claim-status-alert",
      `离线模式暂不支持变更为「${targetStatus}」，认领状态流转与核销需恢复在线后执行。`,
      "error"
    );
    addLog(`[离线限制] 已拦截离线状态变更（目标：${targetStatus}）：状态流转需联网同步服务端`, "err");
    return;
  }

  const res = await fetch(`/api/items/${state.selectedItemId}/status`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status: targetStatus, operator_name: "林同学", auto_delete: true }),
  });
  const data = await res.json();
  if (!data.ok) {
    showAlert("claim-status-alert", `状态机保护拦截：${data.error}`);
    addLog(`L4 状态机约束拦截：${data.error}`, "err");
    pulseLayers(["L4"], { L4: `拦截非法/重复流转：${data.error}` });
    return;
  }

  if (data.deleted) {
    addLog(`POST /api/items/${state.selectedItemId}/status -> 已认领，系统已自动删除记录 [${data.item.id}]`);
    pulseLayers(["L2", "L4", "L5"], {
      L2: `已认领自动清理：记录 [${data.item.id}] 及关联留言已从数据库删除`,
      L4: `闭环完成：《${data.item.title}》已认领并自动清理`,
      L5: data.notification.summary,
    });
    state.selectedItemId = null;
    await loadNotifications();
    await syncOfflineBundle();
    // 在认领页展示已自动删除的闭环完成提示
    $("claim-content").classList.add("hidden");
    $("claim-empty-hint").classList.remove("hidden");
    $("claim-empty-hint").innerHTML = `
      <div class="empty-icon">✅</div>
      <div class="empty-title">「${escapeHtml(data.item.title)}」已确认认领并自动删除</div>
      <div class="empty-desc">记录及关联留言已自动清理，L5 订阅通知流水已保留归档记录。</div>
      <button class="btn-primary-sm" type="button" onclick="switchTab('search')">返回检索列表</button>
    `;
    // 同步刷新右上角库内件数
    const listRes = await fetch("/api/items");
    const listData = await listRes.json();
    if (listData.ok) $("metric-total-items").textContent = `库内 ${listData.count} 件`;
    return;
  }

  showAlert(
    "claim-status-alert",
    `状态已成功更新为「${data.item.status}」` + (data.item.status_locked ? "，终态已锁定（闭环完成）！" : "！"),
    "success"
  );
  addLog(`POST /api/items/${state.selectedItemId}/status -> ${data.item.status} (locked=${data.item.status_locked})`);
  pulseLayers(["L4", "L5"], {
    L4: `状态回写成功：${data.item.status}（locked=${data.item.status_locked}）`,
    L5: data.notification.summary,
  });
  await renderClaimPage();
  await loadNotifications();
  await syncOfflineBundle();
}

async function loadNotifications() {
  if (state.offlineMode) {
    renderNotifications((state.offlineBundle && state.offlineBundle.notifications) || []);
    return;
  }
  const res = await fetch("/api/notifications");
  const data = await res.json();
  if (data.ok) renderNotifications(data.notifications || []);
}

function renderNotifications(list) {
  const box = $("notif-feed");
  box.innerHTML = "";
  list.forEach((n) => {
    const div = document.createElement("div");
    div.className = "notif-item";
    div.innerHTML = `
      <div class="notif-top">
        <strong>${escapeHtml(n.event_type)} · ${escapeHtml(n.recipient_role)}</strong>
        <span>${escapeHtml(n.created_at)}</span>
      </div>
      <div class="notif-body">${escapeHtml(n.summary)}</div>
    `;
    box.appendChild(div);
  });
}

/* ==================== 视频录屏字幕辅助接口 ==================== */
window.setVideoCaption = function (badge, text) {
  const bar = $("video-caption-bar");
  if (!text) {
    bar.classList.add("hidden");
    return;
  }
  $("caption-step-badge").textContent = badge;
  $("caption-text").textContent = text;
  bar.classList.remove("hidden");
};

/* ==================== 初始化绑定 ==================== */
document.addEventListener("DOMContentLoaded", async () => {
  document.querySelectorAll(".tab-item").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.querySelectorAll("#search-type-tabs .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.searchPostType = btn.dataset.type;
      document.querySelectorAll("#search-type-tabs .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      loadSearchItems();
    });
  });

  $("btn-do-search").addEventListener("click", loadSearchItems);
  $("filter-category").addEventListener("change", loadSearchItems);
  $("filter-location").addEventListener("change", loadSearchItems);
  $("filter-date").addEventListener("change", loadSearchItems);
  $("btn-reset-filter").addEventListener("click", window.resetSearchFilters);
  $("toggle-offline-btn").addEventListener("click", () => toggleOfflineMode());

  $("pub-upload-box").addEventListener("click", () => $("pub-file-input").click());
  $("pub-file-input").addEventListener("change", (ev) => {
    const f = ev.target.files[0];
    if (!f) return;
    const reader = new FileReader();
    reader.onload = () => {
      state.pubImageBase64 = reader.result;
      state.pubSampleImage = null;
      $("pub-preview-img").src = reader.result;
      $("pub-preview-img").classList.remove("hidden");
      $("pub-upload-placeholder").classList.add("hidden");
    };
    reader.readAsDataURL(f);
  });

  document.querySelectorAll("[data-pub-sample]").forEach((btn) => {
    btn.addEventListener("click", () => selectPublishSample(btn.dataset.pubSample));
  });
  $("publish-form").addEventListener("submit", handlePublishSubmit);

  $("match-upload-box").addEventListener("click", () => {
    if (state.offlineMode) {
      showAlert("match-alert", OFFLINE_MATCH_UPLOAD_HINT, "error");
      addLog(`[离线限制] ${OFFLINE_MATCH_UPLOAD_HINT}`, "err");
      return;
    }
    $("match-file-input").click();
  });
  $("btn-match-local-upload").addEventListener("click", () => {
    if (state.offlineMode) {
      showAlert("match-alert", OFFLINE_MATCH_UPLOAD_HINT, "error");
      addLog(`[离线限制] ${OFFLINE_MATCH_UPLOAD_HINT}`, "err");
      return;
    }
    $("match-file-input").click();
  });
  $("match-file-input").addEventListener("change", (ev) => {
    handleMatchLocalFile(ev.target.files[0]);
    ev.target.value = "";
  });
  document.querySelectorAll("[data-match-sample]").forEach((btn) => {
    btn.addEventListener("click", () => selectMatchSample(btn.dataset.matchSample));
  });
  $("btn-run-match").addEventListener("click", runSimilarityMatch);

  $("btn-go-search").addEventListener("click", () => switchTab("search"));
  $("btn-send-msg").addEventListener("click", sendClaimMessage);
  $("btn-mark-talking").addEventListener("click", () => changeClaimStatus("沟通中"));
  $("btn-mark-claimed").addEventListener("click", () => changeClaimStatus("已认领"));

  addLog("寻物芯系统初始化完成，正在连接五层技术链路...");
  await syncOfflineBundle();
  await flushOfflinePublishQueue();
  await loadSearchItems();
  await loadNotifications();
});
