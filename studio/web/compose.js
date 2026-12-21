const $ = (id) => document.getElementById(id);
const form = $("create-form");
let kind = "simple";
let source = null;
let canWrite = true;
let dragStart = null;

const names = {
  create: "生成音乐", reference: "按参考生成", remix: "重新编曲", replace: "重做片段",
  extend: "续写结尾", trim: "导出裁剪",
};
const styleText = {
  "华语流行": "华语流行，清晰人声，钢琴和弦乐，副歌渐强",
  "Lo-fi": "Lo-fi hip hop, warm Rhodes piano, brushed drums, vinyl texture",
  "电影配乐": "电影配乐，空间感钢琴，室内弦乐，层层铺开的节奏",
  "电子": "Melodic electronic, fluid synth arpeggios, warm bass, club drums",
};

function refresh() {
  const operation = source ? $("operation").value : "create";
  $("source-panel").hidden = !source;
  $("range-fields").hidden = !["trim", "replace"].includes(operation);
  $("region").hidden = $("range-fields").hidden;
  $("extension-field").hidden = operation !== "extend";
  $("strength-field").hidden = operation !== "remix";
  $("duration-fields").hidden = ["trim", "extend", "replace", "remix"].includes(operation);
  $("prompt-fields").hidden = operation === "trim";
  $("lyrics-fields").hidden = kind !== "custom" || $("instrumental").checked || operation === "trim";
  $("write-option").hidden = !canWrite || operation !== "create";
  $("generate-text").textContent = names[operation];
  $("prompt-count").textContent = `${$("prompt").value.length} / 1200`;
  document.querySelectorAll("[data-form-mode]").forEach(button => {
    button.classList.toggle("active", button.dataset.formMode === kind);
    button.setAttribute("aria-pressed", String(button.dataset.formMode === kind));
  });
  document.querySelectorAll("[data-style]").forEach(button => {
    button.classList.toggle("selected", $("prompt").value.includes(styleText[button.dataset.style]));
  });
  drawRegion();
}

function drawRegion() {
  const wave = $("region-wave");
  if (!source || $("region").hidden) return;
  const start = Number($("range-start").value) / source.duration;
  const end = Number($("range-end").value) / source.duration;
  wave.replaceChildren(...source.peaks.map((peak, index) => {
    const bar = document.createElement("i");
    bar.style.setProperty("--bar", `${Math.max(6, peak * 96)}%`);
    const pos = (index + 0.5) / source.peaks.length;
    bar.classList.toggle("selected", pos >= start && pos <= end);
    return bar;
  }));
}

export function showMessage(message) {
  $("form-message").textContent = message;
  $("form-message").hidden = !message;
}

export function removeSource(trackId) {
  if (source?.id !== trackId) return;
  source = null;
  refresh();
  showMessage("源音频已删除，请重新选择音频或直接创作。");
}

export function useSource(track, operation = "reference") {
  source = track;
  kind = "custom";
  $("source-name").textContent = track.title;
  $("operation").value = operation;
  const end = Math.floor(track.duration * 10) / 10;
  $("range-start").value = 0;
  $("range-start").max = end;
  $("range-end").value = Math.min(30, end);
  $("range-end").max = end;
  $("song-title").value = `${track.title} · ${names[operation]}`.slice(0, 100);
  if (["remix", "replace", "extend"].includes(operation) && !$("prompt").value.trim()) {
    $("prompt").value = track.options.prompt || "";
  }
  showMessage("");
  refresh();
}

function setDuration(value) {
  value = Number(value);
  if (!Number.isFinite(value) || value < 10 || value > 480) return;
  $("duration").value = String(value);
}

