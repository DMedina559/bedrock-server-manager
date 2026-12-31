"""Drag-and-drop extraction test for bounded log pagination and raw line search."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored

LOGS_READER_FILES = ("logs/reader.py",)


def test_logs_reader_runs_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=LOGS_READER_FILES,
        script="""
        import asyncio

        from vendored_app.logs.reader import read_byte_page, search_raw_log_lines

        async def main() -> None:
            log_file = TMP_DIR / "app.log"
            lines = [f"line-{i:03d} status={'ERROR' if i % 10 == 0 else 'OK'}" for i in range(60)]
            full_text = "\\n".join(lines) + "\\n"
            log_file.write_text(full_text, encoding="utf-8", newline="\\n")

            # Paginate backwards in small chunks and reconstruct the full file.
            chunks: list[str] = []
            before = None
            file_id = None
            while True:
                page = await read_byte_page(
                    log_file,
                    before=before,
                    file_id=file_id,
                    page_size=128,
                )
                chunks.append(page.data)
                file_id = page.file_id
                if not page.has_more:
                    break
                before = page.start

            reconstructed = "".join(reversed(chunks))
            assert reconstructed == full_text

            # Stale file_id must be rejected.
            try:
                await read_byte_page(log_file, file_id="wrong-id")
            except ValueError:
                pass
            else:
                raise AssertionError("Expected ValueError on file_id mismatch")

            result = search_raw_log_lines(log_file, search="error", max_matches=50)
            assert result.total_matched == 6
            assert len(result.matches) == 6
            assert result.matches[0].line_number == 1

        asyncio.run(main())
        """,
    )
