"""Entrypoint for the Rocko Web Studio Tier 2 Agent Rocko App backend."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
import copy
import json
import re
from pathlib import Path
import sys
from typing import Any

# Ensure sibling modules in src/ are importable when invoked as `python src/main.py`.
_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

try:
    from .storage import StudioError, sanitize_text_for_log
    from .tools import TOOL_HANDLERS, dispatch_tool
except ImportError:
    from storage import StudioError, sanitize_text_for_log
    from tools import TOOL_HANDLERS, dispatch_tool

MAX_HOST_RESULT_BYTES = 36_000
MAX_STDIN_BYTES = 4 * 1024 * 1024


def _json_byte_len(payload: Any) -> int:
    """Return worst-case serialized byte length across UTF-8 and ASCII JSON encoders."""
    utf8_len = len(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    ascii_len = len(json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("ascii"))
    return max(utf8_len, ascii_len)


def _fit_host_budget(result: dict[str, Any], max_bytes: int = MAX_HOST_RESULT_BYTES) -> dict[str, Any]:
    """Drop whole list entries, never shorten editable strings or hide truncation."""
    if not result.get("ok") and isinstance(result.get("error"), dict):
        cleaned = sanitize_text_for_log(result["error"].get("message", ""))
        if cleaned != result["error"].get("message", ""):
            result = copy.deepcopy(result)
            result["error"]["message"] = cleaned
    if _json_byte_len(result) <= max_bytes:
        return result
    out = copy.deepcopy(result)
    if not out.get("ok"):
        msg = sanitize_text_for_log(out["error"].get("message", ""))[:512]
        out["error"]["message"] = msg
        while msg and _json_byte_len(out) > max_bytes:
            msg = msg[: max(0, len(msg) // 2)]
            out["error"]["message"] = msg
        return out

    out["truncated"] = True
    if "previews" in out:
        out["previews"] = []
    if _json_byte_len(out) <= max_bytes:
        return out
    # Only trim lists of records or items. Preserve revision, counts and diff summary.
    lists = [v for v in out.values() if isinstance(v, list)]
    lists.extend(v for v in out.get("diff", {}).values() if isinstance(v, list))
    for key in ("section", "applied_section"):
        if key in out and isinstance(out[key], dict) and isinstance(out[key].get("items"), list):
            lists.append(out[key]["items"])
    for records in sorted(lists, key=_json_byte_len, reverse=True):
        while records and _json_byte_len(out) > max_bytes:
            records.pop()
        if _json_byte_len(out) <= max_bytes:
            return out
    return StudioError("response.too_large", "Response exceeds the sync budget.").to_response()


def handle_tool(
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    data_dir: str | Path | None = None,
    host_db_path: str | Path | None = None,
    default_actor: str | None = None,
    read_only: bool = False,
) -> dict[str, Any]:
    """Invoke a Rocko Web Studio tool directly in-process."""
    return dispatch_tool(
        tool_name,
        arguments,
        data_dir=data_dir,
        host_db_path=host_db_path,
        default_actor=default_actor,
        read_only=read_only,
    )


def invoke(
    tool: str,
    arguments: dict[str, Any] | None = None,
    context: Mapping[str, Any] | None = None,
    *,
    data_dir: str | Path | None = None,
    default_actor: str | None = None,
) -> dict[str, Any]:
    """Agent Rocko Tier 2 entrypoint: invoke(tool, arguments, context)."""
    eff_data_dir = data_dir
    eff_host_db_path: Path | None = None
    eff_actor = default_actor
    read_only = False

    if isinstance(context, Mapping):
        ctx_db = context.get("db_path")
        if isinstance(ctx_db, (str, Path)) and str(ctx_db).strip():
            eff_host_db_path = Path(str(ctx_db))
        if eff_data_dir is None:
            ctx_dir = context.get("data_dir")
            if isinstance(ctx_dir, (str, Path)) and str(ctx_dir).strip():
                eff_data_dir = Path(str(ctx_dir))
            elif eff_host_db_path is not None:
                eff_data_dir = eff_host_db_path.parent
        read_only = bool(context.get("read_only"))
        if eff_actor is None:
            ctx_actor = context.get("actor")
            if isinstance(ctx_actor, str) and ctx_actor.strip():
                eff_actor = ctx_actor.strip()
            elif isinstance(ctx_actor, Mapping):
                eff_actor = (
                    str(ctx_actor.get("id") or ctx_actor.get("label") or "").strip() or None
                )

    result = handle_tool(
        tool,
        arguments,
        data_dir=eff_data_dir,
        host_db_path=eff_host_db_path,
        default_actor=eff_actor,
        read_only=read_only,
    )
    return _fit_host_budget(result)


def _handle_envelope(envelope: Any, default_data_dir: str | None = None) -> dict[str, Any]:
    if not isinstance(envelope, dict):
        return StudioError("request.invalid", "Request payload must be a JSON object.", status=400).to_response()

    tool_name = envelope.get("tool") or envelope.get("name") or ""
    if "arguments" in envelope:
        tool_args = envelope.get("arguments")
    elif "input" in envelope:
        tool_args = envelope.get("input")
    elif "args" in envelope:
        tool_args = envelope.get("args")
    else:
        tool_args = {}

    data_dir = default_data_dir if default_data_dir is not None else envelope.get("data_dir")
    host_db_path = envelope.get("db_path") if isinstance(envelope.get("db_path"), (str, Path)) else None
    actor = envelope.get("actor") if isinstance(envelope.get("actor"), str) else None
    request_id = envelope.get("request_id")
    if "request_id" in envelope and (not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", request_id)):
        return StudioError("request.invalid", "Invalid bridge request_id.").to_response()
    budget = MAX_HOST_RESULT_BYTES - 1  # final UTF-8 newline
    if request_id:
        budget -= _json_byte_len({"request_id": request_id, "result": None}) - 4
    result = _fit_host_budget(
        handle_tool(
            str(tool_name),
            tool_args,
            data_dir=data_dir,
            host_db_path=host_db_path,
            default_actor=actor,
            read_only=bool(envelope.get("read_only")),
        ),
        budget,
    )
    if request_id:
        return {"request_id": envelope["request_id"], "result": result}
    return result


def main(argv: list[str] | None = None) -> int:
    """CLI / JSON stdio entrypoint for Agent Rocko Tier 2 runtime."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description="Rocko Web Studio backend entrypoint")
    parser.add_argument("--tool", help="Tool name to invoke")
    parser.add_argument("--arguments", help="JSON object string of tool arguments")
    parser.add_argument("--data-dir", help="Override app data directory")
    parser.add_argument("--list-tools", action="store_true", help="Print supported tool names as JSON")
    parsed = parser.parse_args(argv)

    if parsed.list_tools:
        print(json.dumps({"ok": True, "tools": sorted(TOOL_HANDLERS.keys())}, separators=(",", ":")))
        return 0

    if parsed.tool:
        raw_args = parsed.arguments or "{}"
        try:
            args_obj = json.loads(raw_args)
        except (ValueError, RecursionError) as exc:
            resp = StudioError("request.invalid_json", f"Invalid --arguments JSON: {exc}", status=400).to_response()
            print(json.dumps(resp, separators=(",", ":")))
            return 0
        resp = _fit_host_budget(handle_tool(parsed.tool, args_obj, data_dir=parsed.data_dir), MAX_HOST_RESULT_BYTES - 1)
        print(json.dumps(resp, separators=(",", ":"), ensure_ascii=False))
        return 0

    raw_stdin = sys.stdin.buffer.read(MAX_STDIN_BYTES + 1)
    if len(raw_stdin) > MAX_STDIN_BYTES:
        resp = StudioError(
            "request.too_large",
            f"Stdin payload exceeds {MAX_STDIN_BYTES} byte limit.",
            status=413,
        ).to_response()
        print(json.dumps(resp, separators=(",", ":")))
        return 0

    try:
        stripped = raw_stdin.decode("utf-8").strip()
    except UnicodeDecodeError:
        print(json.dumps(StudioError("request.invalid_json", "Expected UTF-8 input.").to_response()))
        return 0
    if not stripped:
        resp = StudioError("request.empty", "No request JSON supplied on stdin.", status=400).to_response()
        print(json.dumps(resp, separators=(",", ":")))
        return 0

    try:
        payload = json.loads(stripped)
        print(json.dumps(_handle_envelope(payload, default_data_dir=parsed.data_dir), separators=(",", ":"), ensure_ascii=False))
        return 0
    except (ValueError, RecursionError):
        pass

    for line in stripped.split("\n"):
        item = line.strip()
        if not item:
            continue
        try:
            payload = json.loads(item)
            resp = _handle_envelope(payload, default_data_dir=parsed.data_dir)
        except (ValueError, RecursionError) as exc:
            resp = StudioError("request.invalid_json", f"Invalid JSON line: {exc}", status=400).to_response()
        print(json.dumps(resp, separators=(",", ":"), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
