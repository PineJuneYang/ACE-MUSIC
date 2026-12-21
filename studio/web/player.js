import {setIcon} from "./icons.js";

const $ = (id) => document.getElementById(id);
const audio = $("audio");
let currentTrack = null;
let trackList = [];
let onChange = () => {};
let onFavorite = () => {};
let segmentEnd = null;

export function timecode(value) {
  const seconds = Math.max(0, Math.floor(value || 0));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function drawWave() {
  const canvas = $("waveform");
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  const dpr = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  const progress = audio.duration ? audio.currentTime / audio.duration : 0;
  const values = currentTrack?.peaks?.length ? currentTrack.peaks : Array(96).fill(0.08);
  const barWidth = width / values.length;
  values.forEach((value, index) => {
    const bar = Math.max(2, value * height * 0.92);
    ctx.fillStyle = index / values.length < progress ? "#d7baff" : currentTrack ? "#665778" : "#383443";
    ctx.fillRect(index * barWidth, (height - bar) / 2, Math.max(1, barWidth - 1.7), bar);
  });
}

function syncPlayer() {
  $("current").textContent = timecode(audio.currentTime);
  $("total").textContent = timecode(audio.duration || currentTrack?.duration);
  $("seek").value = audio.duration ? Math.floor(audio.currentTime / audio.duration * 1000) : 0;
  setIcon($("play"), audio.paused ? "play" : "pause");
  $("play").setAttribute("aria-label", audio.paused ? "播放" : "暂停");
  drawWave();
}

export function selectedTrack() { return currentTrack?.id; }
export function playing() { return !audio.paused; }

export function releaseTrack(trackId) {
  if (currentTrack?.id !== trackId) return;
  currentTrack = null;
  segmentEnd = null;
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  $("player-title").textContent = "未选择曲目";
  $("player-subtitle").textContent = "在作品库选择一首歌";
  $("player-cover").className = "cover cover-default";
  setIcon($("player-cover"), "disc");
  $("player-favorite").classList.remove("is-favorite");
  $("player-favorite").setAttribute("aria-pressed", "false");
  ["play", "seek", "player-favorite", "previous", "next"].forEach(id => { $(id).disabled = true; });
  $("download-current").hidden = true;
  $("download-current").removeAttribute("href");
  syncPlayer();
}

export function playTrack(track) {
  segmentEnd = null;
  if (track.id === currentTrack?.id) {
    togglePlayback();
    return;
  }
  currentTrack = track;
  audio.src = `/api/audio/${encodeURIComponent(track.id)}`;
  updateTrackList(trackList);
  audio.play().catch(() => syncPlayer());
  syncPlayer();
  onChange();
}

export function playRegion(track, start, end) {
  segmentEnd = end;
  const select = () => {
    audio.currentTime = start;
    audio.play().catch(() => syncPlayer());
    syncPlayer();
  };
  if (currentTrack?.id === track.id && audio.readyState >= 1) {
    select();
    return;
  }
  currentTrack = track;
  audio.src = `/api/audio/${encodeURIComponent(track.id)}`;
  audio.addEventListener("loadedmetadata", select, {once: true});
  updateTrackList(trackList);
  onChange();
}

function togglePlayback() {
  if (!currentTrack) {
    if (trackList[0]) playTrack(trackList[0]);
    return;
  }
  if (audio.paused) audio.play().catch(() => syncPlayer());
  else audio.pause();
}

export function updateTrackList(tracks) {
  if (currentTrack && !tracks.some(track => track.id === currentTrack.id)) releaseTrack(currentTrack.id);
  trackList = tracks.filter(track => !track.archived);
  currentTrack = trackList.find(track => track.id === currentTrack?.id) || currentTrack;
  if (!currentTrack && trackList.length) {
    currentTrack = trackList[0];
    audio.src = `/api/audio/${encodeURIComponent(currentTrack.id)}`;
  }
  if (!currentTrack) return;
  $("player-title").textContent = currentTrack.title;
  $("player-subtitle").textContent = `${currentTrack.format} · ${timecode(currentTrack.duration)}`;
  $("player-cover").className = `cover cover-${currentTrack.artwork}`;
  $("player-cover").replaceChildren();
  $("player-favorite").classList.toggle("is-favorite", currentTrack.favorite);
  $("player-favorite").setAttribute("aria-pressed", String(currentTrack.favorite));
  ["play", "seek", "player-favorite"].forEach(id => { $(id).disabled = false; });
  const index = trackList.findIndex(track => track.id === currentTrack.id);
  $("previous").disabled = index < 1;
  $("next").disabled = index < 0 || index >= trackList.length - 1;
  $("download-current").hidden = false;
  $("download-current").href = `/api/audio/${encodeURIComponent(currentTrack.id)}?download=true`;
  syncPlayer();
}

export function configurePlayer({change, favorite}) {
  onChange = change;
  onFavorite = favorite;
  const navigate = (offset) => {
    const index = trackList.findIndex(track => track.id === currentTrack?.id);
    const target = trackList[index + offset];
    if (target) playTrack(target);
  };
  $("play").onclick = togglePlayback;
  $("previous").onclick = () => navigate(-1);
  $("next").onclick = () => navigate(1);
  $("player-favorite").onclick = () => { if (currentTrack) onFavorite(currentTrack); };
  $("seek").oninput = (event) => {
    if (Number.isFinite(audio.duration)) audio.currentTime = Number(event.target.value) * audio.duration / 1000;
  };
  $("volume").oninput = (event) => {
    audio.volume = Number(event.target.value) / 100;
    audio.muted = false;
    setIcon($("mute"), "volume");
  };
  audio.volume = Number($("volume").value) / 100;
  $("mute").onclick = () => {
    audio.muted = !audio.muted;
    setIcon($("mute"), audio.muted ? "mute" : "volume");
    $("mute").setAttribute("aria-label", audio.muted ? "取消静音" : "静音");
  };
  for (const event of ["timeupdate", "loadedmetadata", "durationchange"]) audio.addEventListener(event, syncPlayer);
  audio.addEventListener("timeupdate", () => {
    if (segmentEnd !== null && audio.currentTime >= segmentEnd) {
      audio.pause();
      segmentEnd = null;
    }
  });
  for (const event of ["play", "pause"]) audio.addEventListener(event, () => { syncPlayer(); onChange(); });
  audio.addEventListener("ended", () => { syncPlayer(); navigate(1); });
  new ResizeObserver(drawWave).observe($("waveform"));
  drawWave();
}
