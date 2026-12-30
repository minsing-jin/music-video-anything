const $ = (id) => document.getElementById(id);

const PRESET_TITLES = {
  kpop_hype_drop: "케이팝 하이프",
  indie_cinema_film: "인디 시네마",
  tokyo_night_vlog: "도쿄 나이트",
  amv_flash_velocity: "AMV 플래시",
  retro_nostalgia_tape: "레트로 테이프",
};
const STAGES = [
  ["listen", "노래 분석"],
  ["watch", "레퍼런스 분석"],
  ["index", "내 클립 분석"],
  ["cast", "장면 배치"],
  ["render", "렌더"],
  ["check", "검수"],
];
const SECTION_LABELS = {
  intro: "인트로",
  verse: "벌스",
  build: "빌드업",
  chorus: "후렴",
  drop: "드롭",
  bridge: "브리지",
  outro: "아웃트로",
};
// First match wins; the raw log stays available under the message.
const ERROR_MESSAGES = [
  [/yt-dlp|youtube|Unsupported URL|Video unavailable/i, "유튜브 링크에서 영상을 가져오지 못했어요."],
  [/No space left/i, "저장 공간이 부족해요."],
  [/no (usable )?(video )?clips|clips? folder|No videos/i, "쓸 수 있는 클립이 없어요. 다른 영상을 넣어 주세요."],
  [/Invalid data found|moov atom|could not decode|ffprobe|ffmpeg/i, "영상이나 노래 파일을 읽지 못했어요. 다른 파일로 시도해 주세요."],
  [/unrecognized arguments|invalid choice|ModuleNotFoundError|ImportError|command not found|ENOENT|Failed to spawn/i, "편집 엔진을 실행하지 못했어요."],
];
const VIDEO_EXT = /\.(mp4|mov|m4v|webm|mkv|avi)$/i;
const AUDIO_EXT = /\.(mp3|wav|m4a|aac|flac|ogg)$/i;
const YOUTUBE_HOSTS = ["youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"];

const form = $("form");

