// recall — frontend SPA
// Two views: list (#/) and detail (#/session/<id>)

const $ = (sel) => document.querySelector(sel);
const PAGE_SIZE = 30;

const viewList = $("#view-list");
const viewDetail = $("#view-detail");
const qInput = $("#q");
const projectFilter = $("#project-filter");
const results = $("#results");
const counter = $("#count");
const loader = $("#loader");
const endMarker = $("#end-marker");
const toast = $("#toast");
const rowTpl = $("#row-tpl");
const msgTpl = $("#msg-tpl");

let state = {
    items: [],
    offset: 0,
    isLoading: false,
    isEnd: false,
    currentQuery: "",
    currentProject: "",
};
let searchTimer = null;
let currentSession = null;

// ---------- helpers ----------
function escapeHtml(s) {
    if (s == null) return "";
    return String(s).replace(/[&<>"']/g, c => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[c]));
}

function highlight(snippet, terms) {
    if (!snippet) return "";
    let html = escapeHtml(snippet);
    for (const t of terms) {
        if (!t) continue;
        const re = new RegExp(`(${t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "gi");
        html = html.replace(re, "<mark>$1</mark>");
    }
    return html;
}

function showToast(msg, isError = false) {
    toast.textContent = msg;
    toast.classList.toggle("error", isError);
    toast.classList.add("show");
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => toast.classList.remove("show"), 3500);
}

function fmtDate(ts) {
    if (!ts) return "—";
    return ts.slice(0, 10);
}

// ---------- list rendering ----------
function renderRow(item, terms) {
    const node = rowTpl.content.firstElementChild.cloneNode(true);
    node.querySelector(".date").textContent = item.date || "—";
    node.querySelector(".project").textContent = item.project_label || "—";
    node.querySelector(".msgs").textContent = `${item.msg_count} 条`;
    if (item.is_archived) node.querySelector(".archived").hidden = false;
    node.querySelector(".first").textContent = item.first_user_text || "(空)";

    const snip = node.querySelector(".snippet");
    if (item.snippet) {
        snip.innerHTML = highlight(item.snippet, terms);
        snip.hidden = false;
    }

    if (item.cwd) {
        const path = node.querySelector(".path");
        path.textContent = item.cwd;
        path.hidden = false;
    }

    node.addEventListener("click", () => {
        location.hash = `#/session/${item.session_id}`;
    });
    node.addEventListener("keydown", (e) => {
        if (e.key === "Enter") location.hash = `#/session/${item.session_id}`;
    });
    return node;
}

function appendItems(items, terms) {
    for (const it of items) results.appendChild(renderRow(it, terms));
}

function clearList() {
    results.innerHTML = "";
    state.items = [];
    state.offset = 0;
    state.isEnd = false;
    endMarker.hidden = true;
    counter.textContent = "—";
}

async function loadMore() {
    if (state.isLoading || state.isEnd) return;
    state.isLoading = true;
    loader.hidden = false;

    const terms = state.currentQuery.split(/\s+/).filter(Boolean);
    let url;
    if (state.currentQuery) {
        const params = new URLSearchParams({
            q: state.currentQuery,
            limit: String(PAGE_SIZE),
            offset: String(state.offset),
        });
        if (state.currentProject) params.set("project", state.currentProject);
        url = `/api/search?${params}`;
    } else {
        const params = new URLSearchParams({
            limit: String(PAGE_SIZE),
            offset: String(state.offset),
        });
        if (state.currentProject) params.set("project", state.currentProject);
        url = `/api/recent?${params}`;
    }

    try {
        const res = await fetch(url);
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            showToast(`错误: ${err.error || res.statusText}`, true);
            state.isLoading = false;
            loader.hidden = true;
            return;
        }
        const items = await res.json();
        state.items.push(...items);
        state.offset += items.length;
        appendItems(items, terms);
        counter.textContent = `${state.items.length} 条`;
        if (items.length < PAGE_SIZE) {
            state.isEnd = true;
            endMarker.hidden = state.items.length === 0;
        }
        if (state.items.length === 0) {
            const empty = document.createElement("div");
            empty.className = "empty";
            empty.textContent = "（无结果）";
            results.appendChild(empty);
        }
    } catch (e) {
        showToast(`错误: ${e.message}`, true);
    } finally {
        state.isLoading = false;
        loader.hidden = true;
    }
}

function refreshList() {
    clearList();
    state.currentQuery = qInput.value.trim();
    state.currentProject = projectFilter.value;
    loadMore();
}

function debounceRefresh() {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(refreshList, 150);
}

// ---------- infinite scroll ----------
function checkScroll() {
    if (viewList.hidden) return;
    const scrollY = window.scrollY;
    const viewportH = window.innerHeight;
    const fullH = document.documentElement.scrollHeight;
    if (fullH - (scrollY + viewportH) < 400) {
        loadMore();
    }
}

// ---------- detail view ----------
async function showDetail(sid) {
    viewList.hidden = true;
    viewDetail.hidden = false;
    const conv = $("#conversation");
    conv.innerHTML = "<div class='empty'>加载中…</div>";
    $(".detail-title").textContent = "—";
    $(".detail-sub").textContent = "—";
    $("#resume-btn").disabled = true;

    try {
        const res = await fetch(`/api/session/${sid}`);
        if (!res.ok) {
            conv.innerHTML = "<div class='empty'>会话不存在</div>";
            return;
        }
        const detail = await res.json();
        currentSession = detail;

        $(".detail-title").textContent = detail.meta.first_user_text || detail.meta.session_id;
        const sub = `${detail.meta.project_label}  ·  ${fmtDate(detail.meta.last_ts)}  ·  ${detail.meta.msg_count} 条消息`
                  + (detail.meta.cwd ? `  ·  ${detail.meta.cwd}` : "")
                  + (detail.meta.git_branch ? `  ·  ${detail.meta.git_branch}` : "");
        $(".detail-sub").textContent = sub;
        $("#resume-btn").disabled = false;

        conv.innerHTML = "";
        for (const msg of detail.messages) {
            const node = msgTpl.content.firstElementChild.cloneNode(true);
            node.classList.add(msg.role);
            node.querySelector(".msg-role").textContent = msg.role === "user" ? "USER" : "ASSISTANT";
            node.querySelector(".msg-content").textContent = msg.content;
            conv.appendChild(node);
        }
        window.scrollTo(0, 0);
    } catch (e) {
        conv.innerHTML = `<div class='empty'>加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

function showList() {
    viewList.hidden = false;
    viewDetail.hidden = true;
    currentSession = null;
}

async function doResume(detail) {
    if (!detail) return;
    showToast("正在打开新终端…");
    try {
        const res = await fetch("/api/resume", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                session_id: detail.meta.session_id,
                cwd: detail.meta.cwd,
            }),
        });
        const data = await res.json();
        if (data.ok) {
            showToast("✓ 已在新终端窗口打开");
        } else {
            showToast(`✗ ${data.message || "打开失败"}`, true);
        }
    } catch (e) {
        showToast(`✗ ${e.message}`, true);
    }
}

// ---------- routing ----------
function route() {
    const hash = location.hash || "#/";
    const m = hash.match(/^#\/session\/(.+)$/);
    if (m) {
        showDetail(m[1]);
    } else {
        showList();
    }
}

// ---------- bootstrap ----------
async function loadProjects() {
    try {
        const res = await fetch("/api/projects");
        const projects = await res.json();
        for (const p of projects) {
            const opt = document.createElement("option");
            opt.value = p.project;
            opt.textContent = `${p.label} (${p.count})`;
            projectFilter.appendChild(opt);
        }
    } catch (e) {
        console.error("loadProjects failed:", e);
    }
}

// events
qInput.addEventListener("input", debounceRefresh);
projectFilter.addEventListener("change", refreshList);
window.addEventListener("scroll", checkScroll, { passive: true });
window.addEventListener("hashchange", route);
$("#back-btn").addEventListener("click", () => {
    if (history.length > 1) history.back();
    else location.hash = "#/";
});
$("#resume-btn").addEventListener("click", () => doResume(currentSession));

document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
        if (!viewDetail.hidden) {
            $("#back-btn").click();
        } else if (document.activeElement === qInput) {
            qInput.value = "";
            refreshList();
        }
    }
    if (e.key === "/" && document.activeElement !== qInput && viewList.hidden === false) {
        e.preventDefault();
        qInput.focus();
        qInput.select();
    }
});

(async () => {
    await loadProjects();
    refreshList();
    route();
})();
