"""Run the island design with disposable demo data, never the family's records."""
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
import te_ as homework
import uvicorn

if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="island-preview-") as preview_dir:
        homework.DATA_FILE = str(Path(preview_dir) / "demo.json")
        homework.HTML_TEMPLATE = homework.HTML_TEMPLATE.replace(
            '<div id="app"',
            '<div style="position:fixed;bottom:8px;right:8px;z-index:9999;'
            'background:#365a45;color:white;padding:7px 12px;border-radius:16px;'
            'font-size:11px;pointer-events:none">미리보기 · 임시 데이터</div><div id="app"',
            1,
        )
        uvicorn.run(homework.app, host="127.0.0.1", port=8765)