/* ---------- helpers ---------- */

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function clock(seconds) {
  const s = Math.max(0, Math.floor(seconds || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** Clip names as the user knows them: no extension, no upload order prefix. */
function clipLabel(name) {
  return String(name ?? "").replace(/\.[^.]+$/, "").replace(/^\d{2}_/, "");
}

function setError(node, message) {
  node.textContent = message ?? "";
  node.hidden = !message;
}

async function api(path, options) {
  let res;
  try {
    res = await fetch(path, options);
  } catch {
    throw new Error("서버에 연결할 수 없어요.");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    throw Object.assign(new Error(data?.error || "요청에 실패했어요."), { status: res.status, log: data?.log });
  }
  return data;
}

function postJson(path, body) {
  return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

/** Normalizes a pasted link; null unless it is an https YouTube URL. */
function parseYoutube(text) {
  let url;
  try {
    url = new URL(/^https?:\/\//i.test(text) ? text.replace(/^http:/i, "https:") : `https://${text}`);
  } catch {
    return null;
  }
  if (!YOUTUBE_HOSTS.includes(url.hostname) || url.port || url.username || url.pathname === "/") return null;
  const id =
    url.hostname === "youtu.be"
      ? url.pathname.slice(1)
      : (url.searchParams.get("v") ?? url.pathname.match(/^\/(?:shorts|embed|live)\/([^/]+)/)?.[1]);
  return { href: url.href, id: /^[\w-]{11}$/.test(id ?? "") ? id : null };
}

/* ---------- drag & drop ---------- */

// Keep stray drops from navigating the browser to the dropped file.
for (const type of ["dragover", "drop"]) window.addEventListener(type, (e) => e.preventDefault());

function bindDrop(zone, onFiles) {
  let depth = 0;
  zone.addEventListener("dragenter", (e) => {
    e.preventDefault();
    depth += 1;
    zone.classList.add("over");
  });
  zone.addEventListener("dragover", (e) => e.preventDefault());
  zone.addEventListener("dragleave", () => {
    depth = Math.max(0, depth - 1);
    if (depth === 0) zone.classList.remove("over");
  });
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    depth = 0;
    zone.classList.remove("over");
    onFiles(Array.from(e.dataTransfer?.files ?? []));
  });
}

/* ---------- reference & song: a file or a YouTube link ---------- */

function createSource(root, { accepts, wrongType, filePreview, onChange }) {
  const empty = root.querySelector(".source-empty");
  const filled = root.querySelector(".source-filled");
  const pick = empty.querySelector(".drop");
  const link = empty.querySelector(".link-input");
  const error = empty.querySelector(".field-error");
  const preview = filled.querySelector(".source-preview");
  const name = filled.querySelector(".source-name");
  const clear = filled.querySelector(".source-clear");
  const picker = root.querySelector(".source-file");
  let objectUrl = null;

  const source = {
    file: null,
    url: null,
    set(file, youtube) {
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      objectUrl = file ? URL.createObjectURL(file) : null;
      source.file = file;
      source.url = youtube?.href ?? null;
      link.value = "";
      link.removeAttribute("aria-invalid");
      setError(error, "");

      const has = Boolean(file || youtube);
      empty.hidden = has;
      filled.hidden = !has;
      preview.replaceChildren();
      name.textContent = file ? file.name : (youtube?.href ?? "");
      name.title = name.textContent;
      if (file) preview.append(filePreview(objectUrl));
      else if (youtube?.id) {
        const img = el("img", "yt");
        img.alt = "";
        img.src = `https://i.ytimg.com/vi/${youtube.id}/hqdefault.jpg`;
        img.addEventListener("error", () => img.remove());
        preview.append(img);
      }
      onChange?.();
    },
    /** Takes whatever is typed in the link box. False when it is not a usable link. */
    commit() {
      const text = link.value.trim();
      if (!text) return true;
      const youtube = parseYoutube(text);
      if (!youtube) {
        link.setAttribute("aria-invalid", "true");
        setError(error, "유튜브 링크만 쓸 수 있어요.");
        return false;
      }
      source.set(null, youtube);
      return true;
    },
  };

  function take(files) {
    const file = files.find(accepts);
    if (file) source.set(file);
    else if (files.length) {
      if (source.file || source.url) source.set(null);
      setError(error, wrongType);
    }
  }

  bindDrop(root, take);
  pick.addEventListener("click", () => picker.click());
  picker.addEventListener("change", () => {
    take(Array.from(picker.files));
    picker.value = "";
  });
  link.addEventListener("change", () => source.commit());
  link.addEventListener("input", (e) => {
    link.removeAttribute("aria-invalid");
    setError(error, "");
    if (e.inputType === "insertFromPaste" && parseYoutube(link.value.trim())) source.commit();
  });
  link.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    if (source.commit() && (source.file || source.url)) clear.focus();
  });
  clear.addEventListener("click", () => {
    source.set(null);
    pick.focus();
  });
  return source;
}

const reference = createSource($("ref"), {
  accepts: (f) => f.type.startsWith("video/") || VIDEO_EXT.test(f.name),
  wrongType: "영상 파일을 넣어 주세요.",
  filePreview(src) {
    const video = el("video");
    Object.assign(video, { src, muted: true, controls: true, playsInline: true, preload: "metadata" });
    video.addEventListener("loadedmetadata", () => (video.currentTime = Math.min(1, video.duration / 3)), { once: true });
    return video;
  },
  onChange() {
    $("fallback").hidden = Boolean(reference.file || reference.url);
  },
});

const music = createSource($("music"), {
  accepts: (f) => f.type.startsWith("audio/") || AUDIO_EXT.test(f.name),
  wrongType: "오디오 파일을 넣어 주세요.",
  filePreview(src) {
    const audio = el("audio");
    Object.assign(audio, { src, controls: true, preload: "metadata" });
    return audio;
  },
});

/* ---------- my clips ---------- */

const clips = []; // { file, node, thumb, pick }
let heroClip = null;
let thumbQueue = Promise.resolve();

function mediaEvent(media, name) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(reject, 8000);
    media.addEventListener(name, () => (clearTimeout(timer), resolve()), { once: true });
    media.addEventListener("error", () => (clearTimeout(timer), reject()), { once: true });
  });
}

