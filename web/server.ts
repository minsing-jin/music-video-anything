/**
 * 1-Cup MV — web backend (Bun). Bridges browser uploads / links to the `mva` engine CLI.
 */

import { mkdir, readdir, stat } from "node:fs/promises";
import { basename, extname, isAbsolute, join, relative, resolve, sep } from "node:path";

const WEB_DIR = resolve(import.meta.dir);
const REPO_ROOT = resolve(WEB_DIR, "..");
const ENGINE_DIR = join(REPO_ROOT, "engine");
const WORKSPACE_DIR = join(REPO_ROOT, "workspace");
const PUBLIC_DIR = join(WEB_DIR, "public");
const DATA_DIR = join(WEB_DIR, "data");
const JOBS_DIR = join(DATA_DIR, "jobs");
const DEMO_DIR = join(DATA_DIR, "demo_assets");
const PORT = Number(process.env.PORT || 3100);

const PROGRESS_PREFIX = "@@mva ";
const LOG_TAIL_LINES = 60;
const DEFAULT_PRESET = "kpop_hype_drop";
const ASPECTS = ["16:9", "9:16", "1:1"];
const TONES = ["auto", "cinematic", "ironic_meme", "dance_hype"];
const VIDEO_EXT = /\.(mp4|mov|m4v|webm|mkv|avi)$/i;
const YOUTUBE_HOSTS = ["youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"];

interface Progress {
  stage: string;
  pct: number;
  detail: string;
}

interface JobRecord {
  id: string;
  status: "queued" | "running" | "done" | "error";
  createdAt: string;
  startedAt?: number;
  progress?: Progress;
  title: string;
  story: string;
  aspect: string;
  preset: string;
  tone: string;
  duration?: number;
  heroClip?: string;
  keepClipAudio: boolean;
  microLoops: boolean;
  /** Burn sung lyrics into the video. */
  subtitles: boolean;
  /** Lyrics the user pasted; shown on the sung timing instead of the transcription. */
  lyrics?: string;
  referenceUrl?: string;
  /** Local reference video that GET /reference may serve. */
  referenceFile?: string;
  canRerender: boolean;
  seed: number;
  rerollCount: number;
  /** When the current cuts were written; the browser uses it to reload media after a re-render. */
  renderedAt?: number;
  unlocked: boolean;
  paymentAmount?: string;
  manifest?: Record<string, any>;
  error?: string;
  paths: {
    jobDir: string;
    clipsDir: string;
    /** Local file path or YouTube URL. */
    music: string;
    refPath?: string;
    outDir: string;
  };
}

const jobs = new Map<string, JobRecord>();

async function readLines(stream: ReadableStream<Uint8Array>, onLine: (line: string) => void) {
  const decoder = new TextDecoder();
  let buffer = "";
  for await (const chunk of stream) {
    buffer += decoder.decode(chunk, { stream: true });
    const lines = buffer.split(/\r\n|\n|\r/);
    buffer = lines.pop() ?? "";
    for (const line of lines) onLine(line);
  }
  buffer += decoder.decode();
  if (buffer) onLine(buffer);
}

/** Runs the engine. Progress lines are reported as they arrive; other stderr lines are kept as a log tail. */
async function runMva(args: string[], onProgress?: (p: Progress) => void) {
  const proc = Bun.spawn(["uv", "run", "--directory", ENGINE_DIR, "mva", ...args], {
    stdout: "pipe",
    stderr: "pipe",
    env: { ...process.env, PYTHONUNBUFFERED: "1" },
  });
  const log: string[] = [];
  const onLine = (line: string) => {
    if (line.startsWith(PROGRESS_PREFIX)) {
      try {
        const p = JSON.parse(line.slice(PROGRESS_PREFIX.length));
        onProgress?.({
          stage: String(p.stage),
          pct: Math.max(0, Math.min(100, Number(p.pct) || 0)),
          detail: typeof p.detail === "string" ? p.detail : "",
        });
        return;
      } catch {
        // A malformed progress line is just another log line.
      }
    }
    if (!line.trim()) return;
    log.push(line.slice(0, 500));
    if (log.length > LOG_TAIL_LINES) log.shift();
  };
  const [stdout, , code] = await Promise.all([
    new Response(proc.stdout).text(),
    readLines(proc.stderr, onLine),
    proc.exited,
  ]);
  return { code, stdout, log: log.join("\n") };
}

