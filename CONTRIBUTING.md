# 贡献指南

感谢你对 EdgeLiteGateway 的关注！欢迎提交 Issue 和 Pull Request。

## 开发环境

```bash
# 1. Fork 并克隆
git clone https://github.com/<your-username>/EdgeLiteGateway.git
cd EdgeLiteGateway

# 2. 后端环境
python -m venv venv
source venv/bin/activate
pip install -e ".[dev]"

# 3. 前端环境
cd web && npm install && cd ..

# 4. 启动开发服务
python -m edgelite --reload   # 后端
cd web && npm run dev          # 前端
```

## 代码规范

### Python 后端

- **格式化 & Lint**：Ruff
  ```bash
  ruff check src/ tests/
  ruff format src/ tests/
  ```
- **类型注解**：Python 3.11+ 风格（`list[str]`、`dict[str, Any]`）
- **异步**：全部 `async/await`，禁止同步阻塞
- **日志**：`logging.getLogger(__name__)`，不使用 `print()`
- **导入**：`from __future__ import annotations` 置顶

### Vue 前端

- **组件**：`<script setup lang="ts">` + SFC
- **状态**：Pinia stores
- **样式**：Scoped CSS + Naive UI 主题变量
- **Lint**：ESLint + Prettier
  ```bash
  cd web && npm run lint
  ```

## 提交规范

使用 [Conventional Commits](https://www.conventionalcommits.org/)：

```
<type>(<scope>): <subject>
```

| type | 说明 |
|------|------|
| feat | 新功能 |
| fix | 修复 Bug |
| docs | 文档变更 |
| style | 代码格式（不影响逻辑） |
| refactor | 重构 |
| perf | 性能优化 |
| test | 测试 |
| chore | 构建/工具 |

| scope | 说明 |
|-------|------|
| driver | 协议驱动 |
| engine | 核心引擎 |
| api | API 路由 |
| ui | 前端界面 |
| config | 配置 |
| storage | 存储层 |
| security | 安全 |
| notify | 通知 |

## 分支策略

- `main`：稳定版本
- `dev`：开发分支
- `feat/<name>`：功能分支
- `fix/<name>`：修复分支

## 文档语言与双平台发布

GitHub 与 Gitee 都以 `README.md` 作为仓库首页，因此两个平台的默认语言无法用同一份文件同时满足：

| 文件 | 平台 | 说明 |
|------|------|------|
| `README.md` | GitHub | 英文（GitHub 首页默认显示英文） |
| `README.zh-CN.md` | GitHub | 中文 |
| `README.md`（Gitee 镜像） | Gitee | 中文（由脚本生成，Gitee 首页默认显示中文） |
| `README.en.md`（Gitee 镜像） | Gitee | 英文（由脚本生成） |

- **GitHub 是唯一事实来源**：日常只需维护 `README.md`（英文）与 `README.zh-CN.md`（中文），两者顶部的语言切换链接保持 `README.md ↔ README.zh-CN.md`。
- **Gitee 镜像**：发布到 Gitee 时运行 `scripts/publish_gitee.sh`，脚本会在临时 worktree 中把 `README.zh-CN.md` 重命名为 `README.md`、把英文版发布为 `README.en.md`，再强制推送到 Gitee 的默认分支。Gitee 上的改动会被下次发布会覆盖，请不要直接在 Gitee 上修改。

```bash
# 一次性配置
git remote add gitee git@gitee.com:suoten/EdgeLiteGateway.git

# 每次需要同步时（基于当前 HEAD 生成 Gitee 快照）
scripts/publish_gitee.sh
```

## PR 流程

1. 从 `dev` 创建功能分支：`git checkout -b feat/my-feature dev`
2. 开发并提交（遵循提交规范）
3. 确保测试通过：`pytest tests/ -v`
4. 确保代码检查通过：`ruff check src/`
5. 推送分支：`git push origin feat/my-feature`
6. 创建 Pull Request 到 `dev` 分支

### PR 检查清单

- [ ] 代码通过 Ruff 检查（`ruff check src/`）
- [ ] 代码通过格式化（`ruff format --check src/`）
- [ ] 测试通过（`pytest tests/ -v`）
- [ ] 新功能有对应测试
- [ ] 提交信息遵循 Conventional Commits
- [ ] 无硬编码密钥或敏感信息
- [ ] 文档已更新（如涉及 API 变更）

## 驱动开发

### 创建新协议驱动

1. 在 `src/edgelite/drivers/` 创建驱动文件，继承 `DriverPlugin`
2. 实现必要方法：`start()`, `stop()`, `read_points()`, `write_point()`
3. 可选实现：`discover_devices()`, `on_data()`
4. 在 `registry.py` 中注册驱动
5. 编写测试（`tests/`）
6. 更新文档

### DriverPlugin 接口

```python
class DriverPlugin(ABC):
    plugin_name: str           # 驱动标识
    plugin_version: str        # 版本号
    supported_protocols: list  # 支持的协议列表

    async def start(self, config: dict) -> None
    async def stop(self) -> None
    async def read_points(self, device_id: str, points: list[str]) -> dict[str, Any]
    async def write_point(self, device_id: str, point: str, value: Any) -> bool
    async def discover_devices(self, config: dict) -> list[dict]  # 可选
    def on_data(self, callback: Callable) -> None                  # 可选
    @property
    def is_running(self) -> bool
```

### 驱动测试模板

```python
import pytest
from edgelite.drivers.my_driver import MyDriver

@pytest.fixture
def driver():
    return MyDriver()

@pytest.mark.asyncio
async def test_lifecycle(driver):
    await driver.start({"host": "localhost", "port": 9000})
    assert driver.is_running
    await driver.stop()
    assert not driver.is_running

@pytest.mark.asyncio
async def test_read_points(driver):
    await driver.start({"host": "localhost", "port": 9000})
    result = await driver.read_points("dev-001", ["point1"])
    assert isinstance(result, dict)
    await driver.stop()
```

## Cython 加速模块

如需修改 Cython 加速模块：

1. 修改 `.pyx` 文件
2. 同步修改 `_py.py` 纯 Python 回退
3. 编译测试：`pip install cython && python setup.py build_ext --inplace`
4. 确保纯 Python 回退也能正常工作

## Issue 模板

提交 Issue 时请包含：

- **Bug 报告**：环境信息、复现步骤、期望行为、实际行为、日志
- **功能请求**：使用场景、期望行为、替代方案

## 许可证

贡献的代码遵循 GPL-3.0 许可证。

## AI 编码代理贡献规范

欢迎 AI 编码代理（Claude Code、Copilot 等）贡献代码，但为保障社区质量，请在 PR 中遵循以下实践（社区已有 PR 采用了这些做法并顺利合入）：

1. **如实披露**：在 PR 描述中注明由哪个 AI 代理编写、运行在哪个账号下。
2. **变异验证**：证明测试有杀伤力——临时破坏被测的生产代码分支，确认新测试确实失败，还原后恢复通过。只"跑绿"不能证明测试覆盖了目标行为。
3. **核对 issue 与现实**：issue 描述的模块路径/行为可能与代码现状不一致，以代码为准并在 PR 中说明差异，不要静默改行为去"迎合" issue。
4. **不改生产代码的测试 PR**：明确声明"仅测试"，并逐条说明每个断言与现有实现的对应关系。
5. **依赖缺失处理**：重依赖（onnxruntime、opencv 等）用 `pytest.importorskip` 处理，避免 CI 环境差异导致假失败。