/** Draws one frame of a local clip into its tile. One clip at a time, to keep decoder memory low. */
async function grabThumb(clip) {
  if (!clips.includes(clip)) return;
  const video = el("video");
  Object.assign(video, { muted: true, preload: "auto", playsInline: true });
  const url = URL.createObjectURL(clip.file);
  try {
    const loaded = mediaEvent(video, "loadeddata");
    video.src = url;
    await loaded;
    const seeked = mediaEvent(video, "seeked");
    video.currentTime = Math.min(video.duration * 0.3, Math.max(0, video.duration - 0.1)) || 0;
    await seeked;
    const canvas = el("canvas");
    canvas.width = 320;
    canvas.height = 180;
    const scale = Math.max(canvas.width / video.videoWidth, canvas.height / video.videoHeight);
    const w = video.videoWidth * scale;
    const h = video.videoHeight * scale;
    canvas.getContext("2d").drawImage(video, (canvas.width - w) / 2, (canvas.height - h) / 2, w, h);
    clip.thumb.replaceChildren(canvas, el("span", "clip-dur", clock(video.duration)));
  } catch {
    clip.thumb.replaceChildren(el("span", "clip-nothumb", "미리보기 없음"));
  } finally {
    video.removeAttribute("src");
    video.load();
    URL.revokeObjectURL(url);
  }
}

function makeClip(file) {
  const clip = { file, node: el("li", "clip"), thumb: el("div", "clip-thumb"), pick: el("button", "clip-pick") };

  const remove = el("button", "clip-remove", "×");
  remove.type = "button";
  remove.setAttribute("aria-label", `${file.name} 빼기`);
  remove.addEventListener("click", () => {
    const at = clips.indexOf(clip);
    clips.splice(at, 1);
    if (heroClip === clip) heroClip = null;
    clip.node.remove();
    syncClips();
    const next = clips[Math.min(at, clips.length - 1)];
    (next ? next.node.querySelector(".clip-remove") : $("clips-drop")).focus();
  });

  clip.pick.type = "button";
  clip.pick.setAttribute("aria-label", `${file.name} 후렴 주인공`);
  clip.pick.append(clip.thumb, el("span", "clip-badge", "후렴"));
  clip.pick.addEventListener("click", () => {
    heroClip = heroClip === clip ? null : clip;
    syncClips();
  });

  const name = el("span", "clip-name", file.name);
  name.title = file.name;
  const frame = el("div", "clip-frame");
  frame.append(clip.pick, remove);
  clip.node.append(frame, name);
  return clip;
}

function syncClips() {
  const has = clips.length > 0;
  $("clips").hidden = !has;
  $("clips-drop").hidden = has;
  $("clip-count").textContent = has ? `${clips.length}개` : "";
  $("clip-hint").hidden = clips.length < 2;
  for (const clip of clips) {
    clip.pick.disabled = clips.length < 2;
    clip.pick.setAttribute("aria-pressed", String(heroClip === clip));
  }
}

function addClips(files) {
  let skipped = false;
  for (const file of files) {
    if (!file.type.startsWith("video/") && !VIDEO_EXT.test(file.name)) {
      skipped = true;
      continue;
    }
    const same = (c) => c.file.name === file.name && c.file.size === file.size && c.file.lastModified === file.lastModified;
    if (clips.some(same)) continue;
    const clip = makeClip(file);
    clips.push(clip);
    $("clips").lastElementChild.before(clip.node);
    thumbQueue = thumbQueue.then(() => grabThumb(clip));
  }
  setError($("form-error"), skipped ? "클립은 영상 파일만 넣을 수 있어요." : "");
  syncClips();
}

bindDrop($("clips-block"), addClips);
$("clips-drop").addEventListener("click", () => $("clips-file").click());
$("clip-add").addEventListener("click", () => $("clips-file").click());
$("clips-file").addEventListener("change", (e) => {
  addClips(Array.from(e.target.files));
  e.target.value = "";
});

/** Until the list arrives (or if it fails) the single default option stands for the server's default style. */
async function loadPresets() {
  const { presets } = await api("/api/presets").catch(() => ({ presets: [] }));
  if (presets.length) $("preset").replaceChildren(...presets.map((p) => new Option(PRESET_TITLES[p.id] ?? p.name, p.id)));
}

function resetComposer() {
  form.reset();
  reference.set(null);
  music.set(null);
  for (const clip of clips.splice(0)) clip.node.remove();
  heroClip = null;
  setError($("form-error"), "");
  syncClips();
}

/* ---------- views & routing ---------- */

const views = {
  composer: $("view-composer"),
  progress: $("view-progress"),
  result: $("view-result"),
  error: $("view-error"),
};
const player = $("player");
const refPlayer = $("ref-player");

