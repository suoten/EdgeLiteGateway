"""预置模型骨架生成器（AI-01 诚实性说明）

⚠️ 本脚本生成的"预置模型"是 **未校准的骨架/基线模板**（Identity 直通图），
不含任何有物理或统计意义的权重。它们仅用于:
  1. 让推理管线在无模型文件时也能加载运行（功能联调用）；
  2. 作为现场自学习模块（anomaly_self_learner，本质是 Z-score/EWMA 统计基线）
     的挂载载体。

在完成足够现场样本训练之前，这些模型的推理输出 **不得** 用于关键告警联动。
如需可用的预训练模型，请使用真实样本训练并验证过的权重文件。
"""

from __future__ import annotations

import sys
from pathlib import Path

try:
    import numpy as np
    import onnx
    from onnx import TensorProto, helper, numpy_helper
except ImportError:
    print("onnx/numpy库未安装，跳过模型生成。请运行: pip install onnx numpy")
    sys.exit(0)


def _make_identity_model(name: str, version: str) -> bytes:
    X = helper.make_tensor_value_info("input", TensorProto.FLOAT, [1])
    Y = helper.make_tensor_value_info("output", TensorProto.FLOAT, [1])
    identity_node = helper.make_node("Identity", inputs=["input"], outputs=["output"])
    graph = helper.make_graph([identity_node], f"{name}_graph", [X], [Y])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 7
    model.model_version = 1
    model.doc_string = f"{name} v{version}"
    onnx.checker.check_model(model)
    return model.SerializeToString()


def main() -> None:
    out_dir = Path(__file__).parent
    presets = [
        ("elg-anomaly-v1", "1.0.0", "anomaly detection"),
        ("elg-trend-v1", "1.0.0", "trend prediction"),
        ("elg-threshold-v1", "1.0.0", "dynamic threshold"),
    ]
    for filename, version, _desc in presets:
        data = _make_identity_model(filename, version)
        path = out_dir / f"{filename}.onnx"
        path.write_bytes(data)
        print(f"生成: {path} ({len(data)} bytes)")


if __name__ == "__main__":
    main()
