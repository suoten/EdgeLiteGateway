#!/bin/bash
# EdgeLite Gateway — 发布 Gitee 镜像
#
# 背景:
#   GitHub 与 Gitee 都以 README.md 作为仓库首页。
#   GitHub 默认英文: README.md = 英文, README.zh-CN.md = 中文
#   Gitee  默认中文: README.md = 中文, README.en.md   = 英文
#
# 本脚本以当前 HEAD 为基础，在临时 worktree 中完成读写转换后，
# 生成一个镜像提交并强制推送到 Gitee 的默认分支。
#
# 用法:
#   git remote add gitee git@gitee.com:suoten/EdgeLiteGateway.git   # 仅需一次
#   bash scripts/publish_gitee.sh
#
# 可选环境变量:
#   GITEE_REMOTE  远端名（默认 gitee）
#   GITEE_BRANCH  Gitee 分支（默认 master，与当前仓库一致）
#   GITEE_SRC     要镜像的源提交（默认 HEAD）
#
# 注意:
#   GitHub 是唯一事实来源，Gitee 上的提交会在下次发布时被覆盖，
#   请勿直接在 Gitee 仓库上修改代码或文档。

set -euo pipefail

REMOTE="${GITEE_REMOTE:-gitee}"
BRANCH="${GITEE_BRANCH:-master}"
SRC="${GITEE_SRC:-HEAD}"

ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"

if ! git remote get-url "$REMOTE" >/dev/null 2>&1; then
    echo "❌ 未找到 git 远端 '${REMOTE}'"
    echo "   请先执行: git remote add ${REMOTE} git@gitee.com:suoten/EdgeLiteGateway.git"
    exit 1
fi

if ! git cat-file -e "${SRC}:README.zh-CN.md" 2>/dev/null; then
    echo "❌ ${SRC} 中缺少 README.zh-CN.md（中文版是 Gitee 首页的来源）"
    exit 1
fi

if [ -n "$(git status --porcelain)" ]; then
    echo "⚠️  工作区有未提交的改动，这些改动不会包含在 Gitee 镜像中。"
fi

WORK="$(mktemp -d "${TMPDIR:-/tmp}/edgelite-gitee.XXXXXX")"
cleanup() {
    cd "$ROOT" 2>/dev/null || true
    git worktree remove --force "$WORK" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT

git worktree add --detach "$WORK" "$SRC" >/dev/null

# Gitee 首页: README.md 必须是中文; 英文版保留为 README.en.md
mv "$WORK/README.md" "$WORK/README.en.md"
mv "$WORK/README.zh-CN.md" "$WORK/README.md"

# 修正两个文件顶部的语言切换链接
sed -i.bak 's|](README\.zh-CN\.md)|](README.md)|' "$WORK/README.en.md"
sed -i.bak 's|\[English\](README\.md)|[English](README.en.md)|' "$WORK/README.md"
rm -f "$WORK/README.en.md.bak" "$WORK/README.md.bak"

cd "$WORK"
git add -A

if git diff --cached --quiet; then
    echo "✅ Gitee 镜像内容无变化，跳过发布。"
    exit 0
fi

git commit -q -m "docs: 发布 Gitee 镜像（README.md 使用中文版）"
SHA="$(git rev-parse --short HEAD)"

git push --force "$REMOTE" "HEAD:${BRANCH}"

echo "✅ 已发布到 ${REMOTE}/${BRANCH} (${SHA})"
echo "   Gitee 首页: README.md（中文）  英文版: README.en.md"
