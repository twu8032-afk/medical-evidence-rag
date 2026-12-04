"""Tests for the offline Qwen3.5 tokenizer boundary without any network access."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import sys
from types import ModuleType

import pytest

from app.answering.generation_orchestrator import GenerationChatMessage
from app.answering.qwen35_token_counter import (
    QWEN35_GENERATION_MODEL,
    QWEN35_GENERATION_REVISION,
    QWEN35_TRANSFORMERS_VERSION,
    REQUIRED_QWEN35_TOKENIZER_ARTIFACTS,
    Qwen35GenerationTokenCounter,
    Qwen35TokenCounterError,
)


SYNTHETIC_TEMPLATE = "{% for message in messages %}{{ message['content'] }}{% endfor %}"
_DEFAULT_TEMPLATE_RESULT = object()
OFFICIAL_QWEN35_ARTIFACT_FILENAMES = frozenset(
    {
        "chat_template.jinja",
        "config.json",
        "merges.txt",
        "preprocessor_config.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "video_preprocessor_config.json",
        "vocab.json",
    }
)


class _TemplateComponent:
    def __init__(
        self,
        template: str,
        *,
        token_count: int = 3,
        template_result: object = _DEFAULT_TEMPLATE_RESULT,
    ) -> None:
        self.chat_template = template
        self.token_count = token_count
        self.template_result = template_result
        self.calls: list[dict[str, object]] = []

    def apply_chat_template(self, conversation, *, tokenize, add_generation_prompt):
        self.calls.append(
            {
                "conversation": conversation,
                "tokenize": tokenize,
                "add_generation_prompt": add_generation_prompt,
            }
        )
        if self.template_result is not _DEFAULT_TEMPLATE_RESULT:
            return self.template_result
        return {
            "input_ids": list(range(self.token_count)),
            "attention_mask": [1] * self.token_count,
        }


def _artifact_bundle(tmp_path: Path) -> Path:
    for name in REQUIRED_QWEN35_TOKENIZER_ARTIFACTS:
        content = b"tokenizer-artifact"
        if name == "chat_template.jinja":
            content = SYNTHETIC_TEMPLATE.encode()
        elif name == "tokenizer_config.json":
            content = json.dumps({"chat_template": SYNTHETIC_TEMPLATE}).encode()
        (tmp_path / name).write_bytes(content)
    manifest = {
        "model": QWEN35_GENERATION_MODEL,
        "revision": QWEN35_GENERATION_REVISION,
        "transformers_version": QWEN35_TRANSFORMERS_VERSION,
        "files": {
            name: sha256((tmp_path / name).read_bytes()).hexdigest()
            for name in REQUIRED_QWEN35_TOKENIZER_ARTIFACTS
        },
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return tmp_path


def test_requires_the_exact_official_pinned_artifact_filename_set():
    assert REQUIRED_QWEN35_TOKENIZER_ARTIFACTS == OFFICIAL_QWEN35_ARTIFACT_FILENAMES


def _install_transformers_tokenizer_double(monkeypatch, tokenizer) -> list[tuple[str, dict[str, object]]]:
    calls: list[tuple[str, dict[str, object]]] = []
    module = ModuleType("transformers")
    module.__version__ = QWEN35_TRANSFORMERS_VERSION

    class AutoTokenizer:
        @staticmethod
        def from_pretrained(path, **kwargs):
            calls.append((path, kwargs))
            return tokenizer

    module.AutoTokenizer = AutoTokenizer
    monkeypatch.setitem(sys.modules, "transformers", module)
    return calls


def _counter(monkeypatch, tmp_path, *, tokenizer_count=3, tokenizer_result=_DEFAULT_TEMPLATE_RESULT):
    tokenizer = _TemplateComponent(
        SYNTHETIC_TEMPLATE,
        token_count=tokenizer_count,
        template_result=tokenizer_result,
    )
    calls = _install_transformers_tokenizer_double(monkeypatch, tokenizer)
    return Qwen35GenerationTokenCounter(_artifact_bundle(tmp_path)), tokenizer, calls


def test_counts_complete_messages_with_pinned_template_and_generation_prompt(monkeypatch, tmp_path):
    counter, tokenizer, loader_calls = _counter(monkeypatch, tmp_path, tokenizer_count=8000)
    messages = (
        GenerationChatMessage(role="system", content="Return JSON."),
        GenerationChatMessage(role="user", content="Evidence remains intact."),
    )

    assert counter.count_messages(model=QWEN35_GENERATION_MODEL, messages=messages) == 8000
    expected = [
        {"role": "system", "content": "Return JSON."},
        {"role": "user", "content": "Evidence remains intact."},
    ]
    assert tokenizer.calls == [
        {
            "conversation": expected,
            "tokenize": True,
            "add_generation_prompt": True,
        }
    ]
    assert len(loader_calls) == 1
    for path, kwargs in loader_calls:
        assert Path(path) == tmp_path.resolve()
        assert kwargs == {"local_files_only": True, "trust_remote_code": False}


@pytest.mark.parametrize("count", [8000, 8001])
def test_preserves_exact_token_counter_boundaries(monkeypatch, tmp_path, count):
    counter, _, _ = _counter(monkeypatch, tmp_path, tokenizer_count=count)

    assert counter.count_messages(
        model=QWEN35_GENERATION_MODEL,
        messages=(GenerationChatMessage(role="user", content="Complete evidence."),),
    ) == count


@pytest.mark.parametrize(
    "template_result",
    [
        None,
        [],
        {},
        {"input_ids": []},
        {"input_ids": "not-token-ids"},
        {"input_ids": [[1, 2]]},
        {"input_ids": [1, "2"]},
        {"input_ids": [1, True]},
        {"input_ids": [1, -1]},
    ],
)
def test_rejects_missing_or_invalid_batch_encoding_input_ids(monkeypatch, tmp_path, template_result):
    counter, _, _ = _counter(monkeypatch, tmp_path, tokenizer_result=template_result)

    with pytest.raises(Qwen35TokenCounterError, match="invalid token sequence"):
        counter.count_messages(
            model=QWEN35_GENERATION_MODEL,
            messages=(GenerationChatMessage(role="user", content="Complete evidence."),),
        )


def test_rejects_another_model_before_calling_the_template(monkeypatch, tmp_path):
    counter, tokenizer, _ = _counter(monkeypatch, tmp_path)

    with pytest.raises(Qwen35TokenCounterError, match="does not support"):
        counter.count_messages(
            model="other-model",
            messages=(GenerationChatMessage(role="user", content="text"),),
        )

    assert not tokenizer.calls


def test_rejects_non_text_or_multimodal_content_before_calling_the_template(monkeypatch, tmp_path):
    counter, tokenizer, _ = _counter(monkeypatch, tmp_path)

    with pytest.raises(Qwen35TokenCounterError, match="only supports text"):
        counter.count_messages(
            model=QWEN35_GENERATION_MODEL,
            messages=(object.__new__(GenerationChatMessage),),
        )

    message = GenerationChatMessage(role="user", content="placeholder")
    object.__setattr__(message, "content", [{"type": "image", "image_url": "not-supported"}])
    with pytest.raises(Qwen35TokenCounterError, match="only supports text"):
        counter.count_messages(model=QWEN35_GENERATION_MODEL, messages=(message,))

    assert not tokenizer.calls


def test_rejects_missing_artifacts_before_loading_transformers(monkeypatch, tmp_path):
    artifact_dir = _artifact_bundle(tmp_path)
    (artifact_dir / "tokenizer.json").unlink()
    loader_calls = _install_transformers_tokenizer_double(monkeypatch, _TemplateComponent(SYNTHETIC_TEMPLATE))

    with pytest.raises(Qwen35TokenCounterError, match="artifacts are unavailable"):
        Qwen35GenerationTokenCounter(artifact_dir)

    assert not loader_calls


@pytest.mark.parametrize("unexpected_filename", ["processor_config.json", "unexpected.json"])
def test_rejects_manifest_with_missing_or_unknown_artifact_entries(monkeypatch, tmp_path, unexpected_filename):
    artifact_dir = _artifact_bundle(tmp_path)
    manifest_path = artifact_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"].pop("preprocessor_config.json")
    manifest["files"][unexpected_filename] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    loader_calls = _install_transformers_tokenizer_double(monkeypatch, _TemplateComponent(SYNTHETIC_TEMPLATE))

    with pytest.raises(Qwen35TokenCounterError, match="identity is not approved"):
        Qwen35GenerationTokenCounter(artifact_dir)

    assert not loader_calls


def test_rejects_tampered_artifacts_before_loading_transformers(monkeypatch, tmp_path):
    artifact_dir = _artifact_bundle(tmp_path)
    (artifact_dir / "tokenizer.json").write_text("tampered", encoding="utf-8")
    loader_calls = _install_transformers_tokenizer_double(monkeypatch, _TemplateComponent(SYNTHETIC_TEMPLATE))

    with pytest.raises(Qwen35TokenCounterError, match="integrity"):
        Qwen35GenerationTokenCounter(artifact_dir)

    assert not loader_calls


def test_local_loader_failure_fails_closed(monkeypatch, tmp_path):
    module = ModuleType("transformers")
    module.__version__ = QWEN35_TRANSFORMERS_VERSION

    class AutoTokenizer:
        @staticmethod
        def from_pretrained(path, **kwargs):
            assert kwargs == {"local_files_only": True, "trust_remote_code": False}
            raise OSError("local artifact cannot load")

    module.AutoTokenizer = AutoTokenizer
    monkeypatch.setitem(sys.modules, "transformers", module)

    with pytest.raises(Qwen35TokenCounterError, match="could not be loaded"):
        Qwen35GenerationTokenCounter(_artifact_bundle(tmp_path))

def test_dependency_version_mismatch_fails_closed(monkeypatch, tmp_path):
    module = ModuleType("transformers")
    module.__version__ = "unapproved"
    module.AutoTokenizer = object
    monkeypatch.setitem(sys.modules, "transformers", module)

    with pytest.raises(Qwen35TokenCounterError, match="version"):
        Qwen35GenerationTokenCounter(_artifact_bundle(tmp_path))
