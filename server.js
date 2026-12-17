import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { existsSync } from "node:fs";
import { realpath, stat } from "node:fs/promises";
import path from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import express from "express";

const root = path.dirname(fileURLToPath(import.meta.url));
const input = path.join(root, "input");
const dist = path.join(root, "dist");
const python = path.join(root, ".venv", "Scripts", "python.exe");
const host = "127.0.0.1";
const port = 3210;
const address = `http://${host}:${port}`;
const logLimit = 500;
const clients = new Set();
const youtubeHosts = new Set([
  "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
  "youtu.be", "youtube-nocookie.com", "www.youtube-nocookie.com",
]);
let run = { status: "idle", lines: [], elapsedMs: 0 };

function state() {
  return {
    status: run.status,
    elapsedMs: run.status === "running" ? performance.now() - run.started : run.elapsedMs,
    filename: run.filename,
    videoUrl: run.filename ? `/api/video/${run.id}` : undefined,
    error: run.error,
  };
}

function emit(response, event, data) {
  response.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
}

function publish(event, data) {
  for (const response of clients) {
    // Slow clients reconnect and receive the current log instead of buffering indefinitely.
    if (!emitReady(response)) continue;
    emit(response, event, data);
  }
}

function emitReady(response) {
  if (!response.writableNeedDrain) return true;
  clients.delete(response);
  response.destroy();
  return false;
}

function remember(line) {
  if (!line) return;
  run.lines.push(line);
  if (run.lines.length > logLimit) run.lines.shift();
  publish("line", line);
}

function youtubeUrl(value) {
  if (typeof value !== "string" || value.length > 2048 || /\s/.test(value)) return false;
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) && youtubeHosts.has(url.hostname)
      && !url.username && !url.password && !url.port;
  } catch {
    return false;
  }
}

async function completedFile(reportedPath) {
  if (!reportedPath || !path.isAbsolute(reportedPath)) {
    throw new Error("Python did not report a dubbed MP4.");
  }
  const file = await realpath(reportedPath);
  const directory = await realpath(input);
  const info = await stat(file);
  if (path.dirname(file) !== directory || !path.basename(file).endsWith("_dubbed.mp4")
      || !info.isFile() || info.size === 0) {
    throw new Error("Python did not produce a valid output file in input/.");
  }
  return file;
}

function startDub(url) {
  run = { id: randomUUID(), status: "running", started: performance.now(), lines: [] };
  publish("snapshot", { ...state(), lines: [] });

  const env = { ...process.env, PYTHONIOENCODING: "utf-8" };
  const ffmpeg = path.join(root, ".venv", "ffmpeg");
  const cache = path.join(root, ".venv", "whisper-cache");
  // Keep only one PATH key on Windows, where environment keys are case insensitive.
  const pathKey = Object.keys(env).find((key) => key.toLowerCase() === "path") ?? "Path";
  if (existsSync(ffmpeg)) env[pathKey] = [ffmpeg, env[pathKey]].filter(Boolean).join(path.delimiter);
  if (existsSync(cache)) env.HF_HOME = cache;

  const child = spawn(python, ["-u", "main.py", url], { cwd: root, env, shell: false, windowsHide: true });
  let output;
  let lastError;
  let launchError;
  createInterface({ input: child.stdout, crlfDelay: Infinity }).on("line", (line) => {
    if (line.startsWith("Dubbed MP4: ")) output = line.slice("Dubbed MP4: ".length);
    remember(line);
  });
  createInterface({ input: child.stderr, crlfDelay: Infinity }).on("line", (line) => {
    if (/^error:/i.test(line)) lastError = line;
    remember(line);
  });
  child.on("error", (error) => {
    launchError = `Could not start the local Python interpreter: ${error.message}`;
    remember(launchError);
  });
  child.on("close", async (code, signal) => {
    run.elapsedMs = performance.now() - run.started;
    try {
      if (launchError || code !== 0) {
        throw new Error(launchError ?? lastError ?? `Python exited with ${signal ?? `code ${code}`}.`);
      }
      run.file = await completedFile(output);
      run.filename = path.basename(run.file);
      run.status = "success";
    } catch (error) {
      run.error = error.code === "ENOENT" ? "Python finished, but the output MP4 was not found." : error.message;
      run.status = "error";
    }
    publish("state", state());
  });
}

const app = express();
app.disable("x-powered-by");
app.use((request, response, next) => {
  const hostHeader = request.get("host");
  if (hostHeader !== `${host}:${port}` && hostHeader !== `localhost:${port}`) {
    return response.sendStatus(403);
  }
  const origin = request.get("origin");
  if (origin && origin !== `http://${hostHeader}`) return response.sendStatus(403);
  next();
});
app.use("/api", (_request, response, next) => {
  response.set("Cache-Control", "no-store");
  next();
});
app.get("/api/events", (_request, response) => {
  response.set("Content-Type", "text/event-stream");
  response.flushHeaders();
  clients.add(response);
  emit(response, "snapshot", { ...state(), lines: run.lines });
  const heartbeat = setInterval(() => response.write(": heartbeat\n\n"), 15000);
  response.on("close", () => {
    clearInterval(heartbeat);
    clients.delete(response);
  });
});
app.post("/api/dub", express.json({ limit: "8kb" }), (request, response) => {
  if (run.status === "running") return response.status(409).json({ error: "A dub is already running." });
  const url = typeof request.body?.url === "string" ? request.body.url.trim() : null;
  if (!youtubeUrl(url)) return response.status(400).json({ error: "Enter a valid YouTube video URL." });
  startDub(url);
  response.sendStatus(202);
});
app.get("/api/video/:id", (request, response) => {
  if (run.status !== "success" || request.params.id !== run.id) return response.sendStatus(404);
  response.sendFile(run.file, { acceptRanges: true });
});
app.use(express.static(dist));

if (!existsSync(path.join(dist, "index.html"))) {
  console.error("The React page is not built. Run npm run build from the project folder.");
  process.exit(1);
}

const server = app.listen(port, host, () => {
  console.log(`DUBSYNC is ready at ${address}`);
  if (process.argv.includes("--open")) {
    const browser = spawn("rundll32.exe", ["url.dll,FileProtocolHandler", address], {
      stdio: "ignore", windowsHide: true,
    });
    browser.on("error", () => console.error(`Open ${address} in your browser.`));
  }
});
server.on("error", (error) => {
  console.error(error.code === "EADDRINUSE" ? `Port ${port} is in use. If DUBSYNC is already running, open ${address}.` : error.message);
  process.exitCode = 1;
});
