"""Video for Kevin: the parts of the `video` tool that need no network.

The model is LTX 2.3 (distilled), run by ComfyUI. The graph is ComfyUI's own
template `video_ltx2_3_t2v` written as plain nodes: a small clip first, then
the same clip at twice the size. The template's step that lets a language
model rewrite the prompt is left out on purpose.

WHO MAY USE IT. Only a caller that proves it is the chat server (the shared
secret) AND says the person is an admin, or names an account on the video
list (VIDEO_FILE). Every other caller is refused, so a new account cannot
make videos by accident.

HOW A CLIP REACHES A PHONE. The tool result holds a link like
/videos/<signature>/<file>. The signature is an HMAC of the file name, so
only a link this server wrote opens a clip. Nothing is stored here: the clip
stays in ComfyUI's output folder.
"""
import hashlib
import hmac
import os
import re

CKPT = os.environ.get("VIDEO_CKPT", "ltx-2.3-22b-distilled-fp8.safetensors")
TEXT_ENCODER = os.environ.get("VIDEO_TEXT_ENCODER", "gemma_3_12B_it_fp4_mixed.safetensors")
UPSCALER = os.environ.get("VIDEO_UPSCALER", "ltx-2.3-spatial-upscaler-x2-1.1.safetensors")
FPS = 25
FOLDER = "kevin-video"
SHAPES = {"wide": (1280, 720), "tall": (720, 1280), "square": (960, 960)}
NEGATIVE = "pc game, console game, video game, cartoon, childish, ugly"
_PATH = re.compile(r"^/videos/([0-9a-f]{32})/(kevin_\d{5}_\.mp4)$")

ROLE_HEADER = "x-user-role"
VIDEO_FILE = os.environ.get("VIDEO_FILE", "/config/video")
NOT_ALLOWED = ("Video is not turned on for this account. Tell the user that "
               "you cannot make videos for them, and offer a picture instead.")


def load_video_list(path):
    """Owner keys allowed to make videos, from a file (a mounted Secret): one
    per line, or with commas. Read on every call. No file = nobody."""
    try:
        with open(path, encoding="utf-8") as list_file:
            words = re.split(r"[\s,]+", list_file.read().lower())
    except OSError:
        return frozenset()
    return frozenset(word for word in words if word)


def may_video(owner, role, allowed=None):
    """True when this proven account may make videos: an admin, or an account
    on the video list."""
    if owner is None:
        return False
    if str(role or "").strip().upper() == "ADMIN":
        return True
    if allowed is None:
        allowed = load_video_list(VIDEO_FILE)
    return owner in allowed


def frames(seconds) -> int:
    """Seconds (2 to 8) -> a frame count LTX accepts (a multiple of 8, plus 1)."""
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        seconds = 5
    seconds = max(2.0, min(8.0, seconds))
    return int(round(seconds * FPS / 8)) * 8 + 1


def size(shape) -> tuple:
    return SHAPES.get(str(shape or "").strip().lower(), SHAPES["wide"])


