import asyncio
import contextlib
import sys
import os
import anyio
import torch
import json
import logging
import time
import threading
from collections import Counter
from datetime import datetime, timezone
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool

# Add the parent directory to sys module path so we can import src.model
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.model import build_model
from .config import ALLOWED_ORIGINS
from .database import SessionLocal
from .ratelimit import TokenBucket
from .steady import Slide, SmoothPrediction, SteadySign
from . import models, auth

logger = logging.getLogger(__name__)
router = APIRouter()

# ── WebSocket limits ────────────────────────────────────────
AUTH_TIMEOUT_SECONDS = 10
MAX_MESSAGE_CHARS = 16 * 1024
MAX_LANDMARK = 1e6        # real coordinates are around 0..1
MESSAGES_PER_SECOND = 60  # the frontend sends at most about 30
MESSAGE_BURST = 60        # so that frames held up by the network still all count
MAX_SOCKETS_PER_USER = 5
MAX_PENDING_SOCKETS = 1000        # connected but not authenticated yet, all clients together
AUTH_RECHECK_SECONDS = 60
MIN_CONFIDENCE = 0.65      # below this the answer is "unsure" instead of a sign
clock = time.monotonic

# ── Model state (mutable at runtime) ────────────────────────
MODEL_PATH = "models/landmark_model.pth" # relative to the project folder
PROJECT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')

# These are module-level variables that get swapped on reload.
# Hold _model_lock to swap them, or to read more than one of them.
_model_lock = threading.Lock()
isl_model = None # None until a model has been loaded
actions = []
input_size = None
num_classes = 0
_model_loaded_at = None  # ISO timestamp of last load

# ── Active WebSocket connection tracking ─────────────────
_connections_lock = threading.Lock()
_pending_sockets = Counter()  # not authenticated yet
_user_sockets = Counter()     # user id -> open connections

def get_active_connections():
    """Return the number of currently active WebSocket connections."""
    with _connections_lock:
        return _user_sockets.total()


@contextlib.contextmanager
def connection_slot(counter, key, limit):
    """Count a connection while the block runs. Yields False if there are already `limit`."""
    with _connections_lock:
        free = counter[key] < limit
        if free:
            counter[key] += 1
    try:
        yield free
    finally:
        with _connections_lock:
            if free:
                counter[key] -= 1
            if not counter[key]:
                del counter[key]


def model_file():
    return os.path.join(PROJECT_DIR, MODEL_PATH)


def load_model():
    """
    (Re-)load the model checkpoint from disk.
    Updates the module-level isl_model, actions, input_size, num_classes.
    Returns a dict with metadata about the loaded model.
    If the file is missing or broken this raises, and the current model stays in use.
    """
    global isl_model, actions, input_size, num_classes, _model_loaded_at

    default_actions = [
        'A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'K', 'L', 'M',
        'N', 'O', 'P', 'Q', 'R', 'S', 'SPACE', 'T', 'U', 'V', 'X', 'Y', 'Z'
    ]

    checkpoint = torch.load(model_file(), map_location=device, weights_only=True)
    _actions = checkpoint.get('classes', default_actions)
    _input_size = checkpoint.get('input_size', 63)
    if _input_size not in (63, 126):
        raise ValueError(f"Unsupported input_size {_input_size}")

    new_model = build_model(checkpoint, len(_actions), _input_size).to(device)
    loaded_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # Atomic swap
    with _model_lock:
        actions = _actions
        input_size = _input_size
        num_classes = len(_actions)
        isl_model = new_model
        _model_loaded_at = loaded_at

    print(f"Loaded ASL Model: {len(_actions)} classes, input_size={_input_size}")
    return {
        "status": "loaded",
        "message": f"Model loaded successfully ({len(_actions)} classes, input_size={_input_size})",
        "num_classes": len(_actions),
        "input_size": _input_size,
        "classes": _actions,
        "loaded_at": loaded_at,
    }


# ── Initial load on startup ────────────────────────────────
try:
    load_model()
except Exception as e:
    # Start anyway: logins and the admin page work, and an admin can reload the model later
    logger.error("No sign model loaded, predictions are unavailable: %s", e)


# ── Admin endpoints ─────────────────────────────────────────
@router.post("/api/admin/reload-model", dependencies=[Depends(auth.get_current_admin_user)])
def reload_model():
    """
    Hot-reload the model from disk.
    Call this after retraining to pick up new weights without restarting the server.
    """
    try:
        return load_model()
    except FileNotFoundError:
        logger.error("Model file not found: %s", model_file())
        detail = "The model file was not found on the server."
    except Exception:
        logger.exception("Failed to reload model")
        detail = "The model file could not be loaded. See the server log."
    raise HTTPException(status_code=500, detail=f"{detail} The model in use was not changed.")


