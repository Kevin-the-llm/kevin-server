"""gpu_swap.py -- give the image model the whole GPU, then put the chat model back.

Why: on a 24 GB card, the image model next to a 26B chat model (about 19 GB at a
64k context) has a margin of about half a gigabyte. Unloading the chat model,
drawing, and loading it again from the page cache costs a few seconds and
removes that risk.

What it does, around one generation:
  1. note which Ollama models are loaded and at what context length;
  2. ask Ollama to unload them, and wait (at most UNLOAD_WAIT) until it has;
  3. -- the caller generates the image --
  4. reload each model with its OWN context length and keep_alive -1, then
     check that everything Ollama holds sits fully in VRAM. A chat request that
     arrives mid-image can load the chat model partly onto the CPU while ComfyUI
     holds the card; that would stay slow forever (keep_alive -1), so everything
     is unloaded and every model loaded again, up to RELOAD_TRIES times, waiting a
     little longer each time. Two names for the same weights share one loaded
     model, listed under the first name: so every model is checked, not one name.
     ComfyUI gives the card back a moment after it says it has, so one retry
     is not enough.

If a model does not unload in time (a long chat answer is running), the image
is made anyway: FLUX next to the chat model works, only more tightly. Every
step is best-effort and never raises: an image must not fail over GPU
bookkeeping, and the chat model must come back whatever happened.

Stdlib only, so tests/test_image_gpu_swap.py runs in CI without installs.
"""
import json
import time
import urllib.request

UNLOAD_WAIT = 30.0     # seconds to wait for Ollama to drop its models
LOAD_TIMEOUT = 300     # seconds for one model reload
RELOAD_TRIES = 5       # reloads of a model that came back partly on the CPU
RELOAD_WAITS = (1, 2, 4, 8, 8)   # seconds before each of those reloads


def _call(base, path, body=None, timeout=10):
    req = urllib.request.Request(
        base + path, method="POST" if body is not None else "GET",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"})
    # The URL is fixed config (env), not user input.
    # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
    with urllib.request.urlopen(req, timeout=timeout) as r:  # nosec B310 - fixed in-cluster URL
        raw = r.read()
    return json.loads(raw) if raw.strip() else {}


def loaded(base, call=_call):
    """-> [{"name", "ctx", "size", "size_vram"}] for every model Ollama holds."""
    out = []
    for m in call(base, "/api/ps").get("models") or []:
        out.append({"name": m["name"], "ctx": m.get("context_length"),
                    "size": m.get("size", 0), "size_vram": m.get("size_vram", 0)})
    return out


def unload(base, call=_call, sleep=time.sleep, clock=time.monotonic, wait=UNLOAD_WAIT):
    """Unload every model; -> (what was loaded, whether the GPU is now free)."""
    try:
        before = loaded(base, call)
    except Exception:
        return [], False
    for m in before:
        try:
            call(base, "/api/generate", {"model": m["name"], "keep_alive": 0}, timeout=30)
        except Exception:
            pass
    deadline = clock() + wait
    while True:
        try:
            if not loaded(base, call):
                return before, True
        except Exception:
            return before, False
        if clock() >= deadline:
            return before, False
        sleep(0.2)


def _load(base, m, call):
    body = {"model": m["name"], "keep_alive": -1}
    if m.get("ctx"):
        body["options"] = {"num_ctx": int(m["ctx"])}
    call(base, "/api/generate", body, timeout=LOAD_TIMEOUT)


def _load_all(base, models, call):
    """Load every model, also when one fails. -> list of problems."""
    problems = []
    for model in models:
        try:
            _load(base, model, call)
        except Exception as error:
            problems.append("%s: %s" % (model["name"], type(error).__name__))
    return problems


def _on_cpu(base, call):
    """The names of the loaded models that sit partly on the CPU."""
    names = []
    for model in loaded(base, call):
        if model["size_vram"] < model["size"]:
            names.append(model["name"])
    return names


def restore(base, models, call=_call, sleep=time.sleep):
    """Reload `models` (from unload()) fully onto the GPU. -> list of problems."""
    problems = _load_all(base, models, call)
    try:
        for wait in RELOAD_WAITS[:RELOAD_TRIES]:
            if not _on_cpu(base, call):
                return problems
            # Loaded partly on the CPU while the image held the card. When nothing
            # was loaded before the image, that model is the one to bring back.
            if not models:
                models = loaded(base, call)
            unload(base, call, sleep)
            sleep(wait)
            problems = _load_all(base, models, call)
        for name in _on_cpu(base, call):
            problems.append("%s still partly on the CPU" % name)
    except Exception as error:
        if not problems:
            problems.append("could not check the models: %s" % type(error).__name__)
    return problems