def workflow(prompt, width, height, length, seed, checks=False) -> dict:
    def n(kind, **inputs):
        return {"class_type": kind, "inputs": inputs}
    nodes = {
        "1": n("CheckpointLoaderSimple", ckpt_name=CKPT),
        "2": n("LTXAVTextEncoderLoader", text_encoder=TEXT_ENCODER, ckpt_name=CKPT, device="default"),
        "3": n("LTXVAudioVAELoader", ckpt_name=CKPT),
        "4": n("CLIPTextEncode", clip=["2", 0], text=prompt),
        "5": n("CLIPTextEncode", clip=["2", 0], text=NEGATIVE),
        "6": n("LTXVConditioning", positive=["4", 0], negative=["5", 0], frame_rate=float(FPS)),
        # First pass: half the size.
        "7": n("EmptyLTXVLatentVideo", width=width // 2, height=height // 2, length=length, batch_size=1),
        "8": n("LTXVEmptyLatentAudio", audio_vae=["3", 0], frames_number=length, frame_rate=FPS, batch_size=1),
        "9": n("LTXVConcatAVLatent", video_latent=["7", 0], audio_latent=["8", 0]),
        "10": n("RandomNoise", noise_seed=seed),
        "11": n("KSamplerSelect", sampler_name="euler"),
        "12": n("ManualSigmas", sigmas="1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0"),
        "13": n("CFGGuider", model=["1", 0], positive=["6", 0], negative=["6", 1], cfg=1.0),
        "14": n("SamplerCustomAdvanced", noise=["10", 0], guider=["13", 0], sampler=["11", 0],
                sigmas=["12", 0], latent_image=["9", 0]),
        "15": n("LTXVSeparateAVLatent", av_latent=["14", 0]),
        "16": n("LTXVCropGuides", positive=["6", 0], negative=["6", 1], latent=["15", 0]),
        # Second pass: twice the size, three short steps.
        "17": n("LatentUpscaleModelLoader", model_name=UPSCALER),
        "18": n("LTXVLatentUpsampler", samples=["15", 0], upscale_model=["17", 0], vae=["1", 2]),
        "19": n("LTXVConcatAVLatent", video_latent=["18", 0], audio_latent=["15", 1]),
        "20": n("RandomNoise", noise_seed=42),
        "21": n("ManualSigmas", sigmas="0.85, 0.7250, 0.4219, 0.0"),
        "22": n("CFGGuider", model=["1", 0], positive=["16", 0], negative=["16", 1], cfg=1.0),
        "23": n("SamplerCustomAdvanced", noise=["20", 0], guider=["22", 0], sampler=["11", 0],
                sigmas=["21", 0], latent_image=["19", 0]),
        "24": n("LTXVSeparateAVLatent", av_latent=["23", 0]),
        "25": n("VAEDecodeTiled", samples=["24", 0], vae=["1", 2], tile_size=768, overlap=64,
                temporal_size=4096, temporal_overlap=4),
        "26": n("LTXVAudioVAEDecode", samples=["24", 1], audio_vae=["3", 0]),
        "27": n("CreateVideo", images=["25", 0], audio=["26", 0], fps=float(FPS)),
        "28": n("SaveVideo", video=["27", 0], filename_prefix=FOLDER + "/kevin", format="mp4", codec="h264"),
        # The first frame, as a still picture to show before the clip plays.
        "29": n("ImageFromBatch", image=["25", 0], batch_index=0, length=1),
        "30": n("SaveImage", images=["29", 0], filename_prefix=FOLDER + "/poster"),
    }
    if checks:
        # Two more frames, the middle and the last, for a caller that wants
        # to look at the clip before it hands out the link.
        nodes.update({
            "31": n("ImageFromBatch", image=["25", 0], batch_index=length // 2, length=1),
            "32": n("SaveImage", images=["31", 0], filename_prefix=FOLDER + "/check-middle"),
            "33": n("ImageFromBatch", image=["25", 0], batch_index=length - 1, length=1),
            "34": n("SaveImage", images=["33", 0], filename_prefix=FOLDER + "/check-end"),
        })
    return nodes


def _sign(secret, name) -> str:
    return hmac.new(secret.encode(), b"video:" + name.encode(), hashlib.sha256).hexdigest()[:32]


def path_for(secret, name) -> str:
    return "/videos/%s/%s" % (_sign(secret, name), name)


def check(secret, path):
    """The clip's file name when `path` is a link this server wrote, else None."""
    m = _PATH.match(path or "")
    if not m or not secret:
        return None
    if not hmac.compare_digest(m.group(1).encode(), _sign(secret, m.group(2)).encode()):
        return None
    return m.group(2)


def byte_range(header, total):
    """"bytes=a-b" -> (start, end) inside the file, or None for the whole file.
    A video player asks for parts of a clip; without this it cannot seek."""
    m = re.match(r"^bytes=(\d*)-(\d*)$", (header or "").strip())
    if not m or total <= 0 or (m.group(1) == "" and m.group(2) == ""):
        return None
    if m.group(1) == "":                      # the last N bytes
        start, end = max(0, total - int(m.group(2))), total - 1
    else:
        start = int(m.group(1))
        end = min(int(m.group(2)), total - 1) if m.group(2) else total - 1
    return (start, end) if start <= end < total else None
