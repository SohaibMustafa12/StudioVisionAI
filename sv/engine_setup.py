"""One-click voice cloning for PCs without Python: sets up a private engine (Python + F5-TTS + Whisper + models).

The packaged app can't include it (several GB), so it is downloaded once, on request, into ENGINE_DIR. Nothing is
added to the system: no PATH changes, no admin rights, and deleting the folder removes all of it.
Sources: Python from nuget.org (published by python.org), packages from PyPI, models from Hugging Face."""

import glob
import hashlib
import json
import os
import platform
import re
import shutil
import ssl
import subprocess
import threading
import urllib.request
import zipfile

from .core import DATA_DIR, ENGINE_DIR, IS_WIN, hidden_window_kwargs, log

PY_VERSION = "3.12.10"
PY_URL = f"https://www.nuget.org/api/v2/package/python/{PY_VERSION}"
DOWNLOAD_GB, NEED_FREE_GB = 2.1, 5.0
READY = os.path.join(ENGINE_DIR, "ready.json")  # written last, so a half-finished setup never counts
PYTHON = os.path.join(ENGINE_DIR, "python.exe")
MODELS_DIR = os.path.join(ENGINE_DIR, "models")

# The full, known-good dependency set of f5-tts + faster-whisper. Pinned (and installed with --no-deps) so a new
# release of any of these can't break cloning for people who install later.
PINS = """
accelerate==1.14.0 aiohappyeyeballs==2.7.1 aiohttp==3.14.3 aiosignal==1.4.0 annotated-doc==0.0.5
annotated-types==0.8.0 antlr4-python3-runtime==4.9.3 anyio==4.14.2 attrs==26.1.0 av==19.0.1 bitsandbytes==0.50.2
boto3==1.43.83 botocore==1.43.83 brotli==1.2.0 cached-path==1.8.10 certifi==2026.7.22 cffi==2.1.1
charset-normalizer==3.5.1 click==8.1.8 colorama==0.4.6 contourpy==1.3.3 cryptography==50.0.1 ctranslate2==4.8.2
cycler==0.12.1 datasets==5.0.1 decorator==5.3.1 dill==0.4.1 einops==0.8.2 einx==0.4.3 ema-pytorch==0.8.3
encodec==0.1.1 f5-tts==1.1.22 fastapi==0.141.1 faster-whisper==1.2.1 filelock==3.32.4 flatbuffers==25.12.19
fonttools==4.63.0 frozendict==2.4.7 frozenlist==1.8.0 fsspec==2026.6.0 gitdb==4.0.12 gitpython==3.2.0
google-api-core==2.34.0 google-auth==2.57.0 google-cloud-core==2.7.0 google-cloud-storage==3.13.1
google-crc32c==1.8.0 google-resumable-media==2.10.2 googleapis-common-protos==1.75.2 gradio==6.26.0
gradio-client==2.6.1 groovy==0.1.2 h11==0.16.0 hf-gradio==0.4.1 hf-xet==1.6.0 httpcore==1.0.9 httpx==0.28.1
huggingface-hub==1.16.1 hydra-core==1.3.5 idna==3.19 jinja2==3.1.6 jmespath==1.1.0 joblib==1.5.3
kiwisolver==1.5.1 lazy-loader==0.5 librosa==1.0.0 llvmlite==0.49.0 loguru==0.7.3 markdown-it-py==4.2.0
markupsafe==3.0.3 matplotlib==3.11.1 mdurl==0.1.2 mpmath==1.3.0 msgpack==1.2.1 multidict==6.7.1
multiprocess==0.70.19 narwhals==2.25.0 networkx==3.6.1 numba==0.67.0 numpy==2.5.2 omegaconf==2.3.1
onnxruntime==1.28.0 orjson==3.12.0 packaging==26.3 pandas==3.0.5 pillow==12.3.0 platformdirs==4.11.5 pooch==1.9.0
propcache==0.5.2 proto-plus==1.28.4 protobuf==7.35.1 psutil==7.2.2 pyarrow==25.0.1 pyasn1==0.6.4
pyasn1-modules==0.4.2 pycparser==3.0 pydantic==2.13.5 pydantic-core==2.46.5 pydub==0.25.1 pygments==2.21.0
pyparsing==3.3.2 pypinyin==0.55.0 python-dateutil==2.9.0.post0 python-multipart==0.0.32 pytz==2026.3.post1
pyyaml==6.0.3 regex==2026.7.19 requests==2.34.2 rich==13.9.4 rjieba==0.2.1 s3transfer==0.19.2 safehttpx==0.1.7
safetensors==0.8.0 scikit-learn==1.9.0 scipy==1.18.1 semantic-version==2.10.0 sentry-sdk==2.68.1
setuptools==84.0.0 shellingham==1.5.4 six==1.17.0 smmap==5.0.3 soundfile==0.14.0 soxr==1.1.0 starlette==1.6.0
sympy==1.14.0 threadpoolctl==3.6.0 tokenizers==0.23.1 tomli==2.4.1 tomlkit==0.14.0 torch==2.13.0
torch-einops-utils==0.1.22 torchaudio==2.11.0 torchcodec==0.16.0 torchdiffeq==0.2.5 tqdm==4.70.0
transformers==5.16.1 transformers-stream-generator==0.0.5 typer==0.27.2 typing-extensions==4.16.0
typing-inspection==0.4.4 tzdata==2026.3 unidecode==1.4.0 urllib3==2.7.0 uvicorn==0.52.4 vocos==0.1.0 wandb==0.26.1
win32-setctime==1.2.0 x-transformers==2.28.2 xxhash==4.0.1 yarl==1.24.5
""".split()

