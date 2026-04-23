"""CLI entry point: python -m codexbridge --upstream https://<res>.openai.azure.com"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from urllib.parse import urlparse

import uvicorn

from .auth import TokenProvider
from .proxy import build_app


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="codexbridge",
        description="Header-sanitizer reverse proxy for Codex CLI -> Azure OpenAI with Entra auth.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8787, help="bind port (default 8787)")
    parser.add_argument(
        "--upstream",
        required=True,
        help="bare Azure OpenAI endpoint, e.g. https://your-resource.openai.azure.com",
    )
    parser.add_argument(
        "--scope",
        default=None,
        help="Entra token scope (default: CODEXBRIDGE_SCOPE env or https://cognitiveservices.azure.com/.default)",
    )
    parser.add_argument(
        "--insecure-upstream-for-tests",
        action="store_true",
        help="allow http:// upstream only when it resolves to 127.0.0.1 (test smoke only)",
    )
    return parser.parse_args(argv)


def _validate_upstream(raw: str, allow_insecure_localhost: bool) -> str:
    parsed = urlparse(raw)
    if parsed.scheme not in ("https", "http"):
        raise SystemExit(f"--upstream must be a URL, got: {raw!r}")
    if parsed.scheme == "http":
        if not allow_insecure_localhost:
            raise SystemExit("--upstream must be https:// (http allowed only with --insecure-upstream-for-tests)")
        if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise SystemExit("--insecure-upstream-for-tests only permits 127.0.0.1/localhost upstreams")
    if parsed.path.rstrip("/").endswith("/openai/v1"):
        raise SystemExit("--upstream must be the bare resource URL; drop the /openai/v1 suffix")
    return raw.rstrip("/")


def _validate_bind(host: str) -> None:
    if host in ("127.0.0.1", "localhost", "::1"):
        return
    if os.environ.get("CODEXBRIDGE_ALLOW_REMOTE_BIND") == "1":
        logging.getLogger("codexbridge").warning(
            "binding to non-loopback %s; CODEXBRIDGE_ALLOW_REMOTE_BIND is set", host
        )
        return
    raise SystemExit(
        f"refusing to bind {host}: loopback only unless CODEXBRIDGE_ALLOW_REMOTE_BIND=1"
    )


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    _validate_bind(args.host)
    upstream = _validate_upstream(args.upstream, args.insecure_upstream_for_tests)

    provider = TokenProvider(scope=args.scope)
    app = build_app(upstream, provider)

    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        access_log=False,
        log_config=None,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
