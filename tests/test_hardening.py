"""Hardening tests for host live-sync, stdout budget, POSIX_FADV_DONTNEED, and path safety.

Written with Python stdlib unittest so it runs identically under pytest and `python3 -m unittest`
on both Windows and WSL/Linux.
"""

from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

APP_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from engine import (  # noqa: E402
    PAGE_CACHE_EVICT_MIN_BYTES,
    evict_page_cache,
    prune_stale_export_temps,
    validate_safe_export_dir,
    write_compiled_bundle,
)
from main import MAX_HOST_RESULT_BYTES, _fit_host_budget, _json_byte_len, invoke  # noqa: E402
from storage import StudioError, sanitize_text_for_log  # noqa: E402


HOST_APP_STATE_COLUMNS = [
    "id",
    "state_json",
    "state_revision",
    "updated_at_ns",
    "last_actor_kind",
    "last_actor_id",
    "last_actor_label",
    "last_tool",
]


def _make_temp_dir(prefix: str = "rws_harden_") -> tempfile.TemporaryDirectory[str]:
    base = os.environ.get("TEMP") or os.environ.get("TMP")
    if base and Path(base).is_dir():
        return tempfile.TemporaryDirectory(prefix=prefix, dir=base)
    return tempfile.TemporaryDirectory(prefix=prefix)