let generation = 0; // bumps on every navigation so stale polls stop
let uploading = false;

function show(name) {
  const changed = views[name].hidden;
  for (const [key, node] of Object.entries(views)) node.hidden = key !== name;
  if (name !== "result") {
    player.pause();
    refPlayer.pause();
  }
  if (name !== "composer") for (const media of views.composer.querySelectorAll("video, audio")) media.pause();

  const action = $("header-action");
  action.hidden = uploading;
  action.textContent = name === "composer" ? "샘플로 해보기" : "새 프로젝트";
  action.dataset.action = name === "composer" ? "demo" : "new";

  if (changed) {
    window.scrollTo({ top: 0 });
    views[name].querySelector("h1[tabindex]")?.focus({ preventScroll: true });
  }
}

function navigate(id) {
  history.pushState(null, "", id ? `#${id}` : location.pathname);
  route();
}

function route() {
  generation += 1;
  const id = location.hash.slice(1);
  if (/^\w+$/.test(id)) follow(id, generation);
  else show("composer");
}

window.addEventListener("popstate", route);

async function follow(id, mine) {
  while (mine === generation) {
    let job;
    try {
      job = await api(`/api/jobs/${id}`);
    } catch (err) {
      if (mine !== generation) return;
      if (err.status === 404) return showFailure(null, "이 작업을 찾을 수 없어요.");
      $("progress-note").textContent = "서버에 다시 연결하는 중";
      if (views.progress.hidden) {
        renderProgress({ title: "불러오는 중" });
        show("progress");
      }
      await new Promise((resolve) => setTimeout(resolve, 2000));
      continue;
    }
    if (mine !== generation) return;

    if (job.status === "done") {
      if (job.manifest?.cuts?.length) return renderResult(job);
      return showFailure(job, "만들어진 영상이 없어요.");
    }
    if (job.status === "error") return showFailure(job);

    renderProgress({
      title: job.rerollCount ? "새로 뽑는 중" : job.unlocked ? "고화질로 만드는 중" : "만드는 중",
      pct: job.progress?.pct,
      stage: job.progress?.stage,
      detail: job.progress?.detail,
      hasReference: job.hasReference,
      elapsed: job.elapsed,
    });
    show("progress");
    await new Promise((resolve) => setTimeout(resolve, 900));
  }
}

/* ---------- progress ---------- */

for (const [key, label] of STAGES) {
  const li = el("li");
  li.dataset.stage = key;
  li.append(el("span", "step-name", label), el("span", "step-state"));
  $("steps").append(li);
}

function renderProgress({ title, pct, stage, detail, hasReference = true, elapsed }) {
  $("progress-title").textContent = title;
  $("progress-note").textContent = uploading ? "올리는 동안은 창을 닫지 마세요" : "창을 닫아도 계속 진행돼요";
  $("progress-elapsed").textContent = elapsed === undefined ? "" : `${clock(elapsed)} 경과`;

  const known = typeof pct === "number";
  $("progress-pct").textContent = known ? `${Math.round(pct)}%` : "준비 중";
  const bar = $("progress-bar");
  bar.classList.toggle("indeterminate", !known);
  if (known) bar.setAttribute("aria-valuenow", String(Math.round(pct)));
  else bar.removeAttribute("aria-valuenow");
  bar.style.setProperty("--p", `${known ? pct : 0}%`);

  const active = stage === "done" ? STAGES.length : STAGES.findIndex(([key]) => key === stage);
  for (const [i, li] of Array.from($("steps").children).entries()) {
    li.hidden = li.dataset.stage === "watch" && !hasReference;
    const state = i < active ? "done" : i === active ? "active" : "todo";
    li.dataset.state = state;
    if (state === "active") li.setAttribute("aria-current", "step");
    else li.removeAttribute("aria-current");
    li.lastElementChild.textContent = state === "done" ? "완료" : state === "active" ? detail || "진행 중" : "";
  }
}

/* ---------- failure ---------- */

let failedJob = null;

function showFailure(job, message) {
  failedJob = job;
  const log = job?.error?.trim() ?? "";
  $("error-title").textContent =
    message ?? ERROR_MESSAGES.find(([pattern]) => pattern.test(log))?.[1] ?? "뮤직비디오를 만들지 못했어요.";
  $("error-log").textContent = log.slice(-6000);
  $("error-details").hidden = !log;
  $("error-details").open = false;
  $("retry").hidden = !(job?.status === "error" && job.canRerender);
  $("previous").hidden = !job?.manifest?.cuts?.length;
  show("error");
}