# exactly the files F5-TTS and the "base" recogniser open, so nothing is left to download on first use
MODELS = [("SWivid/F5-TTS", ["F5TTS_v1_Base/model_1250000.safetensors"]),
          ("charactr/vocos-mel-24khz", ["config.yaml", "pytorch_model.bin"]),
          ("Systran/faster-whisper-base", ["config.json", "model.bin", "tokenizer.json", "vocabulary.txt"])]
MODELS_BYTES = 1_551_000_000
ENGINE_MB = 525  # total size of the package downloads, for the progress bar

_FETCH = ("import json, sys\nfrom huggingface_hub import hf_hub_download\n"
          "for repo, files in json.loads(sys.argv[1]):\n"
          "    for f in files:\n        hf_hub_download(repo, f)\n")
_VERIFY = "import torch, torchaudio, faster_whisper\nfrom f5_tts.api import F5TTS\nprint('engine ok')"


class Cancelled(Exception):
    pass


def supported():
    return IS_WIN and platform.machine().upper() in ("AMD64", "X86_64")


def installed():
    return os.path.isfile(READY) and os.path.isfile(PYTHON)


def caps():
    """What the private engine can do (Edge appears once "Repair voice engine" has added it)."""
    return {"f5": True, "whisper": True,
            "edge": os.path.isdir(os.path.join(ENGINE_DIR, "Lib", "site-packages", "edge_tts"))}


def engine_env(base=None):
    """Environment that keeps the private engine separate from any other Python on the PC."""
    env = {k: v for k, v in (base or os.environ).items()
           if not k.upper().startswith(("PYTHON", "PIP_")) and k.upper() not in ("HF_HUB_CACHE",
                                                                                "HUGGINGFACE_HUB_CACHE")}
    env.update(PYTHONNOUSERSITE="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", HF_HOME=MODELS_DIR,
               HF_HUB_DISABLE_SYMLINKS_WARNING="1", HF_HUB_DISABLE_TELEMETRY="1")
    return env


def remove():
    if os.path.isfile(READY):
        os.remove(READY)  # first, so a partly deleted engine is never used
    shutil.rmtree(ENGINE_DIR, ignore_errors=True)
    if os.path.isfile(PYTHON):
        raise RuntimeError("some files are still in use — close the app, open it again and retry")


