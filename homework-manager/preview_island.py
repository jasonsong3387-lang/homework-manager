"""Run the island design with disposable demo data, never the family's records."""
import sys
import tempfile
import time
from copy import deepcopy
from pathlib import Path

sys.dont_write_bytecode = True
import te_ as homework
import uvicorn

if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="island-preview-") as preview_dir:
        homework.DATA_FILE = str(Path(preview_dir) / "demo.json")
        if "--journey-demo" in sys.argv:
            demo = deepcopy(homework.DEFAULT_DATA)
            now = time.time()
            for child in demo["children"].values():
                child["subjects_b"] = {"🌱 나의 미래": [
                    {"title": "어제의 작은 도전", "completed": True, "approved": True, "reward_minutes": 500},
                    {"title": "꿈을 향한 책 읽기", "completed": False, "approved": False, "reward_minutes": 1000}
                ]}
                first_task = next(iter(child["subjects_a"].values()))[0]
                first_task.update(completed=True, approved=True)
                child["points"] = 1500
                child["reward_minutes"] = 30
                child["used_rewards_today"] = [
                    {"timestamp": now - 3600, "requested_at": now - 7200, "approved_at": now - 3600,
                     "minutes": 5, "name": "숙제 승인: " + first_task["title"], "unit": "minutes", "direction": 1},
                    {"timestamp": now - 1800, "requested_at": now - 2400, "approved_at": now - 1800,
                     "minutes": 1000, "name": "숙제 승인: 미래를 위한 작은 실천", "unit": "points", "direction": 1}
                ] + [
                    {"timestamp": now - (35 + i // 3) * 86400 - i, "minutes": 5,
                     "name": f"숙제 승인: 지난달의 도전 {i + 1}", "unit": "minutes", "direction": 1}
                    for i in range(45)
                ]
            homework.save_data(demo)
        homework.HTML_TEMPLATE = homework.HTML_TEMPLATE.replace(
            '<div id="app"',
            '<div style="position:fixed;bottom:8px;right:8px;z-index:9999;'
            'background:#365a45;color:white;padding:7px 12px;border-radius:16px;'
            'font-size:11px;pointer-events:none">미리보기 · 임시 데이터</div><div id="app"',
            1,
        )
        uvicorn.run(homework.app, host="127.0.0.1", port=8765, access_log=False)
