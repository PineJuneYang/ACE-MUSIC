import {fillIcons, icon} from "./icons.js";
import {configureComposer, removeSource, reuse, setEngineOptions, showMessage, useSource} from "./compose.js";
import {configurePlayer, playRegion, playTrack, playing, releaseTrack, selectedTrack, timecode, updateTrackList} from "./player.js";

const $ = (id) => document.getElementById(id);
const labels = {create: "创作工作台", library: "作品库", favorites: "我的收藏", jobs: "生成队列"};
const modes = {create: "生成", reference: "参考", remix: "重编", replace: "片段重做", extend: "续写", trim: "裁剪", upload: "导入"};
let data = {tracks: [], jobs: [], engine: {status: "loading", lyrics: true}};
let view = "create";
let filter = "all";
let toastTimer;
let selectedDialog;
let snapshot = "";

function node(tag, css, value) {
  const element = document.createElement(tag);
  if (css) element.className = css;
  if (value !== undefined) element.textContent = value;
  if (tag === "button") element.type = "button";
  return element;
}

function iconControl(label, name, click, css = "icon-button") {
  const button = node("button", css);
  button.title = label;
  button.setAttribute("aria-label", label);
  button.innerHTML = icon(name);
  button.onclick = click;
  return button;
}

function notify(message) {
  const toast = $("toast");
  clearTimeout(toastTimer);
  toast.textContent = message;
  toast.hidden = false;
  toastTimer = setTimeout(() => { toast.hidden = true; }, 4800);
}

async function request(url, options) {
  const response = await fetch(url, options);
  const payload = await response.json();
  if (!response.ok) {
    const detail = payload.detail;
    throw new Error(typeof detail === "string" ? detail : detail?.map(item => item.msg).join("，") || "请求失败，请重试");
  }
  return payload;
}

const json = (method, payload) => ({method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)});

async function updateTrack(track, patch, message) {
  try {
    await request(`/api/tracks/${encodeURIComponent(track.id)}`, json("PATCH", patch));
    await refresh();
    if (message) notify(message);
  } catch (error) { notify(error.message); }
}

async function deleteTrack(track) {
  if (!window.confirm(`确定删除「${track.title}」吗？\n作品及对应音频文件将被删除，无法恢复。`)) return;
  releaseTrack(track.id);
  try {
    await request(`/api/tracks/${encodeURIComponent(track.id)}`, {method: "DELETE"});
    removeSource(track.id);
    await refresh();
    notify("作品已删除");
  } catch (error) { notify(error.message); }
}

function chooseView(next) {
  view = next;
  filter = "all";
  $("location").textContent = labels[view];
  $("composer").hidden = view !== "create";
  $("workspace").classList.toggle("wide", view !== "create");
  document.querySelectorAll("[data-view]").forEach(button => button.classList.toggle("active", button.dataset.view === view));
  renderLibrary();
}

function showDetails(track) {
  selectedDialog = track;
  $("edit-title").value = track.title;
  $("track-info").textContent = `${track.format}  ·  ${timecode(track.duration)}${track.options.prompt ? `\n\n${track.options.prompt}` : ""}`;
  $("track-lyrics").hidden = !track.options.lyrics;
  $("track-lyrics").textContent = track.options.lyrics || "";
  $("track-dialog").showModal();
}

const favoriteTrack = (track) => updateTrack(track, {favorite: !track.favorite}, track.favorite ? "已取消收藏" : "已收藏");

