"""单行无标点口播字幕。只处理 captions，保留配音原稿、画面、音轨与时长。

给相同的标准化计划生成剪映字幕轨、SRT 和成片字幕，不再添加换行或标点。
示例：
python -B work/subtitle_standard/single_line.py apply 原计划.json 新计划.json --asr 词级.json --term 上涨礼盒 --srt 字幕.srt
python -B work/subtitle_standard/single_line.py check 新计划.json --source 原计划.json
"""
from __future__ import annotations

import argparse
import json
import re
from bisect import bisect_left
from copy import deepcopy
from difflib import SequenceMatcher
from pathlib import Path


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def load_settings():
    return _read(Path(__file__).with_name("settings.json"))


POLICY = load_settings()["subtitle_policy"]
LIMIT = POLICY["max_chars"]
NUMBER = r"\d+(?:点\d+)?"
QUANTITY = re.compile(
    rf"(?:百分之)?(?:{NUMBER}|[零〇一二两三四五六七八九十百千万]+)"
    r"(?:毫升|升|公斤|千克|千米|元|块|岁|号|度|瓶|盒|件|个|套|年|天|款|次|样|ml|kg|g|L)?",
    re.I,
)


def _spelling(text):
    # 先保留会影响数值的符号含义，再删除普通标点。仅在字幕副本中转换。
    text = text.replace(r"\N", "\n").replace(r"\n", "\n")
    text = re.sub(r"(?<=\d),(?=\d{3}(?:[^\d]|$))", "", text)
    text = re.sub(r"(?<=\d)[.．](?=\d)", "点", text)
    text = re.sub(r"(?<=\d)[°º]", "度", text)
    text = re.sub(r"(?<=\d)[~～至–—-](?=\d)", "至", text)
    text = re.sub(r"(?<=\d)[+＋](?=\d)", "加", text)
    text = re.sub(r"[×＊*](?=\d)|(?<=\d)[xX](?=\d)", "乘", text)
    # 斜杠和冒号可能表示日期、比值或时刻，不能猜测其含义。
    if re.search(r"\d[/／:：]\d", text):
        raise ValueError("请先用汉字明确字幕中日期、分数、时刻或比值的读法，原配音稿不变")
    text = re.sub(r"(?<!\d)[-−](?=\d)", "负", text)
    text = re.sub(rf"({NUMBER})\s*[%％]\s*vol(?![a-z])", r"\1度", text, flags=re.I)
    text = re.sub(rf"({NUMBER})\s*[%％]", r"百分之\1", text)
    return re.sub(r"(?<=\d)[、，,；;\s]+(?=\d)", "和", text)


def clean_text(text):
    return "".join(c for c in _spelling(text) if c.isalnum())


def split_text(text, terms=()):
    """按原句语意和词组切屏。terms 可传品牌、产品名、人名等不可拆短语。"""
    raw = _spelling(text)
    s = "".join(c for c in raw if c.isalnum())
    if not s:
        return []
    n = len(s)
    if n <= LIMIT:
        return [s]
    preferred = set()
    pos = 0
    for c in raw:
        if c.isalnum():
            pos += 1
        elif c not in "“‘「『（【":
            preferred.add(pos)
    protected = set()
    if isinstance(terms, str):
        terms = [terms]
    for term in (*POLICY["preferred_terms"], *terms):
        t = clean_text(term)
        if 1 < len(t) <= LIMIT:
            for m in re.finditer(re.escape(t), s):
                protected.update(range(m.start() + 1, m.end()))
    for m in QUANTITY.finditer(s):
        if len(m.group()) <= LIMIT:
            protected.update(range(m.start() + 1, m.end()))
    # 最小化词内断句、句尾孤字和过短字幕。优先在停顿处切屏。
    scores = [0.0] + [float("inf")] * n
    back = [0] * (n + 1)
    for j in range(1, n + 1):
        edge = 0
        if j < n:
            if j in protected:
                edge += 500
            if j in preferred:
                edge -= 13
            if s.startswith(("再", "还", "就", "但", "里面", "只有", "不请", "送一", "点进", "看看", "每瓶"), j):
                edge -= 4
            if s[j-1] in "和与或把给在还每只不再最":
                edge += 12
        for i in range(max(0, j - LIMIT), j):
            size = j - i
            cost = scores[i] + edge + 21 + (size - 7) ** 2 * .36 + max(0, 4 - size) ** 2 * 8
            if cost < scores[j]:
                scores[j], back[j] = cost, i
    lines = []
    while n:
        lines.append(s[back[n]:n])
        n = back[n]
    return lines[::-1]