export function reuse(track) {
  source = null;
  kind = "custom";
  const o = track.options;
  $("prompt").value = o.prompt || "";
  $("lyrics").value = o.lyrics || "";
  $("song-title").value = `${track.title} · 新版`.slice(0, 100);
  $("instrumental").checked = o.instrumental || o.lyrics === "[Instrumental]" || false;
  $("write-lyrics").checked = o.write_lyrics || false;
  $("language").value = o.language || "unknown";
  $("bpm").value = o.bpm ?? "";
  $("seed").value = Number.isInteger(o.seed) && o.seed >= 0 ? o.seed : "";
  $("thinking").checked = o.thinking ?? true;
  $("format").value = ["flac", "wav32", "mp3"].includes(o.format) ? o.format : o.format === "wav" ? "wav32" : "flac";
  setDuration(o.duration);
  showMessage("");
  refresh();
  $("prompt").focus();
}

export function configureComposer({submit, notify, preview}) {
  document.querySelectorAll("[data-form-mode]").forEach(button => {
    button.onclick = () => { kind = button.dataset.formMode; refresh(); };
  });
  document.querySelectorAll("[data-style]").forEach(button => {
    button.onclick = () => {
      const prompt = $("prompt");
      const addition = styleText[button.dataset.style];
      const fragments = prompt.value.split("\n").filter(Boolean);
      const index = fragments.indexOf(addition);
      if (index >= 0) fragments.splice(index, 1);
      else fragments.push(addition);
      if (fragments.join("\n").length > prompt.maxLength) {
        notify("音乐描述已达到长度上限");
        return;
      }
      prompt.value = fragments.join("\n");
      refresh();
    };
  });
  $("reset").onclick = () => { form.reset(); source = null; kind = "simple"; showMessage(""); refresh(); };
  $("clear-source").onclick = () => { source = null; refresh(); };
  $("instrumental").onchange = refresh;
  $("operation").onchange = refresh;
  $("prompt").oninput = refresh;
  $("range-start").oninput = drawRegion;
  $("range-end").oninput = drawRegion;
  $("preview-region").onclick = () => {
    const start = Number($("range-start").value);
    const end = Number($("range-end").value);
    if (source && end > start) preview(source, start, end);
    else notify("请先选择有效的音频片段");
  };
  const wave = $("region-wave");
  const sampleAt = (event) => {
    const rect = wave.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
    return Math.floor(ratio * source.duration * 10) / 10;
  };
  wave.onpointerdown = (event) => {
    if (event.button !== 0 || !source) return;
    dragStart = sampleAt(event);
    wave.setPointerCapture(event.pointerId);
  };
  wave.onpointermove = (event) => {
    if (dragStart === null || !source) return;
    const end = sampleAt(event);
    if (end === dragStart) return;
    $("range-start").value = Math.min(dragStart, end);
    $("range-end").value = Math.max(dragStart, end);
    drawRegion();
  };
  wave.onpointerup = wave.onpointercancel = () => { dragStart = null; };
  form.onsubmit = async (event) => {
    event.preventDefault();
    const operation = source ? $("operation").value : "create";
    const fields = form.elements;
    const prompt = fields.prompt.value.trim();
    const lyrics = kind === "custom" ? fields.lyrics.value.trim() : "";
    const instrumental = fields.instrumental.checked;
    const payload = {
      mode: operation, source: source?.id, prompt, lyrics, instrumental,
      write_lyrics: canWrite && operation === "create" && !instrumental && (kind === "simple" || fields.write_lyrics.checked),
      title: fields.title.value, duration: Number(fields.duration.value), versions: Number(fields.versions.value),
      bpm: fields.bpm.value ? Number(fields.bpm.value) : null, language: fields.language.value,
      thinking: fields.thinking.checked, format: fields.format.value,
      seed: fields.seed.value ? Number(fields.seed.value) : -1,
      start: Number(fields.start.value), end: Number(fields.end.value),
      extension: Number(fields.extension.value), strength: Number(fields.strength.value),
    };
    $("generate").disabled = true;
    showMessage("");
    try { await submit(payload); }
    catch (error) { showMessage(error.message); }
    finally { $("generate").disabled = false; }
  };
  refresh();
}

export function setEngineOptions(engine) {
  canWrite = engine.lyrics;
  $("thinking").disabled = !canWrite;
  refresh();
}
