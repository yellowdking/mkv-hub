const state = {
  data: null,
  selectedGroupKey: null,
  selectedVideoId: null,
  pollTimer: null,
  authMode: null,
  makemkvUnlockClicks: 0,
  makemkvUnlockTimer: null,
  reorderingTrack: false,
};

const fsState = {
  mode: "folder",
  browseKind: "media",
  targetInputId: null,
  currentPath: "",
  parentPath: null,
  selectedPaths: new Set(),
};

const FS_TITLES = {
  folder: "选择目录",
  files: "添加字幕",
  output_dir: "选择目录",
};

const SOURCE_KIND_LABELS = {
  bdmv: "BDMV",
  iso: "ISO",
  folder: "剧集",
  video: "视频",
};

const TYPE_LABELS = {
  video: "视频",
  audio: "音频",
  subtitle: "字幕",
};

const SOURCE_LABELS = {
  embedded: "内封",
  external: "外挂",
};

const SOURCE_ICONS = {
  bdmv: '<svg class="ui-icon source-kind-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><circle cx="12" cy="12" r="3"></circle></svg>',
  iso: '<svg class="ui-icon source-kind-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><circle cx="12" cy="12" r="3"></circle></svg>',
  folder: '<svg class="ui-icon source-kind-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path></svg>',
  video: '<svg class="ui-icon source-kind-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="4" width="20" height="16" rx="2"></rect><polygon points="10 9 15 12 10 15 10 9" fill="currentColor" stroke="none"></polygon></svg>',
};

const FOLDER_ENTRY_ICON =
  '<svg class="ui-icon fs-entry-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path></svg>';

const SUB_EXTS = new Set([".ass", ".ssa", ".srt", ".vtt", ".sup", ".idx", ".sub"]);

const PREF_PREFIX = "mkvhub.";
const DEFAULT_SIDEBAR_WIDTH = 260;
const MIN_SIDEBAR_WIDTH = 180;
const MAX_SIDEBAR_WIDTH = 560;
const DEFAULT_EPISODE_RATIO = 42;
const MIN_EPISODE_RATIO = 18;
const MAX_EPISODE_RATIO = 78;
const MIN_SECTION_HEIGHT = 80;
const MAX_SECTION_HEIGHT = 640;

function $(id) {
  return document.getElementById(id);
}

function readPref(key, fallback = null) {
  try {
    const val = window.localStorage.getItem(PREF_PREFIX + key);
    return val === null ? fallback : val;
  } catch {
    return fallback;
  }
}

function writePref(key, val) {
  try {
    window.localStorage.setItem(PREF_PREFIX + key, String(val));
  } catch {
    // ignore storage quota or privacy restrictions
  }
}

function removePref(key) {
  try {
    window.localStorage.removeItem(PREF_PREFIX + key);
  } catch {
    // ignore storage restrictions
  }
}

function clamp(num, min, max) {
  return Math.max(min, Math.min(max, num));
}

function showToast(msg, kind = "error") {
  const el = $("toast");
  if (!msg) {
    el.classList.remove("ok");
    el.classList.add("hidden");
    return;
  }
  el.textContent = msg;
  el.classList.toggle("ok", kind === "ok");
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => {
    el.classList.remove("ok");
    el.classList.add("hidden");
  }, 3500);
}

function formatBytes(bytes) {
  const num = Number(bytes || 0);
  if (!Number.isFinite(num) || num <= 0) return "";
  const gb = num / (1024 * 1024 * 1024);
  if (gb >= 1) return `${gb.toFixed(1)} GB`;
  const mb = num / (1024 * 1024);
  if (mb >= 1) return `${mb.toFixed(1)} MB`;
  const kb = num / 1024;
  return `${Math.max(1, Math.round(kb))} KB`;
}

function formatDuration(seconds) {
  const sec = Math.round(Number(seconds || 0));
  if (!Number.isFinite(sec) || sec <= 0) return "";
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(h)}:${pad(m)}:${pad(s)}`;
}

function normPath(p) {
  return String(p || "")
    .replace(/\\/g, "/")
    .replace(/\/+$/, "")
    .toLowerCase();
}

function inferSubFormat(track) {
  if (track.codec_label) return track.codec_label;
  const m = /\.([a-z0-9]+)$/i.exec(track.filename || "");
  if (!m) return "";
  const ext = m[1].toUpperCase();
  if (ext === "SUP") return "PGS";
  return ext;
}

async function api(url, method = "GET", body = null) {
  const opts = { method, headers: {} };
  if (body !== null) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const resp = await fetch(url, opts);
  const payload = await resp.json().catch(() => ({}));
  if (resp.status === 401 && payload.auth_required) {
    renderAuthModal({
      auth_required: true,
      authenticated: false,
      setup_pending: false,
    });
  }
  if (!resp.ok && resp.status !== 409) {
    throw new Error(payload.error || "操作失败");
  }
  return { status: resp.status, data: payload };
}

function switchTab(tabName) {
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${tabName}`);
  });
}

function syncLeftSplitterVisibility() {
  const epSection = $("episode-section");
  const splitterLeft = $("splitter-left");
  if (!epSection || !splitterLeft) return;
  const visible =
    !epSection.classList.contains("hidden") &&
    !epSection.classList.contains("collapsed");
  splitterLeft.classList.toggle("hidden", !visible);
}

function setSidebarCollapsed(collapsed, persist = true) {
  const split = $("workbench-split");
  const expandBtn = $("btn-expand-sidebar");
  if (split) {
    split.classList.toggle("sidebar-collapsed", Boolean(collapsed));
  }
  if (expandBtn) {
    expandBtn.classList.toggle("hidden", !collapsed);
  }
  if (persist) {
    writePref("sidebarCollapsed", collapsed ? "1" : "0");
  }
}

function setCollapsibleState(headEl, collapsed, persist = true) {
  const targetId = headEl.dataset.collapseTarget;
  const key = headEl.dataset.collapseKey;
  const targetEl = targetId ? $(targetId) : null;
  if (!targetEl) return;
  targetEl.classList.toggle("collapsed", Boolean(collapsed));
  const chev = headEl.querySelector(".chevron");
  if (chev) {
    chev.textContent = collapsed ? "▸" : "▾";
  }
  if (key === "episodes") {
    syncLeftSplitterVisibility();
  }
  if (persist && key) {
    writePref(`collapse.${key}`, collapsed ? "1" : "0");
  }
}

