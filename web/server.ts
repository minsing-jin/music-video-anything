/**
 * 1-Cup MV — Web App Backend (Bun)
 * Bridges browser uploads/demo requests directly to the shared `mva-engine` CLI.
 * Zero AI video generation cost -> $0.04-$0.19 COGS -> coffee-price (₩3,900 / $4.99) 3-Director-Cut studio.
 */

import { mkdir, readdir, stat } from "node:fs/promises";
import { basename, extname, join, resolve } from "node:path";

const WEB_DIR = resolve(import.meta.dir);
const REPO_ROOT = resolve(WEB_DIR, "..");
const ENGINE_DIR = join(REPO_ROOT, "engine");
const PUBLIC_DIR = join(WEB_DIR, "public");
const DATA_DIR = join(WEB_DIR, "data");
const JOBS_DIR = join(DATA_DIR, "jobs");
const DEMO_DIR = join(DATA_DIR, "demo_assets");
const PORT = Number(process.env.PORT || 3100);

interface JobRecord {
  id: string;
  status: "queued" | "running" | "done" | "error";
  stage: string;
  createdAt: string;
  title: string;
  story: string;
  aspect: string;
  preset: string;
  tone: string;
  heroClip?: string;
  keepClipAudio: boolean;
  microLoops: boolean;
  hasCustomRef: boolean;
  seed: number;
  rerollCount: number;
  unlocked: boolean;
  paymentProvider?: string;
  paymentAmount?: string;
  manifest?: Record<string, unknown>;
  directionMd?: string;
  error?: string;
  paths: {
    jobDir: string;
    clipsDir: string;
    musicPath: string;
    refPath?: string;
    outDir: string;
  };
}

const jobs = new Map<string, JobRecord>();

async function runMva(args: string[]): Promise<{ code: number; stdout: string; stderr: string }> {
  const proc = Bun.spawn(["uv", "run", "--directory", ENGINE_DIR, "mva", ...args], {
    stdout: "pipe",
    stderr: "pipe",
  });
  const [stdout, stderr, code] = await Promise.all([
    new Response(proc.stdout).text(),
    new Response(proc.stderr).text(),
    proc.exited,
  ]);
  return { code, stdout, stderr };
}

async function ensureDemoAssets(): Promise<{ clipsDir: string; songPath: string; refPath: string }> {
  const songPath = join(DEMO_DIR, "song.wav");
  const refPath = join(DEMO_DIR, "reference.mp4");
  const clipsDir = join(DEMO_DIR, "clips");
  try {
    await stat(songPath);
    await stat(refPath);
    const files = await readdir(clipsDir);
    if (files.length >= 4) {
      return { clipsDir, songPath, refPath };
    }
  } catch {
    // Generate synthetic offline demo assets
  }
  await mkdir(DEMO_DIR, { recursive: true });
  const res = await runMva(["demo-assets", DEMO_DIR, "--duration", "16"]);
  if (res.code !== 0) {
    throw new Error(`Failed to generate demo assets: ${res.stderr}`);
  }
  return { clipsDir, songPath, refPath };
}

function safeFileName(name: string, fallback: string): string {
  const clean = basename(name || fallback).replace(/[^a-zA-Z0-9._-]/g, "_");
  return clean || fallback;
}

async function executeJob(job: JobRecord, previewMode = true): Promise<void> {
  job.status = "running";
  job.stage = "Analyzing song beats, drops & reference editing grammar...";
  job.error = undefined;

  try {
    await mkdir(job.paths.outDir, { recursive: true });
    const args = [
      "auto",
      "--clips",
      job.paths.clipsDir,
      "--music",
      job.paths.musicPath,
      "--title",
      job.title,
      "--story",
      job.story,
      "--aspect",
      job.aspect,
      "--variants",
      "3",
      "--seed",
      String(job.seed),
      "--tone",
      job.tone || "cinematic",
      "--out",
      job.paths.outDir,
    ];
    if (job.heroClip) {
      args.push("--hero-clip", job.heroClip);
    }
    if (!job.keepClipAudio) {
      args.push("--no-clip-audio");
    }
    if (!job.microLoops) {
      args.push("--no-micro-loops");
    }
    if (job.paths.refPath) {
      args.push("--reference", job.paths.refPath);
    } else {
      args.push("--preset", job.preset);
    }
    if (previewMode) {
      args.push("--preview", "--watermark", "1-Cup MV Preview · Unlock 1080p + NLE");
    }
    job.stage = "Indexing clips & directing 3 beat-locked MV cuts...";
    const res = await runMva(args);
    if (res.code !== 0) {
      throw new Error(res.stderr || res.stdout || `mva exited with code ${res.code}`);
    }

    const manifestFile = Bun.file(join(job.paths.outDir, "manifest.json"));
    const dirFile = Bun.file(join(job.paths.outDir, "MV_DIRECTION.md"));
    job.manifest = await manifestFile.json();
    job.directionMd = (await dirFile.exists()) ? await dirFile.text() : "";
    job.status = "done";
    job.stage = previewMode ? "3 Director Cuts ready for preview" : "1080p Masters & NLE timelines unlocked";
  } catch (err) {
    job.status = "error";
    job.stage = "Failed";
    job.error = err instanceof Error ? err.message : String(err);
  }
}

