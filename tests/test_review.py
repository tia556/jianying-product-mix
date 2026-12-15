"""仅用 Python 标准库测试审稿、确认以及字幕规则。"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from single_line import clean_text, normalize_plan, to_srt, validate_plan


class ReviewTest(unittest.TestCase):
    def test_review_does_not_start_production(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            job = folder / "job.json"
            shutil.copyfile(ROOT / "examples/review/job.json", job)

            def run(cmd, *args):
                return subprocess.run(
                    [sys.executable, "-B", "-X", "utf8", str(ROOT / "scripts/mix.py"), cmd, str(folder), *args],
                    capture_output=True, encoding="utf8", cwd=tmp,
                )

            review = run("review")
            self.assertEqual(review.returncode, 0, review.stderr)
            pages = list(folder.glob("reviews/*/copy.html"))
            self.assertEqual(len(pages), 1)
            digest = pages[0].parent.name
            self.assertIn(digest, pages[0].read_text("utf8"))
            self.assertFalse((folder / "approved.json").exists())
            self.assertNotEqual(run("seed").returncode, 0)
            self.assertFalse((folder / "seed").exists())
            original = json.loads(job.read_text("utf8"))
            original["offer"] = "修改了活动说明"
            job.write_text(json.dumps(original), encoding="utf8")
            self.assertNotEqual(run("approve", "--digest", digest).returncode, 0)
            self.assertFalse((folder / "approved.json").exists())

    def test_single_line_output(self):
        body = "看看这款双瓶礼盒，每瓶五百毫升。点下方链接，价格有惊喜。"
        source = {"fps": 30, "frames": 180, "captions": [{"start_frame": 0, "end_frame": 180, "text": body}]}
        normalized = normalize_plan(source, terms=["双瓶礼盒", "五百毫升"])
        report = validate_plan(normalized, source=source)
        self.assertLessEqual(report["max_chars"], 11)
        lines = [c["text"] for c in normalized["captions"]]
        self.assertEqual("".join(lines), clean_text(body))
        self.assertIn("五百毫升", "\n".join(lines))
        self.assertTrue(all(line.isalnum() for line in lines))
        self.assertIn("00:00:06,000", to_srt(normalized))


if __name__ == "__main__":
    unittest.main()