function initLayoutAndSplitters() {
  const sourcePane = $("source-pane");
  const savedWidth = Number(readPref("sidebarWidth", DEFAULT_SIDEBAR_WIDTH));
  const initWidth = Number.isFinite(savedWidth)
    ? clamp(Math.round(savedWidth), MIN_SIDEBAR_WIDTH, MAX_SIDEBAR_WIDTH)
    : DEFAULT_SIDEBAR_WIDTH;
  if (sourcePane) {
    sourcePane.style.setProperty("--sidebar-w", `${initWidth}px`);
  }

  const savedRatio = Number(readPref("episodeRatio", DEFAULT_EPISODE_RATIO));
  const initRatio = Number.isFinite(savedRatio)
    ? clamp(Math.round(savedRatio), MIN_EPISODE_RATIO, MAX_EPISODE_RATIO)
    : DEFAULT_EPISODE_RATIO;
  if (sourcePane) {
    sourcePane.style.setProperty("--ep-ratio", `${initRatio}%`);
  }

  const sidebarCollapsed = readPref("sidebarCollapsed", "0") === "1";
  setSidebarCollapsed(sidebarCollapsed, false);

  document.querySelectorAll(".collapsible-head").forEach((headEl) => {
    const key = headEl.dataset.collapseKey;
    const isCollapsed = key ? readPref(`collapse.${key}`, "0") === "1" : false;
    setCollapsibleState(headEl, isCollapsed, false);
    headEl.addEventListener("click", (e) => {
      if (e.target.closest("button, select, input, a")) return;
      const targetEl = $(headEl.dataset.collapseTarget);
      if (!targetEl) return;
      const nextCollapsed = !targetEl.classList.contains("collapsed");
      setCollapsibleState(headEl, nextCollapsed, true);
    });
  });

  $("btn-collapse-sidebar")?.addEventListener("click", () => {
    setSidebarCollapsed(true, true);
  });
  $("btn-expand-sidebar")?.addEventListener("click", () => {
    setSidebarCollapsed(false, true);
  });

  // 1) Main horizontal splitter (.source-pane <-> .inspector-pane)
  const splitterMain = $("splitter-main");
  if (splitterMain && sourcePane) {
    splitterMain.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      splitterMain.setPointerCapture(e.pointerId);
      splitterMain.classList.add("active");
      document.body.classList.add("resizing-col");
      const startX = e.clientX;
      const startWidth = sourcePane.getBoundingClientRect().width;
      let currentWidth = startWidth;

      const onMove = (ev) => {
        currentWidth = clamp(
          Math.round(startWidth + (ev.clientX - startX)),
          MIN_SIDEBAR_WIDTH,
          MAX_SIDEBAR_WIDTH
        );
        sourcePane.style.setProperty("--sidebar-w", `${currentWidth}px`);
      };
      const onEnd = () => {
        splitterMain.classList.remove("active");
        document.body.classList.remove("resizing-col");
        splitterMain.removeEventListener("pointermove", onMove);
        splitterMain.removeEventListener("pointerup", onEnd);
        splitterMain.removeEventListener("pointercancel", onEnd);
        writePref("sidebarWidth", currentWidth);
      };
      splitterMain.addEventListener("pointermove", onMove);
      splitterMain.addEventListener("pointerup", onEnd);
      splitterMain.addEventListener("pointercancel", onEnd);
    });

    splitterMain.addEventListener("dblclick", () => {
      sourcePane.style.setProperty("--sidebar-w", `${DEFAULT_SIDEBAR_WIDTH}px`);
      writePref("sidebarWidth", DEFAULT_SIDEBAR_WIDTH);
    });
  }

  // 2) Left vertical splitter (#source-section <-> #episode-section)
  const splitterLeft = $("splitter-left");
  if (splitterLeft && sourcePane) {
    splitterLeft.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      splitterLeft.setPointerCapture(e.pointerId);
      splitterLeft.classList.add("active");
      document.body.classList.add("resizing-row");
      let currentRatio = initRatio;

      const onMove = (ev) => {
        const rect = sourcePane.getBoundingClientRect();
        const rawPct =
          ((rect.bottom - ev.clientY) / Math.max(1, rect.height)) * 100;
        currentRatio = clamp(
          Math.round(rawPct),
          MIN_EPISODE_RATIO,
          MAX_EPISODE_RATIO
        );
        sourcePane.style.setProperty("--ep-ratio", `${currentRatio}%`);
      };
      const onEnd = () => {
        splitterLeft.classList.remove("active");
        document.body.classList.remove("resizing-row");
        splitterLeft.removeEventListener("pointermove", onMove);
        splitterLeft.removeEventListener("pointerup", onEnd);
        splitterLeft.removeEventListener("pointercancel", onEnd);
        writePref("episodeRatio", currentRatio);
      };
      splitterLeft.addEventListener("pointermove", onMove);
      splitterLeft.addEventListener("pointerup", onEnd);
      splitterLeft.addEventListener("pointercancel", onEnd);
    });

    splitterLeft.addEventListener("dblclick", () => {
      sourcePane.style.setProperty("--ep-ratio", `${DEFAULT_EPISODE_RATIO}%`);
      writePref("episodeRatio", DEFAULT_EPISODE_RATIO);
    });
  }

  // 3) Per-section vertical resize handles (video, audio, sub)
  document.querySelectorAll(".section-resizer").forEach((resizer) => {
    const secKey = resizer.dataset.section;
    const sectionEl = resizer.closest(".track-section");
    const wrapEl = sectionEl?.querySelector(".section-table-wrap");
    if (!secKey || !wrapEl) return;

    const savedH = Number(readPref(`secHeight.${secKey}`, ""));
    if (Number.isFinite(savedH) && savedH >= MIN_SECTION_HEIGHT) {
      const clamped = clamp(Math.round(savedH), MIN_SECTION_HEIGHT, MAX_SECTION_HEIGHT);
      wrapEl.style.maxHeight = `${clamped}px`;
      wrapEl.classList.add("custom-height");
    }

    resizer.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      resizer.setPointerCapture(e.pointerId);
      resizer.classList.add("active");
      document.body.classList.add("resizing-row");
      const startY = e.clientY;
      const startH = wrapEl.getBoundingClientRect().height;
      let nextH = Math.round(startH);

      const onMove = (ev) => {
        nextH = clamp(
          Math.round(startH + (ev.clientY - startY)),
          MIN_SECTION_HEIGHT,
          MAX_SECTION_HEIGHT
        );
        wrapEl.style.maxHeight = `${nextH}px`;
        wrapEl.classList.add("custom-height");
      };
      const onEnd = () => {
        resizer.classList.remove("active");
        document.body.classList.remove("resizing-row");
        resizer.removeEventListener("pointermove", onMove);
        resizer.removeEventListener("pointerup", onEnd);
        resizer.removeEventListener("pointercancel", onEnd);
        writePref(`secHeight.${secKey}`, nextH);
      };
      resizer.addEventListener("pointermove", onMove);
      resizer.addEventListener("pointerup", onEnd);
      resizer.addEventListener("pointercancel", onEnd);
    });

    resizer.addEventListener("dblclick", () => {
      wrapEl.style.maxHeight = "";
      wrapEl.classList.remove("custom-height");
      removePref(`secHeight.${secKey}`);
    });
  });
}

function ensureSelections() {
  const groups = state.data?.groups || [];
  if (!groups.length) {
    state.selectedGroupKey = null;
    state.selectedVideoId = null;
    return;
  }
  let group = groups.find((g) => g.group_key === state.selectedGroupKey);
  if (!group) {
    group = groups[0];
    state.selectedGroupKey = group.group_key;
  }
  const videos = group.videos || [];
  if (!videos.some((v) => v.id === state.selectedVideoId)) {
    state.selectedVideoId = videos[0]?.id || null;
  }
}

function renderAuthModal(auth) {
  const modal = $("auth-modal");
  const errEl = $("auth-error");
  errEl.classList.add("hidden");
  errEl.textContent = "";

  if (auth?.auth_required && !auth?.authenticated) {
    state.authMode = "login";
    $("auth-modal-title").textContent = "登录";
    $("input-auth-password").placeholder = "密码";
    $("input-auth-password").value = "";
    $("btn-auth-login").classList.remove("hidden");
    $("btn-auth-skip").classList.add("hidden");
    $("btn-auth-save").classList.add("hidden");
    modal.classList.remove("hidden");
    return;
  }

  if (!auth?.auth_required && auth?.setup_pending && !window.pywebview) {
    state.authMode = "setup";
    $("auth-modal-title").textContent = "访问密码";
    $("input-auth-password").placeholder = "设置密码（可跳过）";
    $("input-auth-password").value = "";
    $("btn-auth-login").classList.add("hidden");
    $("btn-auth-skip").classList.remove("hidden");
    $("btn-auth-save").classList.remove("hidden");
    modal.classList.remove("hidden");
    return;
  }

  state.authMode = null;
  modal.classList.add("hidden");
}

function showAuthError(msg) {
  const errEl = $("auth-error");
  errEl.textContent = msg;
  errEl.classList.remove("hidden");
}

function renderTopbar() {
  const tools = state.data?.tools || {};
  const pill = $("tool-status-pill");
  pill.textContent = tools.status_text || "缺少 mkvmerge";
  pill.classList.toggle("ok", Boolean(tools.mkvmerge_available));
  pill.classList.toggle("missing", !tools.mkvmerge_available);

  const auth = state.data?.auth || {};
  const logoutBtn = $("btn-logout");
  logoutBtn.classList.toggle("hidden", !(auth.auth_required && auth.authenticated));

  const queue = state.data?.queue || [];
  const activeCount = queue.filter(
    (j) => j.status === "waiting" || j.status === "running"
  ).length;
  const badge = $("queue-badge");
  badge.textContent = String(activeCount);
  badge.classList.toggle("hidden", activeCount === 0);
}

function populatePrioritySelect(selectEl, selectedKey) {
  const priorities = state.data?.priority_keys || [];
  selectEl.innerHTML = "";
  for (const key of priorities) {
    const opt = document.createElement("option");
    opt.value = key;
    opt.textContent = key;
    if (key === selectedKey) {
      opt.selected = true;
    }
    selectEl.appendChild(opt);
  }
}

function renderToolbarControls() {
  const prioKey = state.data?.settings?.default_priority_key || "双语优先";
  populatePrioritySelect($("select-priority"), prioKey);
  $("btn-start-mux").disabled = !(state.data?.videos?.length > 0);
}

function renderPending() {
  const pending = state.data?.pending_subtitles || [];
  const panel = $("pending-panel");
  const list = $("pending-list");
  $("pending-count").textContent = String(pending.length);
  if (!pending.length) {
    panel.classList.add("hidden");
    list.innerHTML = "";
    return;
  }
  panel.classList.remove("hidden");
  list.innerHTML = "";

  const videos = state.data?.videos || [];
  for (const item of pending) {
    const row = document.createElement("div");
    row.className = "pending-row";

    const name = document.createElement("span");
    name.className = "pending-name";
    name.textContent = item.filename;
    row.appendChild(name);

    const status = document.createElement("span");
    status.className = "badge warn";
    status.textContent = item.status === "ambiguous" ? "待确认" : "未匹配";
    row.appendChild(status);

    const lang = document.createElement("span");
    lang.className = "badge";
    lang.textContent = item.language_label || "未知";
    row.appendChild(lang);

    const sel = document.createElement("select");
    sel.className = "select";
    const emptyOpt = document.createElement("option");
    emptyOpt.value = "";
    emptyOpt.textContent = "未选择";
    sel.appendChild(emptyOpt);
    for (const v of videos) {
      const opt = document.createElement("option");
      opt.value = v.id;
      opt.textContent =
        v.source_type === "bdmv" ? v.project_name || v.clean_title : v.filename;
      if (item.video_id === v.id) {
        opt.selected = true;
      }
      sel.appendChild(opt);
    }
    row.appendChild(sel);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn small primary";
    btn.textContent = "确认";
    btn.addEventListener("click", async () => {
      try {
        const res = await api("/api/pending/assign", "POST", {
          subtitle_id: item.subtitle_id,
          video_id: sel.value || null,
          confirm: Boolean(sel.value),
        });
        applyState(res.data);
      } catch (err) {
        showToast(err.message);
      }
    });
    row.appendChild(btn);
    list.appendChild(row);
  }
}

