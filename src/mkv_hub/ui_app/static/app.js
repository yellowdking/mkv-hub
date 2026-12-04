const state = {
  data: null,
  selectedGroupKey: null,
  selectedVideoId: null,
  editingPresetId: null,
  pollTimer: null,
  importPathSeeded: false,
  authMode: null,
  makemkvUnlockClicks: 0,
  makemkvUnlockTimer: null,
};

const fsState = {
  mode: "folder",
  targetInputId: null,
  currentPath: "",
  parentPath: null,
  selectedPaths: new Set(),
};

const FS_TITLES = {
  folder: "选择文件夹",
  files: "选择文件",
  output_dir: "选择输出目录",
};

const TYPE_LABELS = {
  video: "视频",
  audio: "音轨",
  subtitle: "字幕",
};

const SOURCE_LABELS = {
  embedded: "内嵌",
  external: "外挂",
};

function $(id) {
  return document.getElementById(id);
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

function renderPresetSelect() {
  const select = $("select-preset");
  const presets = state.data?.presets || [];
  const activeId = state.data?.active_preset_id;
  select.innerHTML = "";
  for (const preset of presets) {
    const opt = document.createElement("option");
    opt.value = preset.id;
    opt.textContent = preset.name;
    if (preset.id === activeId) {
      opt.selected = true;
    }
    select.appendChild(opt);
  }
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
      opt.textContent = v.filename;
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

function renderGroups() {
  const groups = state.data?.groups || [];
  const dropzone = $("dropzone");
  const split = $("workbench-split");
  dropzone.classList.toggle("compact", groups.length > 0);
  split.classList.toggle("hidden", groups.length === 0);

  const list = $("group-list");
  list.innerHTML = "";
  const plansByVideo = state.data?.plans_by_video || {};

  for (const group of groups) {
    const card = document.createElement("div");
    card.className = "group-card";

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

    const badges = document.createElement("div");
    badges.className = "group-badges";
    const mBadge = document.createElement("span");
    mBadge.className =
      group.matched_count === group.total_videos && group.total_videos > 0
        ? "badge ok"
        : "badge";
    mBadge.textContent = `已匹配 ${group.matched_count}/${group.total_videos}`;
    badges.appendChild(mBadge);
    if (group.ambiguous_count > 0) {
      const aBadge = document.createElement("span");
      aBadge.className = "badge warn";
      aBadge.textContent = `待确认 ${group.ambiguous_count}`;
      badges.appendChild(aBadge);
    }
    head.appendChild(badges);
    card.appendChild(head);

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
      name.textContent = v.filename;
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
      const st = document.createElement("span");
      if (hasAmb) {
        st.className = "badge warn";
        st.textContent = "待确认";
      } else if (hasConf) {
        st.className = "badge ok";
        st.textContent = "已匹配";
      } else {
        st.className = "badge";
        st.textContent = "未匹配";
      }
      rightBadges.appendChild(st);
      item.appendChild(rightBadges);
      epList.appendChild(item);
    }
    card.appendChild(epList);
    list.appendChild(card);
  }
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

  $("ep-source-name").textContent = plan.video_filename;
  $("ep-conflict-badge").classList.toggle("hidden", !plan.duplicate_conflict);

  const ov = state.data?.overrides_by_video?.[vid] || {};
  const preset = (state.data?.presets || []).find(
    (p) => p.id === state.data?.active_preset_id
  );
  $("input-ep-output-name").value = ov.output_name ?? plan.output_filename;
  $("chk-keep-audio").checked =
    ov.keep_original_audio ?? preset?.keep_original_audio ?? true;
  $("chk-keep-subs").checked =
    ov.keep_original_subs ?? preset?.keep_original_subs ?? false;
  $("chk-attach-fonts").checked =
    ov.attach_fonts ?? preset?.attach_fonts ?? true;

  const tbody = $("tracks-tbody");
  tbody.innerHTML = "";
  const languages = state.data?.language_labels || [];
  const tracks = plan.tracks || [];

  for (let idx = 0; idx < tracks.length; idx += 1) {
    const track = tracks[idx];
    const tr = document.createElement("tr");
    if (!track.enabled) {
      tr.classList.add("disabled-row");
    }

    // 保留
    const tdKeep = document.createElement("td");
    const chkKeep = document.createElement("input");
    chkKeep.type = "checkbox";
    chkKeep.checked = Boolean(track.enabled);
    chkKeep.disabled = Boolean(track.disabled_reason);
    chkKeep.addEventListener("change", () =>
      patchTrack(vid, track.track_key, { enabled: chkKeep.checked })
    );
    tdKeep.appendChild(chkKeep);
    tr.appendChild(tdKeep);

    // 类型
    const tdType = document.createElement("td");
    tdType.textContent = TYPE_LABELS[track.track_type] || track.track_type;
    if (track.codec_label) {
      const cb = document.createElement("span");
      cb.className = "badge codec-badge";
      cb.textContent = track.codec_label;
      tdType.appendChild(cb);
    }
    tr.appendChild(tdType);

    // 来源
    const tdSrc = document.createElement("td");
    tdSrc.textContent =
      track.source === "external"
        ? `${SOURCE_LABELS.external} ${track.filename}`
        : SOURCE_LABELS.embedded;
    tr.appendChild(tdSrc);

    // 语言
    const tdLang = document.createElement("td");
    if (track.track_type === "video") {
      tdLang.textContent = "-";
    } else {
      const selLang = document.createElement("select");
      selLang.className = "select";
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
      tdLang.appendChild(selLang);
    }
    tr.appendChild(tdLang);

    // 轨道名
    const tdName = document.createElement("td");
    const inpName = document.createElement("input");
    inpName.type = "text";
    inpName.className = "input";
    inpName.placeholder = "轨道名";
    inpName.value = track.track_name || "";
    inpName.addEventListener("change", () =>
      patchTrack(vid, track.track_key, { track_name: inpName.value })
    );
    tdName.appendChild(inpName);
    tr.appendChild(tdName);

    // 默认
    const tdDef = document.createElement("td");
    if (track.track_type === "video") {
      tdDef.textContent = "-";
    } else {
      const chkDef = document.createElement("input");
      chkDef.type = "checkbox";
      chkDef.checked = Boolean(track.is_default);
      chkDef.disabled = !track.enabled;
      chkDef.addEventListener("change", () =>
        patchTrack(vid, track.track_key, { is_default: chkDef.checked })
      );
      tdDef.appendChild(chkDef);
    }
    tr.appendChild(tdDef);

    // 强制
    const tdForced = document.createElement("td");
    if (track.track_type !== "subtitle") {
      tdForced.textContent = "-";
    } else {
      const chkForced = document.createElement("input");
      chkForced.type = "checkbox";
      chkForced.checked = Boolean(track.is_forced);
      chkForced.disabled = !track.enabled;
      chkForced.addEventListener("change", () =>
        patchTrack(vid, track.track_key, { is_forced: chkForced.checked })
      );
      tdForced.appendChild(chkForced);
    }
    tr.appendChild(tdForced);

    // 顺序
    const tdOrder = document.createElement("td");
    const orderBox = document.createElement("div");
    orderBox.className = "order-btns";

    const btnUp = document.createElement("button");
    btnUp.type = "button";
    btnUp.className = "btn small";
    btnUp.textContent = "↑";
    btnUp.disabled = idx === 0;
    btnUp.addEventListener("click", () => moveTrack(vid, tracks, idx, -1));
    orderBox.appendChild(btnUp);

    const btnDown = document.createElement("button");
    btnDown.type = "button";
    btnDown.className = "btn small";
    btnDown.textContent = "↓";
    btnDown.disabled = idx === tracks.length - 1;
    btnDown.addEventListener("click", () => moveTrack(vid, tracks, idx, 1));
    orderBox.appendChild(btnDown);

    tdOrder.appendChild(orderBox);
    tr.appendChild(tdOrder);

    // 状态
    const tdReason = document.createElement("td");
    if (track.disabled_reason) {
      const sp = document.createElement("span");
      sp.className = "badge danger";
      sp.textContent = track.disabled_reason;
      tdReason.appendChild(sp);
    }
    tr.appendChild(tdReason);

    tbody.appendChild(tr);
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

async function moveTrack(videoId, tracks, idx, delta) {
  const targetIdx = idx + delta;
  if (targetIdx < 0 || targetIdx >= tracks.length) return;
  const order = tracks.map((t) => t.track_key);
  const tmp = order[idx];
  order[idx] = order[targetIdx];
  order[targetIdx] = tmp;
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

function formatJobStatus(job) {
  if (job.status === "waiting") return "等待";
  if (job.status === "running") return `混流中 ${job.progress}%`;
  if (job.status === "done") return job.error_message === "已跳过" ? "已跳过" : "完成";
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
    card.className = "queue-card";

    const top = document.createElement("div");
    top.className = "queue-top";

    const title = document.createElement("span");
    title.className = "queue-title";
    title.textContent = job.title;
    top.appendChild(title);

    const actions = document.createElement("div");
    actions.className = "queue-actions";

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
    fill.style.width = `${job.status === "done" ? 100 : job.progress}%`;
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

function renderPresets() {
  const presets = state.data?.presets || [];
  const priorities = state.data?.priority_keys || [];
  const prioSel = $("preset-priority");
  prioSel.innerHTML = "";
  for (const key of priorities) {
    const opt = document.createElement("option");
    opt.value = key;
    opt.textContent = key;
    prioSel.appendChild(opt);
  }

  if (!presets.some((p) => p.id === state.editingPresetId)) {
    state.editingPresetId = state.data?.active_preset_id || presets[0]?.id || null;
  }

  const list = $("preset-list");
  list.innerHTML = "";
  for (const p of presets) {
    const item = document.createElement("div");
    item.className = "preset-item";
    if (p.id === state.editingPresetId) {
      item.classList.add("active");
    }
    item.addEventListener("click", () => {
      state.editingPresetId = p.id;
      renderPresets();
    });

    const name = document.createElement("span");
    name.textContent = p.name;
    item.appendChild(name);

    if (p.id === state.data?.active_preset_id) {
      const b = document.createElement("span");
      b.className = "badge ok";
      b.textContent = "已应用";
      item.appendChild(b);
    }
    list.appendChild(item);
  }

  const current = presets.find((p) => p.id === state.editingPresetId);
  if (current) {
    $("preset-name").value = current.name || "";
    $("preset-priority").value = current.default_priority_key || "双语优先";
    $("preset-duplicate").value = current.duplicate_policy || "rename";
    $("preset-template").value = current.filename_template || "{name}";
    $("preset-output-dir").value = current.output_dir || "";
    $("preset-keep-audio").checked = Boolean(current.keep_original_audio);
    $("preset-keep-subs").checked = Boolean(current.keep_original_subs);
    $("preset-attach-fonts").checked = Boolean(current.attach_fonts);
    $("preset-drop-compat").checked = Boolean(current.drop_compat_audio ?? true);
  } else {
    $("preset-name").value = "";
    $("preset-priority").value = priorities[0] || "双语优先";
    $("preset-duplicate").value = "rename";
    $("preset-template").value = "{name}";
    $("preset-output-dir").value = "";
    $("preset-keep-audio").checked = true;
    $("preset-keep-subs").checked = false;
    $("preset-attach-fonts").checked = true;
    $("preset-drop-compat").checked = true;
  }
}

function renderSettings() {
  const s = state.data?.settings || {};
  const tools = state.data?.tools || {};
  const auth = state.data?.auth || {};
  $("set-mkvmerge-path").value = s.mkvmerge_path || tools.mkvmerge_path || "";
  $("set-concurrency").value = String(s.concurrency || 1);
  $("set-duplicate").value = s.duplicate_policy || "rename";
  $("set-input-dir").value = s.input_dir || "";
  $("set-output-dir").value = s.output_dir || "";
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
  const inpPath = $("input-import-path");
  if (
    !state.importPathSeeded &&
    inpPath &&
    !inpPath.value.trim() &&
    nextData?.settings?.input_dir
  ) {
    inpPath.value = nextData.settings.input_dir;
    state.importPathSeeded = true;
  }
  ensureSelections();
  renderTopbar();
  renderAuthModal(nextData?.auth);
  renderPresetSelect();
  renderPending();
  renderGroups();
  renderInspector();
  renderQueue();
  renderPresets();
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
      const tag = document.createElement("span");
      tag.className = "badge";
      tag.textContent = "目录";
      row.appendChild(tag);

      const name = document.createElement("span");
      name.className = "fs-entry-name";
      name.textContent = entry.name;
      row.appendChild(name);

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
  const query = new URLSearchParams({ include_files: includeFiles });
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

async function openFsModal({ mode = "folder", targetInputId = null } = {}) {
  fsState.mode = mode;
  fsState.targetInputId = targetInputId;
  fsState.selectedPaths = new Set();
  $("fs-modal-title").textContent = FS_TITLES[mode] || "选择文件夹";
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

  $("btn-pick-files").addEventListener("click", async () => {
    try {
      const res = await api("/api/dialog/files", "POST", {});
      if (res.data.supported && res.data.state) {
        applyState(res.data.state);
      } else if (!res.data.supported) {
        await openFsModal({ mode: "files" });
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-pick-folder").addEventListener("click", async () => {
    try {
      const res = await api("/api/dialog/folder", "POST", {});
      if (res.data.supported && res.data.state) {
        applyState(res.data.state);
      } else if (!res.data.supported) {
        await openFsModal({ mode: "folder" });
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-import-path").addEventListener("click", async () => {
    const raw = $("input-import-path").value.trim();
    if (!raw) return;
    try {
      const paths = raw
        .split(/[;\n]/)
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await api("/api/import", "POST", { paths });
      $("input-import-path").value = "";
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("input-import-path").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      $("btn-import-path").click();
    }
  });

  $("btn-rematch").addEventListener("click", async () => {
    try {
      const res = await api("/api/rematch", "POST", {});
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

  $("select-preset").addEventListener("change", async (e) => {
    try {
      const res = await api("/api/presets/select", "POST", {
        preset_id: e.target.value,
      });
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

  $("btn-new-preset").addEventListener("click", () => {
    state.editingPresetId = "__new__";
    renderPresets();
  });

  $("btn-save-preset").addEventListener("click", async () => {
    try {
      const payload = {
        id: state.editingPresetId && state.editingPresetId !== "__new__" ? state.editingPresetId : "",
        name: $("preset-name").value.trim(),
        default_priority_key: $("preset-priority").value,
        duplicate_policy: $("preset-duplicate").value,
        filename_template: $("preset-template").value.trim() || "{name}",
        output_dir: $("preset-output-dir").value.trim(),
        keep_original_audio: $("preset-keep-audio").checked,
        keep_original_subs: $("preset-keep-subs").checked,
        attach_fonts: $("preset-attach-fonts").checked,
        drop_compat_audio: $("preset-drop-compat").checked,
      };
      const res = await api("/api/presets", "POST", payload);
      const saved = (res.data.presets || []).find((p) => p.name === payload.name);
      if (saved) state.editingPresetId = saved.id;
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-apply-preset").addEventListener("click", async () => {
    if (!state.editingPresetId || state.editingPresetId === "__new__") return;
    try {
      const res = await api("/api/presets/select", "POST", {
        preset_id: state.editingPresetId,
      });
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-delete-preset").addEventListener("click", async () => {
    if (!state.editingPresetId || state.editingPresetId === "__new__") return;
    try {
      const res = await api(
        `/api/presets/${encodeURIComponent(state.editingPresetId)}`,
        "DELETE"
      );
      applyState(res.data);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-preset-browse").addEventListener("click", async () => {
    try {
      const res = await api("/api/dialog/output_dir", "POST", {});
      if (res.data.supported && res.data.path) {
        $("preset-output-dir").value = res.data.path;
      } else if (!res.data.supported) {
        await openFsModal({
          mode: "output_dir",
          targetInputId: "preset-output-dir",
        });
      }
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
        const res = await api("/api/import", "POST", {
          paths: Array.from(fsState.selectedPaths),
        });
        closeFsModal();
        applyState(res.data);
      } else if (fsState.mode === "folder") {
        if (!fsState.currentPath) return;
        const res = await api("/api/import", "POST", {
          paths: [fsState.currentPath],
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
        concurrency: Number($("set-concurrency").value || 1),
        duplicate_policy: $("set-duplicate").value,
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
    } catch (err) {
      showToast(err.message);
    }
  });

  const dropzone = $("dropzone");
  document.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("drag-active");
  });
  document.addEventListener("dragleave", (e) => {
    if (e.relatedTarget === null) {
      dropzone.classList.remove("drag-active");
    }
  });
  document.addEventListener("drop", async (e) => {
    e.preventDefault();
    dropzone.classList.remove("drag-active");
    const files = Array.from(e.dataTransfer?.files || []);
    const paths = files
      .map((f) => f.pywebviewFullPath || f.path || "")
      .filter(Boolean);
    if (paths.length) {
      try {
        const res = await api("/api/import", "POST", { paths });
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
  bindEvents();
  initApp().catch((err) => showToast(err.message));
});