function trackMenu(track) {
  const dropdown = node("details", "track-menu");
  const summary = node("summary", "icon-button");
  summary.title = "作品操作";
  summary.setAttribute("aria-label", `操作 ${track.title}`);
  summary.innerHTML = icon("more");
  const menu = node("div", "menu");
  const item = (title, glyph, click) => {
    const button = node("button");
    button.innerHTML = icon(glyph);
    button.append(document.createTextNode(title));
    button.onclick = () => { dropdown.open = false; click(); };
    menu.append(button);
    return button;
  };
  if (track.archived) {
    item("恢复到作品库", "archive", () => updateTrack(track, {archived: false}, "已恢复到作品库"));
  } else {
    item("作品信息 / 改名", "edit", () => showDetails(track));
    item("重用提示词", "copy", () => { chooseView("create"); reuse(track); window.scrollTo(0, 0); });
    const operations = [["reference", "作为参考音频", "disc"], ["remix", "重新编曲", "wave"],
      ["replace", "重做片段", "spark"], ["extend", "续写结尾", "plus"], ["trim", "裁剪片段", "cut"]];
    operations.forEach(([mode, label, glyph]) => {
      if (mode === "extend" && track.duration > 470) return;
      item(label, glyph, () => { chooseView("create"); useSource(track, mode); window.scrollTo(0, 0); });
    });
    item("归档作品", "archive", () => updateTrack(track, {archived: true}, "已归档，可在作品库恢复"));
  }
  const download = node("a");
  download.href = `/api/audio/${encodeURIComponent(track.id)}?download=true`;
  download.innerHTML = `${icon("download")}下载 ${track.format}`;
  menu.append(download);
  item("删除作品", "trash", () => deleteTrack(track)).classList.add("danger");
  dropdown.append(summary, menu);
  dropdown.addEventListener("toggle", () => {
    if (dropdown.open) document.querySelectorAll(".track-menu[open]").forEach(other => { if (other !== dropdown) other.open = false; });
  });
  return dropdown;
}

function trackRow(track) {
  const selected = track.id === selectedTrack();
  const isPlaying = selected && playing();
  const row = node("article", `track${selected ? " active" : ""}`);
  const cover = iconControl(`${isPlaying ? "暂停" : "播放"} ${track.title}`, isPlaying ? "pause" : "play", () => playTrack(track), `cover cover-play cover-${track.artwork}`);
  const title = node("div", "track-name");
  const button = node("button", "", track.title);
  button.onclick = () => showDetails(track);
  const description = track.options.prompt || modes[track.options.mode] || "本地音频";
  title.append(button, node("small", "", `${description} · ${track.format}`));
  const heart = iconControl(track.favorite ? "取消收藏" : "收藏", "heart", () => favoriteTrack(track));
  heart.classList.toggle("is-favorite", track.favorite);
  heart.setAttribute("aria-pressed", String(track.favorite));
  row.append(cover, title, node("time", "track-time", timecode(track.duration)), heart, trackMenu(track));
  return row;
}

function jobRow(job) {
  const row = node("article", "job");
  row.dataset.status = job.status;
  const mark = node("span", "job-indicator");
  mark.innerHTML = icon(job.status === "failed" ? "close" : "clock");
  const details = node("div", "job-main");
  details.append(node("strong", "", job.options.title), node("small", "", job.message));
  row.append(mark, details);
  if (job.status === "running") {
    const bar = node("progress");
    bar.value = job.progress;
    bar.max = 1;
    bar.setAttribute("aria-label", "生成进度");
    details.append(bar);
    row.append(node("span", "track-time", `${Math.floor(job.progress * 100)}%`));
  }
  const actions = {
    queued: ["取消", async () => request(`/api/jobs/${encodeURIComponent(job.id)}`, {method: "DELETE"})],
    failed: ["重试", async () => request("/api/jobs", json("POST", job.options))],
  };
  if (actions[job.status]) {
    const [label, action] = actions[job.status];
    const control = node("button", "secondary", label);
    control.onclick = async () => {
      control.disabled = true;
      try { await action(); await refresh(); }
      catch (error) { notify(error.message); control.disabled = false; }
    };
    row.append(control);
  }
  return row;
}