$("retry").addEventListener("click", async () => {
  const { id } = failedJob;
  $("retry").disabled = true;
  try {
    await postJson(`/api/jobs/${id}/retry`, {});
    route();
  } catch (err) {
    showFailure(failedJob, err.message);
  } finally {
    $("retry").disabled = false;
  }
});
$("previous").addEventListener("click", () => renderResult(failedJob));
$("back").addEventListener("click", () => navigate(null));

/* ---------- starting a job ---------- */

function upload(data) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/jobs");
    xhr.responseType = "json";
    xhr.upload.addEventListener("progress", (e) => {
      if (e.lengthComputable) renderProgress({ title: "파일 올리는 중", pct: (e.loaded / e.total) * 100 });
    });
    xhr.upload.addEventListener("load", () => renderProgress({ title: "만드는 중" }));
    xhr.addEventListener("load", () => {
      if (xhr.status >= 200 && xhr.status < 300 && xhr.response) resolve(xhr.response);
      else reject(Object.assign(new Error(xhr.response?.error || "업로드에 실패했어요."), { log: xhr.response?.log }));
    });
    xhr.addEventListener("error", () => reject(new Error("서버에 연결할 수 없어요.")));
    xhr.send(data);
  });
}

async function start(title, request) {
  setError($("form-error"), "");
  generation += 1;
  uploading = true;
  renderProgress({ title });
  show("progress");
  try {
    const job = await request();
    uploading = false;
    navigate(job.id);
  } catch (err) {
    uploading = false;
    if (err.log) return showFailure({ error: err.log }, err.message);
    setError($("form-error"), err.message);
    show("composer");
  }
}

form.addEventListener("submit", (e) => {
  e.preventDefault();
  const formError = $("form-error");
  setError(formError, "");

  const linksOk = [reference.commit(), music.commit()].every(Boolean);
  if (!linksOk) {
    setError(formError, "링크를 확인해 주세요.");
    return;
  }
  if (!clips.length) {
    setError(formError, "내 클립을 하나 이상 넣어 주세요.");
    $("clips-drop").focus();
    return;
  }
  if (!music.file && !music.url) {
    setError(formError, "노래를 넣어 주세요.");
    $("music").querySelector(".drop").focus();
    return;
  }

  const fields = form.elements;
  const data = new FormData();
  for (const clip of clips) data.append("clips", clip.file);
  if (music.file) data.append("music", music.file);
  else data.append("musicUrl", music.url);
  if (reference.file) data.append("reference", reference.file);
  else if (reference.url) data.append("referenceUrl", reference.url);
  else data.append("preset", fields.preset.value);
  // With a reference the mood follows it.
  data.append("tone", reference.file || reference.url ? "auto" : fields.tone.value);
  data.append("duration", fields.duration.value);
  data.append("aspect", fields.aspect.value);
  data.append("title", fields.title.value.trim());
  data.append("story", fields.story.value.trim());
  data.append("keepClipAudio", String(fields.keepClipAudio.checked));
  data.append("microLoops", String(fields.microLoops.checked));
  data.append("subtitles", String(fields.subtitles.checked));
  if (fields.subtitles.checked && fields.lyrics.value.trim()) data.append("lyrics", fields.lyrics.value.trim());
  if (heroClip && clips.length > 1) data.append("heroIndex", String(clips.indexOf(heroClip)));

  start("파일 올리는 중", () => upload(data));
});

$("header-action").addEventListener("click", (e) => {
  if (e.currentTarget.dataset.action === "demo") {
    start("샘플 준비 중", () => postJson("/api/jobs/demo", { aspect: form.elements.aspect.value }));
    return;
  }
  resetComposer();
  navigate(null);
});

$("wordmark").addEventListener("click", (e) => {
  e.preventDefault();
  if (!uploading && location.hash) navigate(null);
});

/* ---------- result ---------- */

const timeline = $("timeline");
let result = null; // { job, rev, index, cut, total, segment, pendingSeek }
let frameRequest = 0;

/** A file below the job's output folder; `rev` defeats caching across re-renders. */
function fileUrl(path, download = false) {
  const encoded = path.split("/").map(encodeURIComponent).join("/");
  return `/api/jobs/${result.job.id}/files/${encoded}?${download ? "download=1" : `v=${result.rev}`}`;
}

