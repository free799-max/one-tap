---
name: release
description: 为 OneTap 发布正式版或预发布版：递增语义化版本、生成 CHANGELOG、打 v* 标签并推送，触发 GitLab CI 构建多架构镜像，正式版自动同步更新信息到管理端。用于「发布版本」「预发布」「RC」「打 tag」「升级版本号」「出镜像」「release」等场景。
argument-hint: "[major|minor|patch] [--prerelease <标识>] [--dry-run]"
---

# OneTap 版本发布

一句话：`scripts/release.sh --dry-run` 看版本号和发布说明 → 确认后 `scripts/release.sh` 完成提交、打标签、推送。只有推送 v* 标签才会触发 GitLab CI，分支推送不构建。

## 版本规则

| 提交内容 | 递增 | 示例 |
|---|---|---|
| `feat!:`、正文含 `BREAKING CHANGE` | major | v1.2.3 → v2.0.0 |
| `feat:` | minor | v1.2.3 → v1.3.0 |
| `fix:` / `perf:` / 其他 | patch | v1.2.3 → v1.2.4 |
| 仓库还没有任何 v* 标签 | 首次发布 | → v0.1.0 |

标签是唯一版本来源（`v主.次.修订` 或 `v主.次.修订-标识.N`），CHANGELOG 由脚本从提交信息生成，不要手改版本号。

用户说「小版本 / 小小版本」时指**只递增修订号**（patch），保持当前次版本不变：v0.15.0 → v0.15.1。此时用 `scripts/release.sh patch ...` 强制递增，不再按上表推断。

预发布规则：

- `scripts/release.sh minor --prerelease rc`：按 minor 计算下一个核心版本并生成 `v1.3.0-rc.1`。
- 最近标签是 `v1.3.0-rc.1` 时执行 `scripts/release.sh --prerelease rc`：生成 `v1.3.0-rc.2`，不重复递增核心版本。
- 最近标签是预发布版时执行 `scripts/release.sh`：将 `v1.3.0-rc.2` 转正为 `v1.3.0`。
- 预发布和转正的发布说明都汇总最近稳定版之后的改动；连续 RC 之间必须有新提交。
- 预发布镜像只使用完整标签（如 `v1.3.0-rc.1`），三个镜像仓库都不更新 `latest`。

## 流程

1. 看现状，确认要发布的改动：

```bash
git status --short
git tag --sort=-v:refname | head -3
LAST=$(git describe --tags --abbrev=0 2>/dev/null || true)
if [ -n "$LAST" ]; then git log --oneline "$LAST..HEAD"; else git log --oneline -20; fi
```

2. 预览发布计划（不写文件、不提交、不打标签）：

```bash
scripts/release.sh --dry-run
```

把生成的版本号和发布说明给用户看。需要强制递增级别时加 `major` / `minor` / `patch`：

```bash
scripts/release.sh minor --dry-run
scripts/release.sh minor --prerelease rc --dry-run
```

3. 发布（自动写 CHANGELOG、提交 `chore(release): <版本>`、打 annotated tag，并推送项目）：

```bash
# 正式版；最近标签为 RC 时直接转正
scripts/release.sh

# 第一个 RC
scripts/release.sh minor --prerelease rc

# 有新提交后发布下一个 RC
scripts/release.sh --prerelease rc
```

正式版额外更新 `latest`，并在镜像推送成功后自动把版本与本次 CHANGELOG 写入管理端「OneTap 更新」页面；预发布版只推送完整版本标签，不同步管理端。

正式发版前需确认：

- 管理端环境变量 `ONETAP_RELEASE_SYNC_TOKEN` 已配置。
- 主项目 GitLab CI/CD 同名变量与其一致，使用 masked 保存；若同时启用 protected，正式版本标签也必须是 protected。
- `MANAGE_BASE_URL` 指向可访问的管理端，多个地址会按顺序尝试。

脚本默认发布到两个远端：

- `origin`（GitHub，`https://github.com/free799-max/one-tap`）：逐条重放并保留分批提交说明，排除 `.gitlab-ci.yml`，同时推送指向对应 GitHub 发布提交的版本标签。
- `gitlab`：推送完整 `main` 与版本标签，标签触发 CI。

只推其中一个时用 `RELEASE_REMOTES="gitlab" scripts/release.sh` 或 `RELEASE_REMOTES="origin" scripts/release.sh`。

4. 验证：

```bash
git tag -n1 --sort=-v:refname | head -3
git ls-remote --tags gitlab | tail -5          # 标签已到 GitLab
git ls-remote gitlab refs/heads/main
git ls-remote origin refs/heads/main
```

流水线在 `https://git.cacty.top/nas/one-tap/-/pipelines`，只有 tag 流水线：`base-image` 先构建并推送
`linux/amd64,linux/arm64` 的 `harbor.cacty.top/library/onetap-base:latest`，`app-image` 再构建应用并推送
`harbor.cacty.top/library/onetap:<tag>`；正式版本同时打 `latest`，预发布版本只推 `<tag>`。腾讯云
`ccr.ccs.tencentyun.com/one-tap/one-tap` 与 Docker Hub `docker.io/free5104/one-tap` 使用相同标签规则。
正式版随后运行 `sync-release`，调用管理端 `POST /api/internal/onetap/releases/sync` 幂等写入版本、镜像、发布链接与更新内容；客户端可读取
`GET /api/public/onetap/releases/latest?channel=stable` 和历史版本接口。管理端「OneTap 更新」页面仍可人工修正或撤回。
Docker Hub 推送需要 GitLab CI/CD 变量
`DOCKERHUB_USERNAME` / `DOCKERHUB_PASSWORD`（可用 Access Token），或 Runner 宿主机已有
Docker Hub 登录状态；它是可选镜像源，网络不可达或未登录时流水线只告警跳过，
Harbor / 腾讯云 CCR 的 `<tag>` 与 `latest` 不受影响。
部署侧按标签升级：

```bash
APP_IMAGE=harbor.cacty.top/library/onetap:v1.2.3 docker compose pull app
APP_IMAGE=harbor.cacty.top/library/onetap:v1.2.3 docker compose up -d app
```

## 失败处理

- 推送失败（凭据缺失、网络问题）：提交和标签已经生成在本地，**不要重跑脚本**（会再进一个版本）。修好凭据后手动补推：

```bash
git push gitlab HEAD:main && git push gitlab vX.Y.Z
scripts/push-github.sh HEAD && git push origin origin/main:refs/tags/vX.Y.Z
```

- 需要交互输入 HTTPS 密码时：`GIT_TERMINAL_PROMPT=1 scripts/release.sh`。
- 镜像已推送但 `sync-release` 失败：修复管理端地址或 Token 后重试该 CI 任务；不要重跑发布脚本或重新打标签。
- 标签打错且**尚未推送**：`git tag -d vX.Y.Z && git reset --hard HEAD~1` 后重新发布。
- 标签已推送：不要删除或重打、不要 force push；发一个更高的修订版修正。

## 红线

- 工作区必须干净；脚本会拒绝脏工作区和非 `main` 分支。
- 版本号只增不减，不修改已推送的标签和历史。
- 不改 `CHANGELOG.md` 里已有版本的条目。
- 不读、不打印 `.env` 与任何密钥。
