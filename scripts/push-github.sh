#!/usr/bin/env bash
# 将本地提交逐条重放到 GitHub，保留提交说明并排除 GitLab CI 配置。
# 每个 GitHub 提交记录对应的本地提交 SHA，供下次同步确定增量范围。
set -Eeuo pipefail

SOURCE_REF=${1:-HEAD}
REMOTE=${GITHUB_REMOTE:-origin}
BRANCH=${GITHUB_BRANCH:-main}
export GIT_TERMINAL_PROMPT=${GIT_TERMINAL_PROMPT:-0}

EXCLUDED=(.gitlab-ci.yml)
SOURCE_TRAILER="OneTap-Source-Commit"

die() {
  echo "错误：$*" >&2
  exit 1
}

[ "$#" -le 1 ] || die "用法：scripts/push-github.sh [提交]"
ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT_DIR"
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || die "当前目录不是 Git 仓库"
git remote get-url "$REMOTE" >/dev/null 2>&1 || die "远端不存在：$REMOTE"
SOURCE_SHA=$(git rev-parse -q --verify "$SOURCE_REF^{commit}") || die "提交不存在：$SOURCE_REF"

TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT
TMP_INDEX="$TMP_DIR/index"

sanitized_tree() {
  rm -f "$TMP_INDEX"
  GIT_INDEX_FILE="$TMP_INDEX" git read-tree "$1^{tree}"
  GIT_INDEX_FILE="$TMP_INDEX" git rm --cached --ignore-unmatch "${EXCLUDED[@]}" >/dev/null
  GIT_INDEX_FILE="$TMP_INDEX" git write-tree
}

REMOTE_HEAD=$(git ls-remote "$REMOTE" "refs/heads/$BRANCH" | cut -f1)
if [ -z "$REMOTE_HEAD" ]; then
  die "$REMOTE/$BRANCH 为空，无法自动确定分批同步起点"
fi
git fetch --quiet "$REMOTE" "$BRANCH" || die "无法拉取 $REMOTE/$BRANCH"
REMOTE_HEAD=$(git rev-parse FETCH_HEAD)
SOURCE_TREE=$(sanitized_tree "$SOURCE_SHA")
if [ "$(git rev-parse "$REMOTE_HEAD^{tree}")" = "$SOURCE_TREE" ]; then
  echo "源码没有变化，$REMOTE/$BRANCH 已是最新"
  exit 0
fi

REMOTE_BODY=$(git log -1 --format=%B "$REMOTE_HEAD")
SOURCE_BASE=$(printf '%s\n' "$REMOTE_BODY" | sed -n "s/^${SOURCE_TRAILER}: //p" | tail -1)
if [ -n "$SOURCE_BASE" ]; then
  git rev-parse -q --verify "$SOURCE_BASE^{commit}" >/dev/null || die "找不到远端记录的上游提交：$SOURCE_BASE"
else
  REMOTE_SUBJECT=$(git log -1 --format=%s "$REMOTE_HEAD")
  case "$REMOTE_SUBJECT" in
    "chore(release): v"*)
      VERSION=${REMOTE_SUBJECT#chore(release): }
      SOURCE_BASE=$(git rev-parse -q --verify "$VERSION^{commit}") \
        || die "远端版本 $VERSION 在本地不存在，无法确定同步起点"
      ;;
    "chore: sync OneTap source ("*)
      SHORT_SHA=${REMOTE_SUBJECT#chore: sync OneTap source (}
      SHORT_SHA=${SHORT_SHA%)}
      SOURCE_BASE=$(git rev-parse -q --verify "$SHORT_SHA^{commit}") \
        || die "找不到远端记录的上游提交：$SHORT_SHA"
      ;;
    *)
      die "无法从远端提交 '$REMOTE_SUBJECT' 确定同步起点"
      ;;
  esac
fi

git merge-base --is-ancestor "$SOURCE_BASE" "$SOURCE_SHA" \
  || die "远端同步起点不在 $SOURCE_REF 历史中，拒绝覆盖远端提交"

COMMITS="$TMP_DIR/commits"
git rev-list --reverse "$SOURCE_BASE..$SOURCE_SHA" > "$COMMITS"
[ -s "$COMMITS" ] || die "没有可同步的新提交"

PARENT=$REMOTE_HEAD
COUNT=0
while IFS= read -r COMMIT; do
  TREE=$(sanitized_tree "$COMMIT")
  MESSAGE="$TMP_DIR/message"
  git log -1 --format=%B "$COMMIT" > "$MESSAGE"
  printf '\n%s: %s\n' "$SOURCE_TRAILER" "$COMMIT" >> "$MESSAGE"

  AUTHOR_NAME=$(git show -s --format=%an "$COMMIT")
  AUTHOR_EMAIL=$(git show -s --format=%ae "$COMMIT")
  AUTHOR_DATE=$(git show -s --format=%aI "$COMMIT")
  COMMITTER_NAME=$(git show -s --format=%cn "$COMMIT")
  COMMITTER_EMAIL=$(git show -s --format=%ce "$COMMIT")
  COMMITTER_DATE=$(git show -s --format=%cI "$COMMIT")
  PARENT=$(
    GIT_AUTHOR_NAME="$AUTHOR_NAME" \
    GIT_AUTHOR_EMAIL="$AUTHOR_EMAIL" \
    GIT_AUTHOR_DATE="$AUTHOR_DATE" \
    GIT_COMMITTER_NAME="$COMMITTER_NAME" \
    GIT_COMMITTER_EMAIL="$COMMITTER_EMAIL" \
    GIT_COMMITTER_DATE="$COMMITTER_DATE" \
    git commit-tree "$TREE" -p "$PARENT" -F "$MESSAGE"
  )
  COUNT=$((COUNT + 1))
done < "$COMMITS"

git push "$REMOTE" "$PARENT:refs/heads/$BRANCH"
echo "已逐条推送 $COUNT 个提交到 $REMOTE/$BRANCH"
echo "已排除：${EXCLUDED[*]}"
