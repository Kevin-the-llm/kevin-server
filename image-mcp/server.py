#!/usr/bin/env python3
"""
image-mcp -- the MCP server behind Kevin's `image`, `edit` and `video` tools.

It drives a ComfyUI instance running FLUX.2 (dev by default) for pictures
and LTX 2.3 for video, and serves streamable HTTP on :9300.

  * The chat model writes the prompt. FLUX.2 has no negative prompt.
  * VRAM is shared with Ollama by a SWAP (gpu_swap.py): unload Ollama's
    models, generate, free ComfyUI's memory, reload them. One job at a time
    (a lock), because two overlapping swaps would fight over the card.
    GPU_SWAP=0 skips it when the card is big enough for both.
  * Pictures go back inside the tool result as MCP image content, so the chat
    client shows them under the reply. They travel as JPEG previews: four
    1024px PNGs are over 5 MB as base64, more than LibreChat takes in a line.
  * The size is not the model's choice: `shape` picks one of SHAPES, all about
    one megapixel, so a request cannot spike VAE-decode VRAM. "tall" and
    "wide" have the shape of a US Letter page, so a picture prints on a whole
    page. The model files are set by IMAGE_UNET, IMAGE_TEXT_ENCODER,
    IMAGE_VAE and IMAGE_STEPS, and the number of pictures by IMAGE_OPTIONS.
    FLUX.2 dev also needs IMAGE_GUIDANCE, and draws in 8 steps with a
    turbo LoRA (IMAGE_LORA).
"""
import os
import threading
import time
import json
import random
import urllib.parse

import httpx
from mcp.server.mcpserver import Context, MCPServer, Image

import content_check
import edit_safe
import gpu_swap
import video

COMFYUI_URL = os.environ.get("COMFYUI_URL", "http://comfyui:8188").rstrip("/")
IMAGE_UNET = os.environ.get("IMAGE_UNET", "flux2-dev-Q4_K_M.gguf")
IMAGE_TEXT_ENCODER = os.environ.get("IMAGE_TEXT_ENCODER",
                                    "mistral_3_small_flux2_fp4_mixed.safetensors")
IMAGE_VAE = os.environ.get("IMAGE_VAE", "flux2-vae.safetensors")
IMAGE_STEPS = int(os.environ.get("IMAGE_STEPS", "8"))   # the turbo LoRA is made for 8
IMAGE_LORA = os.environ.get("IMAGE_LORA", "Flux_2-Turbo-LoRA_comfyui.safetensors")
# FLUX.2 dev wants about 4. 0 leaves it out, for a model that takes none.
IMAGE_GUIDANCE = float(os.environ.get("IMAGE_GUIDANCE", "4"))
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://ollama:11434").rstrip("/")
GPU_SWAP = os.environ.get("GPU_SWAP", "1") != "0"
# A picture sometimes has an extra arm or leg, so a request makes a few to pick
# from. This is also the most a request may ask for, so that a slow model ends
# before the chat stops waiting.
OPTIONS = int(os.environ.get("IMAGE_OPTIONS", "2"))
_GEN_LOCK = threading.Lock()
HOST = os.environ.get("MCP_HTTP_HOST", "127.0.0.1")
PORT = int(os.environ.get("MCP_HTTP_PORT", "9300"))
POLL_TIMEOUT = int(os.environ.get("GEN_TIMEOUT", "180"))  # seconds
INLINE_PREVIEW = os.environ.get("INLINE_PREVIEW", "jpeg;92")

# The secret the chat server proves itself with. With no secret set, nobody
# may make videos or change pictures, and no video link opens.
TRUSTED_SECRET = os.environ.get("MCP_TRUSTED_SECRET", "")
VIDEO_PUBLIC_URL = os.environ.get("VIDEO_PUBLIC_URL", "").rstrip("/")
VIDEO_TIMEOUT = int(os.environ.get("VIDEO_TIMEOUT", "900"))  # seconds
# The last clip made: [how many were made, file name, first frame, (who,
# prompt)]. A chat model sometimes calls the tool twice in one turn. The second
# call then waits for the first and gets that clip, instead of holding the
# card for one more minute.
_VIDEO_LAST = [0, None, None, None]

NOT_PROVEN = "Not allowed: this caller did not prove who it is."

mcp = MCPServer("image")


