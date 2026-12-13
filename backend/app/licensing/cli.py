"""离线 License 签发与校验 CLI。

示例：
    python -m app.licensing.cli issue --customer "星河科技" --days 365 --secret "my-secret"
    python -m app.licensing.cli verify --token "dp-lic-v1...." --secret "my-secret"
"""

from __future__ import annotations

import argparse
import json
import sys

from app.licensing.license import (
    DEFAULT_ENTERPRISE_FEATURES,
    LicenseError,
    issue_license,
    verify_license_token,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DataPilot 离线 License 签发与校验工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p_issue = sub.add_parser("issue", help="签发新的离线 License")
    p_issue.add_argument("--customer", required=True, help="客户名称")
    p_issue.add_argument("--secret", required=True, help="签名密钥（需与服务端 LICENSE_SIGNING_SECRET 一致）")
    p_issue.add_argument("--days", type=int, default=365, help="有效天数，默认 365")
    p_issue.add_argument("--edition", default="enterprise", help="版本标识，默认 enterprise")
    p_issue.add_argument("--max-datasources", type=int, default=20, help="允许的最大数据源数量")
    p_issue.add_argument("--max-users", type=int, default=200, help="允许的最大用户数量")
    p_issue.add_argument(
        "--features",
        default=",".join(DEFAULT_ENTERPRISE_FEATURES),
        help="允许的功能列表（逗号分隔）",
    )

    p_verify = sub.add_parser("verify", help="验证已有 License")
    p_verify.add_argument("--token", required=True, help="License 令牌字符串")
    p_verify.add_argument("--secret", required=True, help="签名密钥")

    args = parser.parse_args(argv)
    if args.command == "issue":
        features = tuple(f.strip() for f in args.features.split(",") if f.strip())
        token = issue_license(
            customer=args.customer,
            signing_secret=args.secret,
            days=args.days,
            edition=args.edition,
            max_datasources=args.max_datasources,
            max_users=args.max_users,
            features=features,
        )
        print(token)
        return 0

    try:
        info = verify_license_token(args.token, signing_secret=args.secret)
    except LicenseError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(info.to_public_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
