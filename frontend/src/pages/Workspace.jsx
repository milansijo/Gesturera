import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { HandLandmarker, FilesetResolver } from '@mediapipe/tasks-vision';
import Alphabet from '../Alphabet';
import Brand from '../Brand';
import Hand from '../Hand';
import { FINGERS, PALM, SIGNS } from '../handShape';

// Number of consecutive same-predictions required to append
const STEADY_THRESHOLD = 8;
// Minimum ms between appends
const APPEND_COOLDOWN_MS = 400;
// No hand for this long restarts the streak
const STREAK_RESET_MS = 500;
// No hand for this long allows the same letter again (shorter gaps are detection flicker)
const REPEAT_RESET_MS = 700;
// Keep showing the last letter through this many unclear frames, so that it doesn't flicker
const UNSURE_FRAMES = 6;
// Width / height of the camera pictures the model was trained on
const TRAINING_ASPECT = 4 / 3;
const PREDICT_INTERVAL_MS = 33;
const RECONNECT_MAX_MS = 15000;
// Retry this slowly when the server says the user has too many connections
const RECONNECT_BUSY_MS = 30000;
// Only a connection that lasted this long restarts the backoff
const STABLE_CONNECTION_MS = 5000;
// Give up on a connection attempt that isn't ready after this long
const CONNECT_TIMEOUT_MS = 10000;

const CONNECTION_MESSAGES = {
  down: "Can't reach the translation server. Reconnecting…",
  busy: 'Gesturera is open in too many tabs or devices. Close one and this tab will connect again.',
  noModel: "The sign model isn't available on the server right now, so signs can't be translated.",
  error: 'The translation server had a problem reading that sign. Keep signing to try again.',
};

// Debounce state: prevents duplicate letter appending
// - prediction / count: the current streak of identical predictions
// - lastAppended / lastAppendTime: the last letter appended, and when
// - unsure: how many unclear frames in a row
// - absentSince: when the hand left the frame, or null while it is visible
const newSteady = () => ({ prediction: '', count: 0, lastAppended: '', lastAppendTime: 0, absentSince: null, unsure: 0 });

function markHandSeen(steady) {
  if (steady.absentSince === null) return;
  const absentMs = Date.now() - steady.absentSince;
  steady.absentSince = null;
  if (absentMs >= STREAK_RESET_MS) {
    steady.prediction = '';
    steady.count = 0;
  }
  if (absentMs >= REPEAT_RESET_MS) steady.lastAppended = '';
}

function cameraMessage(err) {
  switch (err.name) {
    case 'NotAllowedError':
      return 'Camera access is blocked. Allow the camera for this site in your browser, then try again.';
    case 'NotFoundError':
      return 'No camera was found. Connect one, then try again.';
    case 'NotSupportedError':
      return "This browser can't use the camera here. Open the site over HTTPS in an up-to-date browser.";
    default:
      return "The camera couldn't be started. Close other apps that are using it, then try again.";
  }
}

function drawHand(ctx, hand) {
  const { width, height } = ctx.canvas;
  const line = (ids) => {
    ctx.beginPath();
    for (const id of ids) ctx.lineTo(hand[id].x * width, hand[id].y * height);
  };
  ctx.lineWidth = width / 200;
  ctx.lineCap = ctx.lineJoin = 'round';
  ctx.strokeStyle = '#fff';
  ctx.fillStyle = '#2457ff';
  line(PALM);
  ctx.closePath();
  ctx.stroke();
  for (const finger of FINGERS) {
    line(finger);
    ctx.stroke();
  }
  for (const { x, y } of hand) {
    ctx.beginPath();
    ctx.arc(x * width, y * height, width / 110, 0, 2 * Math.PI);
    ctx.fill();
  }
}