class TestHostAppStateSync(unittest.TestCase):
    def test_creates_host_compatible_8col_app_state_when_absent(self) -> None:
        with _make_temp_dir() as td:
            data_dir = Path(td) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            # Read-only call must NOT create or bump app_state
            res_read = invoke("site_list", {}, data_dir=data_dir)
            self.assertTrue(res_read["ok"])
            db_file = data_dir / "app.sqlite3"
            with closing(sqlite3.connect(str(db_file))) as con:
                tbl = con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_state'"
                ).fetchone()
                self.assertIsNone(tbl)

            # Mutating call creates exact 8-column host-compatible app_state
            res_mut = invoke(
                "page_save",
                {"action": "upsert", "slug": "pricing", "title": "Pricing — Agent Rocko Static Site"},
                data_dir=data_dir,
            )
            self.assertTrue(res_mut["ok"])

            with closing(sqlite3.connect(str(db_file))) as con:
                cols = [str(r[1]) for r in con.execute("PRAGMA table_info(app_state)").fetchall()]
                self.assertEqual(cols, HOST_APP_STATE_COLUMNS)
                row = con.execute(
                    "SELECT state_json, state_revision, updated_at_ns, last_actor_kind, last_actor_id, last_actor_label, last_tool FROM app_state WHERE id = 1"
                ).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row[0], "{}")
                self.assertGreaterEqual(int(row[1]), 2)
                self.assertGreater(int(row[2]), 0)
                self.assertEqual(row[3], "system")
                self.assertEqual(row[4], "host")
                self.assertEqual(row[5], "Host")
                self.assertEqual(row[6], "")

    def test_preserves_host_columns_and_bumps_on_mutations_and_exports_only(self) -> None:
        with _make_temp_dir() as td:
            data_dir = Path(td) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            self.assertTrue(invoke("site_list", {}, data_dir=data_dir)["ok"])

            db_file = data_dir / "app.sqlite3"
            initial_ns = 1_700_000_000_000_000_000
            with closing(sqlite3.connect(str(db_file))) as con:
                con.execute(
                    """
                    CREATE TABLE app_state (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        state_json TEXT NOT NULL,
                        state_revision INTEGER NOT NULL DEFAULT 1,
                        updated_at_ns INTEGER NOT NULL,
                        last_actor_kind TEXT NOT NULL DEFAULT 'system',
                        last_actor_id TEXT NOT NULL DEFAULT 'host',
                        last_actor_label TEXT NOT NULL DEFAULT 'Host',
                        last_tool TEXT NOT NULL DEFAULT ''
                    )
                    """
                )
                con.execute(
                    """
                    INSERT INTO app_state (
                        id, state_json, state_revision, updated_at_ns,
                        last_actor_kind, last_actor_id, last_actor_label, last_tool
                    ) VALUES (1, '{"canvas":"pinned"}', 42, ?, 'agent', 'master', 'Master Rocko', 'host.init')
                    """,
                    (initial_ns,),
                )
                con.commit()

            def read_host_row() -> tuple[str, int, int, str, str, str, str]:
                with closing(sqlite3.connect(str(db_file))) as c:
                    r = c.execute(
                        "SELECT state_json, state_revision, updated_at_ns, last_actor_kind, last_actor_id, last_actor_label, last_tool FROM app_state WHERE id = 1"
                    ).fetchone()
                    return (str(r[0]), int(r[1]), int(r[2]), str(r[3]), str(r[4]), str(r[5]), str(r[6]))

            # Read-only tools and UI-only session_state MUST NOT bump state_revision
            for tool_name, tool_args in (
                ("site_list", {}),
                ("site_get", {}),
                ("seo_audit", {}),
                ("accessibility_audit", {}),
                ("preflight", {}),
                ("asset_register", {"action": "list"}),
                ("component_library", {"action": "list"}),
                ("diff_snapshot", {"action": "list"}),
                ("diff_snapshot", {"action": "diff", "from_snapshot": "v1-initial-launch"}),
                ("export_static_site", {"dry_run": True}),
                ("session_state", {"action": "get"}),
                ("session_state", {"action": "update", "viewport_px": 768}),
                ("session_state", {"action": "clear_activity"}),
            ):
                resp = invoke(tool_name, tool_args, data_dir=data_dir)
                self.assertTrue(resp["ok"], f"{tool_name} failed: {resp}")
                row = read_host_row()
                self.assertEqual(row[1], 42, f"{tool_name} unexpectedly bumped state_revision")
                self.assertEqual(row[2], initial_ns)

            # Mutating and disk export tools MUST bump state_revision + updated_at_ns while preserving host columns
            expected_rev = 42
            for tool_name, tool_args in (
                ("page_save", {"action": "upsert", "slug": "features", "title": "Features — Agent Rocko Static Site"}),
                ("section_manage", {"action": "add", "page_slug": "features", "kind": "cta", "heading": "Start"}),
                ("tokens_save", {"theme_preset": "studio-sand"}),
                ("asset_register", {"action": "upsert", "path": "assets/badge.png", "alt": "Badge", "width": 64, "height": 64, "role": "icon"}),
                ("component_library", {"action": "apply", "page_slug": "features", "preset_id": "preset-cta-banner"}),
                ("diff_snapshot", {"action": "save", "name": "harden-v1"}),
                ("export_static_site", {"output_dir": "harden-dist", "dry_run": False}),
                ("site_create", {"title": "Hardening Second Site"}),
            ):
                resp = invoke(tool_name, tool_args, data_dir=data_dir)
                self.assertTrue(resp["ok"], f"{tool_name} failed: {resp}")
                expected_rev += 1
                row = read_host_row()
                self.assertEqual(row[0], '{"canvas":"pinned"}')
                self.assertEqual(row[1], expected_rev, f"{tool_name} did not bump state_revision")
                self.assertGreater(row[2], initial_ns)
                self.assertEqual(row[3], "agent")
                self.assertEqual(row[4], "master")
                self.assertEqual(row[5], "Master Rocko")
                self.assertEqual(row[6], "host.init")

    def test_custom_context_db_path_also_bumped_and_best_effort_errors_do_not_break_mutation(self) -> None:
        with _make_temp_dir() as td:
            data_dir = Path(td) / "studio_data"
            data_dir.mkdir(parents=True, exist_ok=True)
            custom_host_db = Path(td) / "host_meta" / "app.sqlite3"
            resp = invoke(
                "page_save",
                {"action": "upsert", "slug": "custom-host", "title": "Custom Host DB Page — Static Site"},
                context={"data_dir": str(data_dir), "db_path": str(custom_host_db)},
            )
            self.assertTrue(resp["ok"])
            self.assertTrue(custom_host_db.is_file())
            with closing(sqlite3.connect(str(custom_host_db))) as con:
                rev = int(con.execute("SELECT state_revision FROM app_state WHERE id = 1").fetchone()[0])
                self.assertEqual(rev, 2)

            # Best-effort: an invalid/unwritable host db_path (directory path) must not fail domain writes
            bad_db = Path(td) / "not_a_file"
            bad_db.mkdir()
            resp2 = invoke(
                "tokens_save",
                {"theme_preset": "terminal-moss"},
                context={"data_dir": str(data_dir), "db_path": str(bad_db)},
            )
            self.assertTrue(resp2["ok"])