function renderMediaSources() {
  const sources = state.data?.media_sources || [];
  const importedNorm = new Set(
    (state.data?.imported_paths || []).map((p) => normPath(p))
  );
  $("media-source-count").textContent = String(sources.length);

  const list = $("media-source-list");
  list.innerHTML = "";
  if (!sources.length) {
    const empty = document.createElement("div");
    empty.className = "empty-inline";
    empty.textContent = "暂无片源";
    list.appendChild(empty);
    return;
  }

  for (const src of sources) {
    const card = document.createElement("div");
    card.className = "source-card";
    if (importedNorm.has(normPath(src.path))) {
      card.classList.add("active");
    }

    const top = document.createElement("div");
    top.className = "source-top";

    const titleWrap = document.createElement("div");
    titleWrap.className = "source-title-wrap";
    titleWrap.insertAdjacentHTML(
      "beforeend",
      SOURCE_ICONS[src.kind] || SOURCE_ICONS.video
    );

    const name = document.createElement("span");
    name.className = "source-name";
    name.textContent = src.name;
    name.title = src.name;
    titleWrap.appendChild(name);
    top.appendChild(titleWrap);

    const badge = document.createElement("span");
    badge.className =
      src.kind === "bdmv" ? "badge accent-badge" : "badge";
    badge.textContent = SOURCE_KIND_LABELS[src.kind] || src.kind;
    top.appendChild(badge);
    card.appendChild(top);

    const metaParts = [];
    const sz = formatBytes(src.size_bytes);
    if (sz) metaParts.push(sz);
    if (src.kind === "folder" && src.video_count > 0) {
      metaParts.push(`${src.video_count} 集`);
    }
    if (metaParts.length) {
      const meta = document.createElement("div");
      meta.className = "source-meta";
      meta.textContent = metaParts.join(" · ");
      card.appendChild(meta);
    }

    card.addEventListener("click", async () => {
      try {
        const res = await api("/api/import", "POST", {
          paths: [src.path],
          replace: true,
        });
        applyState(res.data);
      } catch (err) {
        showToast(err.message);
      }
    });

    list.appendChild(card);
  }
}

function renderGroups() {
  const groups = state.data?.groups || [];
  const allVideos = state.data?.videos || [];
  const epSection = $("episode-section");
  const list = $("group-list");
  list.innerHTML = "";

  if (allVideos.length <= 1) {
    epSection.classList.add("hidden");
    syncLeftSplitterVisibility();
    return;
  }
  epSection.classList.remove("hidden");
  syncLeftSplitterVisibility();
  $("episode-count-badge").textContent = String(allVideos.length);

  const plansByVideo = state.data?.plans_by_video || {};

  for (const group of groups) {
    const card = document.createElement("div");
    card.className = "group-card";

    if (groups.length > 1) {
      const head = document.createElement("div");
      head.className = "group-head";
      head.addEventListener("click", () => {
        state.selectedGroupKey = group.group_key;
        if (group.videos.length) {
          state.selectedVideoId = group.videos[0].id;
        }
        renderGroups();
        renderInspector();
      });

      const title = document.createElement("span");
      title.className = "group-title";
      title.textContent = group.group_name;
      head.appendChild(title);

      const mBadge = document.createElement("span");
      mBadge.className =
        group.matched_count === group.total_videos && group.total_videos > 0
          ? "badge ok"
          : "badge";
      mBadge.textContent = `${group.matched_count}/${group.total_videos}`;
      head.appendChild(mBadge);
      card.appendChild(head);
    }

    const epList = document.createElement("div");
    epList.className = "ep-list";
    for (const v of group.videos || []) {
      const item = document.createElement("div");
      item.className = "ep-item";
      if (v.id === state.selectedVideoId) {
        item.classList.add("active");
      }
      item.addEventListener("click", () => {
        state.selectedGroupKey = group.group_key;
        state.selectedVideoId = v.id;
        renderGroups();
        renderInspector();
      });

      const name = document.createElement("span");
      name.className = "ep-item-name";
      name.textContent =
        v.source_type === "bdmv" ? v.project_name || v.clean_title : v.filename;
      item.appendChild(name);

      const plan = plansByVideo[v.id];
      const rightBadges = document.createElement("div");
      rightBadges.className = "group-badges";
      if (plan?.duplicate_conflict) {
        const dup = document.createElement("span");
        dup.className = "badge danger";
        dup.textContent = "重名";
        rightBadges.appendChild(dup);
      }
      if (plan?.missing_fonts?.length) {
        const mf = document.createElement("span");
        mf.className = "badge warn";
        mf.textContent = `缺字体 ${plan.missing_fonts.length}`;
        rightBadges.appendChild(mf);
      }
      const hasAmb = (v.bindings || []).some((b) => b.status === "ambiguous");
      const hasConf = (v.bindings || []).some((b) => b.status === "confirmed");
      if (hasAmb) {
        const st = document.createElement("span");
        st.className = "badge warn";
        st.textContent = "待确认";
        rightBadges.appendChild(st);
      } else if (hasConf) {
        const st = document.createElement("span");
        st.className = "badge ok";
        st.textContent = "已匹配";
        rightBadges.appendChild(st);
      }
      item.appendChild(rightBadges);
      epList.appendChild(item);
    }
    card.appendChild(epList);
    list.appendChild(card);
  }
}

function clearDropIndicators(tbody) {
  tbody.querySelectorAll("tr.drop-before, tr.drop-after").forEach((r) => {
    r.classList.remove("drop-before", "drop-after");
  });
}

function computeTargetIndex(fromIdx, hoverIdx, placeAfter, count) {
  const insertAt = placeAfter ? hoverIdx + 1 : hoverIdx;
  const adjusted = fromIdx < insertAt ? insertAt - 1 : insertAt;
  return clamp(adjusted, 0, Math.max(0, count - 1));
}

function attachRowDragHandlers(tr, handle, tbody, vid, allTracks, typeTracks, idxInType) {
  tr.dataset.trackIndex = String(idxInType);

  if (typeTracks.length <= 1) {
    handle.style.opacity = "0.35";
    handle.style.cursor = "default";
    return;
  }

  // Pointer-capture drag reorder on ⋮⋮ handle (smooth across desktop browsers & WebView)
  handle.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    handle.setPointerCapture(e.pointerId);
    state.reorderingTrack = true;
    tr.classList.add("row-dragging");
    document.body.classList.add("reordering-track");

    let targetIdx = idxInType;

    const onMove = (ev) => {
      clearDropIndicators(tbody);
      const rows = Array.from(tbody.querySelectorAll("tr[data-track-index]"));
      let matchedRow = null;
      let placeAfter = false;
      for (const row of rows) {
        const rect = row.getBoundingClientRect();
        if (ev.clientY <= rect.top + rect.height / 2) {
          matchedRow = row;
          placeAfter = false;
          break;
        }
        matchedRow = row;
        placeAfter = true;
      }
      if (!matchedRow) return;
      const hoverIdx = Number(matchedRow.dataset.trackIndex);
      if (!Number.isFinite(hoverIdx)) return;
      const nextIdx = computeTargetIndex(
        idxInType,
        hoverIdx,
        placeAfter,
        typeTracks.length
      );
      targetIdx = nextIdx;
      if (nextIdx !== idxInType) {
        matchedRow.classList.add(placeAfter ? "drop-after" : "drop-before");
      }
    };

    const onEnd = () => {
      state.reorderingTrack = false;
      tr.classList.remove("row-dragging");
      document.body.classList.remove("reordering-track");
      clearDropIndicators(tbody);
      handle.removeEventListener("pointermove", onMove);
      handle.removeEventListener("pointerup", onEnd);
      handle.removeEventListener("pointercancel", onEnd);
      if (targetIdx !== idxInType) {
        reorderTrackWithinType(vid, allTracks, typeTracks, idxInType, targetIdx);
      }
    };

    handle.addEventListener("pointermove", onMove);
    handle.addEventListener("pointerup", onEnd);
    handle.addEventListener("pointercancel", onEnd);
  });

  // HTML5 drag-and-drop fallback support
  tr.addEventListener("dragstart", (e) => {
    if (e.target.closest("input, select, button")) {
      e.preventDefault();
      return;
    }
    state.reorderingTrack = true;
    tr.classList.add("row-dragging");
    if (e.dataTransfer) {
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", String(idxInType));
    }
  });

  tr.addEventListener("dragover", (e) => {
    if (!state.reorderingTrack) return;
    e.preventDefault();
    e.stopPropagation();
    clearDropIndicators(tbody);
    const rect = tr.getBoundingClientRect();
    const placeAfter = e.clientY > rect.top + rect.height / 2;
    tr.classList.add(placeAfter ? "drop-after" : "drop-before");
  });

  tr.addEventListener("drop", (e) => {
    if (!state.reorderingTrack) return;
    e.preventDefault();
    e.stopPropagation();
    const fromRaw = Number(e.dataTransfer?.getData("text/plain"));
    const rect = tr.getBoundingClientRect();
    const placeAfter = e.clientY > rect.top + rect.height / 2;
    clearDropIndicators(tbody);
    state.reorderingTrack = false;
    if (!Number.isFinite(fromRaw)) return;
    const toIdx = computeTargetIndex(
      fromRaw,
      idxInType,
      placeAfter,
      typeTracks.length
    );
    if (toIdx !== fromRaw) {
      reorderTrackWithinType(vid, allTracks, typeTracks, fromRaw, toIdx);
    }
  });

  tr.addEventListener("dragend", () => {
    state.reorderingTrack = false;
    tr.classList.remove("row-dragging");
    clearDropIndicators(tbody);
  });
}