function serializeJob(job: JobRecord) {
  return {
    id: job.id,
    status: job.status,
    stage: job.stage,
    createdAt: job.createdAt,
    title: job.title,
    story: job.story,
    aspect: job.aspect,
    preset: job.preset,
    tone: job.tone,
    heroClip: job.heroClip,
    keepClipAudio: job.keepClipAudio,
    microLoops: job.microLoops,
    hasCustomRef: job.hasCustomRef,
    seed: job.seed,
    rerollCount: job.rerollCount,
    unlocked: job.unlocked,
    paymentAmount: job.paymentAmount,
    manifest: job.manifest,
    directionMd: job.directionMd,
    error: job.error,
  };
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

function contentTypeFor(filePath: string): string {
  const ext = extname(filePath).toLowerCase();
  const map: Record<string, string> = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".mp4": "video/mp4",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".otio": "application/json; charset=utf-8",
    ".fcpxml": "application/xml; charset=utf-8",
    ".edl": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
  };
  return map[ext] || "application/octet-stream";
}

await mkdir(JOBS_DIR, { recursive: true });

// Preload any completed CLI/Skill projects in ../workspace/<name>/out so they open directly in the Web UI (#job=<name>)
async function preloadWorkspaceJobs() {
  const wsDir = join(REPO_ROOT, "workspace");
  try {
    const entries = await readdir(wsDir, { withFileTypes: true });
    for (const ent of entries) {
      if (!ent.isDirectory()) continue;
      const jobDir = join(wsDir, ent.name);
      const outDir = join(jobDir, "out");
      const mf = Bun.file(join(outDir, "manifest.json"));
      if (!(await mf.exists())) continue;
      const manifest = (await mf.json()) as Record<string, unknown>;
      const dirFile = Bun.file(join(outDir, "MV_DIRECTION.md"));
      const files = await readdir(jobDir);
      const audioFile = files.find((f) => /\.(wav|mp3|m4a)$/i.test(f));
      const refFile = files.find((f) => /ref.*\.mp4$/i.test(f));
      const id = ent.name.replace(/[^a-zA-Z0-9_]/g, "_");
      jobs.set(id, {
        id,
        status: "done",
        stage: "1080p Masters & NLE timelines unlocked",
        createdAt: new Date().toISOString(),
        title: ent.name === "gangnam_gamst" ? "GAMST STYLE" : ent.name,
        story: "오빤 감스트 스타일 — 방송 준비부터 관제탑 폭발까지",
        aspect: "16:9",
        preset: "kpop_hype_drop",
        tone: "ironic_meme",
        heroClip: "gwanjetap",
        keepClipAudio: true,
        microLoops: true,
        hasCustomRef: Boolean(refFile),
        seed: 42,
        unlocked: true,
        paymentProvider: "local_skill",
        paymentAmount: "Local",
        manifest,
        directionMd: (await dirFile.exists()) ? await dirFile.text() : "",
        paths: {
          jobDir,
          clipsDir: join(jobDir, "clips"),
          musicPath: audioFile ? join(jobDir, audioFile) : "",
          refPath: refFile ? join(jobDir, refFile) : undefined,
          outDir,
        },
      });
    }
  } catch {
    // workspace directory optional
  }
}
await preloadWorkspaceJobs();
const server = Bun.serve({
  port: PORT,
  maxRequestBodySize: 512 * 1024 * 1024, // 512MB for local footage drops
  async fetch(req) {
    const url = new URL(req.url);
    const { pathname } = url;

    // --- API Routes ---
    if (pathname === "/api/health" && req.method === "GET") {
      return Response.json({ ok: true, service: "1-cup-mv", engine: ENGINE_DIR });
    }

    if (pathname === "/api/presets" && req.method === "GET") {
      const presets = await loadPresets();
      return Response.json({ presets });
    }

    if (pathname === "/api/jobs/demo" && req.method === "POST") {
      try {
        const body = (await req.json().catch(() => ({}))) as Record<string, unknown>;
        const demo = await ensureDemoAssets();
        const id = `job_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
        const jobDir = join(JOBS_DIR, id);
        const outDir = join(jobDir, "out");
        const useRef = body.useDemoReference !== false;

        const job: JobRecord = {
          id,
          status: "queued",
          stage: "Queued demo edit...",
          createdAt: new Date().toISOString(),
          title: String(body.title || "Midnight Neon Run"),
          story: String(body.story || "Quiet golden hour departure exploding into midnight neon rhythm"),
          aspect: String(body.aspect || "16:9"),
          preset: String(body.preset || "kpop_hype_drop"),
          tone: String(body.tone || "cinematic"),
          heroClip: body.heroClip ? String(body.heroClip) : undefined,
          keepClipAudio: body.keepClipAudio !== false,
          microLoops: body.microLoops !== false,
          hasCustomRef: useRef,
          seed: Number(body.seed || 42),
          rerollCount: 0,
          unlocked: false,
          paths: {
            jobDir,
            clipsDir: demo.clipsDir,
            musicPath: demo.songPath,
            refPath: useRef ? demo.refPath : undefined,
            outDir,
          },
        };
        jobs.set(id, job);
        void executeJob(job, true);
        return Response.json(serializeJob(job), { status: 202 });
      } catch (err) {
        return Response.json({ error: String(err) }, { status: 500 });
      }
    }

    if (pathname === "/api/jobs" && req.method === "POST") {
      try {
        const form = await req.formData();
        const clipFiles = form.getAll("clips").filter((v): v is File => v instanceof File && v.size > 0);
        const musicFile = form.get("music");
        const refFile = form.get("reference");

        if (clipFiles.length === 0) {
          return Response.json({ error: "Upload at least 1 video clip (or click 'Try Instant Demo')." }, { status: 400 });
        }
        if (!(musicFile instanceof File) || musicFile.size === 0) {
          return Response.json({ error: "Upload a song file (.mp3 or .wav)." }, { status: 400 });
        }

        const id = `job_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
        const jobDir = join(JOBS_DIR, id);
        const clipsDir = join(jobDir, "clips");
        const outDir = join(jobDir, "out");
        await mkdir(clipsDir, { recursive: true });

        for (let i = 0; i < clipFiles.length; i++) {
          const cf = clipFiles[i];
          const dest = join(clipsDir, `${String(i + 1).padStart(2, "0")}_${safeFileName(cf.name, `clip_${i + 1}.mp4`)}`);
          await Bun.write(dest, cf);
        }

        const musicPath = join(jobDir, safeFileName(musicFile.name, "song.mp3"));
        await Bun.write(musicPath, musicFile);

        let refPath: string | undefined;
        if (refFile instanceof File && refFile.size > 0) {
          refPath = join(jobDir, `ref_${safeFileName(refFile.name, "reference.mp4")}`);
          await Bun.write(refPath, refFile);
        }

        const job: JobRecord = {
          id,
          status: "queued",
          stage: "Files uploaded — starting analysis...",
          createdAt: new Date().toISOString(),
          title: String(form.get("title") || "My Music Video"),
          story: String(form.get("story") || ""),
          aspect: String(form.get("aspect") || "16:9"),
          preset: String(form.get("preset") || "kpop_hype_drop"),
          tone: String(form.get("tone") || "cinematic"),
          heroClip: form.get("heroClip") ? String(form.get("heroClip")) : undefined,
          keepClipAudio: form.get("keepClipAudio") !== "false",
          microLoops: form.get("microLoops") !== "false",
          hasCustomRef: Boolean(refPath),
          seed: 42,
          rerollCount: 0,
          unlocked: false,
          paths: { jobDir, clipsDir, musicPath, refPath, outDir },
        };
        void executeJob(job, true);
        return Response.json(serializeJob(job), { status: 202 });
      } catch (err) {
        return Response.json({ error: String(err) }, { status: 500 });
      }
    }

    // Job status
    const jobMatch = pathname.match(/^\/api\/jobs\/([a-zA-Z0-9_]+)$/);
    if (jobMatch && req.method === "GET") {
      const job = jobs.get(jobMatch[1]);
      if (!job) return Response.json({ error: "Job not found" }, { status: 404 });
      return Response.json(serializeJob(job));
    }

    // Director Shuffle (Re-roll 3 fresh variations for ~$0.01-$0.03 COGS)
    const rerollMatch = pathname.match(/^\/api\/jobs\/([a-zA-Z0-9_]+)\/reroll$/);
    if (rerollMatch && req.method === "POST") {
      const job = jobs.get(rerollMatch[1]);
      if (!job) return Response.json({ error: "Job not found" }, { status: 404 });
      if (job.status === "running") {
        return Response.json({ error: "Job is already rendering." }, { status: 409 });
      }
      job.seed += 17;
      job.rerollCount += 1;
      void executeJob(job, !job.unlocked);
      return Response.json(serializeJob(job), { status: 202 });
    }

    // Coffee-Price Unlock (1-Cup Pass: ₩3,900 Toss KR or $4.99 Paddle Global -> renders clean 1080p + NLE files)
    const unlockMatch = pathname.match(/^\/api\/jobs\/([a-zA-Z0-9_]+)\/unlock$/);
    if (unlockMatch && req.method === "POST") {
      const job = jobs.get(unlockMatch[1]);
      if (!job) return Response.json({ error: "Job not found" }, { status: 404 });
      const body = (await req.json().catch(() => ({}))) as Record<string, unknown>;
      const provider = String(body.provider || "toss_kr");
      job.unlocked = true;
      job.paymentProvider = provider;
      job.paymentAmount = provider === "toss_kr" ? "₩3,900" : "$4.99";
      // Re-render full clean 1080p masters without preview watermark
      void executeJob(job, false);
      return Response.json(serializeJob(job), { status: 202 });
    }

    // Job artifact downloads / video streaming (MP4, FCPXML, EDL, OTIO, contact sheets)
    const fileMatch = pathname.match(/^\/api\/jobs\/([a-zA-Z0-9_]+)\/files\/(.+)$/);
    if (fileMatch && req.method === "GET") {
      const job = jobs.get(fileMatch[1]);
      if (!job) return Response.json({ error: "Job not found" }, { status: 404 });
      const rel = decodeURIComponent(fileMatch[2]);
      const target = resolve(job.paths.outDir, rel);
      if (!target.startsWith(job.paths.outDir)) {
        return Response.json({ error: "Invalid path" }, { status: 403 });
      }
      const f = Bun.file(target);
      if (!(await f.exists())) {
        return Response.json({ error: "File not found" }, { status: 404 });
      }
      // Restrict NLE exports (.fcpxml/.edl/.otio) until unlocked
      const ext = extname(target).toLowerCase();
      if ([".fcpxml", ".edl", ".otio"].includes(ext) && !job.unlocked) {
        return Response.json({ error: "Unlock 1-Cup Pass (₩3,900 / $4.99) to download NLE timelines." }, { status: 402 });
      }
      const headers: Record<string, string> = {
        "Content-Type": contentTypeFor(target),
        "Accept-Ranges": "bytes",
      };
      if (url.searchParams.get("download") === "1") {
        headers["Content-Disposition"] = `attachment; filename="${basename(target)}"`;
      }
      const size = f.size;
      const rangeHeader = req.headers.get("range");
      if (rangeHeader && rangeHeader.startsWith("bytes=")) {
        const [startStr, endStr] = rangeHeader.slice(6).split("-");
        const start = startStr ? Math.max(0, Number.parseInt(startStr, 10)) : 0;
        const end = endStr ? Math.min(size - 1, Number.parseInt(endStr, 10)) : size - 1;
        if (!Number.isNaN(start) && !Number.isNaN(end) && start <= end && start < size) {
          headers["Content-Range"] = `bytes ${start}-${end}/${size}`;
          headers["Content-Length"] = String(end - start + 1);
          return new Response(f.slice(start, end + 1), { status: 206, headers });
        }
      }
      headers["Content-Length"] = String(size);
      return new Response(f, { headers });
    }

    // --- Static Public Assets ---
    const staticPath = pathname === "/" ? "/index.html" : pathname;
    const resolvedStatic = resolve(PUBLIC_DIR, "." + staticPath);
    if (resolvedStatic.startsWith(PUBLIC_DIR)) {
      const file = Bun.file(resolvedStatic);
      if (await file.exists()) {
        return new Response(file, { headers: { "Content-Type": contentTypeFor(resolvedStatic) } });
      }
    }

    return new Response("Not Found", { status: 404 });
  },
});

console.log(`1-Cup MV Web Studio running at http://127.0.0.1:${server.port}`);
