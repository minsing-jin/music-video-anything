const $ = (id) => document.getElementById(id);

const PRESET_TITLES = {
  kpop_hype_drop: "케이팝 하이프",
  indie_cinema_film: "인디 시네마",
  tokyo_night_vlog: "도쿄 나이트",
  amv_flash_velocity: "AMV 플래시",
  retro_nostalgia_tape: "레트로 테이프",
};
const CUT_LABELS = ["컷 1 · 레퍼런스", "컷 2 · 시네마", "컷 3 · 하이프"];
const SECTION_COLORS = {
  intro: "var(--sec-intro)",
  verse: "var(--sec-verse)",
  build: "var(--sec-build)",
  drop: "var(--sec-drop)",
  bridge: "var(--sec-bridge)",
  outro: "var(--sec-outro)",
};
const VIDEO_EXT = /\.(mp4|mov|m4v|webm|mkv|avi)$/i;
const AUDIO_EXT = /\.(mp3|wav|m4a|aac|flac|ogg)$/i;
const TONE_LABELS = { cinematic: "멋있게", ironic_meme: "웃기게 · 밈", dance_hype: "댄스 루프" };

const state = {
  clips: [],
  music: null,
  reference: null,
  preset: null,
  aspect: "16:9",
  tone: "cinematic",
  heroClip: null, // File marked ★ 후렴
  presets: [],
  job: null, // latest job from server
  doneJob: null, // latest job with a manifest
  cutIndex: 0,
  busyLabel: null, // overrides stage text for reroll / unlock
};

let pollTimer = null;
let pollBusy = false;
let pollFails = 0;

const views = {
  composer: $("view-composer"),
  progress: $("view-progress"),
  result: $("view-result"),
};

/* ---------- helpers ---------- */

function show(name) {
  for (const [key, el] of Object.entries(views)) el.hidden = key !== name;
  window.scrollTo({ top: 0 });
}

function showError(message) {
  $("banner-text").textContent = message;
  $("banner").hidden = false;
}

function clearError() {
  $("banner").hidden = true;
}