def _headers(ctx) -> dict:
    """The caller's HTTP headers, lower case. No context (a direct call, a
    test, a non-HTTP transport) gives none."""
    if ctx is None:
        return {}
    try:
        return {str(k).lower(): str(v) for k, v in dict(ctx.headers or {}).items()}
    except Exception:  # noqa: BLE001 -- no HTTP request behind this call
        return {}


# US Letter is 8.5 x 11 in (0.773). 880 x 1136 is 0.775: the closest size of
# about one megapixel in steps of 16, which is what the model draws in.
SHAPES = {"tall": (880, 1136), "wide": (1136, 880), "square": (1024, 1024)}


def _size(shape) -> tuple:
    """(width, height) for a shape name. Anything else is "tall"."""
    return SHAPES.get(str(shape or "").strip().lower(), SHAPES["tall"])


def _random_seed(seed) -> int:
    """`seed` as an int, or a random one when it is missing or negative."""
    try:
        seed = int(seed)
    except (TypeError, ValueError):
        seed = -1
    if seed < 0:
        seed = random.randint(0, 2**32 - 1)
    return seed


def _picture_count(count) -> int:
    """`count` as an int from 1 to OPTIONS, or OPTIONS when it is missing."""
    try:
        count = int(count)
    except (TypeError, ValueError):
        return OPTIONS
    return max(1, min(OPTIONS, count))


def _model_loader():
    """The node that loads IMAGE_UNET. A .gguf file needs the ComfyUI-GGUF
    custom node."""
    if IMAGE_UNET.endswith(".gguf"):
        return {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": IMAGE_UNET}}
    return {"class_type": "UNETLoader",
            "inputs": {"unet_name": IMAGE_UNET, "weight_dtype": "default"}}


def _add_model_options(workflow):
    """Put the LoRA and the guidance, when they are set, in front of the
    guider (node 9)."""
    guider = workflow["9"]["inputs"]
    if IMAGE_LORA:
        workflow["30"] = {"class_type": "LoraLoaderModelOnly",
                          "inputs": {"model": guider["model"], "lora_name": IMAGE_LORA,
                                     "strength_model": 1.0}}
        guider["model"] = ["30", 0]
    if IMAGE_GUIDANCE:
        workflow["31"] = {"class_type": "FluxGuidance",
                          "inputs": {"conditioning": guider["conditioning"],
                                     "guidance": IMAGE_GUIDANCE}}
        guider["conditioning"] = ["31", 0]
    return workflow


def _build_workflow(prompt, width, height, seed, count=1):
    """FLUX.2 text-to-image graph in ComfyUI API format: no negative prompt,
    cfg 1 (BasicGuider), euler steps."""
    return _add_model_options({
        "1": _model_loader(),
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": IMAGE_TEXT_ENCODER, "type": "flux2"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": IMAGE_VAE}},
        "4": {"class_type": "CLIPTextEncode",
              "inputs": {"text": prompt, "clip": ["2", 0]}},
        "5": {"class_type": "EmptyFlux2LatentImage",
              "inputs": {"width": width, "height": height, "batch_size": count}},
        "6": {"class_type": "Flux2Scheduler",
              "inputs": {"steps": IMAGE_STEPS, "width": width, "height": height}},
        "7": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "8": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "9": {"class_type": "BasicGuider",
              "inputs": {"model": ["1", 0], "conditioning": ["4", 0]}},
        "10": {"class_type": "SamplerCustomAdvanced",
               "inputs": {"noise": ["8", 0], "guider": ["9", 0], "sampler": ["7", 0],
                          "sigmas": ["6", 0], "latent_image": ["5", 0]}},
        "11": {"class_type": "VAEDecode",
               "inputs": {"samples": ["10", 0], "vae": ["3", 0]}},
        "12": {"class_type": "SaveImage",
               "inputs": {"filename_prefix": "mcp", "images": ["11", 0]}},
    })


def _free_vram(client):
    """Release ComfyUI's VRAM so the chat model has the GPU back."""
    try:
        client.post(f"{COMFYUI_URL}/free",
                    json={"unload_models": True, "free_memory": True},
                    timeout=30)
    except Exception:
        pass  # best-effort; never fail a generation over cleanup


def _with_gpu(job):
    """Run `job()` while holding the GPU: one job at a time, Ollama's models
    unloaded first and reloaded after."""
    with _GEN_LOCK:
        if not GPU_SWAP:
            return job()
        swapped = gpu_swap.unload(OLLAMA_URL)[0]
        try:
            return job()
        finally:
            for problem in gpu_swap.restore(OLLAMA_URL, swapped):
                print("gpu_swap: " + problem, flush=True)