@router.get("/api/admin/model-info", dependencies=[Depends(auth.get_current_admin_user)])
def get_model_info():
    """Return current model metadata."""
    path = model_file()
    model_file_exists = os.path.exists(path)
    model_file_size = os.path.getsize(path) if model_file_exists else 0
    model_file_modified = (
        datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).isoformat(timespec="seconds")
        if model_file_exists else None
    )

    with _model_lock:
        loaded = {
            "num_classes": num_classes,
            "input_size": input_size,
            "classes": actions,
            "loaded_at": _model_loaded_at,
        }

    return {
        **loaded,
        "model_file": MODEL_PATH,
        "model_file_exists": model_file_exists,
        "model_file_size_kb": round(model_file_size / 1024, 1),
        "model_file_modified": model_file_modified,
        "device": str(device),
    }


def normalize_landmarks(raw_landmarks):
    """
    Normalize 63 raw landmark values: translate to wrist origin, scale to [-1, 1].
    Input:  list of 63 floats [x0, y0, z0, x1, y1, z1, ...]
    Output: list of 63 floats (normalized)
    """
    wrist_x, wrist_y, wrist_z = raw_landmarks[0], raw_landmarks[1], raw_landmarks[2]
    coords = []
    for i in range(0, 63, 3):
        coords.extend([
            raw_landmarks[i] - wrist_x,
            raw_landmarks[i+1] - wrist_y,
            raw_landmarks[i+2] - wrist_z
        ])

    max_val = max(abs(v) for v in coords)
    if max_val > 0.0:
        coords = [v / max_val for v in coords]
    return coords


def predict(landmarks, prev_coords, smooth=None):
    """
    Predict the sign for 63 raw landmark values. prev_coords (the previous frame's
    normalized landmarks, or None) is used to compute velocity features. With `smooth`
    (a SmoothPrediction), the answer also takes the frames before this one into account.
    Returns (sign, confidence, normalized landmarks), or None if no model is loaded.
    """
    with _model_lock:
        model, classes, model_input_size = isl_model, actions, input_size
    if model is None:
        return None

    current_coords = normalize_landmarks(landmarks)
    features = current_coords
    if model_input_size == 126:
        if prev_coords is not None:
            velocity = [c - p for c, p in zip(current_coords, prev_coords)]
        else:
            velocity = [0.0] * 63
        features = current_coords + velocity

    input_tensor = torch.tensor([features], dtype=torch.float32).to(device)
    with torch.no_grad():
        probabilities = torch.softmax(model(input_tensor), dim=1)[0].tolist()
    if smooth:
        probabilities = smooth.add(classes, probabilities)
    confidence = max(probabilities)
    return classes[probabilities.index(confidence)], confidence, current_coords


# ── WebSocket helpers ───────────────────────────────────────
def parse_message(text):
    """Parse a client message into a dict. Raises ValueError with a message for the client."""
    if text and len(text) > MAX_MESSAGE_CHARS:
        raise ValueError("Message is too large")
    try:
        payload = json.loads(text)
    except (ValueError, TypeError, RecursionError): # TypeError: a binary frame has no text
        raise ValueError("Message must be valid JSON") from None
    if not isinstance(payload, dict):
        raise ValueError("Message must be a JSON object")
    return payload


def parse_landmarks(payload):
    """Return 63 usable numbers, or None for "no hand". Raises ValueError if malformed."""
    landmarks = payload.get("landmarks")
    if landmarks is None:
        return None
    # The range check is also what refuses NaN and Infinity; type() is what refuses bools
    if not isinstance(landmarks, list) or not all(
        type(v) in (int, float) and abs(v) <= MAX_LANDMARK for v in landmarks
    ):
        raise ValueError("landmarks must be a list of finite numbers")
    return landmarks if len(landmarks) == 63 else None


async def receive_text(websocket):
    """Next message's text (None for a binary frame). Raises WebSocketDisconnect when the client leaves."""
    message = await websocket.receive()
    if message["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code") or 1005)
    return message.get("text")


def is_authorised(claims):
    with SessionLocal() as db:
        return auth.get_claimed_user(claims, db) is not None


async def authenticate(websocket):
    """Wait for {"type": "auth", "token": ...}. Returns the token's claims, or None."""
    try:
        text = await asyncio.wait_for(receive_text(websocket), AUTH_TIMEOUT_SECONDS)
        payload = parse_message(text)
    except (asyncio.TimeoutError, ValueError):
        return None
    token = payload.get("token")
    if payload.get("type") != "auth" or not isinstance(token, str):
        return None
    claims = auth.decode_token(token)
    return claims if claims and await run_in_threadpool(is_authorised, claims) else None