async function ensureDemoAssets() {
  const songPath = join(DEMO_DIR, "song.wav");
  const refPath = join(DEMO_DIR, "reference.mp4");
  const clipsDir = join(DEMO_DIR, "clips");
  try {
    await stat(songPath);
    await stat(refPath);
    if ((await readdir(clipsDir)).length >= 4) return { clipsDir, songPath, refPath };
  } catch {
    // Not generated yet.
  }
  await mkdir(DEMO_DIR, { recursive: true });
  const res = await runMva(["demo-assets", DEMO_DIR, "--duration", "16"]);
  if (res.code !== 0) throw new Error(res.log || "demo-assets failed");
  return { clipsDir, songPath, refPath };
}

/** Keeps letters of any script (Korean clip names stay readable), drops path and shell-hostile characters. */
function safeFileName(name: string, fallback: string): string {
  const clean = basename(name || fallback)
    .normalize("NFC")
    .replace(/[^\p{L}\p{N}._-]/gu, "_");
  return clean.replace(/^\.+/, "") || fallback;
}

function youtubeUrl(value: unknown): string | null {
  if (typeof value !== "string") return null;
  try {
    const u = new URL(value.trim());
    if (u.protocol !== "https:" || u.port || u.username || u.password) return null;
    if (!YOUTUBE_HOSTS.includes(u.hostname) || u.pathname === "/") return null;
    return u.href;
  } catch {
    return null;
  }
}

function isInside(root: string, target: string): boolean {
  const rel = relative(root, target);
  return rel !== "" && rel !== ".." && !rel.startsWith(`..${sep}`) && !isAbsolute(rel);
}

/**
 * The reference video of a finished job: the uploaded file, or whatever the engine says it analyzed
 * (e.g. a link it downloaded to OUT/_fetched). Only files under the job, OUT or workspace/ qualify.
 */
async function resolveReference(job: JobRecord): Promise<string | undefined> {
  const { jobDir, outDir, refPath } = job.paths;
  const ref = job.manifest?.reference;
  if (ref?.is_preset) return undefined;
  const ast = await Bun.file(join(outDir, "reference_ast.json"))
    .json()
    .catch(() => null);
  const candidates = [
    refPath,
    ref?.source_path,
    ast?.source_path,
    ref?.source_name && join(outDir, "_fetched", basename(String(ref.source_name))),
  ];
  for (const candidate of candidates) {
    if (typeof candidate !== "string" || !VIDEO_EXT.test(candidate)) continue;
    const target = resolve(outDir, candidate);
    if (![jobDir, outDir, WORKSPACE_DIR].some((root) => isInside(root, target))) continue;
    if (await Bun.file(target).exists()) return target;
  }
  return undefined;
}

async function executeJob(job: JobRecord): Promise<void> {
  const preview = !job.unlocked;
  job.status = "running";
  job.startedAt = Date.now();
  job.progress = undefined;
  job.error = undefined;

  try {
    await mkdir(job.paths.outDir, { recursive: true });
    const args = [
      "auto",
      "--clips", job.paths.clipsDir,
      "--music", job.paths.music,
      "--title", job.title,
      "--story", job.story,
      "--aspect", job.aspect,
      "--variants", "3",
      "--seed", String(job.seed),
      "--tone", job.tone,
      "--out", job.paths.outDir,
    ];
    const reference = job.paths.refPath ?? job.referenceUrl;
    if (reference) args.push("--reference", reference);
    else args.push("--preset", job.preset);
    if (job.duration) args.push("--duration", String(job.duration));
    if (job.heroClip) args.push("--hero-clip", job.heroClip);
    if (!job.keepClipAudio) args.push("--no-clip-audio");
    if (!job.microLoops) args.push("--no-micro-loops");
    if (!job.subtitles) args.push("--no-lyrics");
    else if (job.lyrics) {
      const lyricsFile = join(job.paths.jobDir, "lyrics.txt");
      await Bun.write(lyricsFile, job.lyrics);
      args.push("--lyrics", lyricsFile);
    }
    if (preview) args.push("--preview", "--watermark", "1-Cup MV Preview · Unlock 1080p + NLE");
    else args.push("--long-edge", "1920");

    const res = await runMva(args, (p) => {
      job.progress = p;
    });
    if (res.code !== 0) {
      throw new Error(res.log || res.stdout.slice(-4000) || `mva exited with code ${res.code}`);
    }

    job.manifest = await Bun.file(join(job.paths.outDir, "manifest.json")).json();
    job.referenceFile = await resolveReference(job);
    job.renderedAt = Date.now();
    job.status = "done";
  } catch (err) {
    job.status = "error";
    job.error = err instanceof Error ? err.message : String(err);
  }
}

