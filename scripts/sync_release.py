#!/usr/bin/env python3
"""正式版本镜像发布后，将版本与更新内容同步到 OneTap 管理端。"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path


def extract_changelog(changelog: str, version: str) -> str:
    pattern = re.compile(
        rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)",
        re.MULTILINE | re.DOTALL,
    )
    match = pattern.search(changelog)
    if match is None or not match.group(1).strip():
        raise ValueError(f"CHANGELOG.md 中找不到 {version} 的更新内容")
    return match.group(1).strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--release-url", required=True)
    parser.add_argument("--changelog", default="CHANGELOG.md")
    args = parser.parse_args()

    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", args.version):
        raise ValueError("只有正式稳定版本允许同步")
    token = os.environ.get("ONETAP_RELEASE_SYNC_TOKEN", "").strip()
    if not token:
        raise ValueError("未配置 ONETAP_RELEASE_SYNC_TOKEN")
    base_urls = [
        item.strip().rstrip("/")
        for item in os.environ.get("MANAGE_BASE_URL", "").split(",")
        if item.strip()
    ]
    if not base_urls:
        raise ValueError("未配置 MANAGE_BASE_URL")

    body = json.dumps(
        {
            "version": args.version,
            "channel": "stable",
            "image": args.image,
            "changelog": extract_changelog(
                Path(args.changelog).read_text(encoding="utf-8"), args.version
            ),
            "release_url": args.release_url,
            "is_published": True,
        },
        ensure_ascii=False,
    ).encode("utf-8")

    errors = []
    for base_url in base_urls:
        url = f"{base_url}/api/internal/onetap/releases/sync"
        request = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                if 200 <= response.status < 300:
                    print(f"已同步 OneTap {args.version} 更新信息到 {base_url}")
                    return 0
                errors.append(f"{base_url}: HTTP {response.status}")
        except (urllib.error.URLError, OSError) as exc:
            errors.append(f"{base_url}: {exc}")
    raise RuntimeError("所有管理端均同步失败：" + "；".join(errors))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        sys.exit(1)