class Installer:
    """Runs the setup steps on the calling thread. Safe to cancel or lose power: running it again carries on."""

    def __init__(self, progress):
        self.progress = progress  # (percent, message)
        self._stop = threading.Event()
        self._proc = None

    def cancel(self):
        self._stop.set()
        proc = self._proc
        if proc and proc.poll() is None:  # pip starts helpers of its own, so end the whole tree
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                           **hidden_window_kwargs())

    def run(self):
        if not supported():
            raise RuntimeError("one-click setup needs 64-bit Windows on an Intel or AMD processor")
        os.makedirs(ENGINE_DIR, exist_ok=True)
        free = shutil.disk_usage(ENGINE_DIR).free / 1024 ** 3
        have = self._size(ENGINE_DIR) / 1024 ** 3  # an earlier, interrupted attempt already took part of it
        if free + have < NEED_FREE_GB:
            raise RuntimeError(f"needs about {NEED_FREE_GB:.0f} GB of free disk space — this PC has {free:.1f} GB")
        with open(os.path.join(DATA_DIR, "engine_setup.log"), "w", encoding="utf-8") as self._log:
            self._python()
            self._packages()
            self._models()
            self.progress(96, "Checking that everything works…")
            self._run([PYTHON, "-c", _VERIFY], "the voice engine didn't start")
            with open(READY, "w", encoding="utf-8") as f:
                json.dump({"python": PY_VERSION, "pins": hashlib.sha1(" ".join(PINS).encode()).hexdigest()}, f)
        self.progress(100, "Voice cloning is installed")

    # -- steps -----------------------------------------------------------------
    def _python(self):
        if os.path.isfile(PYTHON) and os.path.isdir(os.path.join(ENGINE_DIR, "Lib", "site-packages", "pip")):
            return
        self.progress(0, "Downloading Python…")
        pkg = os.path.join(ENGINE_DIR, "python.zip")
        ctx = ssl.create_default_context()
        try:  # a brand-new Windows hasn't collected its root certificates yet, so bring our own as well
            import certifi
            ctx.load_verify_locations(certifi.where())
        except Exception as e:
            log.info("Bundled certificates unavailable: %s", e)
        with urllib.request.urlopen(PY_URL, timeout=60, context=ctx) as r, open(pkg, "wb") as f:
            while chunk := r.read(1 << 18):
                self._check()
                f.write(chunk)
        self.progress(2, "Unpacking Python…")
        with zipfile.ZipFile(pkg) as z:
            root = os.path.abspath(ENGINE_DIR) + os.sep
            for info in z.infolist():
                if not info.filename.startswith("tools/") or info.is_dir():
                    continue
                self._check()
                dst = os.path.abspath(os.path.join(ENGINE_DIR, info.filename[len("tools/"):]))
                if not dst.startswith(root):
                    raise RuntimeError("unexpected file in the Python package")
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with z.open(info) as src, open(dst, "wb") as out:
                    shutil.copyfileobj(src, out)
        os.remove(pkg)
        # PyTorch needs Microsoft's C++ runtime, which a fresh Windows may not have. The app ships it with Qt.
        import PyQt6
        qt_bin = os.path.join(os.path.dirname(PyQt6.__file__), "Qt6", "bin")
        for pattern in ("msvcp140*.dll", "vcruntime140*.dll", "concrt140.dll"):
            for dll in glob.glob(os.path.join(qt_bin, pattern)):
                shutil.copy2(dll, os.path.join(ENGINE_DIR, os.path.basename(dll).lower()))
        if not os.path.isdir(os.path.join(ENGINE_DIR, "Lib", "site-packages", "pip")):
            self._run([PYTHON, "-m", "ensurepip"], "Python setup failed")

    def _packages(self):
        req = os.path.join(ENGINE_DIR, "requirements.txt")
        cache = os.path.join(ENGINE_DIR, "pip-cache")  # keeps finished downloads if the setup is interrupted
        with open(req, "w", encoding="utf-8") as f:
            f.write("\n".join(PINS))
        seen, mb = 0, 0.0

        def line(text):  # pip first looks every package up, then downloads the files, then unpacks them all
            nonlocal seen, mb
            if text.startswith(("Collecting ", "Requirement already satisfied:")):
                seen += 1
                self.progress(3 + int(5 * min(1, seen / len(PINS))),
                              f"Getting the list of parts — {min(seen, len(PINS))} of {len(PINS)}")
                return
            m = re.match(r"(?:Downloading|Using cached) ([\w.]+)-\S+ \(([\d.]+) (kB|MB)\)", text)
            if m and ".metadata" not in text:
                self.progress(8 + int(32 * min(1, mb / ENGINE_MB)),
                              f"Downloading the voice engine — {m.group(1)} ({mb:.0f} of {ENGINE_MB} MB)")
                mb += float(m.group(2)) / (1000 if m.group(3) == "kB" else 1)
            elif text.startswith("Installing collected packages"):
                self.progress(41, "Unpacking the voice engine — this takes a few minutes…")
        self._run([PYTHON, "-m", "pip", "install", "--no-deps", "--no-warn-script-location", "--progress-bar", "off",
                   "--disable-pip-version-check", "--retries", "10", "--timeout", "60", "--cache-dir", cache,
                   "-r", req], "downloading the voice engine failed", line)
        shutil.rmtree(cache, ignore_errors=True)

    def _models(self):
        done = threading.Event()

        def watch():
            while not done.wait(1.0):
                part = min(1.0, self._size(os.path.join(MODELS_DIR, "hub")) / MODELS_BYTES)
                self.progress(48 + int(47 * part), f"Downloading the voice model — {part * 100:.0f}% of 1.5 GB")
        threading.Thread(target=watch, daemon=True).start()
        try:
            self._run([PYTHON, "-c", _FETCH, json.dumps(MODELS)], "downloading the voice model failed")
        finally:
            done.set()

    # -- helpers ---------------------------------------------------------------
    def _check(self):
        if self._stop.is_set():
            raise Cancelled()

    @staticmethod
    def _size(folder):
        total = 0
        for root, _, files in os.walk(folder):
            for f in files:
                p = os.path.join(root, f)
                try:
                    total += 0 if os.path.islink(p) else os.path.getsize(p)
                except OSError:
                    pass
        return total

    def _run(self, cmd, failed, on_line=lambda text: None):
        self._check()
        proc = self._proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                             stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                             env=dict(engine_env(), PIP_CONFIG_FILE=os.devnull), cwd=ENGINE_DIR,
                                             **hidden_window_kwargs())
        if self._stop.is_set():  # cancelled in the instant before the process existed
            self.cancel()
        last = ""
        for raw in proc.stdout:
            text = raw.strip()
            if text:
                last = text
                self._log.write(text + "\n")
                self._log.flush()
                on_line(text)
        code = proc.wait()
        self._check()
        if code != 0:
            log.error("Engine setup: %s (exit %s): %s", failed, code, last)
            raise RuntimeError(f"{failed}: {last[:200]}")