function thumbNode(path, className, fallback) {
  const box = el("span", className);
  if (!path) {
    box.textContent = fallback;
    return box;
  }
  const img = el("img");
  img.alt = "";
  img.loading = "lazy";
  img.src = fileUrl(path);
  img.addEventListener("error", () => box.replaceChildren(fallback));
  box.append(img);
  return box;
}

function renderResult(job) {
  const rev = `${job.id}-${job.renderedAt}`;
  const cuts = job.manifest.cuts;

  if (result?.rev !== rev) {
    const index = result?.job.id === job.id ? Math.min(result.index, cuts.length - 1) : 0;
    result = { job, rev, index, cut: null, total: 0, segment: null, pendingSeek: null };
    player.removeAttribute("src");
    refPlayer.removeAttribute("src");
    refPlayer.load();
    $("compare").checked = false;

    $("cuts").replaceChildren(
      ...cuts.map((cut, i) => {
        const label = el("label");
        const radio = el("input");
        Object.assign(radio, { type: "radio", name: "cut", checked: i === index });
        radio.addEventListener("change", () => selectCut(i));
        const face = el("span");
        face.append(el("b", "", cut.variant_title || `컷 ${i + 1}`));
        label.title = cut.variant_tagline || "";
        label.append(radio, face);
        return label;
      }),
    );

    $("result-title").textContent = job.manifest.title || job.title || "뮤직비디오";
    $("save").hidden = !job.unlocked;
    $("unlock-open").hidden = job.unlocked;
    $("menu").hidden = !job.unlocked;
    $("menu").open = false;
    $("reroll").hidden = !job.canRerender;
    selectCut(index);
  }
  show("result");
}

function selectCut(index) {
  const cut = result.job.manifest.cuts[index];
  const resume =
    result.pendingSeek ?? (result.cut ? { time: player.currentTime, play: !player.paused } : { time: 0, play: false });
  result.index = index;
  result.cut = cut;
  result.segment = null;
  result.pendingSeek = resume;
  const last = cut.segments.at(-1);
  result.total = Math.max(cut.duration || 0, last?.timeline_out || 0) || 1;

  const [w, h] = String(cut.aspect || result.job.aspect || "16:9").split(":").map(Number);
  const stage = $("stage");
  stage.style.setProperty("--ar", `${w || 16} / ${h || 9}`);
  stage.style.setProperty("--arn", String(w / h || 16 / 9));

  player.src = fileUrl(`cuts/${cut.variant_id}.mp4`);
  $("save").href = fileUrl(`cuts/${cut.variant_id}.mp4`, true);
  $("menu-pop").replaceChildren(
    ...["fcpxml", "edl", "otio"].map((ext) => {
      const a = el("a", "", ext.toUpperCase());
      a.href = fileUrl(`cuts/${cut.variant_id}.${ext}`, true);
      a.download = "";
      return a;
    }),
  );

  const bpm = cut.bpm || result.job.manifest.audio?.bpm;
  $("result-meta").textContent = [bpm && `${Math.round(bpm)} BPM`, `${cut.segments.length}컷`, clock(result.total)]
    .filter(Boolean)
    .join(" · ");

  // Comparison needs the reference file and a segment → reference shot mapping (older projects have neither).
  const comparable = result.job.referenceReady && cut.segments.some((s) => s.ref_start != null);
  $("compare-toggle").hidden = !comparable;
  if (!comparable) $("compare").checked = false;
  applyCompare();

  renderTimeline(cut);
  renderCasting(cut);
  update(true);
}

player.addEventListener("loadedmetadata", () => {
  const resume = result?.pendingSeek;
  if (!resume) return;
  result.pendingSeek = null;
  if (resume.time > 0) player.currentTime = Math.min(resume.time, Math.max(0, player.duration - 0.05));
  if (resume.play) player.play().catch(() => {});
  update(true);
});