function fileSize(bytes) {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)}GB`;
  if (bytes >= 1024 ** 2) return `${Math.round(bytes / 1024 ** 2)}MB`;
  return `${Math.max(1, Math.round(bytes / 1024))}KB`;
}

function fileKey(f) {
  return `${f.name}|${f.size}|${f.lastModified}`;
}

function isVideo(f) {
  return f.type.startsWith("video/") || VIDEO_EXT.test(f.name);
}

function isAudio(f) {
  return f.type.startsWith("audio/") || AUDIO_EXT.test(f.name);
}

function errorText(payload, fallback) {
  const raw = payload && typeof payload.error === "string" ? payload.error : "";
  const text = raw.trim();
  if (!text) return fallback;
  return text.length > 300 ? `…${text.slice(-300)}` : text;
}

async function api(path, options) {
  let res;
  try {
    res = await fetch(path, options);
  } catch {
    throw new Error("서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요.");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error(errorText(data, "요청에 실패했어요."));
  return data;
}

function postJson(path, body) {
  return api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

/* ---------- clips ---------- */

function addClips(files) {
  const known = new Set(state.clips.map(fileKey));
  let skipped = 0;
  for (const f of files) {
    if (!isVideo(f)) {
      skipped += 1;
      continue;
    }
    if (known.has(fileKey(f))) continue;
    known.add(fileKey(f));
    state.clips.push(f);
  }
  if (skipped) showError("영상 파일만 추가할 수 있어요.");
  else clearError();
  renderClips();
}

function renderClips() {
  if (state.heroClip && !state.clips.includes(state.heroClip)) state.heroClip = null;
  const has = state.clips.length > 0;
  $("drop-clips").hidden = has;
  $("clips-box").hidden = !has;
  $("drop-clips").classList.remove("attention");
  if (!has) return;

  $("clips-count").textContent = `클립 ${state.clips.length}개`;
  const list = $("clips-list");
  list.replaceChildren(
    ...state.clips.map((file, i) => {
      const li = document.createElement("li");
      const name = document.createElement("span");
      name.className = "name";
      name.textContent = file.name;
      const right = document.createElement("span");
      right.className = "right";
      const size = document.createElement("span");
      size.className = "size";
      size.textContent = fileSize(file.size);
      const x = document.createElement("button");
      x.type = "button";
      x.className = "x";
      x.setAttribute("aria-label", `${file.name} 삭제`);
      x.textContent = "×";
      x.addEventListener("click", () => {
        state.clips.splice(i, 1);
        renderClips();
      });
      if (state.clips.length >= 2) {
        const picked = state.heroClip === file;
        const star = document.createElement("button");
        star.type = "button";
        star.className = "star";
        star.setAttribute("aria-pressed", String(picked));
        star.setAttribute("aria-label", `${file.name} 후렴 대표 컷`);
        star.textContent = picked ? "★ 후렴" : "☆ 후렴";
        star.addEventListener("click", () => {
          state.heroClip = picked ? null : file;
          renderClips();
        });
        right.append(star, size, x);
      } else {
        right.append(size, x);
      }
      li.append(name, right);
      return li;
    }),
  );
}

/* ---------- music ---------- */

function setMusic(file) {
  state.music = file;
  const row = $("drop-music");
  row.classList.toggle("has-file", Boolean(file));
  row.classList.remove("attention");
  $("music-text").textContent = file ? file.name : "MP3 · WAV를 끌어다 놓거나 눌러서 선택";
  $("music-clear").hidden = !file;
}

/* ---------- drag & drop ---------- */

function bindDrop(el, onFiles) {
  let depth = 0;
  el.addEventListener("dragenter", (e) => {
    e.preventDefault();
    depth += 1;
    el.classList.add("over");
  });
  el.addEventListener("dragover", (e) => {
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
    el.classList.add("over");
  });
  el.addEventListener("dragleave", () => {
    depth = Math.max(0, depth - 1);
    if (depth === 0) el.classList.remove("over");
  });
  el.addEventListener("drop", (e) => {
    e.preventDefault();
    depth = 0;
    el.classList.remove("over");
    onFiles(Array.from(e.dataTransfer?.files ?? []));
  });
}

function bindPicker(el, input) {
  el.addEventListener("click", (e) => {
    if (e.target.closest("button")) return;
    input.click();
  });
  el.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      input.click();
    }
  });
}

// Keep stray drops from navigating the browser to the dropped file.
for (const type of ["dragover", "drop"]) window.addEventListener(type, (e) => e.preventDefault());

bindDrop($("drop-clips"), addClips);
bindDrop($("clips-box"), addClips);
bindPicker($("drop-clips"), $("input-clips"));
$("clips-add").addEventListener("click", () => $("input-clips").click());
$("clips-clear").addEventListener("click", () => {
  state.clips = [];
  renderClips();
});
$("input-clips").addEventListener("change", (e) => {
  addClips(Array.from(e.target.files));
  e.target.value = "";
});

function pickMusic(files) {
  const file = files.find(isAudio);
  if (!file) {
    if (files.length) showError("오디오 파일(MP3, WAV)만 선택할 수 있어요.");
    return;
  }
  clearError();
  setMusic(file);
}

bindDrop($("drop-music"), pickMusic);
bindPicker($("drop-music"), $("input-music"));
$("music-clear").addEventListener("click", () => setMusic(null));
$("input-music").addEventListener("change", (e) => {
  pickMusic(Array.from(e.target.files));
  e.target.value = "";
});

/* ---------- style chips ---------- */

function renderChips() {
  const root = $("chips");
  const nodes = state.presets.map((p) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "chip";
    chip.setAttribute("role", "radio");
    chip.dataset.id = p.id;
    chip.textContent = PRESET_TITLES[p.id] ?? p.name;
    chip.addEventListener("click", () => {
      state.preset = p.id;
      state.reference = null;
      syncChips();
    });
    return chip;
  });

  const ref = document.createElement("div");
  ref.className = "chip chip-ref";
  ref.id = "chip-ref";
  nodes.push(ref);

  root.replaceChildren(...nodes);
  syncChips();
}

function syncChips() {
  for (const chip of $("chips").querySelectorAll(".chip[data-id]")) {
    const on = !state.reference && chip.dataset.id === state.preset;
    chip.setAttribute("aria-checked", String(on));
  }

  const ref = $("chip-ref");
  if (!ref) return;
  ref.classList.toggle("has-file", Boolean(state.reference));
  const pick = document.createElement("button");
  pick.type = "button";
  pick.className = "pick";
  const nodes = [pick];
  if (state.reference) {
    pick.className = "pick ref-name";
    pick.textContent = state.reference.name;
    pick.title = state.reference.name;
    const x = document.createElement("button");
    x.type = "button";
    x.className = "x";
    x.setAttribute("aria-label", "레퍼런스 영상 지우기");
    x.textContent = "×";
    x.addEventListener("click", () => {
      state.reference = null;
      syncChips();
    });
    nodes.push(x);
  } else {
    pick.textContent = "+ 레퍼런스 영상";
  }
  pick.addEventListener("click", () => $("input-ref").click());
  ref.replaceChildren(...nodes);
}

$("input-ref").addEventListener("change", (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  if (!isVideo(file)) {
    showError("레퍼런스는 영상 파일이어야 해요.");
    return;
  }
  clearError();
  state.reference = file;
  syncChips();
});

async function loadPresets() {
  try {
    const data = await api("/api/presets");
    state.presets = (data.presets ?? []).slice(0, 5);
    state.preset = state.presets[0]?.id ?? null;
    renderChips();
  } catch (err) {
    $("chips").replaceChildren();
    state.preset = "kpop_hype_drop";
    showError(err.message);
  }
}

/* ---------- details ---------- */

$("aspect").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-v]");
  if (!btn) return;
  state.aspect = btn.dataset.v;
  for (const b of $("aspect").querySelectorAll("button")) {
    const on = b === btn;
    b.classList.toggle("on", on);
    b.setAttribute("aria-checked", String(on));
  }
});

$("tone").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-v]");
  if (!btn) return;
  state.tone = btn.dataset.v;
  for (const b of $("tone").querySelectorAll("button")) {
    const on = b === btn;
    b.classList.toggle("on", on);
    b.setAttribute("aria-checked", String(on));
  }
});

/* ---------- job start ---------- */

function setProgress(text, percent = null) {
  $("progress-stage").textContent = text;
  const bar = document.querySelector(".bar");
  bar.classList.toggle("determinate", percent !== null);
  if (percent !== null) bar.style.setProperty("--p", `${percent}%`);
  else bar.style.removeProperty("--p");
}

function uploadJob(form) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/jobs");
    xhr.responseType = "json";
    xhr.upload.addEventListener("progress", (e) => {
      if (!e.lengthComputable) return;
      const pct = Math.min(100, Math.round((e.loaded / e.total) * 100));
      setProgress(`파일 올리는 중 ${pct}%`, pct);
    });
    xhr.upload.addEventListener("load", () => setProgress("준비 중"));
    xhr.addEventListener("load", () => {
      if (xhr.status >= 200 && xhr.status < 300 && xhr.response) resolve(xhr.response);
      else reject(new Error(errorText(xhr.response, "업로드에 실패했어요.")));
    });
    xhr.addEventListener("error", () => reject(new Error("서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요.")));
    xhr.send(form);
  });
}

async function startJob(request) {
  clearError();
  state.busyLabel = null;
  setProgress("준비 중");
  show("progress");
  try {
    const job = await request();
    trackJob(job);
  } catch (err) {
    showError(err.message);
    show(state.doneJob ? "result" : "composer");
  }
}

function composerValues() {
  return {
    title: $("title").value.trim() || "My MV",
    story: $("story").value.trim(),
    aspect: state.aspect,
    tone: state.tone,
    heroClip: state.heroClip ? state.heroClip.name : undefined,
    keepClipAudio: $("keep-audio").checked,
    microLoops: $("micro-loops").checked,
  };
}

$("form").addEventListener("submit", (e) => {
  e.preventDefault();
  if (state.clips.length === 0) {
    showError("영상 클립을 먼저 추가해 주세요.");
    $("drop-clips").classList.add("attention");
    return;
  }
  if (!state.music) {
    showError("노래를 추가해 주세요.");
    $("drop-music").classList.add("attention");
    return;
  }

  const v = composerValues();
  const form = new FormData();
  for (const clip of state.clips) form.append("clips", clip);
  form.append("music", state.music);
  if (state.reference) form.append("reference", state.reference);
  form.append("preset", state.preset ?? "kpop_hype_drop");
  form.append("title", v.title);
  form.append("story", v.story);
  form.append("aspect", v.aspect);
  form.append("tone", v.tone);
  if (v.heroClip) form.append("heroClip", v.heroClip);
  form.append("keepClipAudio", String(v.keepClipAudio));
  form.append("microLoops", String(v.microLoops));

  state.doneJob = null;
  startJob(() => uploadJob(form));
});

$("demo-btn").addEventListener("click", () => {
  const v = composerValues();
  state.doneJob = null;
  startJob(() =>
    postJson("/api/jobs/demo", {
      title: $("title").value.trim() || undefined,
      story: v.story || undefined,
      aspect: v.aspect,
      tone: v.tone,
      heroClip: v.heroClip,
      keepClipAudio: v.keepClipAudio,
      microLoops: v.microLoops,
      preset: state.preset ?? undefined,
      useDemoReference: false,
    }),
  );
});

/* ---------- polling ---------- */

function stageText(job) {
  if (state.busyLabel) return state.busyLabel;
  const s = (job.stage || "").toLowerCase();
  if (/analy/.test(s)) return "노래와 스타일 분석 중";
  if (/index|direct/.test(s)) return "클립을 골라 컷 편집 중";
  if (/queue|upload/.test(s)) return "준비 중";
  return "만드는 중";
}

function trackJob(job) {
  state.job = job;
  history.replaceState(null, "", `#${job.id}`);
  clearInterval(pollTimer);
  pollFails = 0;
  handleJob(job);
  if (job.status === "queued" || job.status === "running") {
    pollTimer = setInterval(tick, 1200);
  }
}

