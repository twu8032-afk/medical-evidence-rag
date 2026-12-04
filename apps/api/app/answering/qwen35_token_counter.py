"""Offline, artifact-pinned token counting for Qwen3.5 generation requests.

The counter deliberately has no model identifier or network fallback. A caller
must supply a local, integrity-checked tokenizer bundle produced from the
official revision named below. Missing dependencies, artifacts, or templates
all fail closed.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Protocol

from app.answering.generation_orchestrator import GenerationChatMessage


QWEN35_GENERATION_MODEL = "Qwen/Qwen3.5-35B-A3B"
QWEN35_GENERATION_REVISION = "2508b2437e382c605eb0fc52b83f5545960f6b4a"
QWEN35_TRANSFORMERS_VERSION = "5.25.1"
QWEN35_TOKENIZER_MANIFEST_FILENAME = "manifest.json"

# This exact set is the tokenizer and processor configuration layout published
# by the pinned Qwen3.5 revision. The processor configuration is verified as
# part of the immutable official artifact bundle even though this counter only
# accepts text messages and loads only AutoTokenizer. These files contain
# configuration metadata only; no model weights belong in this bundle.
REQUIRED_QWEN35_TOKENIZER_ARTIFACTS = frozenset(
    {
        "config.json",
        "preprocessor_config.json",
        "video_preprocessor_config.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "chat_template.jinja",
        "merges.txt",
        "vocab.json",
    }
)


class Qwen35TokenCounterError(RuntimeError):
    """The local Qwen3.5 tokenizer cannot safely produce an exact count."""


class _ChatTemplateApplier(Protocol):
    chat_template: str | None

    def apply_chat_template(
        self,
        conversation: list[dict[str, str]],
        *,
        tokenize: bool,
        add_generation_prompt: bool,
    ) -> Any: ...


@dataclass(frozen=True)
class Qwen35TokenizerArtifactManifest:
    """The immutable local tokenizer artifact identity required at runtime.

    SHA256 values must come from a vetted artifact provisioning process, never
    from a guessed or runtime-downloaded value.
    """

    model: str
    revision: str
    transformers_version: str
    files: Mapping[str, str]

    @classmethod
    def load(cls, path: Path) -> "Qwen35TokenizerArtifactManifest":
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise Qwen35TokenCounterError("Qwen3.5 tokenizer manifest is unavailable.") from error
        if not isinstance(payload, dict):
            raise Qwen35TokenCounterError("Qwen3.5 tokenizer manifest is invalid.")
        files = payload.get("files")
        if not isinstance(files, dict) or any(
            not isinstance(name, str) or not isinstance(digest, str)
            for name, digest in files.items()
        ):
            raise Qwen35TokenCounterError("Qwen3.5 tokenizer manifest is invalid.")
        return cls(
            model=payload.get("model", ""),
            revision=payload.get("revision", ""),
            transformers_version=payload.get("transformers_version", ""),
            files=files,
        )

    def validate_identity(self) -> None:
        if (
            self.model != QWEN35_GENERATION_MODEL
            or self.revision != QWEN35_GENERATION_REVISION
            or self.transformers_version != QWEN35_TRANSFORMERS_VERSION
            or set(self.files) != REQUIRED_QWEN35_TOKENIZER_ARTIFACTS
        ):
            raise Qwen35TokenCounterError("Qwen3.5 tokenizer artifact identity is not approved.")
        if any(not _is_sha256(digest) for digest in self.files.values()):
            raise Qwen35TokenCounterError("Qwen3.5 tokenizer artifact hashes are invalid.")


class Qwen35GenerationTokenCounter:
    """Count final text chat messages with Qwen3.5's official local template."""

    def __init__(self, artifact_dir: Path) -> None:
        self._artifact_dir = artifact_dir.resolve()
        manifest = Qwen35TokenizerArtifactManifest.load(
            self._artifact_dir / QWEN35_TOKENIZER_MANIFEST_FILENAME
        )
        manifest.validate_identity()
        _verify_artifacts(self._artifact_dir, manifest)
        template = _verify_official_template(self._artifact_dir)
        self._tokenizer = _load_local_tokenizer(self._artifact_dir)
        if self._tokenizer.chat_template != template:
            raise Qwen35TokenCounterError("Qwen3.5 tokenizer chat template did not load exactly.")

    def count_messages(
        self,
        *,
        model: str,
        messages: tuple[GenerationChatMessage, ...],
    ) -> int:
        if model != QWEN35_GENERATION_MODEL:
            raise Qwen35TokenCounterError("Qwen3.5 tokenizer does not support the requested model.")
        conversation = _text_conversation(messages)
        return _count_with_template(self._tokenizer, conversation)