def _layout(plan, *, fill_gaps=False):
    fps = float(plan.get("fps", 30))
    if fps <= 0:
        raise ValueError("帧率必须大于零")
    frames = int(plan["frames"]) if "frames" in plan else round(plan["duration"] * fps)
    if frames < 1 or ("duration" in plan and round(plan["duration"] * fps) != frames):
        raise ValueError("总帧数和视频时长不一致")
    last = 0
    spans = []
    for index, cue in enumerate(plan["captions"], 1):
        a = cue.get("start_frame")
        b = cue.get("end_frame")
        if a is None:
            a = round(cue["start"] * fps)
        if b is None:
            b = round((cue.get("start", a / fps) + cue["duration"]) * fps)
        if a < last or (a != last and not fill_gaps) or b <= a or int(a) != a or int(b) != b:
            raise ValueError(f"第{index}条字幕有空帧、重叠或无效帧边界")
        if ("start" in cue and round(cue["start"] * fps) != a) or (
                "duration" in cue and round((cue.get("start", a / fps) + cue["duration"]) * fps) != b):
            raise ValueError(f"第{index}条字幕的秒数与帧边界不一致")
        spans.append((int(a), int(b)))
        last = b
    if fill_gaps and spans and last <= frames:
        # 旧版计划在音频停顿处留白。只延长前句的显示时间，不移动下一句和配音。
        starts = [0] + [a for a, _ in spans[1:]]
        spans = list(zip(starts, starts[1:] + [frames]))
    elif last != frames:
        raise ValueError("末条字幕未与视频末帧对齐")
    return fps, frames, spans


def _anchors(asr, body, fps):
    """接受 Whisper segments[].words、words 字段或词级列表。时间单位为秒。"""
    if not asr:
        return {}
    if isinstance(asr, dict):
        words = asr.get("words") or [w for seg in asr.get("segments", []) for w in seg.get("words", [])]
    else:
        words = asr
    chars, times = [], []
    for word in words:
        txt = clean_text(word.get("word", word.get("text", "")))
        a, b = float(word["start"]), float(word["end"])
        if b < a or a < 0:
            raise ValueError("词级时间戳无效")
        for k, c in enumerate(txt):
            chars.append(c)
            times.append(round((a + (b - a) * k / len(txt)) * fps))
    matcher = SequenceMatcher(None, body, "".join(chars), autojunk=False)
    if not chars or matcher.ratio() < .65:
        raise ValueError("词级时间与原口播不匹配，请核对录音或不传 ASR 参数使用语意切分")
    return {i+k: times[j+k] for i, j, n in matcher.get_matching_blocks() for k in range(n)}