async function tick() {
  if (pollBusy || !state.job) return;
  pollBusy = true;
  try {
    const job = await api(`/api/jobs/${state.job.id}`);
    pollFails = 0;
    state.job = job;
    handleJob(job);
    if (job.status === "done" || job.status === "error") clearInterval(pollTimer);
  } catch (err) {
    pollFails += 1;
    if (pollFails >= 4) {
      clearInterval(pollTimer);
      showError(err.message);
      show(state.doneJob ? "result" : "composer");
    }
  } finally {
    pollBusy = false;
  }
}

function handleJob(job) {
  if (job.status === "queued" || job.status === "running") {
    setProgress(stageText(job));
    show("progress");
    return;
  }
  state.busyLabel = null;
  if (job.status === "error") {
    showError(errorText({ error: job.error }, "영상을 만들지 못했어요. 다시 시도해 주세요."));
    show(state.doneJob ? "result" : "composer");
    return;
  }
  if (job.manifest?.cuts?.length) {
    state.doneJob = job;
    state.cutIndex = Math.min(state.cutIndex, job.manifest.cuts.length - 1);
    renderResult();
    show("result");
  } else {
    showError("결과 영상을 찾지 못했어요. 다시 시도해 주세요.");
    show("composer");
  }
}

/* ---------- result ---------- */