function buildOrderControls(vid, allTracks, typeTracks, idxInType, tr, tbody) {
  const orderBox = document.createElement("div");
  orderBox.className = "order-controls";

  const grip = document.createElement("span");
  grip.className = "drag-handle";
  grip.textContent = "⋮⋮";
  orderBox.appendChild(grip);

  const btnUp = document.createElement("button");
  btnUp.type = "button";
  btnUp.className = "btn small order-btn";
  btnUp.textContent = "↑";
  btnUp.disabled = idxInType === 0;
  btnUp.addEventListener("click", () =>
    moveTrackWithinType(vid, allTracks, typeTracks, idxInType, -1)
  );
  orderBox.appendChild(btnUp);

  const btnDown = document.createElement("button");
  btnDown.type = "button";
  btnDown.className = "btn small order-btn";
  btnDown.textContent = "↓";
  btnDown.disabled = idxInType === typeTracks.length - 1;
  btnDown.addEventListener("click", () =>
    moveTrackWithinType(vid, allTracks, typeTracks, idxInType, 1)
  );
  orderBox.appendChild(btnDown);

  attachRowDragHandlers(tr, grip, tbody, vid, allTracks, typeTracks, idxInType);
  return orderBox;
}

function buildLangSelect(vid, track, languages) {
  const selLang = document.createElement("select");
  selLang.className = "select lang-select";
  for (const label of languages) {
    const opt = document.createElement("option");
    opt.value = label;
    opt.textContent = label;
    if (label === track.language_label) {
      opt.selected = true;
    }
    selLang.appendChild(opt);
  }
  selLang.addEventListener("change", () =>
    patchTrack(vid, track.track_key, { language_label: selLang.value })
  );
  return selLang;
}

function buildTrackNameInput(vid, track) {
  const inpName = document.createElement("input");
  inpName.type = "text";
  inpName.className = "input track-name-input";
  inpName.placeholder = "轨道名";
  inpName.value = track.track_name || "";
  inpName.addEventListener("change", () =>
    patchTrack(vid, track.track_key, { track_name: inpName.value })
  );
  return inpName;
}

function buildDefaultCheckbox(vid, track) {
  const chkDef = document.createElement("input");
  chkDef.type = "checkbox";
  chkDef.checked = Boolean(track.is_default);
  chkDef.disabled = !track.enabled;
  chkDef.addEventListener("change", () =>
    patchTrack(vid, track.track_key, { is_default: chkDef.checked })
  );
  return chkDef;
}

function buildMutedDashCell() {
  const td = document.createElement("td");
  td.className = "cell-center";
  const dash = document.createElement("span");
  dash.className = "cell-muted";
  dash.textContent = "—";
  td.appendChild(dash);
  return td;
}

function renderEmptyRow(tbody, colSpan, text) {
  const tr = document.createElement("tr");
  const td = document.createElement("td");
  td.colSpan = colSpan;
  td.style.color = "var(--muted)";
  td.textContent = text;
  tr.appendChild(td);
  tbody.appendChild(tr);
}

