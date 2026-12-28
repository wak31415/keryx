"""What serves the models: llama.cpp's `llama-server` and Hugging Face's speech-to-speech.

Keryx uses what the machine already has — a `llama-server` on PATH, or Ollama — and installs
what it lacks the way it installs itself, natively and without docker (which has no GPU on a
Mac): llama.cpp from its own release builds into `CACHE_DIR/llama.cpp` (or Homebrew on a Mac
that has it), speech-to-speech as a `uv tool`. Both are pinned, so a working setup stays
working.
"""

import hashlib
import os
import platform
import re
import shutil
import tarfile
import tempfile
from collections.abc import Callable
from pathlib import Path

import httpx

from keryx.config import secure_dir
from keryx.localmodels.hardware import Hardware

#: The llama.cpp build installed when the machine has none (2026-10-04).
LLAMA_CPP_BUILD = "b11399"
LLAMA_CPP_RELEASES = "https://github.com/ggml-org/llama.cpp/releases/download"
#: Each of that build's archives Keryx installs, by its SHA-256 as GitHub's release lists it
#: (read 2026-10-18; the macOS arm64 one downloaded and checked against it).
LLAMA_CPP_SHA256 = {
    f"llama-{LLAMA_CPP_BUILD}-bin-macos-arm64.tar.gz":
        "bbd48f4f7fc20c942635f0d8d9c69b9e605a34d6100add6ed04aa68a3df3f254",
    f"llama-{LLAMA_CPP_BUILD}-bin-macos-x64.tar.gz":
        "f3d2f30f1724899756777b79ab96f0cf7c3227a181c85e197f6a2a8baa2ef2f6",
    f"llama-{LLAMA_CPP_BUILD}-bin-ubuntu-x64.tar.gz":
        "da013120cdb86a7f6390ef3b61da04800f4bdf692bcd7cdbd0680ad63dcf8b08",
    f"llama-{LLAMA_CPP_BUILD}-bin-ubuntu-arm64.tar.gz":
        "88acd0a61a6ebc0d325a076f12f3590e865761e2a105567066cfc296912da919",
    f"llama-{LLAMA_CPP_BUILD}-bin-ubuntu-cuda-13.4-x64.tar.gz":
        "a81eea65a088ce857462781c853f67094921fd011e75d35e0a7fb803014adfe9",
    f"cudart-llama-{LLAMA_CPP_BUILD}-bin-ubuntu-cuda-13.4-x64.tar.gz":
        "8cb7e5994d0915c4ea869e6d54f66c2e809575177dc7f6b203afee345d764a43",
    f"llama-{LLAMA_CPP_BUILD}-bin-ubuntu-cuda-13.4-arm64.tar.gz":
        "a112311cdf8b17fadbaf405768de083fed09360af9854dfa0edcbcea8e54597f",
    f"cudart-llama-{LLAMA_CPP_BUILD}-bin-ubuntu-cuda-13.4-arm64.tar.gz":
        "5477975025153908b703b559eac625412e7e913e3bbea0863edd28e2290177b2",
}
#: speech-to-speech, with the two voices that are extras of it (Kokoro, Phonon). Kokoro's
#: phonemizer downloads a spaCy model at first use with a `pip` that a uv tool does not
#: have, so the model is installed with it (found on 2026-10-04).
S2S_VERSION = "1.1.0"
S2S_EXTRAS = "kokoro,phonon"
SPACY_MODEL = (
    "en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/"
    "en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"
)
#: uv's own Python: one from elsewhere (a conda base, say) can carry a certificate store
#: that cannot verify the downloads speech-to-speech makes on its first start.
S2S_PYTHON = "3.12"


def which(name: str) -> str | None:
    return shutil.which(name)


def llama_cpp_dir(cache_dir: Path) -> Path:
    return cache_dir / "llama.cpp" / LLAMA_CPP_BUILD


def llama_server(
    cache_dir: Path, *, lookup: Callable[[str], str | None] | None = None
) -> str | None:
    """`llama-server`: the one on PATH (`lookup` finds it), else the build Keryx installed."""
    found = (lookup or which)("llama-server")
    if found:
        return found
    installed = llama_cpp_dir(cache_dir)
    for candidate in sorted(installed.rglob("llama-server")) if installed.is_dir() else []:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def ollama() -> str | None:
    return which("ollama")


def speech_to_speech() -> str | None:
    """The `speech-to-speech` command: on PATH, else where `uv tool` puts commands."""
    found = which("speech-to-speech")
    if found:
        return found
    candidate = Path(os.environ.get("UV_TOOL_BIN_DIR") or "~/.local/bin").expanduser()
    candidate = candidate / "speech-to-speech"
    return str(candidate) if candidate.is_file() else None


def s2s_version(program: str | None = None) -> str | None:
    """The version of the speech-to-speech at `program`, read from its environment's
    `.dist-info` with nothing run; None when it cannot be told."""
    program = program or speech_to_speech()
    if program is None:
        return None
    try:
        packages = Path(program).resolve().parent.parent
    except (OSError, RuntimeError):  # a loop of links
        return None
    found = sorted(packages.glob("lib/python*/site-packages/speech_to_speech-*.dist-info"))
    return found[-1].name.removesuffix(".dist-info").rpartition("-")[2] if found else None