const player = $("player");

function fileUrl(job, cut, ext, download = false) {
  const base = `/api/jobs/${job.id}/files/cuts/${encodeURIComponent(cut.variant_id)}.${ext}`;
  const params = new URLSearchParams();
  if (download) params.set("download", "1");
  else params.set("v", `${job.rerollCount}-${job.unlocked ? 1 : 0}`);
  return `${base}?${params}`;
}

function renderResult() {
  const job = state.doneJob;
  const cuts = job.manifest.cuts;

  $("tabs").replaceChildren(
    ...cuts.map((cut, i) => {
      const tab = document.createElement("button");
      tab.type = "button";
      tab.className = "tab";
      tab.setAttribute("role", "tab");
      tab.textContent = CUT_LABELS[i] ?? `컷 ${i + 1}`;
      tab.addEventListener("click", () => selectCut(i, true));
      return tab;
    }),
  );

  const unlocked = Boolean(job.unlocked);
  $("unlock-open").hidden = unlocked;
  $("save").hidden = !unlocked;
  $("menu").hidden = !unlocked;
  $("menu").open = false;

  selectCut(state.cutIndex, false);
}

function selectCut(index, keepPlace) {
  const job = state.doneJob;
  const cut = job.manifest.cuts[index];
  state.cutIndex = index;

  for (const [i, tab] of Array.from($("tabs").children).entries()) {
    tab.setAttribute("aria-selected", String(i === index));
  }

  const wasPlaying = keepPlace && !player.paused;
  const at = keepPlace ? player.currentTime : 0;
  const [w, h] = String(cut.aspect || job.aspect || "16:9").split(":").map(Number);
  const ratio = w > 0 && h > 0 ? w / h : 16 / 9;
  const stage = $("stage");
  stage.style.setProperty("--ar", `${w || 16} / ${h || 9}`);
  stage.style.setProperty("--arn", String(ratio));
  $("timeline").style.setProperty("--arn", String(ratio));

  player.src = fileUrl(job, cut, "mp4");
  player.addEventListener(
    "loadedmetadata",
    () => {
      if (at > 0 && at < player.duration) player.currentTime = at;
      if (wasPlaying) player.play().catch(() => {});
    },
    { once: true },
  );

  renderTimeline(cut);
  const crafted = cut.segments.some((s) => s.is_hero_motif || s.punch_in_audio || s.loop_mode === "ping_pong");
  const toneTag = crafted ? TONE_LABELS[job.tone] : null;
  $("meta").textContent =
    `${Math.round(cut.bpm)} BPM · ${cut.segment_count}컷 · ${cut.duration.toFixed(1)}초` + (toneTag ? ` · ${toneTag}` : "");
  $("save").href = fileUrl(job, cut, "mp4", true);

  $("menu-pop").replaceChildren(
    ...["fcpxml", "edl", "otio"].map((ext) => {
      const a = document.createElement("a");
      a.href = fileUrl(job, cut, ext, true);
      a.download = "";
      a.textContent = `.${ext}`;
      return a;
    }),
  );
}