def _verify_artifacts(artifact_dir: Path, manifest: Qwen35TokenizerArtifactManifest) -> None:
    if not artifact_dir.is_dir():
        raise Qwen35TokenCounterError("Qwen3.5 tokenizer artifacts are unavailable.")
    for name, expected_digest in manifest.files.items():
        path = artifact_dir / name
        try:
            digest = sha256(path.read_bytes()).hexdigest()
        except OSError as error:
            raise Qwen35TokenCounterError("Qwen3.5 tokenizer artifacts are unavailable.") from error
        if digest != expected_digest:
            raise Qwen35TokenCounterError("Qwen3.5 tokenizer artifact integrity check failed.")


def _verify_official_template(artifact_dir: Path) -> str:
    try:
        template = (artifact_dir / "chat_template.jinja").read_text(encoding="utf-8")
        tokenizer_config = json.loads((artifact_dir / "tokenizer_config.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise Qwen35TokenCounterError("Qwen3.5 tokenizer template is unavailable.") from error
    if not template or not isinstance(tokenizer_config, dict) or tokenizer_config.get("chat_template") != template:
        raise Qwen35TokenCounterError("Qwen3.5 tokenizer template is not the pinned official template.")
    return template


def _load_local_tokenizer(artifact_dir: Path) -> _ChatTemplateApplier:
    try:
        import transformers
        from transformers import AutoTokenizer
    except ImportError as error:
        raise Qwen35TokenCounterError("Qwen3.5 tokenizer dependency is unavailable.") from error
    if getattr(transformers, "__version__", None) != QWEN35_TRANSFORMERS_VERSION:
        raise Qwen35TokenCounterError("Qwen3.5 tokenizer dependency version is not approved.")
    try:
        tokenizer = AutoTokenizer.from_pretrained(
            str(artifact_dir),
            local_files_only=True,
            trust_remote_code=False,
        )
    except Exception as error:
        raise Qwen35TokenCounterError("Qwen3.5 local tokenizer could not be loaded.") from error
    if not hasattr(tokenizer, "apply_chat_template"):
        raise Qwen35TokenCounterError("Qwen3.5 local tokenizer does not support chat templates.")
    return tokenizer


def _text_conversation(messages: tuple[GenerationChatMessage, ...]) -> list[dict[str, str]]:
    if not messages:
        raise Qwen35TokenCounterError("Qwen3.5 token counting requires at least one text message.")
    conversation: list[dict[str, str]] = []
    for message in messages:
        role = getattr(message, "role", None)
        content = getattr(message, "content", None)
        if role not in {"system", "user", "assistant"} or not isinstance(content, str):
            raise Qwen35TokenCounterError("Qwen3.5 token counting only supports text chat messages.")
        conversation.append({"role": role, "content": content})
    return conversation


def _count_with_template(component: _ChatTemplateApplier, conversation: list[dict[str, str]]) -> int:
    try:
        token_ids = component.apply_chat_template(
            conversation,
            tokenize=True,
            add_generation_prompt=True,
        )
    except Exception as error:
        raise Qwen35TokenCounterError("Qwen3.5 chat template tokenization failed.") from error
    return _token_count(token_ids)


def _token_count(token_ids: Any) -> int:
    if not isinstance(token_ids, Mapping):
        raise Qwen35TokenCounterError("Qwen3.5 chat template returned an invalid token sequence.")
    input_ids = token_ids.get("input_ids")
    if (
        isinstance(input_ids, (str, bytes, bytearray))
        or not isinstance(input_ids, Sequence)
        or not input_ids
        or any(
            isinstance(token_id, bool)
            or not isinstance(token_id, int)
            or token_id < 0
            for token_id in input_ids
        )
    ):
        raise Qwen35TokenCounterError("Qwen3.5 chat template returned an invalid token sequence.")
    return len(input_ids)


def _is_sha256(value: str) -> bool:
    return len(value) == 64 and all(character in "0123456789abcdef" for character in value)
