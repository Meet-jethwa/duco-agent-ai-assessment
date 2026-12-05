"""Gemini JSON API client with hashed disk caching for --replay."""
import base64, hashlib, json, os, time
from pathlib import Path
import requests

CACHE = Path(__file__).with_name("cache")
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".pdf": "application/pdf", ".txt": "text/plain"}


class CacheMiss(RuntimeError):
    """Raised only when --replay has no matching cached reply."""


def _load_dotenv():
    """Load key=value pairs from .env without overriding shell environment variables."""
    env = Path(__file__).with_name(".env")
    if not env.is_file():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if raw and not raw.startswith("#") and "=" in raw:
            k, v = raw.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


def ask_json(prompt, files=(), replay=False):
    _load_dotenv()
    parts = [{"text": prompt}]
    for f in files:
        if isinstance(f, tuple):
            mime, raw = f
        else:
            p = Path(f)
            mime, raw = MIME[p.suffix.lower()], p.read_bytes()
        data = base64.b64encode(raw).decode()
        parts.append({"inline_data": {"mime_type": mime, "data": data}})
    model = os.environ.get("MODEL", "")
    parts_hash = hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:16]
    model_tag = hashlib.sha256(model.encode()).hexdigest()[:8] if model else "default"
    cached = CACHE / f"{model_tag}-{parts_hash}.json"
    # Return existing cache in both live and replay mode so cached chains stay consistent.
    if cached.is_file():
        return json.loads(cached.read_text(encoding="utf-8"))
    if replay:
        if not model and CACHE.is_dir():
            matches = sorted(CACHE.glob(f"*-{parts_hash}.json"))
            if len(matches) == 1:
                return json.loads(matches[0].read_text(encoding="utf-8"))
        raise CacheMiss("No cached reply for this request. Do one live run first.")
    key = os.environ.get("GEMINI_API_KEY")
    if not key or not model:
        raise RuntimeError("Set GEMINI_API_KEY and MODEL, or use --offline.")
    for wait in (1, 3, 0):
        reply = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": key}, timeout=90,
            json={"contents": [{"parts": parts}], "generationConfig": {"responseMimeType": "application/json"}})
        if getattr(reply, "status_code", 200) not in (429, 500, 502, 503, 504) or not wait:
            break
        time.sleep(wait)
    reply.raise_for_status()
    result = json.loads(reply.json()["candidates"][0]["content"]["parts"][0]["text"])
    CACHE.mkdir(exist_ok=True)
    cached.write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result