@mcp.tool(name="image")
def generate_image(prompt: str, shape: str = "tall", seed: int = -1,
                   count: int = OPTIONS, ctx: Context = None):
    """Generate images with the local FLUX image model; they are shown to the
    user automatically. Call this when the user asks to create, draw, generate
    or imagine a picture. By default it draws a few options of the same prompt,
    so the user can pick the best one (a small model sometimes draws an extra
    arm or leg in one of them).

    `prompt`: plain English, 1-3 sentences, main subject and action first.
    Include EVERY element the user asked for in this conversation: when they
    ask for a change, repeat everything from the earlier picture that should
    stay (e.g. "riding a horse" AND "holding an apple").
    YOU are Kevin: a small, round, cartoon octopus in a soft coral-orange
    colour with a darker red-brown outline, a big round head, two shiny dark
    eyes, pink cheeks, a small smile, and eight short, curly arms. For a
    picture of you, describe yourself that way in `prompt`. When someone only
    asks what you look like, answer in those words and do not draw.
    Name the style, e.g. for a coloring page: "black and white coloring page,
    thick bold outlines, white background, no color, no shading". Describe
    what should be in the picture; this model has no negative prompt.
    `shape`: "tall" (default), "wide" or "square". Tall and wide fill a
    US Letter page when printed. Keep "tall" for almost everything,
    coloring pages and posters too. Use "wide" only when the subject itself
    is wide (a landscape or skyline, a long train, many people side by side,
    a banner) or the user asks for wide or landscape; "square" only when they
    ask for it.
    Optional: `seed` (-1 = random), `count` (how many options; leave it out
    unless the user asks for only one). In your reply just confirm what you
    made and invite the user to pick their favorite option."""
    # Only the chat server may use the graphics card: every call unloads
    # the chat model while it draws.
    if content_check.caller(_headers(ctx), TRUSTED_SECRET) is None:
        return NOT_PROVEN
    width, height = _size(shape)
    seed = _random_seed(seed)
    count = _picture_count(count)
    pngs = _with_gpu(lambda: _generate(prompt, width, height, seed, count))
    return _deliver(pngs)


def _generate(prompt, width, height, seed, count, workflow=None):
    """One ComfyUI job, `count` images in one batch -> [image bytes]."""
    client_id = f"mcp-{random.randint(0, 2**31)}"
    if workflow is None:
        workflow = _build_workflow(prompt, width, height, seed, count)

    with httpx.Client() as client:
        try:
            r = client.post(f"{COMFYUI_URL}/prompt",
                            json={"prompt": workflow, "client_id": client_id},
                            timeout=30)
            r.raise_for_status()
            prompt_id = r.json()["prompt_id"]

            deadline = time.time() + POLL_TIMEOUT
            outputs = None
            while time.time() < deadline:
                h = client.get(f"{COMFYUI_URL}/history/{prompt_id}", timeout=30)
                hist = h.json()
                if prompt_id in hist and hist[prompt_id].get("outputs"):
                    outputs = hist[prompt_id]["outputs"]
                    break
                if prompt_id in hist and hist[prompt_id].get("status", {}).get("status_str") == "error":
                    raise RuntimeError("ComfyUI failed: %s" % json.dumps(hist[prompt_id]["status"])[:300])
                time.sleep(0.25)   # one picture takes a few seconds; 1 s polls add up
            if not outputs:
                raise RuntimeError(f"generation timed out after {POLL_TIMEOUT}s")

            # Every image output, one per batch item.
            imgs = [im for node in outputs.values() for im in node.get("images", [])]
            if not imgs:
                raise RuntimeError("ComfyUI returned no image")

            pictures = []
            for img in imgs:
                params = {
                    "filename": img["filename"],
                    "subfolder": img.get("subfolder", ""),
                    "type": img.get("type", "output"),
                    "preview": INLINE_PREVIEW,
                }
                q = urllib.parse.urlencode(params)
                v = client.get(f"{COMFYUI_URL}/view?{q}", timeout=60)
                v.raise_for_status()
                pictures.append(v.content)
        finally:
            _free_vram(client)
    return pictures