async def wait_until_unauthorised(claims):
    """Return when the token expires, or soon after its user is gone or changed their password."""
    while (left := claims["exp"] - time.time()) > 0:
        await asyncio.sleep(min(left, AUTH_RECHECK_SECONDS))
        if time.time() >= claims["exp"]:
            return
        try:
            if not await run_in_threadpool(is_authorised, claims):
                return
        except Exception: # a temporary database problem must not disconnect anybody
            logger.exception("Could not recheck a WebSocket's authorisation")


def save_prediction(user_id, sign, confidence):
    """Store one stable sign. A database problem is logged, never raised."""
    try:
        with SessionLocal() as db:
            db.add(models.Prediction(user_id=user_id, predicted_sign=sign, confidence=confidence))
            db.commit()
    except Exception:
        logger.exception("Could not save prediction")


@router.websocket("/ws/predict")
async def websocket_predict(websocket: WebSocket):
    """
    WebSocket endpoint for real-time predictions.
    The client first sends {"type": "auth", "token": "<jwt>"} and gets {"type": "ready"},
    then sends JSON payloads with {"landmarks": [63 floats]}.
    Closes with 1008 if the login is missing, invalid or has ended (the client should log in
    again) and with 1013 if there are too many connections.
    Server tracks previous frame per connection to compute velocity features.
    """
    # Browsers always send Origin; other clients may leave it out but still need a token
    if any(origin not in ALLOWED_ORIGINS for origin in websocket.headers.getlist("origin")):
        await websocket.close(code=1008)
        return

    try:
        with connection_slot(_pending_sockets, "all", MAX_PENDING_SOCKETS) as free:
            if not free:
                await websocket.close(code=1013)
                return
            await websocket.accept()
            claims = await authenticate(websocket)
        if claims is None:
            await websocket.close(code=1008, reason="Authentication required")
            return
        with connection_slot(_user_sockets, claims["uid"], MAX_SOCKETS_PER_USER) as free:
            if not free:
                await websocket.close(code=1013, reason="Too many connections")
                return
            await websocket.send_json({"type": "ready"})
            print(f"Client connected. Active connections: {get_active_connections()}")
            await predict_while_authorised(websocket, claims)
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("WebSocket error")
        with contextlib.suppress(RuntimeError): # already closed
            await websocket.close(code=1011)


async def predict_while_authorised(websocket, claims):
    """Answer the client until it disconnects or its authorisation ends."""
    login_ended = False

    async def watch():
        nonlocal login_ended
        await wait_until_unauthorised(claims)
        login_ended = True
        tasks.cancel_scope.cancel()

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(watch)
        try:
            await predict_frames(websocket, claims["uid"])
        except WebSocketDisconnect:
            tasks.cancel_scope.cancel()
    if login_ended:
        await websocket.close(code=1008, reason="Login has ended")


async def predict_frames(websocket, user_id):
    """Answer landmark messages. Only ends by raising, normally WebSocketDisconnect."""
    # Per-connection state
    prev_coords = None # for velocity tracking
    smooth = SmoothPrediction(clock)
    steady = SteadySign(clock)
    slide = Slide(clock)
    bucket = TokenBucket(MESSAGES_PER_SECOND, MESSAGE_BURST, clock)

    while True:
        text = await receive_text(websocket)
        if not bucket.take():
            await websocket.send_json({"error": "Too many messages"})
            continue
        try:
            landmarks = parse_landmarks(parse_message(text))
        except ValueError as e:
            await websocket.send_json({"error": str(e)})
            continue

        if landmarks is None:
            # No landmarks → signal "no hand"
            prev_coords = None
            smooth.hand_lost()
            steady.hand_lost()
            slide.restart()
            await websocket.send_json({"predicted_sign": None, "confidence": 0})
            continue

        prediction = predict(landmarks, prev_coords, smooth)
        if prediction is None:
            await websocket.send_json({
                "error": "The sign model is not available", "code": "model_unavailable"
            })
            continue

        sign, confidence, prev_coords = prediction
        # "repeat" tells the client that the last sign may now count a second time
        repeat = {"repeat": True} if slide.finished(landmarks) and steady.allow_repeat() else {}
        if confidence < MIN_CONFIDENCE:
            steady.unsure()
            await websocket.send_json({"predicted_sign": None, "confidence": confidence, "unsure": True, **repeat})
            continue
        await websocket.send_json({"predicted_sign": sign, "confidence": confidence, **repeat})
        if steady.predicted(sign):
            slide.restart()
            await run_in_threadpool(save_prediction, user_id, sign, confidence)