function serializeJob(job: JobRecord) {
  return {
    id: job.id,
    status: job.status,
    createdAt: job.createdAt,
    elapsed: job.status === "running" && job.startedAt ? Math.round((Date.now() - job.startedAt) / 1000) : undefined,
    progress: job.progress,
    title: job.title,
    aspect: job.aspect,
    tone: job.tone,
    hasReference: Boolean(job.paths.refPath || job.referenceUrl || job.referenceFile),
    referenceReady: Boolean(job.referenceFile),
    canRerender: job.canRerender,
    rerollCount: job.rerollCount,
    renderedAt: job.renderedAt,
    unlocked: job.unlocked,
    paymentAmount: job.paymentAmount,
    manifest: job.manifest,
    error: job.error,
  };
}

function newJobId(): string {
  return `job_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
}

function startNewJob(job: JobRecord): Response {
  jobs.set(job.id, job);
  void executeJob(job);
  return Response.json(serializeJob(job), { status: 202 });
}

function pick(value: unknown, allowed: string[], fallback: string): string {
  return typeof value === "string" && allowed.includes(value) ? value : fallback;
}

let cachedPresets: unknown[] | null = null;
async function loadPresets() {
  if (cachedPresets) return cachedPresets;
  const res = await runMva(["presets"]);
  if (res.code === 0) {
    cachedPresets = JSON.parse(res.stdout);
    return cachedPresets;
  }
  return [];
}

const CONTENT_TYPES: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".mp4": "video/mp4",
  ".m4v": "video/mp4",
  ".mov": "video/quicktime",
  ".webm": "video/webm",
  ".mkv": "video/x-matroska",
  ".avi": "video/x-msvideo",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".png": "image/png",
  ".svg": "image/svg+xml",
  ".otio": "application/json; charset=utf-8",
  ".fcpxml": "application/xml; charset=utf-8",
  ".edl": "text/plain; charset=utf-8",
  ".md": "text/markdown; charset=utf-8",
};

function contentTypeFor(filePath: string): string {
  return CONTENT_TYPES[extname(filePath).toLowerCase()] ?? "application/octet-stream";
}

/** File response with single byte-range support, so <video> can seek. */
async function serveFile(req: Request, path: string, extra: Record<string, string> = {}): Promise<Response> {
  const file = Bun.file(path);
  if (!(await file.exists())) return Response.json({ error: "File not found" }, { status: 404 });
  const size = file.size;
  const headers: Record<string, string> = { "Content-Type": contentTypeFor(path), "Accept-Ranges": "bytes", ...extra };
  const match = req.headers.get("range")?.match(/^bytes=(\d*)-(\d*)$/);
  if (match && (match[1] || match[2])) {
    const start = match[1] ? Number(match[1]) : Math.max(0, size - Number(match[2]));
    const end = match[1] && match[2] ? Math.min(size - 1, Number(match[2])) : size - 1;
    if (start > end || start >= size) {
      return new Response(null, { status: 416, headers: { "Content-Range": `bytes */${size}` } });
    }
    headers["Content-Range"] = `bytes ${start}-${end}/${size}`;
    headers["Content-Length"] = String(end - start + 1);
    return new Response(file.slice(start, end + 1), { status: 206, headers });
  }
  headers["Content-Length"] = String(size);
  return new Response(file, { headers });
}

await mkdir(JOBS_DIR, { recursive: true });

// Completed CLI/Skill projects in workspace/<name>/out open directly in the web UI (#<name>).
async function preloadWorkspaceJobs() {
  const entries = await readdir(WORKSPACE_DIR, { withFileTypes: true }).catch(() => []);
  for (const ent of entries) {
    if (!ent.isDirectory()) continue;
    const jobDir = join(WORKSPACE_DIR, ent.name);
    const outDir = join(jobDir, "out");
    try {
      const manifestFile = Bun.file(join(outDir, "manifest.json"));
      if (!(await manifestFile.exists())) continue;
      const manifest = await manifestFile.json();
      const files = await readdir(jobDir);
      const audioFile = files.find((f) => /\.(wav|mp3|m4a)$/i.test(f));
      const refFile = files.find((f) => /ref.*\.mp4$/i.test(f));
      const id = ent.name.replace(/[^a-zA-Z0-9_]/g, "_");
      const job: JobRecord = {
        id,
        status: "done",
        createdAt: new Date(manifestFile.lastModified).toISOString(),
        title: manifest.title || ent.name,
        story: "",
        aspect: pick(manifest.aspect ?? manifest.cuts?.[0]?.aspect, ASPECTS, "16:9"),
        preset: DEFAULT_PRESET,
        tone: pick(manifest.tone, TONES, "auto"),
        keepClipAudio: true,
        microLoops: true,
        subtitles: true,
        canRerender: Boolean(audioFile) && files.includes("clips"),
        seed: 42,
        rerollCount: 0,
        renderedAt: manifestFile.lastModified,
        unlocked: true,
        paymentAmount: "Local",
        manifest,
        paths: {
          jobDir,
          clipsDir: join(jobDir, "clips"),
          music: audioFile ? join(jobDir, audioFile) : "",
          refPath: refFile ? join(jobDir, refFile) : undefined,
          outDir,
        },
      };
      job.referenceFile = await resolveReference(job);
      jobs.set(id, job);
    } catch (err) {
      console.error(`Skipping workspace project ${ent.name}:`, err);
    }
  }
}
await preloadWorkspaceJobs();

async function createDemoJob(req: Request): Promise<Response> {
  const body = (await req.json().catch(() => ({}))) as Record<string, unknown>;
  const demo = await ensureDemoAssets();
  const id = newJobId();
  const jobDir = join(JOBS_DIR, id);
  await mkdir(jobDir, { recursive: true });
  const refPath = join(jobDir, "ref_demo.mp4");
  await Bun.write(refPath, Bun.file(demo.refPath));

  return startNewJob({
    id,
    status: "queued",
    createdAt: new Date().toISOString(),
    title: "",
    story: "Quiet golden hour departure exploding into midnight neon rhythm",
    aspect: pick(body.aspect, ASPECTS, "16:9"),
    preset: DEFAULT_PRESET,
    tone: "auto",
    keepClipAudio: true,
    microLoops: true,
    subtitles: true,
    canRerender: true,
    seed: 42,
    rerollCount: 0,
    unlocked: false,
    paths: { jobDir, clipsDir: demo.clipsDir, music: demo.songPath, refPath, outDir: join(jobDir, "out") },
  });
}

async function createJob(req: Request): Promise<Response> {
  const form = await req.formData();
  const clipFiles = form.getAll("clips").filter((v): v is File => v instanceof File && v.size > 0);
  const musicFile = form.get("music");
  const refFile = form.get("reference");
  const musicLink = String(form.get("musicUrl") ?? "").trim();
  const referenceLink = String(form.get("referenceUrl") ?? "").trim();
  const musicUrl = youtubeUrl(musicLink);
  const referenceUrl = youtubeUrl(referenceLink);
  const hasMusicFile = musicFile instanceof File && musicFile.size > 0;
  const hasRefFile = refFile instanceof File && refFile.size > 0;

  const invalid = (error: string) => Response.json({ error }, { status: 400 });
  if (clipFiles.length === 0) return invalid("내 클립을 하나 이상 넣어 주세요.");
  if ((musicLink && !musicUrl) || (referenceLink && !referenceUrl)) return invalid("유튜브 링크만 쓸 수 있어요.");
  if (!hasMusicFile && !musicUrl) return invalid("노래 파일이나 유튜브 링크를 넣어 주세요.");

  const id = newJobId();
  const jobDir = join(JOBS_DIR, id);
  const clipsDir = join(jobDir, "clips");
  await mkdir(clipsDir, { recursive: true });

  const clipNames: string[] = [];
  for (const [i, clip] of clipFiles.entries()) {
    const name = `${String(i + 1).padStart(2, "0")}_${safeFileName(clip.name, "clip.mp4")}`;
    clipNames.push(name);
    await Bun.write(join(clipsDir, name), clip);
  }

  let music = musicUrl ?? "";
  if (hasMusicFile) {
    music = join(jobDir, `song_${safeFileName(musicFile.name, "song.mp3")}`);
    await Bun.write(music, musicFile);
  }

  let refPath: string | undefined;
  if (hasRefFile) {
    refPath = join(jobDir, `ref_${safeFileName(refFile.name, "reference.mp4")}`);
    await Bun.write(refPath, refFile);
  }

  const hasReference = Boolean(refPath || referenceUrl);
  const duration = Number(form.get("duration"));
  const hero = form.get("heroIndex");

  return startNewJob({
    id,
    status: "queued",
    createdAt: new Date().toISOString(),
    title: String(form.get("title") || "").trim(),
    story: String(form.get("story") || ""),
    aspect: pick(form.get("aspect"), ASPECTS, "16:9"),
    preset: String(form.get("preset") || DEFAULT_PRESET),
    // With a reference the mood follows the reference.
    tone: hasReference ? "auto" : pick(form.get("tone"), TONES, "auto"),
    duration: Number.isFinite(duration) && duration > 0 ? duration : undefined,
    heroClip: hero === null ? undefined : clipNames[Number(hero)],
    keepClipAudio: form.get("keepClipAudio") !== "false",
    microLoops: form.get("microLoops") !== "false",
    subtitles: form.get("subtitles") !== "false",
    lyrics: String(form.get("lyrics") ?? "").trim().slice(0, 8000) || undefined,
    referenceUrl: refPath ? undefined : (referenceUrl ?? undefined),
    canRerender: true,
    seed: 42,
    rerollCount: 0,
    unlocked: false,
    paths: { jobDir, clipsDir, music, refPath, outDir: join(jobDir, "out") },
  });
}

const server = Bun.serve({
  port: PORT,
  maxRequestBodySize: 512 * 1024 * 1024, // local footage drops
  async fetch(req) {
    const url = new URL(req.url);
    const { pathname } = url;

    if (pathname === "/api/health" && req.method === "GET") {
      return Response.json({ ok: true, service: "1-cup-mv", engine: ENGINE_DIR });
    }

    if (pathname === "/api/presets" && req.method === "GET") {
      return Response.json({ presets: await loadPresets() });
    }

    if ((pathname === "/api/jobs" || pathname === "/api/jobs/demo") && req.method === "POST") {
      try {
        return await (pathname === "/api/jobs" ? createJob(req) : createDemoJob(req));
      } catch (err) {
        console.error("Job start failed:", err);
        return Response.json({ error: "작업을 시작하지 못했어요.", log: String(err) }, { status: 500 });
      }
    }

    const jobMatch = pathname.match(/^\/api\/jobs\/([a-zA-Z0-9_]+)(?:\/(.+))?$/);
    if (jobMatch) {
      const [, id, rest] = jobMatch;
      const job = jobs.get(id);
      if (!job) return Response.json({ error: "Job not found" }, { status: 404 });

      if (!rest && req.method === "GET") return Response.json(serializeJob(job));

      if ((rest === "reroll" || rest === "retry" || rest === "unlock") && req.method === "POST") {
        if (job.status === "queued" || job.status === "running") {
          return Response.json({ error: "아직 만드는 중이에요." }, { status: 409 });
        }
        if (rest === "unlock") {
          const body = (await req.json().catch(() => ({}))) as Record<string, unknown>;
          job.unlocked = true;
          job.paymentAmount = body.provider === "paddle_global" ? "$4.99" : "₩3,900";
        } else {
          if (!job.canRerender) {
            return Response.json({ error: "원본 파일이 없어서 다시 만들 수 없어요." }, { status: 409 });
          }
          // A retry repeats the failed render; a reroll asks for a different edit.
          if (rest === "reroll") {
            job.seed += 17;
            job.rerollCount += 1;
          }
        }
        // Unlocked jobs render clean 1080p masters; others keep the preview watermark.
        void executeJob(job);
        return Response.json(serializeJob(job), { status: 202 });
      }

      if (rest === "reference" && req.method === "GET") {
        const file = job.referenceFile;
        if (!file) return Response.json({ error: "No reference video" }, { status: 404 });
        return serveFile(req, file);
      }

      if (rest?.startsWith("files/") && req.method === "GET") {
        const target = resolve(job.paths.outDir, decodeURIComponent(rest.slice("files/".length)));
        if (!isInside(job.paths.outDir, target)) return Response.json({ error: "Invalid path" }, { status: 403 });
        if ([".fcpxml", ".edl", ".otio"].includes(extname(target).toLowerCase()) && !job.unlocked) {
          return Response.json({ error: "Unlock to download NLE timelines." }, { status: 402 });
        }
        const download = url.searchParams.get("download") === "1";
        return serveFile(
          req,
          target,
          download ? { "Content-Disposition": `attachment; filename="${encodeURIComponent(basename(target))}"` } : {},
        );
      }
    }

    const staticPath = resolve(PUBLIC_DIR, `.${pathname === "/" ? "/index.html" : pathname}`);
    if (isInside(PUBLIC_DIR, staticPath) && (await Bun.file(staticPath).exists())) {
      return new Response(Bun.file(staticPath), { headers: { "Content-Type": contentTypeFor(staticPath) } });
    }

    return new Response("Not Found", { status: 404 });
  },
});

console.log(`1-Cup MV Web Studio running at http://127.0.0.1:${server.port}`);