def _deliver(pictures):
    """The tool result: a line for the chat model, then the pictures."""
    n = len(pictures)
    if n == 1:
        said = "This image is shown to the user automatically under your reply."
    else:
        said = ("These %d images are shown to the user automatically under your "
                "reply. Just say there are %d options and ask which one they "
                "like." % (n, n))
    image_format = INLINE_PREVIEW.split(";")[0] or "png"
    return [said] + [Image(data=picture, format=image_format) for picture in pictures]


# The picture to change comes from the chat server's pictures service: the newest
# picture the person sent in THIS chat. The chat server says who and which
# message in headers, proven by the shared secret. The model never names a
# picture, so it cannot reach anyone else's.
#
# Personal photos must not stay on the GPU box. The photo goes into ComfyUI's
# input/edits/ folder and the results are PreviewImage (temp/) files, never
# SaveImage; kevin-deploy runs a cleaner next to ComfyUI that deletes both
# after an hour.
PICTURES_URL = os.environ.get("PICTURES_URL", "http://librechat-pictures:9800").rstrip("/")
EDIT_OPTIONS = int(os.environ.get("EDIT_OPTIONS", "2"))
EDIT_MAX_BYTES = 20 * 1024 * 1024
NO_PICTURE = ("Not changed: there is no picture from the user in this chat. "
              "Ask them to send one first, with the camera or the picture "
              "button next to the message box.")


def _sent_picture(headers):
    """The newest picture the caller sent in this chat (bytes), or None."""
    user = headers.get("x-user-id", "").strip()
    msg = headers.get("x-message-id", "").strip()
    if not user or not msg or "{{" in user or "{{" in msg or not TRUSTED_SECRET:
        return None
    try:
        r = httpx.get(PICTURES_URL + "/picture", params={"message": msg}, timeout=30,
                      headers={"X-MCP-Secret": TRUSTED_SECRET, "X-User-Id": user})
    except httpx.HTTPError:
        return None
    if r.status_code != 200 or not r.content or len(r.content) > EDIT_MAX_BYTES:
        return None
    return r.content


def _upload_input(data):
    """Put the photo into ComfyUI's input/edits/ -> the name LoadImage wants."""
    name = "edit-%d-%d.png" % (int(time.time()), random.randint(0, 2**31))
    r = httpx.post(f"{COMFYUI_URL}/upload/image", timeout=60,
                   files={"image": (name, data, "application/octet-stream")},
                   data={"subfolder": "edits", "type": "input", "overwrite": "true"})
    r.raise_for_status()
    got = r.json()
    return "%s/%s" % (got.get("subfolder") or "edits", got["name"])


def _edit_workflow(change, picture, seed, count):
    """FLUX.2 edit graph: the sent photo is the reference latent, and the
    new picture keeps its shape (about one megapixel, sides a multiple of
    16). Results are PreviewImage, so nothing lands in output/."""
    return _add_model_options({
        "1": _model_loader(),
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": IMAGE_TEXT_ENCODER, "type": "flux2"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": IMAGE_VAE}},
        "4": {"class_type": "CLIPTextEncode",
              "inputs": {"text": change, "clip": ["2", 0]}},
        "20": {"class_type": "LoadImage", "inputs": {"image": picture}},
        "21": {"class_type": "ImageScaleToTotalPixels",
               "inputs": {"image": ["20", 0], "upscale_method": "lanczos",
                          "megapixels": 1.0, "resolution_steps": 16}},
        "24": {"class_type": "GetImageSize", "inputs": {"image": ["21", 0]}},
        "22": {"class_type": "VAEEncode", "inputs": {"pixels": ["21", 0], "vae": ["3", 0]}},
        "23": {"class_type": "ReferenceLatent",
               "inputs": {"conditioning": ["4", 0], "latent": ["22", 0]}},
        "5": {"class_type": "EmptyFlux2LatentImage",
              "inputs": {"width": ["24", 0], "height": ["24", 1], "batch_size": count}},
        "6": {"class_type": "Flux2Scheduler",
              "inputs": {"steps": IMAGE_STEPS, "width": ["24", 0], "height": ["24", 1]}},
        "7": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "8": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "9": {"class_type": "BasicGuider",
              "inputs": {"model": ["1", 0], "conditioning": ["23", 0]}},
        "10": {"class_type": "SamplerCustomAdvanced",
               "inputs": {"noise": ["8", 0], "guider": ["9", 0], "sampler": ["7", 0],
                          "sigmas": ["6", 0], "latent_image": ["5", 0]}},
        "11": {"class_type": "VAEDecode",
               "inputs": {"samples": ["10", 0], "vae": ["3", 0]}},
        "12": {"class_type": "PreviewImage", "inputs": {"images": ["11", 0]}},
    })