class TestStdoutBudgetAndSanitization(unittest.TestCase):
    def test_worst_case_ascii_and_utf8_stdout_budget_under_36k(self) -> None:
        with _make_temp_dir() as td:
            data_dir = Path(td) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            # 32 items x 1000 4-byte emoji chars => ~128 KiB UTF-8, ~384 KiB ASCII (\uXXXX\uXXXX)
            emoji_items = [{"title": f"Item {i}", "description": "\U0001f984" * 1000} for i in range(32)]
            saved = invoke(
                "section_manage",
                {"action": "add", "page_slug": "index", "kind": "faq", "heading": "Emoji Stress", "items": emoji_items},
                data_dir=data_dir,
            )
            self.assertTrue(saved["ok"])
            self.assertLessEqual(
                len(json.dumps(saved, separators=(",", ":"), ensure_ascii=False).encode("utf-8")),
                MAX_HOST_RESULT_BYTES,
            )
            self.assertLessEqual(
                len(json.dumps(saved, separators=(",", ":"), ensure_ascii=True).encode("ascii")),
                MAX_HOST_RESULT_BYTES,
            )

            # Verify site_get full response AND every chunk stay <= 36 KiB under BOTH UTF-8 and ASCII
            got = invoke("site_get", {"site_id": "agent-rocko-launch"}, data_dir=data_dir)
            self.assertTrue(got["ok"])
            self.assertTrue(got.get("truncated"))
            self.assertLessEqual(_json_byte_len(got), MAX_HOST_RESULT_BYTES)

            offset = 0
            chunks: list[str] = []
            while True:
                part = invoke("site_get", {"site_id": "agent-rocko-launch", "chunk_offset": offset}, data_dir=data_dir)
                self.assertTrue(part["ok"], part)
                self.assertLessEqual(
                    len(json.dumps(part, separators=(",", ":"), ensure_ascii=False).encode("utf-8")),
                    MAX_HOST_RESULT_BYTES,
                )
                self.assertLessEqual(
                    len(json.dumps(part, separators=(",", ":"), ensure_ascii=True).encode("ascii")),
                    MAX_HOST_RESULT_BYTES,
                )
                chunks.append(part["chunk"])
                if not part["next_offset"]:
                    break
                self.assertGreater(part["next_offset"], offset)
                offset = part["next_offset"]
            rebuilt = json.loads("".join(chunks))
            self.assertEqual(rebuilt["pages"][0]["sections"][-1]["items"], emoji_items)

    def test_ansi_and_control_chars_stripped_from_error_responses(self) -> None:
        raw = "\x1b[31mERROR:\x1b[0m bad\x07\x00\x1b]0;title\x07 payload"
        cleaned = sanitize_text_for_log(raw)
        self.assertEqual(cleaned, "ERROR: bad payload")
        err_resp = StudioError("test.err", raw).to_response()
        self.assertEqual(err_resp["error"]["message"], "ERROR: bad payload")
        fitted = _fit_host_budget({"ok": False, "error": {"code": "x", "message": "\x1b[33m" + "\U0001f984" * 4000}}, max_bytes=2000)
        self.assertFalse(fitted["ok"])
        self.assertNotIn("\x1b", fitted["error"]["message"])
        self.assertLessEqual(_json_byte_len(fitted), 2000)


