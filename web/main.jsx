import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";

function formatTime(milliseconds) {
  const seconds = Math.floor(milliseconds / 1000);
  const minutes = Math.floor(seconds / 60);
  return `${String(minutes).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

function Waveform() {
  return <span className="waveform" aria-hidden="true"><i /><i /><i /><i /><i /></span>;
}

function App() {
  const [url, setUrl] = useState("");
  const [job, setJob] = useState({ status: "idle", elapsedMs: 0, receivedAt: 0 });
  const [lines, setLines] = useState([]);
  const [connected, setConnected] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [requestError, setRequestError] = useState("");
  const [playbackError, setPlaybackError] = useState("");
  const [now, setNow] = useState(0);
  const log = useRef(null);
  const followLog = useRef(true);

  useEffect(() => {
    const events = new EventSource("/api/events");
    events.onopen = () => setConnected(true);
    events.onerror = () => setConnected(false);
    function receiveJob({ data }) {
      const receivedAt = performance.now();
      setNow(receivedAt);
      setJob({ ...data, receivedAt });
    }
    events.addEventListener("snapshot", (event) => {
      const snapshot = JSON.parse(event.data);
      followLog.current = true;
      setLines(snapshot.lines);
      setPlaybackError("");
      receiveJob({ data: snapshot });
    });
    events.addEventListener("state", (event) => receiveJob({ data: JSON.parse(event.data) }));
    events.addEventListener("line", (event) => {
      const line = JSON.parse(event.data);
      setLines((previous) => [...previous.slice(-499), line]);
    });
    return () => events.close();
  }, []);

  useEffect(() => {
    if (job.status !== "running") return;
    const timer = setInterval(() => setNow(performance.now()), 250);
    return () => clearInterval(timer);
  }, [job.status]);

  useEffect(() => {
    if (log.current && followLog.current) log.current.scrollTop = log.current.scrollHeight;
  }, [lines]);

  async function handleSubmit(event) {
    event.preventDefault();
    setRequestError("");
    setSubmitting(true);
    try {
      const response = await fetch("/api/dub", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });
      if (!response.ok) {
        const problem = await response.json().catch(() => ({}));
        throw new Error(problem.error ?? `The local server returned HTTP ${response.status}.`);
      }
    } catch (error) {
      setRequestError(error.message);
    } finally {
      setSubmitting(false);
    }
  }

  const running = job.status === "running";
  const busy = running || submitting;
  const elapsed = job.elapsedMs + (running ? Math.max(0, now - job.receivedAt) : 0);
  const status = { idle: "Ready", running: "Dubbing", success: "Complete", error: "Failed" }[job.status];
  const failure = requestError || job.error;

  return (
    <main className="studio">
      <header className="topbar">
        <div className="brand"><Waveform /><span>DUBSYNC</span></div>
        <span className="connection"><i className={connected ? "online" : ""} />{connected ? "Local server connected" : "Connecting to local server"}</span>
      </header>

      <section className="intro" aria-labelledby="page-title">
        <h1 id="page-title">Dub to <span>English</span></h1>
        <p>Turn a YouTube video into a playable English dub.</p>
      </section>

      <form className="source panel" onSubmit={handleSubmit}>
        <label htmlFor="youtube-url">YouTube URL</label>
        <div className="source-controls">
          <input id="youtube-url" type="url" placeholder="https://www.youtube.com/watch?v=…" value={url}
            maxLength={2048} onChange={(event) => setUrl(event.target.value)} required disabled={busy} />
          <button type="submit" disabled={busy || !connected || !url.trim()}>
            {busy && <span className="spinner" aria-hidden="true" />}
            {busy ? "Dubbing…" : "Dub to English"}
          </button>
        </div>
        {failure && <div className="error-message" role="alert">{failure}</div>}
      </form>

      <div className="workspace">
        <section className="panel workspace-panel" aria-labelledby="progress-title">
          <div className="panel-heading">
            <div>
              <h2 id="progress-title">Progress</h2>
              <span className={`status ${job.status}`} role="status"><i />{status}</span>
            </div>
            <div className="timer"><span>Elapsed</span><output aria-label="Elapsed time">{job.status === "success" || job.status === "error" ? `${(elapsed / 1000).toFixed(2)} s` : formatTime(elapsed)}</output></div>
          </div>
          <pre className="log" tabIndex={0} aria-label="Progress log" ref={log} onScroll={(event) => {
            const element = event.currentTarget;
            followLog.current = element.scrollHeight - element.scrollTop - element.clientHeight < 24;
          }}>{lines.length ? lines.join("\n") : "Progress will appear here when you start a dub."}</pre>
        </section>

        <section className="panel workspace-panel" aria-labelledby="output-title">
          <div className="panel-heading"><h2 id="output-title">Dubbed video</h2></div>
          {job.videoUrl ? (
            <>
              <video key={job.videoUrl} src={job.videoUrl} controls preload="metadata" playsInline
                aria-label="Dubbed video player" onError={() => setPlaybackError("The browser could not play this MP4.")} />
              <a className="filename" href={job.videoUrl} download={job.filename}>{job.filename}<span aria-hidden="true">↓</span></a>
              {playbackError && <p className="error-message" role="alert">{playbackError}</p>}
            </>
          ) : (
            <div className="preview-empty">
              <span className="play-icon" aria-hidden="true" />
              <span>{running ? "The finished MP4 will appear here." : "No dubbed video yet"}</span>
            </div>
          )}
        </section>
      </div>
    </main>
  );
}

createRoot(document.getElementById("root")).render(<App />);