@mcp.tool(name="edit")
def edit_picture(change: str, ctx: Context = None):
    """Change the picture the user sent in this chat (a photo from their
    camera or gallery). The tool finds that picture by itself: the newest one
    the user sent in this chat. You can already see the picture; use this tool
    only when the user asks you to CHANGE it, not to describe it.

    `change`: plain English, 1-3 sentences, saying what to change and what to
    keep, e.g. "Make the sofa dark blue. Keep everything else the same." or
    "Turn this photo into a black and white coloring page with thick
    outlines." When the user asks for a further change, repeat every change
    they asked for in this chat, because each call starts from their photo.

    Fun and tidy changes are fine, and so are harmless changes to how a person
    looks (hair colour, an outfit, glasses, a costume). The tool refuses
    anything sexual or revealing, anything that shows a person hurt, mocked or
    doing something bad, and fakes such as face swaps; then tell the user
    kindly and offer a fun change instead. It makes 2 options; in your reply
    just say what you changed and ask which one they like."""
    change = " ".join(str(change or "").split())[:1000]
    if not change:
        return "Not changed: say what to change."
    headers = _headers(ctx)
    if content_check.caller(headers, TRUSTED_SECRET) is None:
        return edit_safe.NOT_CHECKED
    # Checks 1 and 2 on the words, before the photo is fetched or the GPU is
    # touched.
    ok, why, checked = edit_safe.change_ok(change)
    if not ok:
        return edit_safe.refusal(why, checked)
    photo = _sent_picture(headers)
    if not photo:
        return NO_PICTURE
    try:
        picture = _upload_input(photo)
    except (httpx.HTTPError, KeyError, ValueError):
        return "Not changed: the picture server is not answering. Try again in a minute."
    seed = random.randint(0, 2**32 - 1)
    count = max(1, min(4, EDIT_OPTIONS))
    workflow = _edit_workflow(change, picture, seed, count)
    pictures = _with_gpu(lambda: _generate(change, 0, 0, seed, count, workflow=workflow))
    # Check 3: each new picture is looked at; one that does not pass is
    # thrown away.
    keep = []
    whys = []
    for new_picture in pictures:
        ok, why, checked = edit_safe.result_ok(new_picture)
        if ok:
            keep.append(new_picture)
        else:
            whys.append((why, checked))
    if not keep:
        why = next((w for w, c in whys if c and w), "")
        checked = any(c for _, c in whys)
        return edit_safe.refusal(why or "the new pictures did not pass the check", checked)
    return _deliver(keep)


@mcp.tool(name="video")
def generate_video(prompt: str, seconds: int = 5, shape: str = "wide",
                   seed: int = -1, ctx: Context = None):
    """Make a short video clip WITH SOUND from a description. Call this only
    when the user asks for a video, a clip or an animation. It takes about one
    minute, and the chat is slower for a moment after.

    `prompt`: plain English, 3-6 sentences, like a film shot. Say who or what
    is in the shot and how it looks. Say what HAPPENS, in order ("she walks,
    then turns and smiles"). Say how the camera moves ("the camera follows at
    eye level"). Say what is heard ("sound of waves and soft wind"). Include
    every element the user asked for.
    Optional: `seconds` (2-8, default 5), `shape` ("wide", "tall" or
    "square"; default wide), `seed` (-1 = random).
    The first frame of the clip is shown to the user under your reply, and
    their app plays the clip. In your reply say in one sentence what you made,
    and give them the link from the result exactly as it is written."""
    headers = _headers(ctx)
    owner = content_check.caller(headers, TRUSTED_SECRET)
    if not video.may_video(owner, headers.get(video.ROLE_HEADER)):
        return video.NOT_ALLOWED
    width, height = video.size(shape)
    length = video.frames(seconds)
    seed = _random_seed(seed)
    seen, mine = _VIDEO_LAST[0], (owner, prompt)

    def make_clip():
        if _VIDEO_LAST[0] != seen and _VIDEO_LAST[3] == mine:
            # The same person asked for the same video two times, and it was
            # made while this call waited: hand out that one. Never a video
            # that someone else asked for.
            return _VIDEO_LAST[1], _VIDEO_LAST[2]
        name, poster, _ = _generate_video(prompt, width, height, length, seed)
        _VIDEO_LAST[:] = [_VIDEO_LAST[0] + 1, name, poster, mine]
        return name, poster

    name, poster = _with_gpu(make_clip)
    link = VIDEO_PUBLIC_URL + video.path_for(TRUSTED_SECRET, name)
    said = ("The video is ready: %d seconds, with sound. Its first frame is "
            "shown to the user under your reply. Give them this link exactly "
            "as written, on its own line, and do not change it:\n\n%s"
            % (round((length - 1) / video.FPS), link))
    return [said, Image(data=poster, format="jpeg")] if poster else said