function renderInspector() {
  const vid = state.selectedVideoId;
  const plan = vid ? state.data?.plans_by_video?.[vid] : null;
  const empty = $("inspector-empty");
  const body = $("inspector-body");
  if (!plan) {
    empty.classList.remove("hidden");
    body.classList.add("hidden");
    return;
  }
  empty.classList.add("hidden");
  body.classList.remove("hidden");

  const allVideos = state.data?.videos || [];
  const isBdmv = plan.source_type === "bdmv";
  const titleText = isBdmv
    ? plan.project_name || plan.display_title || plan.output_filename
    : plan.display_title || plan.video_filename;
  $("ep-source-name").textContent = titleText;
  $("ep-source-name").title = titleText;

  $("ep-type-badge").textContent = isBdmv
    ? "BDMV"
    : allVideos.length > 1
    ? "剧集"
    : "视频";

  const specParts = [];
  if (plan.resolution) specParts.push(plan.resolution);
  if (plan.video_codec) specParts.push(plan.video_codec);
  if (plan.hdr_type) specParts.push(plan.hdr_type);
  const durStr = formatDuration(plan.duration_seconds);
  if (durStr) specParts.push(durStr);
  const sizeStr = formatBytes(plan.size_bytes);
  if (sizeStr) specParts.push(sizeStr);
  const specPill = $("ep-spec-pill");
  if (specParts.length) {
    specPill.textContent = specParts.join(" · ");
    specPill.classList.remove("hidden");
  } else {
    specPill.textContent = "";
    specPill.classList.add("hidden");
  }

  $("ep-conflict-badge").classList.toggle("hidden", !plan.duplicate_conflict);

  const currentGroup = (state.data?.groups || []).find(
    (g) => g.group_key === state.selectedGroupKey
  );
  const isMultiEp = (currentGroup?.videos?.length || 0) > 1;
  $("btn-group-sync").classList.toggle("hidden", !isMultiEp);

  // Inline BDMV playlist selector
  const plWrap = $("bdmv-playlist-wrap");
  const plSelect = $("select-bdmv-playlist");
  const playlists = plan.playlists || [];
  plSelect.innerHTML = "";
  if (isBdmv && playlists.length > 0) {
    plWrap.classList.remove("hidden");
    for (const pl of playlists) {
      const opt = document.createElement("option");
      opt.value = pl.playlist_name;
      const parts = [pl.playlist_name];
      const d = formatDuration(pl.duration_seconds);
      if (d) parts.push(d);
      const sz = formatBytes(pl.size_bytes);
      if (sz) parts.push(sz);
      if (pl.chapter_count > 0) parts.push(`${pl.chapter_count}章`);
      opt.textContent = parts.join(" · ");
      if (pl.playlist_name === plan.playlist_name) {
        opt.selected = true;
      }
      plSelect.appendChild(opt);
    }
  } else {
    plWrap.classList.add("hidden");
  }

  const ov = state.data?.overrides_by_video?.[vid] || {};
  const settings = state.data?.settings || {};
  $("input-ep-output-name").value = ov.output_name ?? plan.output_filename;

  const outDir = plan.output_dir || settings.output_dir || "";
  const outHint = $("ep-output-dir-hint");
  if (outDir) {
    outHint.textContent = outDir;
    outHint.title = plan.output_path || outDir;
    outHint.classList.remove("hidden");
  } else {
    outHint.textContent = "";
    outHint.classList.add("hidden");
  }

  $("chk-keep-audio").checked =
    ov.keep_original_audio ?? settings.keep_original_audio ?? true;
  $("chk-keep-subs").checked =
    ov.keep_original_subs ?? settings.keep_original_subs ?? true;
  $("chk-attach-fonts").checked =
    ov.attach_fonts ?? settings.attach_fonts ?? false;

  const languages = state.data?.language_labels || [];
  const allTracks = plan.tracks || [];
  const videoTracks = allTracks.filter((t) => t.track_type === "video");
  const audioTracks = allTracks.filter((t) => t.track_type === "audio");
  const subTracks = allTracks.filter((t) => t.track_type === "subtitle");

  $("count-video-tracks").textContent = String(videoTracks.length);
  $("count-audio-tracks").textContent = String(audioTracks.length);
  $("count-sub-tracks").textContent = String(subTracks.length);

  // 1. 视频轨道 (8 aligned columns)
  const vTbody = $("video-tracks-tbody");
  vTbody.innerHTML = "";
  if (!videoTracks.length) {
    renderEmptyRow(vTbody, 8, "暂无视频轨");
  } else {
    for (const track of videoTracks) {
      const tr = document.createElement("tr");
      if (!track.enabled) tr.classList.add("disabled-row");

      // Col 1: 保留
      const tdKeep = document.createElement("td");
      tdKeep.className = "cell-center";
      const chkKeep = document.createElement("input");
      chkKeep.type = "checkbox";
      chkKeep.checked = Boolean(track.enabled);
      chkKeep.disabled = Boolean(track.disabled_reason);
      chkKeep.addEventListener("change", () =>
        patchTrack(vid, track.track_key, { enabled: chkKeep.checked })
      );
      tdKeep.appendChild(chkKeep);
      tr.appendChild(tdKeep);

      // Col 2: 顺序 (—)
      const tdOrder = document.createElement("td");
      const orderDash = document.createElement("span");
      orderDash.className = "cell-muted";
      orderDash.textContent = "—";
      tdOrder.appendChild(orderDash);
      tr.appendChild(tdOrder);

      // Col 3: 规格
      const tdSpec = document.createElement("td");
      const specItems = [];
      if (plan.resolution) specItems.push(plan.resolution);
      const vCodec = track.codec_label || plan.video_codec;
      if (vCodec) specItems.push(vCodec);
      if (plan.hdr_type) specItems.push(plan.hdr_type);
      const specBadge = document.createElement("span");
      specBadge.className = "badge codec-badge video-spec-badge";
      const specLabel = specItems.length ? specItems.join(" · ") : "视频";
      specBadge.textContent = specLabel;
      specBadge.title = specLabel;
      tdSpec.appendChild(specBadge);
      tr.appendChild(tdSpec);

      // Col 4: 时长 (duration · size)
      const tdDur = document.createElement("td");
      tdDur.className = "cell-duration";
      const durSizeParts = [
        formatDuration(plan.duration_seconds),
        formatBytes(plan.size_bytes),
      ].filter(Boolean);
      const durSizeText = durSizeParts.length ? durSizeParts.join(" · ") : "-";
      tdDur.textContent = durSizeText;
      tdDur.title = durSizeText;
      tr.appendChild(tdDur);

      // Col 5: 轨道名
      const tdName = document.createElement("td");
      tdName.appendChild(buildTrackNameInput(vid, track));
      tr.appendChild(tdName);

      // Col 6: 默认
      const tdDef = document.createElement("td");
      tdDef.className = "cell-center";
      tdDef.appendChild(buildDefaultCheckbox(vid, track));
      tr.appendChild(tdDef);

      // Col 7: 强制 (—)
      tr.appendChild(buildMutedDashCell());

      // Col 8: 状态
      const tdStatus = document.createElement("td");
      if (track.disabled_reason) {
        const sp = document.createElement("span");
        sp.className = "badge warn";
        sp.textContent = track.disabled_reason;
        tdStatus.appendChild(sp);
      }
      tr.appendChild(tdStatus);

      vTbody.appendChild(tr);
    }
  }

  // 2. 音频轨道 (8 aligned columns)
  const aTbody = $("audio-tracks-tbody");
  aTbody.innerHTML = "";
  if (!audioTracks.length) {
    renderEmptyRow(aTbody, 8, "暂无音轨");
  } else {
    for (let idx = 0; idx < audioTracks.length; idx += 1) {
      const track = audioTracks[idx];
      const tr = document.createElement("tr");
      if (!track.enabled) tr.classList.add("disabled-row");
      else if (track.is_default) tr.classList.add("is-default-row");

      // Col 1: 保留
      const tdKeep = document.createElement("td");
      tdKeep.className = "cell-center";
      const chkKeep = document.createElement("input");
      chkKeep.type = "checkbox";
      chkKeep.checked = Boolean(track.enabled);
      chkKeep.disabled = Boolean(track.disabled_reason);
      chkKeep.addEventListener("change", () =>
        patchTrack(vid, track.track_key, { enabled: chkKeep.checked })
      );
      tdKeep.appendChild(chkKeep);
      tr.appendChild(tdKeep);

      // Col 2: 顺序
      const tdOrder = document.createElement("td");
      tdOrder.appendChild(
        buildOrderControls(vid, allTracks, audioTracks, idx, tr, aTbody)
      );
      tr.appendChild(tdOrder);

      // Col 3: 编码
      const tdCodec = document.createElement("td");
      const cb = document.createElement("span");
      cb.className = "badge codec-badge";
      const codecText = track.codec_label || "音频";
      cb.textContent = codecText;
      cb.title = codecText;
      tdCodec.appendChild(cb);
      tr.appendChild(tdCodec);

      // Col 4: 语言
      const tdLang = document.createElement("td");
      tdLang.appendChild(buildLangSelect(vid, track, languages));
      tr.appendChild(tdLang);

      // Col 5: 轨道名
      const tdName = document.createElement("td");
      tdName.appendChild(buildTrackNameInput(vid, track));
      tr.appendChild(tdName);

      // Col 6: 默认
      const tdDef = document.createElement("td");
      tdDef.className = "cell-center";
      tdDef.appendChild(buildDefaultCheckbox(vid, track));
      tr.appendChild(tdDef);

      // Col 7: 强制 (—)
      tr.appendChild(buildMutedDashCell());

      // Col 8: 状态
      const tdStatus = document.createElement("td");
      if (track.disabled_reason) {
        const sp = document.createElement("span");
        sp.className = "badge warn";
        sp.textContent = track.disabled_reason;
        tdStatus.appendChild(sp);
      }
      tr.appendChild(tdStatus);

      aTbody.appendChild(tr);
    }
  }

  // 3. 字幕轨道 (8 aligned columns)
  const sTbody = $("sub-tracks-tbody");
  sTbody.innerHTML = "";
  if (!subTracks.length) {
    renderEmptyRow(sTbody, 8, "暂无字幕");
  } else {
    for (let idx = 0; idx < subTracks.length; idx += 1) {
      const track = subTracks[idx];
      const tr = document.createElement("tr");
      if (!track.enabled) tr.classList.add("disabled-row");
      else if (track.is_default) tr.classList.add("is-default-row");

      // Col 1: 保留
      const tdKeep = document.createElement("td");
      tdKeep.className = "cell-center";
      const chkKeep = document.createElement("input");
      chkKeep.type = "checkbox";
      chkKeep.checked = Boolean(track.enabled);
      chkKeep.disabled = Boolean(track.disabled_reason);
      chkKeep.addEventListener("change", () =>
        patchTrack(vid, track.track_key, { enabled: chkKeep.checked })
      );
      tdKeep.appendChild(chkKeep);
      tr.appendChild(tdKeep);

      // Col 2: 顺序
      const tdOrder = document.createElement("td");
      tdOrder.appendChild(
        buildOrderControls(vid, allTracks, subTracks, idx, tr, sTbody)
      );
      tr.appendChild(tdOrder);

      // Col 3: 来源
      const tdSrc = document.createElement("td");
      const srcWrap = document.createElement("div");
      srcWrap.className = "src-cell";

      const srcBadge = document.createElement("span");
      srcBadge.className =
        track.source === "external" ? "badge accent-badge" : "badge";
      srcBadge.textContent = SOURCE_LABELS[track.source] || track.source;
      srcWrap.appendChild(srcBadge);

      const fmt = inferSubFormat(track);
      if (fmt) {
        const fmtBadge = document.createElement("span");
        fmtBadge.className = "badge codec-badge sub-codec-badge";
        fmtBadge.textContent = fmt;
        srcWrap.appendChild(fmtBadge);
      }

      if (track.source === "external" && track.filename) {
        const fn = document.createElement("span");
        fn.className = "src-filename";
        fn.textContent = track.filename;
        fn.title = track.filename;
        srcWrap.appendChild(fn);
      }

      tdSrc.appendChild(srcWrap);
      tr.appendChild(tdSrc);

      // Col 4: 语言
      const tdLang = document.createElement("td");
      tdLang.appendChild(buildLangSelect(vid, track, languages));
      tr.appendChild(tdLang);

      // Col 5: 轨道名
      const tdName = document.createElement("td");
      tdName.appendChild(buildTrackNameInput(vid, track));
      tr.appendChild(tdName);

      // Col 6: 默认
      const tdDef = document.createElement("td");
      tdDef.className = "cell-center";
      tdDef.appendChild(buildDefaultCheckbox(vid, track));
      tr.appendChild(tdDef);

      // Col 7: 强制
      const tdForced = document.createElement("td");
      tdForced.className = "cell-center";
      const chkForced = document.createElement("input");
      chkForced.type = "checkbox";
      chkForced.checked = Boolean(track.is_forced);
      chkForced.disabled = !track.enabled;
      chkForced.addEventListener("change", () =>
        patchTrack(vid, track.track_key, { is_forced: chkForced.checked })
      );
      tdForced.appendChild(chkForced);
      tr.appendChild(tdForced);

      // Col 8: 状态
      const tdStatus = document.createElement("td");
      if (track.disabled_reason) {
        const sp = document.createElement("span");
        sp.className = "badge danger";
        sp.textContent = track.disabled_reason;
        tdStatus.appendChild(sp);
      }
      tr.appendChild(tdStatus);

      sTbody.appendChild(tr);
    }
  }

  const fontsBar = $("fonts-bar");
  const attached = plan.attached_fonts || [];
  const missing = plan.missing_fonts || [];
  if (!attached.length && !missing.length) {
    fontsBar.classList.add("hidden");
    fontsBar.innerHTML = "";
  } else {
    fontsBar.classList.remove("hidden");
    fontsBar.innerHTML = "";
    const countBadge = document.createElement("span");
    countBadge.className = "badge";
    countBadge.textContent = `字体 ${attached.length}`;
    fontsBar.appendChild(countBadge);
    if (missing.length) {
      const missBadge = document.createElement("span");
      missBadge.className = "badge warn";
      missBadge.textContent = `缺字体 ${missing.length}`;
      fontsBar.appendChild(missBadge);
    }
    for (const fp of attached.slice(0, 8)) {
      const chip = document.createElement("span");
      chip.className = "badge";
      chip.textContent = fp.split(/[\\/]/).pop();
      fontsBar.appendChild(chip);
    }
  }
}

async function patchTrack(videoId, trackKey, fields) {
  try {
    const res = await api("/api/episode/override", "POST", {
      video_id: videoId,
      track: { track_key: trackKey, ...fields },
    });
    applyState(res.data);
  } catch (err) {
    showToast(err.message);
  }
}

