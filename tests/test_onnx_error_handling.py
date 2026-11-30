"""ONNX 模型加载与推理的错误处理测试（真实 onnxruntime，无 mock）。

覆盖：模型文件不存在、文件损坏、输入无法转换为数值、输入长度与模型不一致，
以及加载失败后换成合法文件可恢复。
"""

from __future__ import annotations

import pytest

pytest.importorskip("onnxruntime")
pytest.importorskip("onnx")
pytest.importorskip("numpy")

from edgelite.engine.edge_ai_inference import (  # noqa: E402
    AiInferenceEngine,
    OnnxModelWrapper,
    _generate_onnx_model,
)

MODEL_ID = "onnx-err"


def _wrapper(path) -> OnnxModelWrapper:
    return OnnxModelWrapper(
        model_id=MODEL_ID,
        model_name="err-model",
        model_version="v1",
        model_type="anomaly",
        is_preset=False,
        model_path=str(path),
        input_schema={"shape": [1, 10]},
        output_schema={"shape": [1]},
    )


def _engine_with(tmp_path, wrapper: OnnxModelWrapper) -> AiInferenceEngine:
    engine = AiInferenceEngine(models_dir=str(tmp_path), enabled=True)
    engine._loaded_models[wrapper.model_id] = wrapper
    return engine


def _valid_model_bytes() -> bytes:
    data = _generate_onnx_model("elg-anomaly-v1.onnx", [1, 10], [1])
    assert data, "onnx is installed, the preset generator must return bytes"
    return data


@pytest.mark.asyncio
async def test_missing_model_file_marks_error_and_infer_reports_unavailable(tmp_path):
    wrapper = _wrapper(tmp_path / "does-not-exist.onnx")
    await wrapper.load()

    assert wrapper.status == "error"
    assert wrapper.session is None

    result = await _engine_with(tmp_path, wrapper).infer(MODEL_ID, [0.0] * 10)
    assert result.status == "error"
    # 消息主干保持稳定（下游可能按前缀匹配），修复建议作为附加说明
    assert result.error_message.startswith(f"Model not available: {MODEL_ID}")
    assert "onnxruntime is installed" in result.error_message


@pytest.mark.asyncio
@pytest.mark.parametrize("content", [b"", b"this is not an onnx model"], ids=["empty", "garbage"])
async def test_corrupt_model_file_marks_error(tmp_path, content):
    path = tmp_path / "corrupt.onnx"
    path.write_bytes(content)
    wrapper = _wrapper(path)

    await wrapper.load()

    assert wrapper.status == "error"
    assert wrapper.session is None
    assert wrapper.loaded_at is None


@pytest.mark.asyncio
async def test_failed_load_recovers_once_a_valid_file_is_in_place(tmp_path):
    path = tmp_path / "model.onnx"
    wrapper = _wrapper(path)
    await wrapper.load()
    assert wrapper.status == "error"

    path.write_bytes(_valid_model_bytes())
    await wrapper.load()

    assert wrapper.status == "active"
    assert wrapper.session is not None


@pytest.mark.asyncio
async def test_non_numeric_input_returns_an_error_result_not_an_exception(tmp_path):
    path = tmp_path / "model.onnx"
    path.write_bytes(_valid_model_bytes())
    wrapper = _wrapper(path)
    await wrapper.load()
    engine = _engine_with(tmp_path, wrapper)

    result = await engine.infer(MODEL_ID, ["not-a-number"])  # type: ignore[list-item]

    assert result.status == "error"
    assert result.error_message
    assert result.output_data == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [3, 25], ids=["too-short", "too-long"])
async def test_input_length_mismatch_is_padded_or_truncated_not_rejected(tmp_path, size):
    path = tmp_path / "model.onnx"
    path.write_bytes(_valid_model_bytes())
    wrapper = _wrapper(path)
    await wrapper.load()
    engine = _engine_with(tmp_path, wrapper)

    result = await engine.infer(MODEL_ID, [0.5] * size)

    assert result.status == "success"
    assert "output_0" in result.output_data