def _generate_video(prompt, width, height, length, seed, checks=False):
    """One ComfyUI job -> (file name of the clip, JPEG of its first frame,
    [JPEG frames to look at]). With `checks` the frames are the first, the
    middle and the last one; without, only the first."""
    with httpx.Client() as client:
        try:
            r = client.post(f"{COMFYUI_URL}/prompt",
                            json={"prompt": video.workflow(prompt, width, height, length,
                                                           seed, checks),
                                  "client_id": f"mcp-video-{random.randint(0, 2**31)}"},
                            timeout=30)
            r.raise_for_status()
            prompt_id = r.json()["prompt_id"]
            deadline = time.time() + VIDEO_TIMEOUT
            outputs = None
            while time.time() < deadline:
                hist = client.get(f"{COMFYUI_URL}/history/{prompt_id}", timeout=30).json()
                if prompt_id in hist and hist[prompt_id].get("outputs"):
                    outputs = hist[prompt_id]["outputs"]
                    break
                if prompt_id in hist and hist[prompt_id].get("status", {}).get("status_str") == "error":
                    raise RuntimeError("ComfyUI failed: %s" % json.dumps(hist[prompt_id]["status"])[:300])
                time.sleep(1)
            if not outputs:
                raise RuntimeError(f"the video timed out after {VIDEO_TIMEOUT}s")
            files = [f for node in outputs.values() for group in node.values()
                     if isinstance(group, list)
                     for f in group if isinstance(f, dict) and "filename" in f]
            clips = [f["filename"] for f in files if f["filename"].endswith(".mp4")]
            if not clips:
                raise RuntimeError("ComfyUI returned no video")
            poster, frames = None, []
            # "poster" sorts before "check-...": the first frame comes first.
            stills = sorted((f for f in files if not f["filename"].endswith(".mp4")),
                            key=lambda f: not f["filename"].startswith("poster"))
            for still in stills:
                q = urllib.parse.urlencode({
                    "filename": still["filename"],
                    "subfolder": still.get("subfolder", ""),
                    "type": still.get("type", "output"), "preview": "jpeg;88"})
                v = client.get(f"{COMFYUI_URL}/view?{q}", timeout=60)
                if v.status_code == 200:
                    frames.append(v.content)
                    if still["filename"].startswith("poster"):
                        poster = v.content
        finally:
            _free_vram(client)
    return clips[0], poster, frames


@mcp.custom_route("/videos/{signature}/{name}", methods=["GET", "HEAD"])
async def serve_video(request):
    """A clip, for a link this server wrote (video.check). Anything else: 404."""
    from starlette.responses import Response
    name = video.check(TRUSTED_SECRET, request.url.path)
    if not name:
        return Response(status_code=404)
    q = urllib.parse.urlencode({"filename": name, "subfolder": video.FOLDER, "type": "output"})
    async with httpx.AsyncClient() as client:
        r = await client.get(f"{COMFYUI_URL}/view?{q}", timeout=120)
    if r.status_code != 200:
        return Response(status_code=404)
    data = r.content
    head = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=86400"}
    part = video.byte_range(request.headers.get("range"), len(data))
    if part:
        head["Content-Range"] = "bytes %d-%d/%d" % (part[0], part[1], len(data))
        return Response(data[part[0]:part[1] + 1], status_code=206,
                        media_type="video/mp4", headers=head)
    return Response(data, media_type="video/mp4", headers=head)


if __name__ == "__main__":
    # host/port are `run` kwargs in mcp 2.x, not constructor args. In a
    # container the default 127.0.0.1 means nothing outside the pod can reach
    # it, so the image sets MCP_HTTP_HOST.
    mcp.run(transport="streamable-http", host=HOST, port=PORT)