async function reorderTrackWithinType(videoId, allTracks, typeTracks, fromIdx, toIdx) {
  if (
    fromIdx === toIdx ||
    fromIdx < 0 ||
    toIdx < 0 ||
    fromIdx >= typeTracks.length ||
    toIdx >= typeTracks.length
  ) {
    return;
  }
  const reordered = [...typeTracks];
  const [moved] = reordered.splice(fromIdx, 1);
  reordered.splice(toIdx, 0, moved);
  const targetType = typeTracks[0].track_type;
  let ptr = 0;
  const order = allTracks.map((t) =>
    t.track_type === targetType ? reordered[ptr++].track_key : t.track_key
  );
  try {
    const res = await api("/api/episode/override", "POST", {
      video_id: videoId,
      track_order: order,
    });
    applyState(res.data);
  } catch (err) {
    showToast(err.message);
  }
}

async function moveTrackWithinType(videoId, allTracks, typeTracks, idxInType, delta) {
  const targetInType = idxInType + delta;
  if (targetInType < 0 || targetInType >= typeTracks.length) return;
  await reorderTrackWithinType(videoId, allTracks, typeTracks, idxInType, targetInType);
}

function formatJobStatus(job) {
  if (job.status === "waiting") return "等待中";
  if (job.status === "running") return "进行中";
  if (job.status === "done") return job.error_message === "已跳过" ? "已跳过" : "已完成";
  if (job.status === "failed") return "失败";
  if (job.status === "cancelled") return "已取消";
  return job.status;
}

function renderQueue() {
  const queue = state.data?.queue || [];
  const empty = $("queue-empty");
  const list = $("queue-list");
  empty.classList.toggle("hidden", queue.length > 0);
  list.innerHTML = "";

  for (const job of queue) {
    const card = document.createElement("div");
    card.className = `queue-card status-${job.status || "waiting"}`;

    const top = document.createElement("div");
    top.className = "queue-top";

    const title = document.createElement("span");
    title.className = "queue-title";
    title.textContent = job.title;
    top.appendChild(title);

    const actions = document.createElement("div");
    actions.className = "queue-actions";

    const pct = job.status === "done" ? 100 : Number(job.progress || 0);
    const pctEl = document.createElement("span");
    pctEl.className = "queue-pct";
    pctEl.textContent = `${pct}%`;
    actions.appendChild(pctEl);

    const badge = document.createElement("span");
    badge.className = "badge";
    if (job.status === "done") badge.classList.add("ok");
    if (job.status === "failed") badge.classList.add("danger");
    if (job.status === "running") badge.classList.add("warn");
    badge.textContent = formatJobStatus(job);
    actions.appendChild(badge);

    if (job.status === "waiting" || job.status === "running") {
      const btnCancel = document.createElement("button");
      btnCancel.type = "button";
      btnCancel.className = "btn small";
      btnCancel.textContent = "取消";
      btnCancel.addEventListener("click", async () => {
        try {
          const res = await api("/api/queue/cancel", "POST", { job_id: job.job_id });
          applyState(res.data);
        } catch (err) {
          showToast(err.message);
        }
      });
      actions.appendChild(btnCancel);
    }

    if (job.status === "failed" || job.status === "cancelled") {
      const btnRetry = document.createElement("button");
      btnRetry.type = "button";
      btnRetry.className = "btn small";
      btnRetry.textContent = "重试";
      btnRetry.addEventListener("click", async () => {
        try {
          const res = await api("/api/queue/retry", "POST", { job_id: job.job_id });
          applyState(res.data);
        } catch (err) {
          showToast(err.message);
        }
      });
      actions.appendChild(btnRetry);
    }

    const desktopOpenSupported =
      state.data?.tools?.desktop_open_supported !== false;
    if (desktopOpenSupported && job.status === "done" && job.output_path) {
      const btnOpen = document.createElement("button");
      btnOpen.type = "button";
      btnOpen.className = "btn small";
      btnOpen.textContent = "打开目录";
      btnOpen.addEventListener("click", async () => {
        try {
          await api("/api/queue/open_dir", "POST", { path: job.output_path });
        } catch (err) {
          showToast(err.message);
        }
      });
      actions.appendChild(btnOpen);
    }

    top.appendChild(actions);
    card.appendChild(top);

    const pathEl = document.createElement("div");
    pathEl.className = "queue-path";
    pathEl.textContent = job.output_path;
    card.appendChild(pathEl);

    const bar = document.createElement("div");
    bar.className = "progress-track";
    const fill = document.createElement("div");
    fill.className = "progress-fill";
    if (job.status === "done") fill.classList.add("done");
    if (job.status === "failed") fill.classList.add("failed");
    fill.style.width = `${pct}%`;
    bar.appendChild(fill);
    card.appendChild(bar);

    if (job.error_message && job.status === "failed") {
      const errEl = document.createElement("div");
      errEl.className = "badge danger";
      errEl.textContent = job.error_message;
      card.appendChild(errEl);
    }

    list.appendChild(card);
  }
}

function renderSettings() {
  const s = state.data?.settings || {};
  const tools = state.data?.tools || {};
  const auth = state.data?.auth || {};
  const fixedDirs = Boolean(state.data?.fixed_dirs);

  const inInput = $("set-input-dir");
  const outInput = $("set-output-dir");
  inInput.value = s.input_dir || "";
  outInput.value = s.output_dir || "";
  inInput.readOnly = fixedDirs;
  outInput.readOnly = fixedDirs;
  $("btn-set-input-browse").classList.toggle("hidden", fixedDirs);
  $("btn-set-browse").classList.toggle("hidden", fixedDirs);

  populatePrioritySelect($("set-priority"), s.default_priority_key || "双语优先");
  $("set-concurrency").value = String(s.concurrency || 1);
  $("set-duplicate").value = s.duplicate_policy || "rename";
  $("set-keep-audio").checked = Boolean(s.keep_original_audio ?? true);
  $("set-keep-subs").checked = Boolean(s.keep_original_subs ?? true);
  $("set-attach-fonts").checked = Boolean(s.attach_fonts ?? false);

  $("set-mkvmerge-path").value = s.mkvmerge_path || tools.mkvmerge_path || "";
  $("set-password").value = "";
  $("btn-clear-password").disabled = !auth.auth_required;

  const mkInp = $("set-makemkv-key");
  if (document.activeElement !== mkInp) {
    mkInp.value = "";
  }
  mkInp.removeAttribute("placeholder");
  mkInp.placeholder = "";

  const mkStatus = $("makemkv-key-status");
  const mkKind = state.data?.makemkv_key_kind || "";
  if (mkKind === "beta") {
    mkStatus.textContent = "已启用免费码";
    mkStatus.classList.add("ok");
  } else if (mkKind === "registered") {
    mkStatus.textContent = "已启用注册码";
    mkStatus.classList.add("ok");
  } else if (mkKind === "builtin") {
    mkStatus.textContent = "已启用内置码";
    mkStatus.classList.add("ok");
  } else {
    mkStatus.textContent = "未设置";
    mkStatus.classList.remove("ok");
  }

  const badge = $("settings-tool-badge");
  badge.textContent = tools.status_text || "缺少 mkvmerge";
  badge.classList.toggle("ok", Boolean(tools.mkvmerge_available));
  badge.classList.toggle("missing", !tools.mkvmerge_available);
}

function applyState(nextData) {
  state.data = nextData;
  ensureSelections();
  renderTopbar();
  renderAuthModal(nextData?.auth);
  renderToolbarControls();
  renderPending();
  renderMediaSources();
  renderGroups();
  renderInspector();
  renderQueue();
  renderSettings();
  manageQueuePolling();
}

