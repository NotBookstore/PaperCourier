"use strict";

(() => {
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  const state = {
    view: "overview",
    status: null,
    pending: { items: [], count: 0, max: 20 },
    jobs: [],
    conversations: [],
    activeId: null,
    messages: [],
    settings: null,
    printers: null,
    blacklist: [],
    auth: null,
    started: false,
    ws: null,
    statusTimer: null,
    messageTimer: null,
  };

  const VIEWS = {
    overview: ["概览", "所有用户共享同一个预打印列表"],
    chats: ["会话", "查看私聊与群聊记录，管理黑名单"],
    jobs: ["打印记录", "每次打印的进度与结果"],
    settings: ["设置", "打印机、接入、列表限制和聊天关键词"],
  };

  const STATUS_TEXT = {
    pending: "等待中",
    printing: "打印中",
    printed: "已打印",
    failed: "打印失败",
    cancelled: "已取消",
    requeued: "已重新加入",
  };

  let toastTimer = null;

  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function formatDate(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function formatShort(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
  }

  function toast(message, isError = false) {
    const node = $("#toast");
    node.textContent = String(message);
    node.classList.toggle("error", Boolean(isError));
    node.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      node.hidden = true;
    }, isError ? 5200 : 2800);
  }

  async function copyText(text) {
    const value = String(text || "");
    if (!value) return;
    let copied = false;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        try {
          await navigator.clipboard.writeText(value);
          copied = true;
        } catch (error) {
          copied = false;
        }
      }
      if (!copied) {
        const input = document.createElement("textarea");
        input.value = value;
        input.setAttribute("readonly", "");
        input.style.position = "fixed";
        input.style.top = "0";
        input.style.left = "0";
        input.style.opacity = "0";
        document.body.append(input);
        input.focus();
        input.select();
        input.setSelectionRange(0, value.length);
        copied = document.execCommand("copy");
        input.remove();
      }
    } catch (error) {
      copied = false;
    }
    if (copied) {
      toast("已复制 OpenID");
    } else {
      toast("复制失败，请手动选择 OpenID", true);
    }
  }

  async function api(path, options = {}) {
    const opts = { ...options };
    opts.headers = { ...(options.headers || {}) };
    if (opts.body && !(opts.body instanceof FormData)) {
      opts.headers["Content-Type"] = "application/json";
    }
    const response = await fetch(path, opts);
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok) {
      if (response.status === 401 && !path.startsWith("/api/auth/")) {
        showAuthGate("login", "登录已过期，请重新登录");
      }
      const detail = data && data.detail ? data.detail : response.statusText;
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return data;
  }

  // -------------------------------------------------------------------- auth
  function showAuthGate(mode, message = "") {
    state.authMode = mode;
    state.started = false;
    if (state.statusTimer) {
      clearInterval(state.statusTimer);
      state.statusTimer = null;
    }
    if (state.messageTimer) {
      clearInterval(state.messageTimer);
      state.messageTimer = null;
    }
    if (state.ws) {
      try {
        state.ws.close();
      } catch {
        /* noop */
      }
      state.ws = null;
    }
    const setup = mode === "setup";
    $("#auth-gate").hidden = false;
    document.body.classList.add("auth-locked");
    $("#auth-subtitle").textContent = setup
      ? "首次使用，请设置网页密码"
      : "请输入网页密码以进入管理台";
    $("#auth-password-label").textContent = setup ? "设置密码（至少 8 位）" : "密码";
    $("#auth-confirm-field").hidden = !setup;
    $("#auth-confirm").required = setup;
    $("#auth-submit").textContent = setup ? "设置密码并进入" : "登录";
    $("#auth-error").textContent = message;
    $("#auth-password").value = "";
    $("#auth-confirm").value = "";
    setTimeout(() => $("#auth-password").focus(), 30);
  }

  function hideAuthGate() {
    $("#auth-gate").hidden = true;
    document.body.classList.remove("auth-locked");
  }

  async function bootstrapAuth() {
    let status;
    try {
      status = await api("/api/auth/status");
    } catch {
      showAuthGate("login", "无法连接服务器，请检查服务是否运行");
      return;
    }
    state.auth = status;
    if (!status.configured) {
      showAuthGate("setup");
      return;
    }
    if (!status.authenticated) {
      showAuthGate("login");
      return;
    }
    hideAuthGate();
    startApp();
  }

  async function submitAuth(event) {
    event.preventDefault();
    const setup = state.authMode === "setup";
    const password = $("#auth-password").value;
    const confirm = $("#auth-confirm").value;
    const remember = $("#auth-remember").checked;
    const errorNode = $("#auth-error");
    errorNode.textContent = "";
    if (password.length < 8) {
      errorNode.textContent = "密码至少需要 8 位";
      return;
    }
    if (setup && password !== confirm) {
      errorNode.textContent = "两次输入的密码不一致";
      return;
    }
    const button = $("#auth-submit");
    button.disabled = true;
    try {
      const path = setup ? "/api/auth/setup" : "/api/auth/login";
      await api(path, {
        method: "POST",
        body: JSON.stringify({ password, remember }),
      });
      state.auth = await api("/api/auth/status");
      hideAuthGate();
      startApp();
    } catch (error) {
      errorNode.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  }

  async function logout() {
    try {
      await api("/api/auth/logout", { method: "POST" });
    } catch {
      /* ignore */
    }
    location.reload();
  }

  async function changePassword() {
    const current = $("#current-password").value;
    const next = $("#new-password").value;
    const confirm = $("#new-password-confirm").value;
    if (next.length < 8) {
      toast("新密码至少需要 8 位", true);
      return;
    }
    if (next !== confirm) {
      toast("两次输入的新密码不一致", true);
      return;
    }
    try {
      await api("/api/auth/password", {
        method: "POST",
        body: JSON.stringify({ current_password: current, new_password: next }),
      });
      $("#current-password").value = "";
      $("#new-password").value = "";
      $("#new-password-confirm").value = "";
      toast("密码已修改，其他设备已退出登录");
    } catch (error) {
      toast(error.message, true);
    }
  }

  function setView(view, updateHash = true) {
    if (!VIEWS[view]) return;
    state.view = view;
    if (updateHash && location.hash !== `#${view}`) {
      history.replaceState(null, "", `#${view}`);
    }
    $$(".nav-item").forEach((button) => {
      button.classList.toggle("is-active", button.dataset.view === view);
    });
    $$(".view").forEach((section) => {
      section.classList.toggle("is-active", section.id === `view-${view}`);
    });
    $("#view-title").textContent = VIEWS[view][0];
    $("#view-subtitle").textContent = VIEWS[view][1];
    if (view === "chats") {
      loadConversations();
      if (state.activeId) loadMessages(state.activeId, true);
    } else if (view === "jobs") {
      loadJobs();
    } else if (view === "settings") {
      loadSettings();
      loadPrinters();
      loadBlacklist();
    }
  }

  // ---------------------------------------------------------------- loaders
  async function loadStatus() {
    try {
      state.status = await api("/api/status");
      renderStatus();
    } catch (error) {
      console.error(error);
    }
  }

  async function loadPending() {
    try {
      state.pending = await api("/api/pending");
      renderPending();
      renderStats();
    } catch (error) {
      console.error(error);
    }
  }

  async function loadJobs() {
    try {
      const data = await api("/api/jobs");
      state.jobs = data.jobs || [];
      renderJobs();
    } catch (error) {
      console.error(error);
    }
  }

  async function loadSettings() {
    try {
      state.settings = await api("/api/settings");
      renderSettings();
    } catch (error) {
      console.error(error);
    }
  }

  async function loadPrinters() {
    try {
      state.printers = await api("/api/printers");
      renderPrinterOptions();
      renderStatus();
    } catch (error) {
      console.error(error);
    }
  }

  async function loadBlacklist() {
    try {
      const data = await api("/api/blacklist");
      state.blacklist = data.items || [];
      renderBlacklist();
      renderChatHead();
    } catch (error) {
      console.error(error);
    }
  }

  async function loadConversations() {
    try {
      const data = await api("/api/conversations");
      state.conversations = data.items || [];
      renderConversations();
    } catch (error) {
      console.error(error);
    }
  }

  async function loadMessages(conversationId, keepPosition = false) {
    if (!conversationId) return;
    try {
      const data = await api(`/api/conversations/${encodeURIComponent(conversationId)}/messages`);
      state.activeId = conversationId;
      state.messages = data.items || [];
      const conversation = data.conversation;
      if (conversation) {
        const index = state.conversations.findIndex((item) => item.id === conversationId);
        if (index >= 0) state.conversations[index] = { ...state.conversations[index], ...conversation };
        renderConversations();
      }
      renderMessages(keepPosition);
    } catch (error) {
      console.error(error);
      toast(error.message, true);
    }
  }

  // ---------------------------------------------------------------- renderers
  function renderStatus() {
    const status = state.status;
    if (!status) return;

    const qq = status.qq || {};
    const online = Boolean(qq.online);
    const qqText = online ? `QQ 在线` : qq.status === "connecting" ? "QQ 连接中" : "QQ 离线";
    const side = $("#side-qq");
    side.textContent = qqText;
    side.className = `pill ${online ? "ok" : qq.status === "connecting" ? "warn" : "bad"}`;
    $("#side-version").textContent = `v${status.version || ""}`;

    const connectPill = $("#qq-connect-pill");
    connectPill.textContent = online ? "已连接" : qq.status === "connecting" ? "连接中" : "未连接";
    connectPill.className = `pill ${online ? "ok" : qq.status === "connecting" ? "warn" : ""}`;
    const detail = $("#qq-detail");
    detail.textContent = online
      ? `机器人：${qq.bot_name || "PaperCourier"} · AppID ${qq.app_id || "-"} · ${qq.detail || ""}`
      : `${qq.detail || "尚未连接 QQ"}`;

    const printer = status.printer || {};
    const printerPill = $("#printer-pill");
    const configured = state.settings ? state.settings.printer_name : "";
    const defaultName = printer.default || configured || "";
    printerPill.textContent = printer.dry_run
      ? "演练模式"
      : defaultName
        ? `打印机：${defaultName}`
        : printer.available
          ? "未选择打印机"
          : "未检测到 CUPS";
    printerPill.className = `pill ${printer.dry_run ? "warn" : defaultName ? "ok" : "bad"}`;

    const settingsPill = $("#printer-settings-pill");
    if (settingsPill) {
      settingsPill.textContent = printer.dry_run
        ? "演练模式"
        : printer.available
          ? `${(printer.printers || []).length} 台打印机`
          : "CUPS 不可用";
      settingsPill.className = `pill ${printer.available ? (printer.dry_run ? "warn" : "ok") : "bad"}`;
    }

    const qqApp = $("#qq-app-id");
    if (qqApp && !qqApp.value && qq.app_id) qqApp.value = qq.app_id;

    renderStats();
    renderActiveJob();
  }

  function renderStats() {
    const status = state.status;
    const pending = state.pending || { count: 0, max: 20 };
    const active = status && status.active_job;
    const qq = status ? status.qq || {} : {};
    const printer = status ? status.printer || {} : {};
    const printerName = state.settings && state.settings.printer_name ? state.settings.printer_name : printer.default || "";
    const rows = [
      {
        label: "预打印列表",
        value: `${pending.count} / ${pending.max}`,
        note: pending.count >= pending.max ? "已满，需要打印或删除" : "所有用户共享",
      },
      {
        label: "默认打印机",
        value: printerName || "未设置",
        note: printer.dry_run ? "演练模式，不会实际出纸" : printer.available ? "CUPS 可用" : "未检测到 CUPS",
      },
      {
        label: "QQ 机器人",
        value: qq.online ? "在线" : qq.status === "connecting" ? "连接中" : "离线",
        note: qq.bot_name ? qq.bot_name : "等待接入",
      },
      {
        label: "当前任务",
        value: active ? `${active.printed + active.failed} / ${active.total}` : "空闲",
        note: active ? "正在打印，请稍候" : "没有进行中的打印",
      },
    ];
    $("#stats").innerHTML = rows
      .map(
        (row) => `
        <div class="stat">
          <div class="stat-label">${escapeHtml(row.label)}</div>
          <div class="stat-value" title="${escapeHtml(row.value)}">${escapeHtml(row.value)}</div>
          <div class="stat-note">${escapeHtml(row.note)}</div>
        </div>`,
      )
      .join("");

    const printButton = $("#print-all-btn");
    if (printButton) {
      printButton.disabled = pending.count === 0 || Boolean(active);
      printButton.title = active ? "已有打印任务正在进行" : pending.count === 0 ? "预打印列表是空的" : "";
    }
  }

  function renderPending() {
    const pending = state.pending || { items: [], count: 0, max: 20 };
    $("#pending-summary").textContent = `共 ${pending.count} 个文件 · 上限 ${pending.max} 个 · 所有用户共享`;
    const body = $("#pending-body");
    const empty = $("#pending-empty");
    if (!pending.items.length) {
      body.innerHTML = "";
      empty.hidden = false;
      renderStats();
      return;
    }
    empty.hidden = true;
    body.innerHTML = pending.items
      .map(
        (item) => `
        <tr>
          <td class="num mono">${item.index}</td>
          <td>
            <a class="file-name" href="${escapeHtml(item.download_url)}">${escapeHtml(item.original_name)}</a>
            <div class="file-sub">${escapeHtml(item.mime || "未知类型")}</div>
          </td>
          <td>${escapeHtml(item.user_name || (item.source === "web" ? "网页" : "QQ 用户"))}
            <div class="file-sub">${item.source === "web" ? "网页上传" : item.source === "retry" ? "重新加入" : item.source === "group" ? "QQ 群聊" : "QQ 私聊"}</div>
          </td>
          <td class="mono nowrap">${escapeHtml(item.size_text || "")}</td>
          <td class="mono nowrap">${escapeHtml(formatShort(item.created_at))}</td>
          <td class="actions-col">
            <button class="btn small danger-ghost" type="button" data-delete-pending="${escapeHtml(item.id)}">删除</button>
          </td>
        </tr>`,
      )
      .join("");
    renderStats();
  }

  function itemStatusText(status) {
    return STATUS_TEXT[status] || status || "";
  }

  function itemRows(items) {
    return (items || [])
      .map(
        (item) => `
        <div class="job-item">
          <span class="name" title="${escapeHtml(item.name)}">${escapeHtml(item.position)}. ${escapeHtml(item.name)}</span>
          ${item.error ? `<span class="muted" title="${escapeHtml(item.error)}">${escapeHtml(String(item.error).slice(0, 40))}</span>` : ""}
          <span class="status ${escapeHtml(item.status)}">${escapeHtml(itemStatusText(item.status))}</span>
        </div>`,
      )
      .join("");
  }

  function renderActiveJob() {
    const active = state.status && state.status.active_job;
    const panel = $("#active-job-panel");
    if (!active) {
      panel.hidden = true;
      return;
    }
    panel.hidden = false;
    const done = active.printed + active.failed;
    const percent = active.total ? Math.round((done / active.total) * 100) : 0;
    $("#active-job-summary").textContent =
      `成功 ${active.printed} 个 · 失败 ${active.failed} 个 · 共 ${active.total} 个`;
    $("#active-job-badge").textContent = "打印中";
    $("#active-progress").style.width = `${percent}%`;
    $("#active-items").innerHTML = itemRows(active.items);
  }

  function jobStatusLabel(job) {
    if (job.status === "printing") return ["打印中", "warn"];
    if (job.status === "completed") return ["全部成功", "ok"];
    if (job.status === "completed_with_errors") return ["部分失败", "bad"];
    if (job.status === "interrupted") return ["已中断", "warn"];
    if (job.status === "cancelled") return ["已取消", "warn"];
    if (job.status === "failed") return ["任务失败", "bad"];
    return [job.status, ""];
  }

  function renderJobs() {
    const jobs = state.jobs || [];
    const list = $("#jobs-list");
    $("#jobs-empty").hidden = jobs.length > 0;
    list.innerHTML = jobs
      .map((job) => {
        const [label, tone] = jobStatusLabel(job);
        const failed = (job.items || []).filter((item) => item.status === "failed").length;
        return `
        <div class="job-card">
          <div class="job-card-head">
            <div>
              <div class="job-title">${escapeHtml(job.total)} 个文件 · ${escapeHtml(job.requester_name || job.requester_id || "未知用户")}</div>
              <div class="job-meta">${escapeHtml(formatDate(job.created_at))} · ${job.source === "web" ? "网页发起" : job.source === "group" ? "QQ 群聊发起" : "QQ 私聊发起"} · #${escapeHtml(String(job.id).slice(0, 8))}</div>
            </div>
            <span class="pill ${tone}">${escapeHtml(label)}</span>
          </div>
          <div class="job-items">${itemRows(job.items)}</div>
          <div class="job-foot">
            <span class="muted">成功 ${job.printed} · 失败 ${job.failed}${job.finished_at ? ` · ${escapeHtml(formatDate(job.finished_at))} 完成` : ""}</span>
            <span class="job-foot-actions">
              ${job.status === "printing" ? `<button class="btn small danger-ghost" type="button" data-cancel-job="${escapeHtml(job.id)}">取消打印</button>` : ""}
              ${failed || (job.items || []).some((item) => item.status === "cancelled") ? `<button class="btn small ghost" type="button" data-retry-job="${escapeHtml(job.id)}">失败/取消文件重新加入</button>` : ""}
            </span>
          </div>
        </div>`;
      })
      .join("");
  }

  function renderConversations() {
    const list = $("#conversation-list");
    $("#conversation-summary").textContent = `${state.conversations.length} 个会话`;
    if (!state.conversations.length) {
      list.innerHTML = '<div class="empty">暂无会话</div>';
      return;
    }
    list.innerHTML = state.conversations
      .map(
        (item) => `
        <button class="conversation ${item.id === state.activeId ? "is-active" : ""}" type="button" data-conversation="${escapeHtml(item.id)}">
          <div class="conversation-title">${escapeHtml(item.title || item.id)}</div>
          <div class="conversation-last">${escapeHtml(item.last_message || "暂无消息")}</div>
        </button>`,
      )
      .join("");
  }

  function attachmentNames(message) {
    const list = Array.isArray(message.attachment) ? message.attachment : [];
    if (!list.length) return "";
    return list
      .map((item) => `<span class="attachment-chip">📎 ${escapeHtml(item.filename || "文件")}</span>`)
      .join(" ");
  }

  function renderMessages(keepPosition = false) {
    const list = $("#message-list");
    const active = state.conversations.find((item) => item.id === state.activeId);
    $("#chat-title").textContent = active ? active.title || state.activeId : "选择一个会话";
    $("#chat-subtitle").textContent = active
      ? `${state.messages.length} 条消息 · ${state.activeId}`
      : "在左侧查看私聊与群聊记录";
    renderChatHead();

    if (!state.activeId) {
      list.innerHTML = '<div class="empty">在左侧选择一个用户查看对话</div>';
      return;
    }
    if (!state.messages.length) {
      list.innerHTML = '<div class="empty">这个会话还没有消息</div>';
      return;
    }

    const nearBottom = !keepPosition || list.scrollHeight - list.scrollTop - list.clientHeight < 80;
    list.innerHTML = state.messages
      .map((message) => {
        const role = message.role === "bot" ? "bot" : "user";
        const name =
          role === "bot"
            ? "PaperCourier"
            : message.sender_name || active?.title || "用户";
        const sender =
          role !== "bot" &&
          message.sender_id &&
          String(active?.id || "").startsWith("group:")
            ? ` <span class="sender-id"><span class="mono">${escapeHtml(message.sender_id)}</span><button class="copy-btn" type="button" data-copy="${escapeHtml(message.sender_id)}" title="复制 OpenID">复制</button></span>`
            : "";
        const errorClass = message.status === "failed" ? " error" : "";
        const errorLine =
          message.error && message.status !== "sent" && message.status !== "received"
            ? `<div class="message-meta">${escapeHtml(message.error)}</div>`
            : "";
        return `
          <div class="message-row ${role}">
            <div class="message-meta">${escapeHtml(name)}${sender} · ${escapeHtml(formatShort(message.created_at))}</div>
            <div class="message-bubble${errorClass}">${escapeHtml(message.content)}</div>
            ${attachmentNames(message)}
            ${errorLine}
          </div>`;
      })
      .join("");
    if (nearBottom) {
      list.scrollTop = list.scrollHeight;
    }
  }

  function renderBlacklist() {
    const list = $("#blacklist-list");
    if (!list) return;
    if (!state.blacklist.length) {
      list.innerHTML = '<div class="muted">暂无黑名单</div>';
      return;
    }
    list.innerHTML = state.blacklist
      .map(
        (item) => `
        <div class="blacklist-item">
          <span class="blacklist-name">${escapeHtml(item.name || "未命名")}
            <span class="sender-id"><span class="mono">${escapeHtml(item.user_id)}</span><button class="copy-btn" type="button" data-copy="${escapeHtml(item.user_id)}" title="复制 OpenID">复制</button></span>
          </span>
          <button class="btn small ghost" type="button" data-remove-blacklist="${escapeHtml(item.user_id)}">移出</button>
        </div>`,
      )
      .join("");
  }

  function renderChatHead() {
    const button = $("#block-user-btn");
    if (!button) return;
    const active = state.conversations.find((item) => item.id === state.activeId);
    const copy = $("#copy-chat-id-btn");
    if (copy) {
      copy.hidden = !active;
      if (active) {
        const isGroup = String(active.id).startsWith("group:");
        copy.textContent = isGroup ? "复制群 OpenID" : "复制 OpenID";
        copy.dataset.copy = isGroup ? String(active.id).slice("group:".length) : active.id;
      }
    }
    if (!active || String(active.id).startsWith("group:")) {
      button.hidden = true;
      return;
    }
    const blocked = state.blacklist.some((item) => item.user_id === active.id);
    button.hidden = false;
    button.textContent = blocked ? "解除黑名单" : "加入黑名单";
    button.dataset.blocked = blocked ? "1" : "0";
    button.className = `btn small ${blocked ? "ghost" : "danger-ghost"}`;
  }

  function renderSettings() {
    const config = state.settings;
    if (!config) return;
    const setValue = (id, value) => {
      const element = $(`#${id}`);
      if (element && document.activeElement !== element) element.value = value ?? "";
    };
    const setChecked = (id, value) => {
      const element = $(`#${id}`);
      if (element && document.activeElement !== element) {
        element.checked = Boolean(value);
      }
    };
    setValue("max-files", config.max_files);
    setValue("max-file-mb", config.max_file_mb);
    setValue("copies", config.copies);
    const paperSelect = $("#paper-size");
    if (paperSelect && config.paper_size && !Array.from(paperSelect.options).some((option) => option.value === config.paper_size)) {
      const option = document.createElement("option");
      option.value = config.paper_size;
      option.textContent = `${config.paper_size}（当前设置）`;
      paperSelect.append(option);
    }
    setValue("paper-size", config.paper_size);
    setValue("orientation", config.orientation);
    setValue("duplex", config.duplex);
    setValue("color-mode", config.color_mode);
    setValue("print-timeout", config.print_timeout);
    setChecked("fit-to-page", config.fit_to_page);
    setChecked("wait-for-completion", config.wait_for_completion);
    setChecked("dry-run", config.dry_run);
    setValue("private-access-mode", config.private_access_mode || "blacklist");
    setValue("private-allowed-members", (config.private_allowed_members || []).join("\n"));
    setChecked("group-enabled", config.group_enabled);
    setValue("group-access-mode", config.group_access_mode || "whitelist");
    setValue("group-allowed-members", (config.group_allowed_members || []).join("\n"));
    const keywords = config.keywords || {};
    setValue("kw-list", (keywords.list || []).join(", "));
    setValue("kw-delete", (keywords.delete || []).join(", "));
    setValue("kw-print", (keywords.print || []).join(", "));
    setValue("kw-help", (keywords.help || []).join(", "));
    renderPrinterOptions();
    updateAccessModeUi();
  }

  function updateAccessModeUi() {
    const privateMode = $("#private-access-mode");
    const privateList = $("#private-allowed-members");
    if (privateList) {
      privateList.disabled = privateMode ? privateMode.value !== "whitelist" : false;
      privateList.closest(".field")?.classList.toggle("is-muted", privateList.disabled);
    }
    const groupMode = $("#group-access-mode");
    const groupList = $("#group-allowed-members");
    if (groupList) {
      groupList.disabled = groupMode ? groupMode.value !== "whitelist" : false;
      groupList.closest(".field")?.classList.toggle("is-muted", groupList.disabled);
    }
    renderAccessPreviews();
  }

  function renderMemberChips(containerId, textareaId) {
    const container = $(`#${containerId}`);
    const textarea = $(`#${textareaId}`);
    if (!container || !textarea) return;
    const members = splitKeywords(textarea.value);
    container.innerHTML = members.length
      ? members
          .map(
            (member) =>
              `<span class="member-chip"><span class="mono">${escapeHtml(member)}</span><button class="copy-btn" type="button" data-copy="${escapeHtml(member)}" title="复制 OpenID">复制</button></span>`,
          )
          .join("")
      : '<span class="muted">名单为空</span>';
  }

  function renderAccessPreviews() {
    renderMemberChips("private-members-preview", "private-allowed-members");
    renderMemberChips("group-members-preview", "group-allowed-members");
  }

  function renderPrinterOptions() {
    const select = $("#printer-name");
    if (!select) return;
    if (document.activeElement === select) return;
    const config = state.settings || {};
    const current = config.printer_name || "";
    const printers = (state.printers && state.printers.items) || [];
    const defaultName = (state.printers && state.printers.default) || "";
    const options = [`<option value="">使用系统默认${defaultName ? `（${escapeHtml(defaultName)}）` : ""}</option>`];
    for (const item of printers) {
      options.push(`<option value="${escapeHtml(item.name)}">${escapeHtml(item.name)}</option>`);
    }
    if (current && !printers.some((item) => item.name === current)) {
      options.push(`<option value="${escapeHtml(current)}">${escapeHtml(current)}（当前设置）</option>`);
    }
    select.innerHTML = options.join("");
    select.value = current;
  }

  // ----------------------------------------------------------------- actions
  async function uploadFiles(fileList) {
    const files = Array.from(fileList || []).filter(Boolean);
    if (!files.length) return;
    const form = new FormData();
    for (const file of files) form.append("files", file, file.name);
    try {
      const result = await api("/api/pending/upload", { method: "POST", body: form });
      if (result.added) toast(`已加入 ${result.added} 个文件，当前 ${result.count} 个`);
      if (result.errors && result.errors.length) {
        toast(result.errors.join("；"), true);
      }
      await Promise.all([loadPending(), loadStatus()]);
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function deletePending(fileId) {
    try {
      const result = await api(`/api/pending/${encodeURIComponent(fileId)}`, { method: "DELETE" });
      toast(`已删除 ${result.deleted}，剩余 ${result.count} 个`);
      await Promise.all([loadPending(), loadStatus()]);
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function printAll() {
    try {
      const result = await api("/api/print", { method: "POST" });
      toast(`开始打印 ${result.job.total} 个文件`);
      await Promise.all([loadPending(), loadStatus(), loadJobs()]);
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function cancelJob(jobId) {
    if (!window.confirm("取消当前打印任务？已经打印的页面无法撤销。")) return;
    try {
      await api(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });
      toast("打印任务已取消");
      await Promise.all([loadJobs(), loadStatus(), loadPending()]);
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function cancelActiveJob() {
    const active = state.status && state.status.active_job;
    if (!active) return;
    await cancelJob(active.id);
  }

  async function retryJob(jobId) {
    try {
      const result = await api(`/api/jobs/${encodeURIComponent(jobId)}/retry`, { method: "POST" });
      const extra = result.skipped ? `，${result.skipped} 个未能加入（列表已满或文件不存在）` : "";
      toast(`已重新加入 ${result.requeued} 个文件${extra}`, !result.requeued);
      await Promise.all([loadPending(), loadJobs(), loadStatus()]);
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function addBlacklist() {
    const userId = $("#blacklist-input").value.trim();
    const name = $("#blacklist-name").value.trim();
    if (!userId) {
      toast("请填写用户 OpenID", true);
      return;
    }
    try {
      await api("/api/blacklist", {
        method: "POST",
        body: JSON.stringify({ user_id: userId, name }),
      });
      $("#blacklist-input").value = "";
      $("#blacklist-name").value = "";
      await loadBlacklist();
      toast("已加入黑名单");
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function removeBlacklist(userId) {
    try {
      await api(`/api/blacklist/${encodeURIComponent(userId)}`, { method: "DELETE" });
      await loadBlacklist();
      toast("已移出黑名单");
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function toggleActiveBlock() {
    const active = state.conversations.find((item) => item.id === state.activeId);
    if (!active) return;
    const blocked = state.blacklist.some((item) => item.user_id === active.id);
    if (blocked) {
      await removeBlacklist(active.id);
    } else {
      try {
        await api("/api/blacklist", {
          method: "POST",
          body: JSON.stringify({ user_id: active.id, name: active.title || "" }),
        });
        await loadBlacklist();
        toast("已加入黑名单");
      } catch (error) {
        toast(error.message, true);
      }
    }
  }

  function splitKeywords(value) {
    return String(value || "")
      .split(/[,，\n]/)
      .map((item) => item.trim())
      .filter(Boolean);
  }

  function collectSettings() {
    return {
      max_files: Number($("#max-files").value),
      max_file_mb: Number($("#max-file-mb").value),
      printer_name: $("#printer-name").value,
      copies: Number($("#copies").value),
      paper_size: $("#paper-size").value,
      orientation: $("#orientation").value,
      duplex: $("#duplex").value,
      color_mode: $("#color-mode").value,
      fit_to_page: $("#fit-to-page").checked,
      wait_for_completion: $("#wait-for-completion").checked,
      dry_run: $("#dry-run").checked,
      private_access_mode: $("#private-access-mode").value,
      private_allowed_members: splitKeywords($("#private-allowed-members").value),
      group_enabled: $("#group-enabled").checked,
      group_access_mode: $("#group-access-mode").value,
      group_allowed_members: splitKeywords($("#group-allowed-members").value),
      print_timeout: Number($("#print-timeout").value),
      keywords: {
        list: splitKeywords($("#kw-list").value),
        delete: splitKeywords($("#kw-delete").value),
        print: splitKeywords($("#kw-print").value),
        help: splitKeywords($("#kw-help").value),
      },
    };
  }

  async function saveSettings(silent = false) {
    const result = await api("/api/settings", {
      method: "PUT",
      body: JSON.stringify(collectSettings()),
    });
    state.settings = result;
    renderSettings();
    if (!silent) toast("设置已保存");
    return result;
  }

  const AUTO_SETTINGS = {
    "max-files": ["max_files", "number"],
    "max-file-mb": ["max_file_mb", "number"],
    "printer-name": ["printer_name", "text"],
    copies: ["copies", "number"],
    "paper-size": ["paper_size", "text"],
    orientation: ["orientation", "text"],
    duplex: ["duplex", "text"],
    "color-mode": ["color_mode", "text"],
    "print-timeout": ["print_timeout", "number"],
    "fit-to-page": ["fit_to_page", "check"],
    "wait-for-completion": ["wait_for_completion", "check"],
    "dry-run": ["dry_run", "check"],
    "private-access-mode": ["private_access_mode", "text"],
    "group-enabled": ["group_enabled", "check"],
    "group-access-mode": ["group_access_mode", "text"],
    "private-allowed-members": ["private_allowed_members", "members"],
    "group-allowed-members": ["group_allowed_members", "members"],
    "kw-list": ["list", "keywords"],
    "kw-delete": ["delete", "keywords"],
    "kw-print": ["print", "keywords"],
    "kw-help": ["help", "keywords"],
  };

  let settingsSaveTimer = null;
  let pendingSettingsPatch = {};
  let settingsSaveChain = Promise.resolve();

  function setSaveHint(text) {
    const node = $("#save-hint");
    if (node) node.textContent = text;
  }

  function settingsPatchFor(element) {
    if (!element || !element.id) return null;
    const definition = AUTO_SETTINGS[element.id];
    if (!definition) return null;
    const [key, kind] = definition;
    if (kind === "check") return { [key]: Boolean(element.checked) };
    if (kind === "number") return { [key]: Number(element.value) };
    if (kind === "members") return { [key]: splitKeywords(element.value) };
    if (kind === "keywords") return { keywords: { [key]: splitKeywords(element.value) } };
    return { [key]: element.value };
  }

  async function persistSettingsPatch(patch) {
    setSaveHint("正在自动保存…");
    try {
      const result = await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify(patch),
      });
      state.settings = result;
      updateAccessModeUi();
      const time = new Date().toLocaleTimeString("zh-CN", { hour12: false });
      setSaveHint(`已自动保存 ${time}`);
    } catch (error) {
      setSaveHint(`保存失败：${error.message}`);
      toast(error.message, true);
    }
  }

  function flushSettingsSave() {
    clearTimeout(settingsSaveTimer);
    settingsSaveTimer = null;
    const patch = pendingSettingsPatch;
    pendingSettingsPatch = {};
    if (!Object.keys(patch).length) return settingsSaveChain;
    settingsSaveChain = settingsSaveChain.then(() => persistSettingsPatch(patch));
    return settingsSaveChain;
  }

  function queueSettingsSave(element) {
    if (element && element.id && element.id.endsWith("access-mode")) {
      updateAccessModeUi();
    }
    if (
      element &&
      (element.id === "private-allowed-members" ||
        element.id === "group-allowed-members")
    ) {
      renderAccessPreviews();
    }
    const patch = settingsPatchFor(element);
    if (!patch) return;
    if (patch.keywords) {
      pendingSettingsPatch.keywords = {
        ...(pendingSettingsPatch.keywords || {}),
        ...patch.keywords,
      };
    } else {
      Object.assign(pendingSettingsPatch, patch);
    }
    setSaveHint("正在自动保存…");
    clearTimeout(settingsSaveTimer);
    const immediate =
      element.type === "checkbox" ||
      element.tagName === "SELECT";
    if (immediate) {
      flushSettingsSave();
    } else {
      settingsSaveTimer = setTimeout(flushSettingsSave, 650);
    }
  }

  async function testPrint() {
    const button = $("#test-print-btn");
    button.disabled = true;
    try {
      await saveSettings(true);
      const result = await api("/api/printer/test", { method: "POST" });
      toast(result.detail || "测试页已提交");
    } catch (error) {
      toast(error.message, true);
    } finally {
      button.disabled = false;
    }
  }

  async function connectQQ() {
    const appId = $("#qq-app-id").value.trim();
    const secret = $("#qq-app-secret").value.trim();
    const remember = $("#qq-remember").checked;
    const button = $("#qq-connect-btn");
    button.disabled = true;
    try {
      if (!secret) {
        await api("/api/qq/reconnect", { method: "POST" });
        toast("已使用保存的凭据重新连接");
      } else {
        if (!appId) throw new Error("请填写 AppID");
        await api("/api/qq/connect", {
          method: "POST",
          body: JSON.stringify({ app_id: appId, app_secret: secret, remember }),
        });
        $("#qq-app-secret").value = "";
        toast("QQ 连接中");
      }
      await loadStatus();
    } catch (error) {
      toast(error.message, true);
    } finally {
      button.disabled = false;
    }
  }

  async function disconnectQQ() {
    try {
      await api("/api/qq/disconnect", { method: "POST" });
      toast("已断开 QQ");
      await loadStatus();
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function forgetQQ() {
    if (!window.confirm("清除本机保存的 QQ 凭据？当前连接不会被立即断开。")) return;
    try {
      await api("/api/qq/credentials", { method: "DELETE" });
      toast("已清除保存的凭据");
    } catch (error) {
      toast(error.message, true);
    }
  }

  // -------------------------------------------------------------------- websocket
  function connectWS() {
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${protocol}//${location.host}/ws`);
    state.ws = ws;
    ws.onmessage = (event) => {
      try {
        handleEvent(JSON.parse(event.data));
      } catch (error) {
        console.error(error);
      }
    };
    ws.onclose = (event) => {
      state.ws = null;
      if (event && event.code === 4401) {
        showAuthGate("login", "登录已过期，请重新登录");
        return;
      }
      if (!state.started) return;
      setTimeout(connectWS, 3000);
    };
    ws.onerror = () => {
      try {
        ws.close();
      } catch {
        /* noop */
      }
    };
  }

  function handleEvent(event) {
    const type = event.type;
    const data = event.data;
    if (type === "pending.changed") {
      state.pending = data;
      renderPending();
    } else if (type === "jobs.changed") {
      loadJobs();
      loadStatus();
    } else if (type === "message.created") {
      if (state.view === "chats") {
        loadConversations();
        const message = data && data.message;
        if (message && message.conversation_id === state.activeId) {
          loadMessages(state.activeId, true);
        }
      }
    } else if (type === "settings.changed") {
      state.settings = data;
      renderSettings();
    } else if (type === "qq.status") {
      if (state.status) {
        state.status.qq = { ...data, online: data.status === "online" };
        renderStatus();
      }
    }
  }

  // ------------------------------------------------------------------- events
  function bindEvents() {
    $("#auth-form").addEventListener("submit", submitAuth);
    $("#logout-btn").addEventListener("click", logout);
    $("#change-password-btn").addEventListener("click", changePassword);
    $("#blacklist-add-btn").addEventListener("click", addBlacklist);
    $("#copy-chat-id-btn").addEventListener("click", (event) => {
      copyText(event.currentTarget.dataset.copy);
    });
    $("#block-user-btn").addEventListener("click", toggleActiveBlock);
    $("#cancel-active-btn").addEventListener("click", cancelActiveJob);

    $$(".nav-item").forEach((button) => {
      button.addEventListener("click", () => setView(button.dataset.view));
    });

    $("#refresh-btn").addEventListener("click", async () => {
      await Promise.all([loadStatus(), loadPending(), loadJobs()]);
      if (state.view === "chats") await loadConversations();
      if (state.view === "settings") await Promise.all([loadSettings(), loadPrinters()]);
      toast("已刷新");
    });

    $("#reload-jobs-btn").addEventListener("click", loadJobs);

    $("#file-input").addEventListener("change", async (event) => {
      await uploadFiles(event.target.files);
      event.target.value = "";
    });

    const dropzone = $("#dropzone");
    dropzone.addEventListener("click", () => $("#file-input").click());
    ["dragenter", "dragover"].forEach((name) => {
      dropzone.addEventListener(name, (event) => {
        event.preventDefault();
        dropzone.classList.add("is-over");
      });
    });
    ["dragleave", "drop"].forEach((name) => {
      dropzone.addEventListener(name, (event) => {
        event.preventDefault();
        dropzone.classList.remove("is-over");
      });
    });
    dropzone.addEventListener("drop", (event) => {
      uploadFiles(event.dataTransfer && event.dataTransfer.files);
    });

    $("#print-all-btn").addEventListener("click", printAll);

    $("#pending-body").addEventListener("click", (event) => {
      const button = event.target.closest("[data-delete-pending]");
      if (button) deletePending(button.dataset.deletePending);
    });

    $("#jobs-list").addEventListener("click", (event) => {
      const retry = event.target.closest("[data-retry-job]");
      if (retry) retryJob(retry.dataset.retryJob);
      const cancel = event.target.closest("[data-cancel-job]");
      if (cancel) cancelJob(cancel.dataset.cancelJob);
    });

    $("#blacklist-list").addEventListener("click", (event) => {
      const copy = event.target.closest("[data-copy]");
      if (copy) {
        copyText(copy.dataset.copy);
        return;
      }
      const button = event.target.closest("[data-remove-blacklist]");
      if (button) removeBlacklist(button.dataset.removeBlacklist);
    });

    $("#message-list").addEventListener("click", (event) => {
      const copy = event.target.closest("[data-copy]");
      if (copy) copyText(copy.dataset.copy);
    });

    const settingsForm = $("#settings-form");
    settingsForm.addEventListener("input", (event) => {
      if (
        event.target.matches(
          'input[type="text"], input[type="number"], input[type="password"], textarea',
        )
      ) {
        queueSettingsSave(event.target);
      }
    });
    settingsForm.addEventListener("change", (event) => {
      if (
        event.target.matches(
          'select, input[type="checkbox"], input[type="text"], input[type="number"], textarea',
        )
      ) {
        queueSettingsSave(event.target);
      }
    });
    settingsForm.addEventListener("click", (event) => {
      const copy = event.target.closest("[data-copy]");
      if (copy) copyText(copy.dataset.copy);
    });

    $("#conversation-list").addEventListener("click", (event) => {
      const button = event.target.closest("[data-conversation]");
      if (!button) return;
      loadMessages(button.dataset.conversation);
    });

    $("#settings-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      await flushSettingsSave();
      await loadStatus();
    });

    $("#refresh-printers-btn").addEventListener("click", async () => {
      await loadPrinters();
      toast("打印机列表已更新");
    });
    $("#test-print-btn").addEventListener("click", testPrint);
    $("#qq-connect-btn").addEventListener("click", connectQQ);
    $("#qq-disconnect-btn").addEventListener("click", disconnectQQ);
    $("#qq-forget-btn").addEventListener("click", forgetQQ);

    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) loadStatus();
    });

    window.addEventListener("hashchange", () => {
      const view = location.hash.replace(/^#/, "");
      if (VIEWS[view] && view !== state.view) setView(view);
    });
  }

  async function startApp() {
    if (state.started) return;
    state.started = true;
    const initialView = location.hash.replace(/^#/, "");
    if (VIEWS[initialView]) setView(initialView);
    await Promise.allSettled([
      loadStatus(),
      loadPending(),
      loadJobs(),
      loadSettings(),
      loadPrinters(),
      loadConversations(),
      loadBlacklist(),
    ]);
    connectWS();
    if (!state.statusTimer) {
      state.statusTimer = setInterval(loadStatus, 5000);
      state.messageTimer = setInterval(() => {
        if (state.view === "chats" && state.activeId) loadMessages(state.activeId, true);
      }, 6000);
    }
  }

  function init() {
    bindEvents();
    bootstrapAuth();
  }

  init();
})();