export default function Workspace() {
  const videoRef = useRef(null);
  const canvasRef = useRef(null);
  const [sentence, setSentence] = useState('');
  const [currentSign, setCurrentSign] = useState(null);
  const [unsure, setUnsure] = useState(false); // a hand is visible, but its sign isn't clear
  const [hold, setHold] = useState(0); // how much of the current sign's steady time has passed, 0 to 1
  const [copied, setCopied] = useState(null);
  const [connection, setConnection] = useState('connecting');
  const [cameraError, setCameraError] = useState(null);
  const [cameraAttempt, setCameraAttempt] = useState(0);
  const [trackerFailed, setTrackerFailed] = useState(false);
  const navigate = useNavigate();
  // Only set while the server is ready for landmarks
  const socketRef = useRef(null);
  const steadyRef = useRef(newSteady());

  const clearSentence = useCallback(() => {
    setSentence('');
    steadyRef.current = newSteady();
  }, []);

  const deleteLetter = useCallback(() => setSentence(prev => prev.slice(0, -1)), []);

  const copySentence = async () => {
    try {
      await navigator.clipboard.writeText(sentence);
      setCopied('done');
    } catch {
      setCopied('failed');
    }
  };

  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(null), 2000);
    return () => clearTimeout(timer);
  }, [copied]);

  // Keyboard shortcut listener
  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const target = e.target;
      if (target.isContentEditable || (target.matches?.('input, textarea, select') && !target.readOnly)) return;
      if (e.key === 'Backspace') {
        deleteLetter();
      } else if (e.key === 'c' || e.key === 'C') {
        clearSentence();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [clearSentence, deleteLetter]);

  // Prediction socket: authenticates on open, reconnects with backoff when it drops
  useEffect(() => {
    let socket = null;
    let timer = null;
    let attempt = 0;
    let stopped = false;

    const handlePrediction = (sign) => {
      setCurrentSign(sign);
      const steady = steadyRef.current;
      markHandSeen(steady);
      steady.unsure = 0;
      setUnsure(false);

      if (sign === steady.prediction) {
        steady.count += 1;
      } else {
        // New prediction detected — reset the streak
        steady.prediction = sign;
        steady.count = 1;
      }

      const now = Date.now();
      const cooldownOk = (now - steady.lastAppendTime) >= APPEND_COOLDOWN_MS;

      // Only append if:
      // 1. The streak is long enough (hand held steady)
      // 2. This letter hasn't already been appended in the current streak
      // 3. Enough time has passed since the last append (cooldown)
      if (steady.count >= STEADY_THRESHOLD && sign !== steady.lastAppended && cooldownOk) {
        setSentence(prev => prev + (sign === 'SPACE' ? ' ' : sign));
        steady.lastAppended = sign;
        steady.lastAppendTime = now;
        // Reset count to prevent re-triggering if lastAppended is ever cleared
        steady.count = 0;
      }
      setHold(sign === steady.lastAppended ? 1 : Math.min(1, steady.count / STEADY_THRESHOLD));
    };

    // A hand is visible, but its sign isn't clear
    const handleUnsure = () => {
      const steady = steadyRef.current;
      markHandSeen(steady);
      steady.prediction = '';
      steady.count = 0;
      steady.unsure += 1;
      if (steady.unsure >= UNSURE_FRAMES) {
        setCurrentSign(null);
        setUnsure(true);
      }
    };

    const goToLogin = () => {
      localStorage.removeItem('token');
      navigate('/login');
    };

    const connect = () => {
      const token = localStorage.getItem('token');
      if (!token) {
        goToLogin();
        return;
      }

      const ws = new WebSocket(`${import.meta.env.VITE_WS_URL}/ws/predict`);
      socket = ws;
      timer = setTimeout(() => ws.close(), CONNECT_TIMEOUT_MS);

      ws.onopen = () => ws.send(JSON.stringify({ type: 'auth', token }));

      ws.onmessage = (event) => {
        if (stopped) return;
        let data;
        try {
          data = JSON.parse(event.data);
        } catch {
          return;
        }
        // The hand slid to the side, which means "the same letter again"
        if (data?.repeat) steadyRef.current.lastAppended = '';
        if (data?.type === 'ready') {
          clearTimeout(timer);
          timer = setTimeout(() => { attempt = 0; }, STABLE_CONNECTION_MS);
          socketRef.current = ws;
          setConnection('ready');
        } else if (data?.error) {
          // Skipped frames don't matter: the next ones will be answered
          if (data.error !== 'Too many messages') setConnection(data.code === 'model_unavailable' ? 'noModel' : 'error');
        } else if (data?.predicted_sign) {
          setConnection('ready');
          handlePrediction(data.predicted_sign);
        } else if (data?.unsure) {
          setConnection('ready');
          handleUnsure();
        } else if (data?.predicted_sign === null) {
          setCurrentSign(null);
          setUnsure(false);
        }
      };

      ws.onclose = (event) => {
        clearTimeout(timer);
        if (stopped) return;
        socketRef.current = null;
        setCurrentSign(null);
        setUnsure(false);
        if (event.code === 1008) {
          goToLogin();
          return;
        }
        const busy = event.code === 1013;
        setConnection(busy ? 'busy' : 'down');
        const delay = busy ? RECONNECT_BUSY_MS : Math.min(1000 * 2 ** attempt, RECONNECT_MAX_MS);
        attempt += 1;
        timer = setTimeout(connect, delay * (0.5 + Math.random() / 2));
      };
    };
    connect();

    return () => {
      stopped = true;
      clearTimeout(timer);
      socketRef.current = null;
      socket?.close();
    };
  }, [navigate]);

  // Webcam
  useEffect(() => {
    let stream = null;
    let cancelled = false;

    const enableWebcam = async () => {
      try {
        if (!navigator.mediaDevices?.getUserMedia) throw new DOMException('No camera API', 'NotSupportedError');
        const media = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: 'user', width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 30 } },
        });
        if (cancelled) {
          media.getTracks().forEach(track => track.stop());
          return;
        }
        stream = media;
        stream.getVideoTracks()[0].onended = () => setCameraError('The camera was disconnected. Reconnect it, then try again.');
        videoRef.current.srcObject = stream;
      } catch (err) {
        if (!cancelled) setCameraError(cameraMessage(err));
      }
    };
    enableWebcam();

    return () => {
      cancelled = true;
      stream?.getTracks().forEach(track => track.stop());
    };
  }, [cameraAttempt]);

  // MediaPipe hand tracking loop
  useEffect(() => {
    let landmarker = null;
    let frameId = 0;
    let cancelled = false;
    let handVisible = false;
    let lastPredictTime = 0;
    let lastVideoTime = -1;

    const send = (landmarks) => {
      if (socketRef.current?.readyState === WebSocket.OPEN) {
        socketRef.current.send(JSON.stringify({ landmarks }));
      }
    };

    const detect = () => {
      const video = videoRef.current;
      const canvas = canvasRef.current;
      // Only run if there is a new frame to prevent MediaPipe timestamp errors
      if (!video || !canvas || video.readyState < 2 || video.currentTime === lastVideoTime) return;
      lastVideoTime = video.currentTime;
      const now = performance.now();

      const ctx = canvas.getContext('2d');
      canvas.width = video.videoWidth;
      canvas.height = video.videoHeight;

      const hand = landmarker.detectForVideo(video, now).landmarks?.[0];

      ctx.clearRect(0, 0, canvas.width, canvas.height);

      if (hand) {
        handVisible = true;
        markHandSeen(steadyRef.current);
        drawHand(ctx, hand);
        // x and z are fractions of the picture's width, so a wide or upright picture would distort the hand
        const stretch = video.videoWidth / video.videoHeight / TRAINING_ASPECT;
        const coordinates = hand.flatMap(({ x, y, z }) => [(1 - x) * stretch, y, z * stretch]);

        if (now - lastPredictTime >= PREDICT_INTERVAL_MS) {
          send(coordinates);
          lastPredictTime = now;
        }
      } else {
        // Tell the server once, so it forgets the previous hand position
        if (handVisible) send(null);
        handVisible = false;
        setCurrentSign(null);
        setUnsure(false);
        steadyRef.current.absentSince ??= Date.now();
      }
    };

    const loop = () => {
      try {
        detect();
      } catch (error) {
        console.error('MediaPipe detection error:', error);
      }
      frameId = requestAnimationFrame(loop);
    };

    const initModel = async () => {
      try {
        // Keep this version in step with @mediapipe/tasks-vision in package.json
        const vision = await FilesetResolver.forVisionTasks(
          'https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.34/wasm'
        );
        const loaded = await HandLandmarker.createFromOptions(vision, {
          baseOptions: {
            modelAssetPath: 'https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task',
            delegate: 'GPU'
          },
          runningMode: 'VIDEO',
          numHands: 1
        });
        if (cancelled) {
          loaded.close();
          return;
        }
        landmarker = loaded;
        loop();
      } catch (error) {
        if (cancelled) return;
        console.error('MediaPipe load error:', error);
        setTrackerFailed(true);
      }
    };
    initModel();

    return () => {
      cancelled = true;
      cancelAnimationFrame(frameId);
      landmarker?.close();
    };
  }, []);

  const shownSign = SIGNS.includes(currentSign) ? currentSign : null;

  return (
    <div className="app">
      <header className="header">
        <Brand />
        <button className="btn" onClick={() => {
          localStorage.removeItem('token');
          navigate('/login');
        }}>Logout</button>
      </header>

      <main className="workspace">
        <h1 className="visually-hidden">Workspace</h1>

        {/* Problems the user can see or fix */}
        <div className="workspace-messages">
          <div role="status">
            {CONNECTION_MESSAGES[connection] && (
              <div className="toast toast-error">{CONNECTION_MESSAGES[connection]}</div>
            )}
          </div>
          {cameraError && (
            <div className="toast toast-error" role="alert">
              {cameraError}
              <button
                className="btn"
                onClick={() => { setCameraError(null); setCameraAttempt(n => n + 1); }}
              >
                Try again
              </button>
            </div>
          )}
          {trackerFailed && (
            <div className="toast toast-error" role="alert">
              Hand tracking couldn't be loaded. Check your connection, then reload the page.
            </div>
          )}
        </div>

        <div className="camera">
          <video ref={videoRef} autoPlay playsInline muted />
          <canvas ref={canvasRef} />
        </div>

        <div className="workspace-side">
          <section className="live" aria-label="Current sign">
            <div className="ws-live-badge">
              <span>{currentSign ? 'You are signing' : unsure ? 'Not sure yet. Hold the sign clearly' : 'Show a sign to the camera'}</span>
              <strong className={!currentSign ? 'is-empty' : currentSign.length > 1 ? 'is-word' : undefined}>{currentSign || '—'}</strong>
            </div>
            {shownSign && <Hand sign={shownSign} />}
            {/* Fills while a sign is held, and is full once it has been added */}
            <div className="hold" aria-hidden="true">
              <div style={{ transform: `scaleX(${currentSign ? hold : 0})` }} />
            </div>
          </section>

          <section className="translation">
            <h2><label htmlFor="translation">Your text</label></h2>
            <textarea
              id="translation"
              className="ws-sentence"
              value={sentence}
              readOnly
              placeholder="Letters you sign appear here. Keep your whole hand in the picture."
            />
            <div className="translation-actions">
              <button className="btn btn-primary" onClick={copySentence} disabled={!sentence}>
                {copied === 'failed' ? "Couldn't copy" : copied ? 'Copied' : 'Copy text'}
              </button>
              <button className="btn" onClick={deleteLetter} disabled={!sentence}>
                Delete letter
              </button>
              <button className="btn" onClick={clearSentence} disabled={!sentence}>
                Clear
              </button>
            </div>
            <p className="note shortcuts">Or press Backspace to delete and C to clear.</p>
          </section>
        </div>

        <section className="guide">
          <h2>Sign guide</h2>
          <p className="note">
            For a double letter, keep the sign and slide your hand a little to the side.
            Or take your hand out of view for a second, then sign it again.
          </p>
          <Alphabet active={shownSign} />
        </section>
      </main>
    </div>
  );
}
