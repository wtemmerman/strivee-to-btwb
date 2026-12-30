"""Centralised access to the local Ollama model.

Every Ollama call in the pipeline goes through this module so that retry
behaviour and error classification live in one place.

The key distinction this module enforces:

* **Infrastructure failure** — Ollama is not running, the model is not pulled,
  or the connection drops. No usable response can be produced, so we raise
  :class:`LLMUnavailableError` and the caller should abort the whole run rather
  than silently degrade.
* **Content problem** — the service answered but the answer is empty or badly
  shaped. That is returned to the caller, which decides whether to repair it,
  retry with a fallback model, or keep the original input.

Conflating the two is dangerous for this tool: a silent fallback on an
infrastructure failure means raw, unformatted programming gets posted to BTWB.
"""

import functools
import hashlib
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
import ollama

from . import config

logger = logging.getLogger("llm")


class LLMUnavailableError(RuntimeError):
    """Raised when Ollama cannot be reached or the requested model is missing.

    Distinct from a model returning poor content: this means no usable response
    was produced at all, so callers should stop rather than fall back.
    """


# Transient connection/transport failures worth retrying. These are matched by
# TYPE (not by message text), so classification never drifts with Ollama/httpx
# wording. A successful ollama.chat() call never raises — any exception means we
# got no usable answer, so every failure ultimately becomes LLMUnavailableError.
_TRANSIENT_EXC: tuple[type[Exception], ...] = (
    ConnectionError,
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.ReadTimeout,
)


@dataclass
class _ResponseCache:
    directory: Path | None = None
    offline: bool = False
    hits: int = 0
    misses: int = 0


_cache = _ResponseCache()


def use_response_cache(directory: Path | None, *, offline: bool = False) -> None:
    """Answer repeated calls from *directory* instead of the model; None turns it off.

    For the benchmark only. At temperature 0 the model gives a prompt the answer it
    gave last time, so a run after a change to the code around the model need only
    ask it the prompts that changed. Real runs never set this: a stale answer must
    not be able to reach BTWB.

    *offline* answers from the cache alone, Ollama untouched: the model's digest
    comes from the one an online run recorded, and a prompt with no cached answer
    fails loud instead of reaching the model.
    """
    _cache.directory = directory
    _cache.offline = offline
    _cache.hits = _cache.misses = 0
    _model_digest.cache_clear()


def response_cache_stats() -> tuple[int, int]:
    """(hits, misses) since the cache was last turned on."""
    return _cache.hits, _cache.misses


def _digests_path() -> Path:
    if _cache.directory is None:  # invariant: only consulted with the cache on
        raise LLMUnavailableError("internal error: model digests read with the cache off")
    return _cache.directory / "models.json"


@functools.cache
def _model_digest(model: str) -> str:
    """The pulled model's digest, so re-pulling an updated model misses the cache.

    Online it comes from Ollama and is recorded beside the cache; offline it is read
    back from that record.
    """
    path = _digests_path()
    recorded = json.loads(path.read_text()) if path.exists() else {}
    if _cache.offline:
        if model not in recorded:
            raise LLMUnavailableError(
                f"Offline replay: no digest recorded for '{model}' — run the benchmark "
                "online once to fill the cache."
            )
        return recorded[model]
    digest = _pulled_digest(model)
    if recorded.get(model) != digest:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({**recorded, model: digest}, indent=2))
    return digest


def _pulled_digest(model: str) -> str:
    try:
        models = ollama.list()["models"]
    except Exception as exc:
        raise LLMUnavailableError(f"Ollama unreachable while reading models ({exc})") from exc
    for entry in models:
        if entry["model"] == model:
            return entry["digest"]
    raise LLMUnavailableError(f"Model '{model}' is not pulled ('ollama pull {model}').")


def check_models(models: list[str]) -> None:
    """Raise :class:`LLMUnavailableError` unless Ollama answers and has every model."""
    for model in dict.fromkeys(models):
        _pulled_digest(model)
        logger.info("Ollama is up and has %s", model)