def s2s_outdated(program: str | None = None) -> bool:
    """Whether the one installed is older than the one Keryx sets up. False when its version
    cannot be told: a newer one, or one of the owner's own making, is left alone."""
    def parts(version: str) -> tuple[int, ...]:
        return tuple(int(n) for n in re.findall(r"\d+", version)[:3])

    installed = s2s_version(program)
    return installed is not None and parts(installed) < parts(S2S_VERSION)


def speech_to_speech_python(program: str | None = None) -> str | None:
    """The Python of speech-to-speech's own environment, which has the `huggingface_hub` it
    reads its models with: beside its command — a uv tool's command is a link into its
    environment's `bin/` — else the interpreter its first line names. `program` is the
    command, found as `speech_to_speech` finds it unless a caller says."""
    program = program or speech_to_speech()
    if program is None:
        return None
    command = Path(program)
    try:
        beside = command.resolve().parent / "python"
    except (OSError, RuntimeError):  # a loop of links
        return None
    if beside.is_file():
        return str(beside)  # the environment's own link, never resolved past it
    try:
        with command.open("rb") as script:
            first = script.readline(1024)
    except OSError:
        return None
    if not first.startswith(b"#!"):
        return None
    words = first[2:].decode(errors="replace").split()
    named = Path(words[0]) if words else None
    return str(named) if named is not None and named.is_file() else None


def llama_cpp_assets(
    hardware: Hardware, *, system: str | None = None, machine: str | None = None
) -> list[str]:
    """The release archives that make a working `llama-server` here, or none: CUDA with its
    runtime beside it on an NVIDIA card, the CPU build otherwise, and macOS's own."""
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    build = LLAMA_CPP_BUILD
    if system == "Darwin":
        return [f"llama-{build}-bin-macos-{arch}.tar.gz"]
    if system != "Linux":
        return []
    if hardware.accelerator == "cuda":
        return [
            f"llama-{build}-bin-ubuntu-cuda-13.4-{arch}.tar.gz",
            f"cudart-llama-{build}-bin-ubuntu-cuda-13.4-{arch}.tar.gz",
        ]
    return [f"llama-{build}-bin-ubuntu-{arch}.tar.gz"]


def fetch(
    url: str, dest: Path, *, progress: Callable[[int, int | None], None] | None = None
) -> None:
    """One file, over https, to `dest`; `progress` told the bytes so far and the size, or
    None when the server does not say it."""
    with httpx.stream("GET", url, follow_redirects=True, timeout=60.0) as response:
        response.raise_for_status()
        length = response.headers.get("content-length")
        total = int(length) if length and length.isdigit() else None
        done = 0
        with dest.open("wb") as out:
            for chunk in response.iter_bytes(1024 * 1024):
                out.write(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, total)


def install_llama_cpp(
    cache_dir: Path,
    hardware: Hardware,
    *,
    get: Callable[[str, Path], None] = fetch,
    system: str | None = None,
    machine: str | None = None,
) -> str:
    """Download, check and unpack llama.cpp's release build into `CACHE_DIR/llama.cpp`; the
    path of its `llama-server`. Each archive is checked against `LLAMA_CPP_SHA256` and the
    whole build unpacked beside it, moved into place only once complete: a download cut off
    or tampered with leaves nothing that looks installed. `RuntimeError` with a sentence when
    there is no build for here, or an archive is not the one listed."""
    assets = llama_cpp_assets(hardware, system=system, machine=machine)
    if not assets:
        raise RuntimeError("llama.cpp has no release build for this system; install it yourself")
    target = llama_cpp_dir(cache_dir)
    for directory in (cache_dir, target.parent):
        secure_dir(directory)
    unpacked = Path(tempfile.mkdtemp(prefix=f".{LLAMA_CPP_BUILD}-", dir=target.parent))
    try:
        for name in assets:
            archive = target.parent / f"{unpacked.name}-{name}"
            try:
                get(f"{LLAMA_CPP_RELEASES}/{LLAMA_CPP_BUILD}/{name}", archive)
                if _sha256(archive) != LLAMA_CPP_SHA256.get(name):
                    raise RuntimeError(f"{name} does not match its checksum")
                with tarfile.open(archive) as tar:
                    tar.extractall(unpacked, filter="data")
            finally:
                archive.unlink(missing_ok=True)
        found = next((path for path in sorted(unpacked.rglob("llama-server"))
                      if path.is_file()), None)
        if found is None:
            raise RuntimeError(f"the llama.cpp {LLAMA_CPP_BUILD} build has no llama-server in it")
        found.chmod(0o755)
        shutil.rmtree(target, ignore_errors=True)  # one an older Keryx left half-unpacked
        os.replace(unpacked, target)
    except BaseException:
        shutil.rmtree(unpacked, ignore_errors=True)
        raise
    return str(target / found.relative_to(unpacked))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def s2s_install_argv(*, system: str | None = None) -> list[str]:
    """The `uv tool install` that makes `speech-to-speech` work on its first start."""
    argv = [
        "uv", "tool", "install", "--force", "--managed-python", "--python", S2S_PYTHON,
        f"speech-to-speech[{S2S_EXTRAS}]=={S2S_VERSION}", "--with", SPACY_MODEL,
    ]
    if (system or platform.system()) != "Darwin":
        argv += ["--with", "soundfile"]
    return argv
