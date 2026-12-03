from __future__ import annotations

import base64
import json
import os
import threading
import traceback
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cards

HERE = Path(__file__).parent
CONFIG_PATH = HERE / "config.json"
ENV_PATH = HERE / ".env"
ENV_KEY = "ANTHROPIC_API_KEY"
ANKI_URL = "http://127.0.0.1:8765"
PORT = 5757

DEFAULT_CONFIG = {
    "german": {"deck": "", "model": "", "section": "", "tags": ""},
    "japanese": {"deck": "", "model": "", "tags": ""},
}


# ---------- secrets (.env, never committed) ----------

def read_env() -> dict:
    env = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def save_api_key(key: str) -> None:
    lines = ENV_PATH.read_text(encoding="utf-8").splitlines() if ENV_PATH.exists() else []
    lines = [l for l in lines if not l.strip().startswith(f"{ENV_KEY}=")]
    lines.append(f"{ENV_KEY}={key}")
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def api_key() -> str | None:
    return read_env().get(ENV_KEY) or os.environ.get(ENV_KEY) or None


def migrate_key_from_config() -> None:
    """Older versions stored the key in config.json - move it to .env."""
    if not CONFIG_PATH.exists():
        return
    saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    if "api_key" in saved:
        key = saved.pop("api_key")
        if key and not read_env().get(ENV_KEY):
            save_api_key(key)
        save_config(saved)


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if CONFIG_PATH.exists():
        saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        for k, v in saved.items():
            if isinstance(v, dict):
                cfg.setdefault(k, {}).update(v)
            else:
                cfg[k] = v
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


# ---------- AnkiConnect ----------

def anki(action: str, **params):
    body = json.dumps({"action": action, "version": 6, "params": params}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(ANKI_URL, body), timeout=15) as r:
            res = json.load(r)
    except OSError:
        raise RuntimeError("Can't reach Anki. Open Anki and make sure the AnkiConnect add-on is installed.")
    if res.get("error"):
        raise RuntimeError(f"AnkiConnect: {res['error']}")
    return res["result"]


def detect_model(deck: str) -> str:
    """Most common note type among the newest notes in the deck."""
    ids = anki("findNotes", query=f'"deck:{deck}"')
    if not ids:
        return ""
    infos = anki("notesInfo", notes=sorted(ids)[-50:])
    counts: dict[str, int] = {}
    for n in infos:
        counts[n["modelName"]] = counts.get(n["modelName"], 0) + 1
    return max(counts, key=counts.get)


def anki_status() -> dict:
    decks = sorted(anki("deckNames"))
    models = sorted(anki("modelNames"))
    cfg = load_config()
    guesses = {"german": ("deutsch", "german"), "japanese": ("kaishi", "japan", "日本")}
    changed = False
    for lang, words in guesses.items():
        c = cfg[lang]
        if not c["deck"] or c["deck"] not in decks:
            top = [d for d in decks if "::" not in d] + decks
            c["deck"] = next((d for d in top if any(w in d.lower() for w in words)), "")
            changed = True
        if c["deck"] and (not c["model"] or c["model"] not in models):
            c["model"] = detect_model(c["deck"])
            changed = True
    if changed:
        save_config(cfg)
    return {"decks": decks, "models": models, "config": cfg, "has_key": bool(api_key())}


def add_notes(lang: str, notes: list[dict]) -> list[dict]:
    cfg = load_config()[lang]
    deck, model = cfg["deck"], cfg["model"]
    if not deck or not model:
        raise RuntimeError("Choose a deck and note type first.")
    model_fields = anki("modelFieldNames", modelName=model)
    missing = sorted({k for n in notes for k in n} - set(model_fields))
    if missing:
        raise RuntimeError(f"Note type '{model}' has no field(s) {missing}. Its fields are {model_fields}.")
    tags = [t for t in cfg.get("tags", "").split() if t]
    payload = []
    for n in notes:
        fields = {k: v for k, v in n.items() if k in model_fields}
        if lang == "german" and "Section" in model_fields and cfg.get("section"):
            fields.setdefault("Section", cfg["section"])
        payload.append({
            "deckName": deck, "modelName": model, "fields": fields, "tags": tags,
            "options": {"allowDuplicate": False, "duplicateScope": "deck"},
        })
    checks = anki("canAddNotesWithErrorDetail", notes=payload)
    results = []
    for note, check in zip(payload, checks):
        if not check["canAdd"]:
            results.append({"ok": False, "error": "duplicate" if "duplicate" in check.get("error", "") else check.get("error")})
            continue
        try:
            results.append({"ok": True, "id": anki("addNote", note=note)})
        except RuntimeError as e:
            results.append({"ok": False, "error": str(e)})
    return results


# ---------- HTTP server ----------

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/api/status":
            return self._api(anki_status)
        self._send(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        req = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/api/config":
            def f():
                key = str(req.pop("api_key", "")).strip()
                if key:
                    save_api_key(key)
                cfg = load_config()
                for k, v in req.items():
                    if isinstance(v, dict) and k in cfg:
                        cfg[k].update(v)
                save_config(cfg)
                return {"config": cfg, "has_key": bool(api_key())}
            return self._api(f)
        if self.path == "/api/model_for_deck":
            return self._api(lambda: {"model": detect_model(req["deck"])})
        if self.path == "/api/generate":
            def f():
                images = []
                for url in req.get("images", []):
                    head, b64 = url.split(",", 1)
                    images.append((head.split(":")[1].split(";")[0], base64.b64decode(b64)))
                return {"cards": cards.generate(req["lang"], images, req.get("text", ""), req.get("extra", ""), api_key())}
            return self._api(f)
        if self.path == "/api/add":
            return self._api(lambda: {"results": add_notes(req["lang"], req["notes"])})
        self._send(404, {"error": "not found"})

    def _api(self, fn):
        try:
            self._send(200, fn())
        except Exception as e:  
            traceback.print_exc()
            self._send(500, {"error": str(e)})


if __name__ == "__main__":
    migrate_key_from_config()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://127.0.0.1:{PORT}"
    print(f"Anki card maker running at {url}  (Ctrl+C to stop)")
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    server.serve_forever()