def _cache_path(directory: Path, kwargs: dict) -> Path:
    # keep_alive changes how long the model stays loaded, never what it answers.
    keyed = {k: v for k, v in kwargs.items() if k != "keep_alive"}
    keyed["digest"] = _model_digest(kwargs["model"])
    key = hashlib.sha256(json.dumps(keyed, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return directory / key[:2] / f"{key}.json"


def _chat(
    prompt: str,
    model: str,
    *,
    fmt: dict | str | None = None,
    retries: int = 2,
    backoff_s: float = 1.0,
) -> str:
    """Send *prompt* to *model* and return the message content (``""`` if empty).

    Either returns a string or raises :class:`LLMUnavailableError`. Transient
    connection failures are retried up to *retries* times; any other failure of
    the call (server error, model not pulled, malformed response) is wrapped in
    :class:`LLMUnavailableError` without retry — we never guess infra-vs-content
    from the message text, and we never silently return a degraded result.
    """
    kwargs: dict = {
        "model": model,
        "think": False,  # suppress qwen3 thinking tokens that produce empty visible output
        "messages": [{"role": "user", "content": prompt}],
        # num_ctx must hold the full prompt + input: qwen3 pins none, so Ollama's
        # small default would silently truncate the start of the parse prompt.
        "options": {"temperature": 0, "num_ctx": config.OLLAMA_NUM_CTX},
        # Keep the model resident across the analyse/format calls of one run.
        "keep_alive": config.OLLAMA_KEEP_ALIVE,
    }
    if fmt is not None:
        kwargs["format"] = fmt

    if _cache.directory is None:
        return _call(kwargs, model, retries, backoff_s)
    path = _cache_path(_cache.directory, kwargs)
    if path.exists():
        _cache.hits += 1
        return json.loads(path.read_text())["response"]
    if _cache.offline:
        raise LLMUnavailableError(
            "Offline replay: a prompt has no cached answer — the code changed what the "
            "model is asked. Run the benchmark online to answer it."
        )
    _cache.misses += 1
    content = _call(kwargs, model, retries, backoff_s)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"model": model, "response": content}, ensure_ascii=False))
    tmp.replace(path)  # a run killed mid-write must not leave a truncated answer behind
    return content


def _call(kwargs: dict, model: str, retries: int, backoff_s: float) -> str:
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            response = ollama.chat(**kwargs)
            content = response["message"]["content"]
            # Ollama types content as Optional[str]; a thinking-only/empty turn
            # yields None. Normalise to "" so callers can treat it as empty.
            return content if content is not None else ""
        except _TRANSIENT_EXC as exc:
            last_exc = exc
            if attempt < retries:
                logger.warning(
                    "Ollama unreachable (%s) — retry %d/%d in %.0fs",
                    exc,
                    attempt + 1,
                    retries,
                    backoff_s,
                )
                time.sleep(backoff_s)
                continue
            break
        except Exception as exc:
            # Non-transient failure of the call (HTTP 5xx, model not pulled, bad
            # response shape). Retrying won't help; fail loud so callers abort
            # rather than fall back to unformatted content.
            last_exc = exc
            break

    raise LLMUnavailableError(
        f"Ollama call failed for model '{model}' ({last_exc}). "
        f"Start Ollama ('ollama serve') and pull the model ('ollama pull {model}')."
    ) from last_exc


def chat_text(prompt: str, model: str, *, retries: int = 2) -> str:
    """Return the model's raw text response for *prompt*.

    Raises :class:`LLMUnavailableError` if Ollama/the model cannot be reached.
    """
    return _chat(prompt, model, retries=retries)


def chat_json(
    prompt: str,
    model: str,
    *,
    schema: dict | None = None,
    retries: int = 2,
) -> str:
    """Return the model's response constrained to JSON.

    When *schema* is provided it is passed to Ollama's structured-output
    ``format`` parameter so the model is forced to emit valid JSON matching the
    schema. With no schema, plain ``"json"`` mode is requested.

    Raises :class:`LLMUnavailableError` if Ollama/the model cannot be reached.
    """
    return _chat(prompt, model, fmt=schema if schema is not None else "json", retries=retries)