class TestPageCacheEvictionAndSecurityHardening(unittest.TestCase):
    def test_evict_page_cache_threshold_oserror_and_symlink_safety(self) -> None:
        with _make_temp_dir() as td:
            root = Path(td)
            small = root / "small.bin"
            small.write_bytes(b"a" * 1024)
            large = root / "large.bin"
            large.write_bytes(b"b" * PAGE_CACHE_EVICT_MIN_BYTES)

            calls: list[tuple[int, int, int, int]] = []

            def fake_fadvise(fd: int, offset: int, length: int, advice: int) -> None:
                calls.append((fd, offset, length, advice))

            with mock.patch.object(os, "posix_fadvise", fake_fadvise, create=True), \
                 mock.patch.object(os, "POSIX_FADV_DONTNEED", 4, create=True):
                # Below 4 MiB threshold -> skipped
                self.assertFalse(evict_page_cache(small))
                self.assertEqual(calls, [])

                # At/above 4 MiB path -> posix_fadvise invoked with POSIX_FADV_DONTNEED
                self.assertTrue(evict_page_cache(large))
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][1:], (0, 0, 4))

                # Open fd >= 4 MiB -> posix_fadvise invoked directly on fd
                with large.open("rb") as fh:
                    self.assertTrue(evict_page_cache(fh.fileno()))
                    self.assertEqual(len(calls), 2)
                    self.assertEqual(calls[1], (fh.fileno(), 0, 0, 4))

                # Symlink to large file -> never followed
                if os.name != "nt":
                    link = root / "link.bin"
                    link.symlink_to(large)
                    self.assertFalse(evict_page_cache(link))
                    self.assertEqual(len(calls), 2)

            # OSError from posix_fadvise is swallowed safely
            def failing_fadvise(_fd: int, _off: int, _len: int, _adv: int) -> None:
                raise OSError("EINVAL")

            with mock.patch.object(os, "posix_fadvise", failing_fadvise, create=True), \
                 mock.patch.object(os, "POSIX_FADV_DONTNEED", 4, create=True):
                self.assertFalse(evict_page_cache(large))

            # Missing posix_fadvise (Windows behavior) returns False cleanly
            with mock.patch.object(os, "posix_fadvise", None, create=True):
                self.assertFalse(evict_page_cache(large))

    def test_write_compiled_bundle_evicts_large_exports_and_prunes_stale_temps(self) -> None:
        with _make_temp_dir() as td:
            dest = Path(td) / "export_out"
            dest.mkdir(parents=True, exist_ok=True)
            stale_tmp = dest / ".rocko-stale123.tmp"
            stale_tmp.write_text("stale", encoding="utf-8")
            old_ts = time.time() - (25 * 3600)
            os.utime(stale_tmp, (old_ts, old_ts))

            fresh_tmp = dest / ".rocko-fresh456.tmp"
            fresh_tmp.write_text("fresh", encoding="utf-8")
            user_file = dest / "keep-me.txt"
            user_file.write_text("user-owned", encoding="utf-8")

            calls: list[tuple[int, int, int, int]] = []

            def fake_fadvise(fd: int, offset: int, length: int, advice: int) -> None:
                calls.append((fd, offset, length, advice))

            big_html = "<!doctype html><html><body>" + ("A" * PAGE_CACHE_EVICT_MIN_BYTES) + "</body></html>"
            with mock.patch.object(os, "posix_fadvise", fake_fadvise, create=True), \
                 mock.patch.object(os, "POSIX_FADV_DONTNEED", 4, create=True):
                manifest = write_compiled_bundle(
                    {"index.html": big_html, "styles.css": "body{margin:0}"},
                    dest,
                )
            self.assertEqual(len(manifest), 2)
            self.assertGreaterEqual(len(calls), 2)
            self.assertFalse(stale_tmp.exists())
            self.assertTrue(fresh_tmp.exists())
            self.assertTrue(user_file.exists())

            # Direct prune_stale_export_temps returns 0 when nothing is stale
            self.assertEqual(prune_stale_export_temps(dest), 0)

    def test_zero_os_kill_and_strict_c_drive_and_symlink_rejection(self) -> None:
        for py_file in sorted(SRC_DIR.glob("*.py")):
            source = py_file.read_text(encoding="utf-8")
            self.assertNotIn("os.kill(", source, f"Forbidden os.kill found in {py_file.name}")

        with _make_temp_dir() as td:
            data_dir = Path(td) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            for bad in (r"C:\out", "c:/out", "/mnt/c/out", "/mnt/C/nested", "../escape"):
                with self.assertRaises(StudioError):
                    validate_safe_export_dir(bad, data_dir=data_dir)

            # Symlink target rejection on POSIX (and junction on Windows)
            target = data_dir / "real_target"
            target.mkdir()
            exports = data_dir / "exports"
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(target), str(exports))
            else:
                exports.symlink_to(target, target_is_directory=True)
            try:
                with self.assertRaises(StudioError) as ctx:
                    validate_safe_export_dir("sub", data_dir=data_dir)
                self.assertEqual(ctx.exception.code, "export.symlink_blocked")
            finally:
                if os.name == "nt":
                    exports.rmdir()
                else:
                    exports.unlink()


if __name__ == "__main__":
    unittest.main()