function renderTimeline(cut) {
  const audio = result.job.manifest.audio ?? {};
  const total = result.total;
  const percent = (t) => `${(Math.min(t, total) / total) * 100}%`;

  const curve = audio.energy_curve ?? [];
  const times = audio.energy_times?.length === curve.length ? audio.energy_times : null;
  const span = audio.duration || total;
  let path = "M0,100";
  let x = 0;
  for (let i = 0; i < curve.length; i++) {
    const t = times ? times[i] : (i / Math.max(1, curve.length - 1)) * span;
    if (t > total) break;
    x = ((t / total) * 1000).toFixed(1);
    path += `L${x},${(100 - Math.max(0, Math.min(1, curve[i])) * 92).toFixed(1)}`;
  }
  $("tl-energy").firstElementChild.setAttribute("d", `${path}L${x},100Z`);

  $("tl-sections").replaceChildren(
    ...(audio.sections ?? [])
      .filter((s) => s.start < total)
      .map((s) => {
        const node = el("span", "", SECTION_LABELS[s.label] ?? s.label);
        node.style.left = percent(s.start);
        node.style.width = percent(Math.min(s.end, total) - s.start);
        return node;
      }),
  );

  $("tl-segments").replaceChildren(
    ...cut.segments.map((seg) => {
      const node = thumbNode(seg.thumb, "tl-seg", "");
      node.style.left = percent(seg.timeline_in);
      node.style.width = percent(seg.duration);
      node.title = clipLabel(seg.source_name);
      return node;
    }),
  );
  timeline.setAttribute("aria-valuemax", String(Math.round(total)));
}

function renderCasting(cut) {
  const casting = cut.casting ?? [];
  $("casting").hidden = !casting.length;
  $("casting-list").replaceChildren(
    ...casting.map((role) => {
      const button = el("button", "role");
      button.type = "button";
      const pair = el("span", "role-pair");
      pair.append(
        thumbNode(role.ref_thumb, "role-thumb", role.group),
        el("span", "role-arrow", "→"),
        thumbNode(role.thumb, "role-thumb", "?"),
      );
      const caption = el("span", "role-caption");
      caption.append(
        el("b", "", role.group),
        el("span", "role-name", clipLabel(role.source_name)),
        el("span", "role-count", `${role.shot_count}장면`),
      );
      button.append(pair, caption);
      button.setAttribute("aria-label", `레퍼런스 장면 ${role.group} 역할은 ${clipLabel(role.source_name)}. 첫 장면 보기`);
      button.addEventListener("click", () => {
        const first = cut.segments.find((s) => s.ref_group === role.group);
        if (!first) return;
        player.currentTime = first.timeline_in + 0.01;
        $("stage").scrollIntoView({ block: "nearest" });
      });
      const li = el("li");
      li.append(button);
      return li;
    }),
  );
}

/** Playhead, current section/lyric and the synced reference for the player's current time. */
function update(seeked) {
  if (!result?.cut) return;
  const t = result.pendingSeek?.time ?? player.currentTime ?? 0;
  const { segments } = result.cut;
  let segment = segments[0];
  for (const s of segments) {
    if (s.timeline_in > t) break;
    segment = s;
  }
  const changed = segment !== result.segment;
  result.segment = segment;

  $("tl-head").style.left = `${Math.min(100, (t / result.total) * 100)}%`;
  const audio = result.job.manifest.audio ?? {};
  const label = audio.sections?.find((s) => t >= s.start && t < s.end)?.label ?? segment?.section;
  const lyric = audio.lyrics?.length
    ? audio.lyrics.find((l) => t >= l.start && t < l.end)?.text
    : segment?.lyric_text;
  const time = `${clock(t)} / ${clock(result.total)}`;
  const section = SECTION_LABELS[label] ?? label ?? "";
  if ($("readout-time").textContent !== time) {
    $("readout-time").textContent = time;
    timeline.setAttribute("aria-valuenow", String(Math.round(t)));
    timeline.setAttribute("aria-valuetext", `${clock(t)} ${section}`);
  }
  if ($("readout-section").textContent !== section) $("readout-section").textContent = section;
  if ($("readout-lyric").textContent !== (lyric ?? "")) $("readout-lyric").textContent = lyric ?? "";

  syncReference(t, segment, seeked || changed);
}

/**
 * Keeps the muted reference on the shot that the current segment recreates. The position inside the segment
 * is scaled into the shot's [ref_start, ref_end]; it only seeks on a new segment, a user seek or >0.25s drift.
 */