function renderLibrary() {
  const query = $("search").value.trim().toLowerCase();
  const alive = data.tracks.filter(track => !track.archived);
  let tracks = view === "favorites" ? alive.filter(track => track.favorite) : alive;
  if (view === "jobs") tracks = [];
  if (filter === "archived") tracks = data.tracks.filter(track => track.archived);
  if (filter === "generated") tracks = tracks.filter(track => track.options.mode !== "upload");
  if (filter === "uploaded") tracks = tracks.filter(track => track.options.mode === "upload");
  if (query) tracks = tracks.filter(track => `${track.title} ${track.options.prompt || ""}`.toLowerCase().includes(query));
  const activeJobs = data.jobs.filter(job => ["running", "queued"].includes(job.status));
  const jobs = view === "jobs" ? data.jobs : view === "create" && filter === "all" ? activeJobs : [];
  $("library-title").textContent = view === "create" ? "作品库" : labels[view];
  $("library-summary").textContent = `${alive.length} 首作品${activeJobs.length ? ` · ${activeJobs.length} 个生成任务` : " · 本机保存"}`;
  $("section-title").textContent = view === "jobs" ? "任务记录" : view === "favorites" ? "收藏作品" : "最近作品";
  $("track-count").textContent = String(view === "jobs" ? jobs.length : tracks.length);
  $("filters").hidden = view === "jobs" || view === "favorites";
  document.querySelectorAll("[data-filter]").forEach(button => button.classList.toggle("active", button.dataset.filter === filter));
  $("jobs").hidden = !jobs.length;
  $("jobs").replaceChildren(...jobs.map(jobRow));
  $("tracks").replaceChildren(...tracks.map(trackRow));
  $("empty").hidden = Boolean(tracks.length || jobs.length);
  $("empty-title").textContent = query ? "没有找到作品" : view === "jobs" ? "暂无生成任务" : view === "favorites" ? "暂无收藏" : "暂无作品";
  $("empty-text").textContent = query ? "试试其他关键词。" : view === "jobs" ? "提交创作后可以在这里查看进度。" : "在创作工作台生成或导入音乐。";
  $("nav-count").hidden = !activeJobs.length;
  $("nav-count").textContent = String(activeJobs.length);
}

async function refresh() {
  const payload = await request("/api/state");
  const signature = JSON.stringify(payload);
  if (signature === snapshot) return;
  const hadOpenMenu = document.querySelector(".track-menu[open]");
  data = payload;
  $("engine-detail").textContent = data.engine.status === "ready" ? (data.engine.lyrics ? "ACE-Step 1.5 已就绪" : "快速模式已就绪") : data.engine.status === "failed" ? "模型加载失败" : "正在加载模型";
  document.querySelector(".engine-card").dataset.status = data.engine.status;
  document.querySelector(".engine-card").title = data.engine.error || "本地 CUDA 推理";
  setEngineOptions(data.engine);
  updateTrackList(data.tracks);
  if (!hadOpenMenu) {
    snapshot = signature;
    renderLibrary();
  }
}

fillIcons(document);
configurePlayer({change: renderLibrary, favorite: favoriteTrack});
configureComposer({notify, preview: playRegion, submit: async (payload) => {
  if (data.engine.status === "failed") throw new Error(data.engine.error || "模型加载失败");
  await request("/api/jobs", json("POST", payload));
  showMessage("已加入生成队列");
  notify("已加入生成队列");
  await refresh();
}});
document.querySelectorAll("[data-view]").forEach(button => { button.onclick = () => chooseView(button.dataset.view); });
document.querySelectorAll("[data-filter]").forEach(button => { button.onclick = () => { filter = button.dataset.filter; renderLibrary(); }; });
document.querySelectorAll(".import-trigger").forEach(button => { button.onclick = () => $("upload").click(); });
$("search").oninput = renderLibrary;
$("dialog-form").onsubmit = (event) => {
  if (event.submitter?.value === "save" && selectedDialog) updateTrack(selectedDialog, {title: $("edit-title").value});
};
$("upload").onchange = async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  try {
    const {id} = await request("/api/uploads", {method: "POST", body: form});
    await refresh();
    const source = data.tracks.find(track => track.id === id);
    if (source) { chooseView("create"); useSource(source); }
    notify("音频已导入作品库");
  } catch (error) { notify(error.message); }
  finally { event.target.value = ""; }
};
document.addEventListener("keydown", (event) => {
  if (event.key === "/" && !event.target.matches("input,textarea,select") && !$("track-dialog").open) {
    event.preventDefault();
    $("search").focus();
  }
});
document.addEventListener("click", (event) => {
  document.querySelectorAll(".track-menu[open]").forEach(menu => { if (!menu.contains(event.target)) menu.open = false; });
});
const poll = async () => {
  try { await refresh(); }
  catch { $("engine-detail").textContent = "暂时未连接"; }
  setTimeout(poll, data.jobs.some(job => ["queued", "running"].includes(job.status)) ? 1100 : 2400);
};
poll();
