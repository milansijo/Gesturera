# Gestara

This project implements a deep learning model for translating sign language gestures into text using Python and PyTorch.

## Features

- Hand gesture recognition using MediaPipe
- Sequence modeling with LSTM or Transformer
- Training and inference pipelines

## Installation

1. Clone the repository
2. Install dependencies (add `--extra-index-url https://download.pytorch.org/whl/cpu` on a server without a GPU):
   - Web backend: `pip install -r backend/requirements.txt`
   - Dataset, training and webcam tools: `pip install -r requirements.txt`
   - Everything, plus the tests: `pip install -r requirements-dev.txt`

## Backend configuration

Copy `backend/.env.example` to `backend/.env` (never commit it) and fill in:

| Variable | |
|---|---|
| `DATABASE_URL` | SQLAlchemy URL of the database. `python -m backend.init_mysql_db` creates the database it names. |
| `SECRET_KEY` | Signs login tokens, at least 32 characters. The backend refuses to start without it. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Changing it logs everybody out. |
| `ALLOWED_ORIGINS` | Optional, comma-separated: extra browser origins for the API and the WebSocket. |
| `ENABLE_DOCS` | Optional: `1` serves `/docs`, `/redoc` and `/openapi.json`. |

### Admins

Signing up never creates an admin. Create one, or promote an existing user, with:

`python -m backend.create_admin <email>`

The password is read from the `ADMIN_PASSWORD` environment variable or a prompt. An existing user keeps their password unless you add `--reset-password`, which also ends their existing logins.

`python -m backend.setup_db_data` fills an empty database with demo users and shows their random passwords once.

## Usage

### Web App
1. **Backend**: `python -m uvicorn backend.main:app --reload --port 8000`
2. **Frontend**: `cd frontend`, then `npm install` (first time only) and `npm run dev`

The frontend finds the backend through two variables, which are built into the pages:

| Variable | `npm run dev` (`frontend/.env.development`) | Production example |
|---|---|---|
| `VITE_API_URL` | `http://localhost:8000` | `https://your-domain.example` |
| `VITE_WS_URL` | `ws://localhost:8000` | `wss://your-domain.example` |

Set both (in the environment or `frontend/.env`) before `npm run build`.

### Machine Learning Workflows
- **Collect Custom Dataset**: Record your custom dataset directly via your camera. Just show it a letter, hold down that letter's key on your keyboard for a few seconds to map your hand, and hit '1' to save it! Data will be appended to `data/custom_landmarks_v2.csv`.
  `python src/collect_data.py`
  *(To reset your dataset, delete the file: `Remove-Item -Path "data\custom_landmarks_v2.csv"`)*
- **Train the Model**: Takes about a minute. It first reports the accuracy on recordings it left out, then trains on everything and saves `models/landmark_model.pth`.
  `python src/train.py`
- **Update the Hand Drawings** in the web app after recording new signs.
  `python src/export_signs.py`
- **Check the Model**: Predict a few dataset samples.
  `python src/infer.py`
- **Run Live Inference Demo**: Try the model on your own webcam without the web app.
  `python src/webcam_test.py`

### Tests
`python -m pytest tests` (uses a temporary SQLite database, never the one in `backend/.env`)

## Deployment

`deploy/gesturera-backend.service` runs the backend behind a reverse proxy. The backend reads its settings from `backend/.env`, which must be readable by the service's user and should be readable by nobody else (`chmod 600`).

nginx must pass on the real client address and scheme. Set the header to `$remote_addr` rather than appending to it, so that clients can't make up an address to get around the login rate limit:

```nginx
location ~ ^/(api|ws)/ {
    proxy_pass http://127.0.0.1:8000;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
}
```

The rate and connection limits are kept in memory per process, so run a single worker.

**Upgrading a deployment made before `SECRET_KEY` existed:**
1. Set a new `SECRET_KEY` before restarting. The old key was published in this repository, so anybody could forge an admin login.
2. Older versions of `setup_db_data` created `admin@example.com`, `user@example.com` and `john@example.com` with published passwords, and anybody could sign up as `admin@example.com` and become an admin. Delete these accounts, or replace the admin's password with `python -m backend.create_admin admin@example.com --reset-password`.
3. Check for admins you don't know: `SELECT id, email, created_at FROM users WHERE role = 'admin';`
4. Delete `mysql_password.txt` if the old `init_mysql_db.py` left one, and change that password if it was a common one.

## Project Structure

- `data/`: Dataset and preprocessing scripts
- `models/`: Saved model weights and checkpoints
- `backend/`: FastAPI server
- `frontend/`: React app
- `src/`: Model, training and webcam tools
- `tests/`: Unit tests

## Requirements

- Python 3.11+
- PyTorch
- OpenCV
- MediaPipe