function syncReference(t, segment, jump) {
  if (!$("compare").checked) return;
  if (segment?.ref_start == null || refPlayer.readyState === 0) {
    refPlayer.pause();
    return;
  }
  const shot = Math.max(0, segment.ref_end - segment.ref_start);
  const length = segment.timeline_out - segment.timeline_in;
  const scale = length > 0 ? shot / length : 1;
  const target = segment.ref_start + Math.max(0, Math.min((t - segment.timeline_in) * scale, shot - 0.03));
  const rate = Math.max(0.25, Math.min(4, scale || 1));
  if (refPlayer.playbackRate !== rate) refPlayer.playbackRate = rate;
  if (jump || (!refPlayer.seeking && Math.abs(refPlayer.currentTime - target) > 0.25)) refPlayer.currentTime = target;

  const playing = !player.paused && !player.ended && player.readyState > 2;
  if (playing && refPlayer.paused) refPlayer.play().catch(() => {});
  else if (!playing && !refPlayer.paused) refPlayer.pause();
}

function applyCompare() {
  const on = $("compare").checked;
  $("stage").classList.toggle("comparing", on);
  $("frame-ref").hidden = !on;
  $("player-caption").hidden = !on;
  if (!on) refPlayer.pause();
  else if (!refPlayer.getAttribute("src")) refPlayer.src = `/api/jobs/${result.job.id}/reference`;
}

$("compare").addEventListener("change", () => {
  applyCompare();
  update(true);
});
refPlayer.addEventListener("loadedmetadata", () => update(true));

function followPlayback() {
  update(false);
  frameRequest = player.paused ? 0 : requestAnimationFrame(followPlayback);
}
player.addEventListener("play", () => {
  if (!frameRequest) frameRequest = requestAnimationFrame(followPlayback);
});
for (const type of ["pause", "waiting", "playing"]) player.addEventListener(type, () => update(false));
for (const type of ["seeking", "seeked", "timeupdate"]) {
  player.addEventListener(type, () => update(type !== "timeupdate"));
}

function seekTo(time) {
  if (!result) return;
  player.currentTime = Math.max(0, Math.min(result.total, time));
}

function seekToPointer(e) {
  const rect = timeline.getBoundingClientRect();
  if (rect.width) seekTo(((e.clientX - rect.left) / rect.width) * result.total);
}
timeline.addEventListener("pointerdown", (e) => {
  if (e.button !== 0) return;
  timeline.setPointerCapture(e.pointerId);
  seekToPointer(e);
});
timeline.addEventListener("pointermove", (e) => {
  if (timeline.hasPointerCapture(e.pointerId)) seekToPointer(e);
});
timeline.addEventListener("keydown", (e) => {
  const step = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1, PageDown: -5, PageUp: 5 }[e.key];
  if (step) seekTo(player.currentTime + step);
  else if (e.key === "Home") seekTo(0);
  else if (e.key === "End") seekTo(result.total - 0.1);
  else if (e.key === " " || e.key === "Enter") {
    if (player.paused) player.play().catch(() => {});
    else player.pause();
  } else return;
  e.preventDefault();
});

/* ---------- result actions ---------- */

$("reroll").addEventListener("click", async () => {
  $("reroll").disabled = true;
  try {
    await postJson(`/api/jobs/${result.job.id}/reroll`, {});
    route();
  } catch (err) {
    showFailure(result.job, err.message);
  } finally {
    $("reroll").disabled = false;
  }
});

const dialog = $("unlock-dialog");
$("unlock-open").addEventListener("click", () => {
  setError($("unlock-error"), "");
  player.pause();
  dialog.showModal();
});
dialog.addEventListener("click", (e) => {
  if (e.target === dialog) dialog.close();
});
for (const button of dialog.querySelectorAll(".pay")) {
  button.addEventListener("click", async () => {
    const buttons = dialog.querySelectorAll(".pay");
    for (const b of buttons) b.disabled = true;
    try {
      await postJson(`/api/jobs/${result.job.id}/unlock`, { provider: button.dataset.provider });
      dialog.close();
      route();
    } catch (err) {
      setError($("unlock-error"), err.message);
    } finally {
      for (const b of buttons) b.disabled = false;
    }
  });
}

document.addEventListener("click", (e) => {
  const menu = $("menu");
  if (menu.open && !menu.contains(e.target)) menu.open = false;
});
document.addEventListener("keydown", (e) => {
  const menu = $("menu");
  if (e.key === "Escape" && menu.open) {
    menu.open = false;
    menu.querySelector("summary").focus();
  }
});

loadPresets();
syncClips();
route();