function manageQueuePolling() {
  const queue = state.data?.queue || [];
  const running = queue.some(
    (j) => j.status === "waiting" || j.status === "running"
  );
  if (running && !state.pollTimer) {
    state.pollTimer = setInterval(async () => {
      try {
        const res = await api("/api/state");
        applyState(res.data);
      } catch {
        // ignore transient poll failure
      }
    }, 500);
  } else if (!running && state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

async function openPreviewModal(videoId) {
  try {
    const res = await api(`/api/episode/preview?video_id=${encodeURIComponent(videoId)}`);
    const pv = res.data;
    const container = $("preview-content");
    container.innerHTML = "";

    const outRow = document.createElement("div");
    outRow.className = "queue-path";
    outRow.textContent = pv.output_path;
    if (pv.duplicate_conflict) {
      const b = document.createElement("span");
      b.className = "badge danger";
      b.style.marginLeft = "8px";
      b.textContent = "重名";
      outRow.appendChild(b);
    }
    container.appendChild(outRow);

    const tbl = document.createElement("table");
    tbl.className = "tracks-table";
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    for (const h of ["类型", "来源", "语言", "轨道名", "默认", "强制"]) {
      const th = document.createElement("th");
      th.textContent = h;
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    tbl.appendChild(thead);
    const tbody = document.createElement("tbody");
    for (const t of (pv.tracks || []).filter((x) => x.enabled)) {
      const tr = document.createElement("tr");
      const cells = [
        TYPE_LABELS[t.track_type] || t.track_type,
        SOURCE_LABELS[t.source] || t.source,
        t.language_label || "-",
        t.track_name || "-",
        t.is_default ? "是" : "-",
        t.is_forced ? "是" : "-",
      ];
      for (const val of cells) {
        const td = document.createElement("td");
        td.textContent = val;
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
    tbl.appendChild(tbody);
    container.appendChild(tbl);

    const cmd = document.createElement("pre");
    cmd.className = "cmd-box";
    cmd.textContent = (pv.command || []).join(" ");
    container.appendChild(cmd);

    $("preview-modal").classList.remove("hidden");
  } catch (err) {
    showToast(err.message);
  }
}

function updateFsConfirmState() {
  if (fsState.mode === "files") {
    $("btn-fs-confirm").disabled = fsState.selectedPaths.size === 0;
  } else {
    $("btn-fs-confirm").disabled = !fsState.currentPath;
  }
}

function renderFsRoots(roots) {
  const box = $("fs-roots");
  box.innerHTML = "";
  for (const root of roots || []) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn small";
    btn.textContent = root.name;
    btn.addEventListener("click", () => {
      loadFsList(root.path).catch((err) => showToast(err.message));
    });
    box.appendChild(btn);
  }
}

function renderFsEntries(entries) {
  const list = $("fs-list");
  list.innerHTML = "";
  if (!entries || !entries.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "暂无内容";
    list.appendChild(empty);
    updateFsConfirmState();
    return;
  }

  for (const entry of entries) {
    const row = document.createElement("div");
    row.className = "fs-entry";

    if (entry.is_dir) {
      row.insertAdjacentHTML("beforeend", FOLDER_ENTRY_ICON);

      const name = document.createElement("span");
      name.className = "fs-entry-name";
      name.textContent = entry.name;
      row.appendChild(name);

      const tag = document.createElement("span");
      tag.className = "badge";
      tag.textContent = "目录";
      row.appendChild(tag);

      row.addEventListener("click", () => {
        loadFsList(entry.path).catch((err) => showToast(err.message));
      });
    } else {
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = fsState.selectedPaths.has(entry.path);
      if (chk.checked) {
        row.classList.add("selected");
      }

      const toggle = (checked) => {
        if (checked) {
          fsState.selectedPaths.add(entry.path);
        } else {
          fsState.selectedPaths.delete(entry.path);
        }
        chk.checked = checked;
        row.classList.toggle("selected", checked);
        updateFsConfirmState();
      };

      chk.addEventListener("click", (e) => {
        e.stopPropagation();
        toggle(chk.checked);
      });
      row.addEventListener("click", () => {
        toggle(!fsState.selectedPaths.has(entry.path));
      });

      const name = document.createElement("span");
      name.className = "fs-entry-name";
      name.textContent = entry.name;

      row.appendChild(chk);
      row.appendChild(name);
    }

    list.appendChild(row);
  }
  updateFsConfirmState();
}

async function loadFsList(pathStr = "") {
  const includeFiles = fsState.mode === "files" ? "1" : "0";
  const query = new URLSearchParams({
    include_files: includeFiles,
    mode: fsState.browseKind || "media",
  });
  if (pathStr) {
    query.set("path", pathStr);
  }
  const res = await api(`/api/fs/list?${query.toString()}`);
  const data = res.data;
  fsState.currentPath = data.current_path || "";
  fsState.parentPath = data.parent_path || null;
  $("fs-path-input").value = fsState.currentPath;
  $("btn-fs-up").disabled = !fsState.parentPath;
  renderFsRoots(data.roots || []);
  renderFsEntries(data.entries || []);
}

async function openFsModal({
  mode = "folder",
  browseKind = "media",
  targetInputId = null,
} = {}) {
  fsState.mode = mode;
  fsState.browseKind = browseKind;
  fsState.targetInputId = targetInputId;
  fsState.selectedPaths = new Set();
  $("fs-modal-title").textContent = FS_TITLES[mode] || "选择目录";
  const initialPath = targetInputId ? $(targetInputId).value.trim() : "";
  try {
    await loadFsList(initialPath);
  } catch {
    await loadFsList("");
  }
  $("fs-modal").classList.remove("hidden");
}

function closeFsModal() {
  $("fs-modal").classList.add("hidden");
}

async function startMux(confirmedOverwrite = false) {
  try {
    const res = await api("/api/queue/start", "POST", {
      confirmed_overwrite: confirmedOverwrite,
    });
    if (res.status === 409 && res.data.needs_confirm) {
      const box = $("confirm-conflicts");
      box.innerHTML = "";
      for (const p of res.data.conflicts || []) {
        const line = document.createElement("div");
        line.className = "queue-path";
        line.textContent = p;
        box.appendChild(line);
      }
      $("confirm-modal").classList.remove("hidden");
      return;
    }
    $("confirm-modal").classList.add("hidden");
    applyState(res.data.state);
    switchTab("queue");
  } catch (err) {
    showToast(err.message);
  }
}

function resetMakemkvUnlockClicks() {
  state.makemkvUnlockClicks = 0;
  if (state.makemkvUnlockTimer) {
    clearTimeout(state.makemkvUnlockTimer);
    state.makemkvUnlockTimer = null;
  }
}

function openUnlockModal() {
  resetMakemkvUnlockClicks();
  const inp = $("input-unlock-passcode");
  const errEl = $("unlock-error");
  inp.value = "";
  errEl.textContent = "";
  errEl.classList.add("hidden");
  $("unlock-modal").classList.remove("hidden");
  inp.focus();
}

function closeUnlockModal() {
  $("unlock-modal").classList.add("hidden");
  $("input-unlock-passcode").value = "";
  const errEl = $("unlock-error");
  errEl.textContent = "";
  errEl.classList.add("hidden");
}

function bindEvents() {
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("tool-status-pill").addEventListener("click", () => switchTab("settings"));

  $("btn-refresh-media").addEventListener("click", async () => {
    try {
      const res = await api("/api/media/scan", "POST", {});
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-pick-folder").addEventListener("click", async () => {
    try {
      const res = await api("/api/dialog/folder", "POST", { replace: true });
      if (res.data.supported && res.data.state) {
        applyState(res.data.state);
      } else if (!res.data.supported) {
        await openFsModal({ mode: "folder", browseKind: "media" });
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-pick-files").addEventListener("click", async () => {
    const hasOpenProject = Boolean(state.data?.imported_paths?.length);
    try {
      const res = await api("/api/dialog/files", "POST", {
        replace: !hasOpenProject,
      });
      if (res.data.supported && res.data.state) {
        applyState(res.data.state);
      } else if (!res.data.supported) {
        await openFsModal({ mode: "files", browseKind: "media" });
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  $("select-priority").addEventListener("change", async (e) => {
    try {
      const res = await api("/api/settings", "POST", {
        default_priority_key: e.target.value,
      });
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-clear").addEventListener("click", async () => {
    try {
      const res = await api("/api/clear", "POST", {});
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-start-mux").addEventListener("click", () => startMux(false));
  $("btn-confirm-cancel").addEventListener("click", () =>
    $("confirm-modal").classList.add("hidden")
  );
  $("btn-confirm-ok").addEventListener("click", () => startMux(true));
  $("btn-close-preview").addEventListener("click", () =>
    $("preview-modal").classList.add("hidden")
  );

  $("select-bdmv-playlist").addEventListener("change", async (e) => {
    if (!state.selectedVideoId) return;
    try {
      const res = await api("/api/episode/override", "POST", {
        video_id: state.selectedVideoId,
        playlist_name: e.target.value,
      });
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("input-ep-output-name").addEventListener("change", async (e) => {
    if (!state.selectedVideoId) return;
    try {
      const res = await api("/api/episode/override", "POST", {
        video_id: state.selectedVideoId,
        output_name: e.target.value,
      });
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  for (const [id, key] of [
    ["chk-keep-audio", "keep_original_audio"],
    ["chk-keep-subs", "keep_original_subs"],
    ["chk-attach-fonts", "attach_fonts"],
  ]) {
    $(id).addEventListener("change", async (e) => {
      if (!state.selectedVideoId) return;
      try {
        const res = await api("/api/episode/override", "POST", {
          video_id: state.selectedVideoId,
          [key]: e.target.checked,
        });
        applyState(res.data);
      } catch (err) {
        showToast(err.message);
      }
    });
  }

  $("btn-ep-bdinfo").addEventListener("click", () => {
    if (!state.selectedVideoId) return;
    $("bdinfo-textarea").value = "";
    $("bdinfo-modal").classList.remove("hidden");
  });

  $("btn-bdinfo-cancel").addEventListener("click", () => {
    $("bdinfo-modal").classList.add("hidden");
  });

  $("btn-bdinfo-apply").addEventListener("click", async () => {
    if (!state.selectedVideoId) return;
    const rawText = $("bdinfo-textarea").value;
    try {
      const res = await api("/api/episode/bdinfo", "POST", {
        video_id: state.selectedVideoId,
        raw_text: rawText,
      });
      $("bdinfo-modal").classList.add("hidden");
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-ep-preview").addEventListener("click", () => {
    if (state.selectedVideoId) {
      openPreviewModal(state.selectedVideoId);
    }
  });

  $("btn-ep-reset").addEventListener("click", async () => {
    if (!state.selectedVideoId) return;
    try {
      const res = await api("/api/episode/reset", "POST", {
        video_id: state.selectedVideoId,
      });
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-group-sync").addEventListener("click", async () => {
    if (!state.selectedGroupKey || !state.selectedVideoId) return;
    try {
      const res = await api("/api/group/sync", "POST", {
        group_key: state.selectedGroupKey,
        source_video_id: state.selectedVideoId,
      });
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-retry-failed").addEventListener("click", async () => {
    try {
      const res = await api("/api/queue/retry", "POST", { failed_only: true });
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-clear-done").addEventListener("click", async () => {
    try {
      const res = await api("/api/queue/clear_done", "POST", {});
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-cancel-all").addEventListener("click", async () => {
    try {
      const res = await api("/api/queue/cancel", "POST", {});
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-set-input-browse").addEventListener("click", async () => {
    try {
      const res = await api("/api/dialog/output_dir", "POST", {});
      if (res.data.supported && res.data.path) {
        $("set-input-dir").value = res.data.path;
      } else if (!res.data.supported) {
        await openFsModal({
          mode: "output_dir",
          browseKind: "media",
          targetInputId: "set-input-dir",
        });
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-set-browse").addEventListener("click", async () => {
    try {
      const res = await api("/api/dialog/output_dir", "POST", {});
      if (res.data.supported && res.data.path) {
        $("set-output-dir").value = res.data.path;
      } else if (!res.data.supported) {
        await openFsModal({
          mode: "output_dir",
          browseKind: "output",
          targetInputId: "set-output-dir",
        });
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-fs-close").addEventListener("click", closeFsModal);
  $("btn-fs-cancel").addEventListener("click", closeFsModal);
  $("btn-fs-up").addEventListener("click", () => {
    if (fsState.parentPath) {
      loadFsList(fsState.parentPath).catch((err) => showToast(err.message));
    }
  });
  $("btn-fs-go").addEventListener("click", () => {
    const p = $("fs-path-input").value.trim();
    if (p) {
      loadFsList(p).catch((err) => showToast(err.message));
    }
  });
  $("fs-path-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      $("btn-fs-go").click();
    }
  });
  $("btn-fs-confirm").addEventListener("click", async () => {
    try {
      if (fsState.mode === "files") {
        if (!fsState.selectedPaths.size) return;
        const hasOpenProject = Boolean(state.data?.imported_paths?.length);
        const res = await api("/api/import", "POST", {
          paths: Array.from(fsState.selectedPaths),
          replace: !hasOpenProject,
        });
        closeFsModal();
        applyState(res.data);
      } else if (fsState.mode === "folder") {
        if (!fsState.currentPath) return;
        const res = await api("/api/import", "POST", {
          paths: [fsState.currentPath],
          replace: true,
        });
        closeFsModal();
        applyState(res.data);
      } else if (fsState.mode === "output_dir") {
        if (!fsState.currentPath) return;
        if (fsState.targetInputId) {
          $(fsState.targetInputId).value = fsState.currentPath;
        }
        closeFsModal();
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-detect-tools").addEventListener("click", async () => {
    try {
      await api("/api/settings", "POST", {
        mkvmerge_path: $("set-mkvmerge-path").value.trim(),
      });
      const res = await api("/api/state");
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-clear-password").addEventListener("click", async () => {
    try {
      const res = await api("/api/settings", "POST", { clear_password: true });
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-apply-makemkv-key").addEventListener("click", async () => {
    const inp = $("set-makemkv-key");
    const val = inp.value.trim();
    if (!val) {
      state.makemkvUnlockClicks += 1;
      if (state.makemkvUnlockTimer) {
        clearTimeout(state.makemkvUnlockTimer);
      }
      if (state.makemkvUnlockClicks >= 7) {
        openUnlockModal();
      } else {
        state.makemkvUnlockTimer = setTimeout(() => {
          resetMakemkvUnlockClicks();
        }, 5000);
      }
      return;
    }
    resetMakemkvUnlockClicks();
    try {
      const res = await api("/api/makemkv/key", "POST", {
        action: "set",
        key: val,
      });
      inp.value = "";
      if (res.data.state) {
        applyState(res.data.state);
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  $("set-makemkv-key").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      $("btn-apply-makemkv-key").click();
    }
  });

  $("btn-refresh-makemkv-key").addEventListener("click", async () => {
    resetMakemkvUnlockClicks();
    try {
      const res = await api("/api/makemkv/key", "POST", { action: "refresh" });
      $("set-makemkv-key").value = "";
      if (res.data.state) {
        applyState(res.data.state);
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-unlock-cancel").addEventListener("click", closeUnlockModal);

  $("btn-unlock-confirm").addEventListener("click", async () => {
    const passcode = $("input-unlock-passcode").value;
    const errEl = $("unlock-error");
    errEl.classList.add("hidden");
    errEl.textContent = "";
    try {
      const res = await api("/api/makemkv/key", "POST", {
        action: "unlock",
        passcode,
      });
      closeUnlockModal();
      if (res.data.state) {
        applyState(res.data.state);
      }
      showToast("已解锁内置密钥", "ok");
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  $("input-unlock-passcode").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      $("btn-unlock-confirm").click();
    }
  });

  $("btn-logout").addEventListener("click", async () => {
    try {
      await api("/api/auth/logout", "POST", {});
      if (state.pollTimer) {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
      }
      await initApp();
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-auth-login").addEventListener("click", async () => {
    const password = $("input-auth-password").value;
    try {
      await api("/api/auth/login", "POST", { password });
      renderAuthModal({ auth_required: true, authenticated: true, setup_pending: false });
      await refresh();
    } catch (err) {
      showAuthError(err.message);
    }
  });

  $("btn-auth-save").addEventListener("click", async () => {
    const password = $("input-auth-password").value;
    try {
      await api("/api/auth/setup", "POST", { password, skip: false });
      renderAuthModal({ auth_required: true, authenticated: true, setup_pending: false });
      await refresh();
    } catch (err) {
      showAuthError(err.message);
    }
  });

  $("btn-auth-skip").addEventListener("click", async () => {
    try {
      await api("/api/auth/setup", "POST", { password: "", skip: true });
      renderAuthModal({ auth_required: false, authenticated: true, setup_pending: false });
      await refresh();
    } catch (err) {
      showAuthError(err.message);
    }
  });

  $("input-auth-password").addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    if (state.authMode === "login") {
      $("btn-auth-login").click();
    } else if (state.authMode === "setup") {
      $("btn-auth-save").click();
    }
  });

  $("btn-save-settings").addEventListener("click", async () => {
    try {
      const payload = {
        mkvmerge_path: $("set-mkvmerge-path").value.trim(),
        default_priority_key: $("set-priority").value,
        concurrency: Number($("set-concurrency").value || 1),
        duplicate_policy: $("set-duplicate").value,
        keep_original_audio: $("set-keep-audio").checked,
        keep_original_subs: $("set-keep-subs").checked,
        attach_fonts: $("set-attach-fonts").checked,
        input_dir: $("set-input-dir").value.trim(),
        output_dir: $("set-output-dir").value.trim(),
      };
      const rawMkKey = $("set-makemkv-key").value.trim();
      if (rawMkKey) {
        payload.makemkv_key = rawMkKey;
      }
      const newPassword = $("set-password").value;
      if (newPassword && newPassword.trim()) {
        payload.password = newPassword;
      }
      const res = await api("/api/settings", "POST", payload);
      $("set-makemkv-key").value = "";
      applyState(res.data);
      showToast("已保存", "ok");
    } catch (err) {
      showToast(err.message);
    }
  });

  const workbench = $("tab-workbench");
  const isExternalFileDrag = (e) =>
    !state.reorderingTrack &&
    Array.from(e.dataTransfer?.types || []).includes("Files");

  document.addEventListener("dragover", (e) => {
    if (!isExternalFileDrag(e)) return;
    e.preventDefault();
    workbench.classList.add("drag-active");
  });
  document.addEventListener("dragleave", (e) => {
    if (e.relatedTarget === null) {
      workbench.classList.remove("drag-active");
    }
  });
  document.addEventListener("drop", async (e) => {
    if (state.reorderingTrack) return;
    e.preventDefault();
    workbench.classList.remove("drag-active");
    const files = Array.from(e.dataTransfer?.files || []);
    const paths = files
      .map((f) => f.pywebviewFullPath || f.path || "")
      .filter(Boolean);
    if (paths.length) {
      const allSubs = paths.every((p) => {
        const idx = p.lastIndexOf(".");
        return idx >= 0 && SUB_EXTS.has(p.slice(idx).toLowerCase());
      });
      const replace = !(allSubs && state.data?.videos?.length > 0);
      try {
        const res = await api("/api/import", "POST", { paths, replace });
        applyState(res.data);
      } catch (err) {
        showToast(err.message);
      }
    }
  });
}

async function refresh() {
  const res = await api("/api/state");
  applyState(res.data);
}

async function initApp() {
  const statusRes = await api("/api/auth/status");
  const auth = statusRes.data || {};
  if (auth.auth_required && !auth.authenticated) {
    renderAuthModal(auth);
    return;
  }
  await refresh();
}

window.__mkvHubRefresh = () => initApp().catch(() => {});

document.addEventListener("DOMContentLoaded", () => {
  initLayoutAndSplitters();
  bindEvents();
  initApp().catch((err) => showToast(err.message));
});