function renderTimeline(cut) {
  const total = cut.segments.reduce((sum, s) => sum + s.duration, 0) || 1;
  const groups = [];
  let t = 0;
  for (const seg of cut.segments) {
    const last = groups[groups.length - 1];
    if (last && last.section === seg.section) {
      last.duration += seg.duration;
      last.end = t + seg.duration;
    } else {
      groups.push({ section: seg.section, duration: seg.duration, start: t, end: t + seg.duration });
    }
    t += seg.duration;
  }

  const bars = groups.map((g) => {
    const bar = document.createElement("span");
    bar.className = "seg-bar";
    bar.style.flex = `${g.duration / total} 0 0`;
    bar.style.background = SECTION_COLORS[g.section] ?? "var(--sec-outro)";
    bar.dataset.end = String(g.end);
    bar.title = g.section;
    return bar;
  });
  const head = document.createElement("i");
  head.className = "head";
  $("timeline").replaceChildren(...bars, head);
  $("timeline").dataset.total = String(total);
  syncHead();
}

function syncHead() {
  const tl = $("timeline");
  const total = Number(tl.dataset.total) || player.duration || 1;
  const t = player.currentTime || 0;
  const head = tl.querySelector(".head");
  if (head) head.style.left = `${Math.min(100, (t / total) * 100)}%`;
  for (const bar of tl.querySelectorAll(".seg-bar")) {
    bar.classList.toggle("past", Number(bar.dataset.end) <= t);
  }
}

player.addEventListener("timeupdate", syncHead);
player.addEventListener("seeked", syncHead);

$("timeline").addEventListener("click", (e) => {
  const rect = $("timeline").getBoundingClientRect();
  const total = Number($("timeline").dataset.total) || player.duration;
  if (!rect.width || !total) return;
  player.currentTime = Math.max(0, Math.min(total, ((e.clientX - rect.left) / rect.width) * total));
});

/* ---------- result actions ---------- */

$("reroll").addEventListener("click", async () => {
  clearError();
  player.pause();
  state.busyLabel = "새로 뽑는 중";
  setProgress(state.busyLabel);
  show("progress");
  try {
    trackJob(await postJson(`/api/jobs/${state.doneJob.id}/reroll`, {}));
  } catch (err) {
    state.busyLabel = null;
    showError(err.message);
    show("result");
  }
});

$("restart").addEventListener("click", () => {
  clearInterval(pollTimer);
  player.pause();
  player.removeAttribute("src");
  player.load();
  state.job = null;
  state.doneJob = null;
  state.cutIndex = 0;
  history.replaceState(null, "", location.pathname);
  clearError();
  show("composer");
});

$("wordmark").addEventListener("click", (e) => {
  e.preventDefault();
  if (state.job?.status === "queued" || state.job?.status === "running") return;
  if (state.doneJob) $("restart").click();
  else show("composer");
});

/* ---------- unlock ---------- */

const dialog = $("unlock-dialog");

$("unlock-open").addEventListener("click", () => dialog.showModal());
dialog.addEventListener("click", (e) => {
  if (e.target === dialog) dialog.close();
});

for (const btn of dialog.querySelectorAll(".pay")) {
  btn.addEventListener("click", async () => {
    const buttons = dialog.querySelectorAll(".pay");
    for (const b of buttons) b.disabled = true;
    try {
      const job = await postJson(`/api/jobs/${state.doneJob.id}/unlock`, { provider: btn.dataset.provider });
      dialog.close();
      player.pause();
      state.busyLabel = "고화질로 다시 만드는 중";
      setProgress(state.busyLabel);
      show("progress");
      trackJob(job);
    } catch (err) {
      dialog.close();
      showError(err.message);
    } finally {
      for (const b of buttons) b.disabled = false;
    }
  });
}

/* ---------- misc ---------- */

$("banner-close").addEventListener("click", clearError);

document.addEventListener("click", (e) => {
  const menu = $("menu");
  if (menu.open && !menu.contains(e.target)) menu.open = false;
});

async function resume() {
  const id = location.hash.slice(1);
  if (!/^[a-zA-Z0-9_]+$/.test(id)) return;
  try {
    trackJob(await api(`/api/jobs/${id}`));
  } catch {
    history.replaceState(null, "", location.pathname);
  }
}

renderClips();
setMusic(null);
await loadPresets();
await resume();