def _boundaries(a, b, lines, offset, anchors, fps):
    if b - a < len(lines):
        raise ValueError("字幕可用帧数不足以容纳拆分后的短句")
    total = sum(map(len, lines))
    local = {k-offset: v for k, v in anchors.items() if offset < k < offset + total and a < v < b}
    local.update({0: a, total: b})
    points = sorted(local)
    minimum = min(max(1, round(.5 * fps)), (b - a) // len(lines))
    cuts = [a]
    pos = 0
    for i, text in enumerate(lines[:-1], 1):
        pos += len(text)
        k = bisect_left(points, pos)
        left, right = points[k-1:k+1]
        estimate = local[left] + (local[right] - local[left]) * (pos - left) / (right - left)
        cuts.append(max(cuts[-1] + minimum, min(round(estimate), b - (len(lines) - i) * minimum)))
    return cuts + [b]


def validate_plan(plan, source=None):
    """验证单行、无标点、完整覆盖。传入原计划时再逐字检查正文与非字幕轨道。"""
    fps, frames, _ = _layout(plan)
    texts = [c["text"] for c in plan["captions"]]
    for i, t in enumerate(texts, 1):
        if not isinstance(t, str) or not t.isalnum() or len(t) > LIMIT:
            raise ValueError(f"第{i}条字幕应为单行无标点且不超过{LIMIT}字，当前为{t!r}")
    if source is not None:
        if {k: v for k, v in plan.items() if k != "captions"} != {k: v for k, v in source.items() if k != "captions"}:
            raise ValueError("除字幕外的计划数据有变动")
        if "".join(texts) != "".join(clean_text(c["text"]) for c in source["captions"]):
            raise ValueError("字幕与原文不符")
    return dict(segments=len(texts), max_chars=max(map(len, texts)), characters=sum(map(len, texts)), frames=frames, fps=fps)


def normalize_plan(plan, asr=None, terms=()):
    fps, _, spans = _layout(plan, fill_gaps=True)
    result = deepcopy(plan)
    rows = result["captions"] = []
    parts = [split_text(c["text"], terms=terms) for c in plan["captions"]]
    body = "".join(t for lines in parts for t in lines)
    anchors = _anchors(asr, body, fps)
    offset = 0
    for i, (cue, (a, b), lines) in enumerate(zip(plan["captions"], spans, parts), 1):
        if not lines:
            raise ValueError(f"第{i}条字幕只有标点或空白，请核对原始字幕时间")
        cuts = _boundaries(a, b, lines, offset, anchors, fps)
        for text, start, end in zip(lines, cuts, cuts[1:]):
            row = deepcopy(cue)
            row.update(text=text, start_frame=start, end_frame=end, start=start/fps, duration=(end-start)/fps)
            rows.append(row)
            offset += len(text)
    validate_plan(result, source=plan)
    return result


def to_srt(plan):
    fps, _, spans = _layout(plan)
    validate_plan(plan)

    def stamp(f):
        seconds, ms = divmod(round(f * 1000 / fps), 1000)
        hours, rem = divmod(seconds, 3600)
        mins, seconds = divmod(rem, 60)
        return f"{hours:02}:{mins:02}:{seconds:02},{ms:03}"

    return "\n".join(f"{i}\n{stamp(a)} --> {stamp(b)}\n{cue['text']}\n"
                     for i, ((a, b), cue) in enumerate(zip(spans, plan["captions"]), 1))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    check = sub.add_parser("check", help="检查已生成的字幕计划")
    check.add_argument("plan", type=Path)
    check.add_argument("--source", type=Path)
    apply = sub.add_parser("apply", help="生成新计划并检查字幕")
    apply.add_argument("plan", type=Path)
    apply.add_argument("output", type=Path)
    apply.add_argument("--asr", type=Path)
    apply.add_argument("--srt", type=Path)
    apply.add_argument("--term", action="append", default=[], help="需要保持完整的短语，可重复传入")
    args = parser.parse_args()
    source = _read(args.plan)
    if args.action == "check":
        report = validate_plan(source, _read(args.source) if args.source else None)
    else:
        inputs = {p.resolve() for p in (args.plan, args.asr) if p}
        outputs = [p.resolve() for p in (args.output, args.srt) if p]
        if inputs.intersection(outputs) or len(set(outputs)) != len(outputs):
            parser.error("请使用独立的输出路径，以保留原计划和原配音数据")
        plan = normalize_plan(source, _read(args.asr) if args.asr else None, terms=args.term)
        for p in outputs:
            p.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if args.srt:
            args.srt.write_text(to_srt(plan), encoding="utf-8-sig")
        report = validate_plan(plan, source)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
