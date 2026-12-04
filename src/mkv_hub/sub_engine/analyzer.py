"""Subtitle content cleaning, language/script classification, and 3D bilingual detection."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import re

from mkv_hub.contracts import LANGUAGE_MAPPINGS, EncodingResult, SubtitleAnalysis
from mkv_hub.sub_engine.encoding import detect_encoding_bytes
from mkv_hub.sub_engine.fonts import extract_ass_referenced_fonts
from mkv_hub.sub_engine.parser import extract_filename_language_hint

# Strictly disjoint Simplified <-> Traditional differential character pairs.
# Polysemous/shared chars (台/后/面/只/系/余/准/干/里/云/范/松/才/胡/致/舍/蒙/克/了) are intentionally excluded.
_SIMP_TO_TRAD_PAIRS: tuple[tuple[str, str], ...] = (
    ("这", "這"), ("个", "個"), ("们", "們"), ("说", "說"), ("为", "為"),
    ("会", "會"), ("还", "還"), ("对", "對"), ("过", "過"), ("时", "時"),
    ("进", "進"), ("样", "樣"), ("动", "動"), ("发", "發"), ("头", "頭"),
    ("见", "見"), ("经", "經"), ("实", "實"), ("长", "長"), ("开", "開"),
    ("问", "問"), ("现", "現"), ("点", "點"), ("电", "電"), ("机", "機"),
    ("关", "關"), ("话", "話"), ("请", "請"), ("谢", "謝"), ("爱", "愛"),
    ("听", "聽"), ("写", "寫"), ("读", "讀"), ("买", "買"), ("卖", "賣"),
    ("车", "車"), ("门", "門"), ("马", "馬"), ("鸟", "鳥"), ("鱼", "魚"),
    ("飞", "飛"), ("龙", "龍"), ("国", "國"), ("学", "學"), ("体", "體"),
    ("业", "業"), ("东", "東"), ("华", "華"), ("亲", "親"), ("欢", "歡"),
    ("乐", "樂"), ("声", "聲"), ("边", "邊"), ("远", "遠"), ("难", "難"),
    ("错", "錯"), ("认", "認"), ("识", "識"), ("记", "記"), ("觉", "覺"),
    ("应", "應"), ("该", "該"), ("么", "麼"), ("谁", "誰"), ("两", "兩"),
    ("万", "萬"), ("亿", "億"), ("没", "沒"), ("让", "讓"), ("从", "從"),
    ("给", "給"), ("将", "將"), ("与", "與"), ("无", "無"), ("当", "當"),
    ("于", "於"), ("并", "並"), ("虽", "雖"), ("吗", "嗎"), ("战", "戰"),
    ("击", "擊"), ("伤", "傷"), ("护", "護"), ("卫", "衛"), ("军", "軍"),
    ("队", "隊"), ("师", "師"), ("领", "領"), ("导", "導"), ("统", "統"),
    ("权", "權"), ("规", "規"), ("则", "則"), ("计", "計"), ("划", "劃"),
    ("选", "選"), ("择", "擇"), ("变", "變"), ("转", "轉"), ("换", "換"),
    ("联", "聯"), ("结", "結"), ("构", "構"), ("筑", "築"), ("设", "設"),
    ("备", "備"), ("装", "裝"), ("运", "運"), ("输", "輸"), ("传", "傳"),
    ("递", "遞"), ("达", "達"), ("离", "離"), ("弃", "棄"), ("兴", "興"),
    ("胜", "勝"), ("败", "敗"), ("优", "優"), ("热", "熱"), ("湿", "濕"),
    ("净", "淨"), ("脏", "髒"), ("旧", "舊"), ("轻", "輕"), ("细", "細"),
    ("软", "軟"), ("圆", "圓"), ("弯", "彎"), ("红", "紅"), ("蓝", "藍"),
    ("绿", "綠"), ("银", "銀"), ("铜", "銅"), ("铁", "鐵"), ("钢", "鋼"),
    ("钱", "錢"), ("财", "財"), ("宝", "寶"), ("贵", "貴"), ("贱", "賤"),
    ("穷", "窮"), ("价", "價"), ("数", "數"), ("单", "單"), ("双", "雙"),
    ("复", "複"), ("杂", "雜"), ("简", "簡"), ("专", "專"), ("独", "獨"),
    ("众", "眾"), ("类", "類"), ("种", "種"), ("属", "屬"), ("层", "層"),
    ("级", "級"), ("阶", "階"), ("区", "區"), ("处", "處"), ("环", "環"),
    ("场", "場"), ("馆", "館"), ("厂", "廠"), ("楼", "樓"), ("灯", "燈"),
    ("纸", "紙"), ("笔", "筆"), ("书", "書"), ("画", "畫"), ("图", "圖"),
    ("响", "響"), ("戏", "戲"), ("剧", "劇"), ("诗", "詩"), ("词", "詞"),
    ("语", "語"), ("节", "節"), ("页", "頁"), ("题", "題"), ("标", "標"),
    ("签", "籤"), ("号", "號"), ("码", "碼"), ("证", "證"), ("据", "據"),
    ("报", "報"), ("闻", "聞"), ("评", "評"), ("论", "論"), ("议", "議"),
    ("谈", "談"), ("讲", "講"), ("诉", "訴"), ("辩", "辯"), ("闹", "鬧"),
    ("泪", "淚"), ("肤", "膚"), ("脸", "臉"), ("脑", "腦"), ("肠", "腸"),
    ("肾", "腎"), ("气", "氣"), ("灵", "靈"), ("圣", "聖"), ("农", "農"),
    ("医", "醫"), ("药", "藥"), ("酸", "酸"), ("咸", "鹹"), ("饭", "飯"),
    ("汤", "湯"), ("岛", "島"), ("桥", "橋"), ("镇", "鎮"), ("乡", "鄉"),
    ("县", "縣"), ("岁", "歲"), ("纪", "紀"), ("历", "歷"), ("归", "歸"),
    ("梦", "夢"), ("忆", "憶"), ("晓", "曉"), ("疑", "疑"), ("托", "託"),
    ("获", "獲"), ("寻", "尋"), ("帮", "幫"), ("坏", "壞"), ("毁", "毀"),
    ("补", "補"), ("减", "減"), ("称", "稱"), ("测", "測"), ("验", "驗"),
    ("检", "檢"), ("视", "視"), ("观", "觀"), ("顾", "顧"), ("随", "隨"),
    ("赶", "趕"), ("躲", "躲"), ("藏", "藏"), ("隐", "隱"), ("断", "斷"),
    ("绝", "絕"), ("连", "連"), ("续", "續"), ("忙", "忙"), ("浑", "渾"),
    ("浊", "濁"), ("纯", "純"), ("虚", "虛"), ("满", "滿"), ("亏", "虧"),
    ("够", "夠"), ("极", "極"), ("颇", "頗"), ("渐", "漸"), ("猛", "猛"),
    ("惨", "慘"), ("怒", "怒"), ("忧", "憂"), ("烦", "煩"), ("惊", "驚"),
    ("吓", "嚇"), ("惧", "懼"), ("慌", "慌"), ("张", "張"), ("紧", "緊"),
    ("稳", "穩"), ("缓", "緩"), ("迟", "遲"), ("钟", "鐘"), ("尽", "盡"),
    ("汇", "匯"), ("扑", "撲"), ("虫", "蟲"), ("丰", "豐"), ("几", "幾"),
    ("总", "總"), ("确", "確"), ("态", "態"), ("条", "條"), ("带", "帶"),
    ("够", "夠"), ("却", "卻"), ("属", "屬"), ("广", "廣"), ("严", "嚴"),
    ("众", "眾"), ("团", "團"), ("园", "園"), ("压", "壓"), ("坏", "壞"),
    ("坚", "堅"), ("执", "執"), ("声", "聲"), ("够", "夠"), ("夺", "奪"),
    ("奋", "奮"), ("奥", "奧"), ("奖", "獎"), ("妇", "婦"), ("妈", "媽"),
    ("孙", "孫"), ("宁", "寧"), ("宝", "寶"), ("审", "審"), ("宪", "憲"),
    ("宫", "宮"), ("导", "導"), ("寻", "尋"), ("尘", "塵"), ("尝", "嚐"),
    ("属", "屬"), ("冈", "岡"), ("岁", "歲"), ("岛", "島"), ("师", "師"),
    ("帮", "幫"), ("庆", "慶"), ("库", "庫"), ("应", "應"), ("废", "廢"),
    ("异", "異"), ("张", "張"), ("归", "歸"), ("录", "錄"), ("彻", "徹"),
    ("态", "態"), ("怀", "懷"), ("怜", "憐"), ("总", "總"), ("恋", "戀"),
    ("恶", "惡"), ("悬", "懸"), ("战", "戰"), ("戏", "戲"), ("户", "戶"),
    ("执", "執"), ("扫", "掃"), ("扰", "擾"), ("找", "找"), ("护", "護"),
    ("担", "擔"), ("拥", "擁"), ("择", "擇"), ("损", "損"), ("换", "換"),
    ("据", "據"), ("敌", "敵"), ("断", "斷"), ("无", "無"), ("时", "時"),
    ("显", "顯"), ("晓", "曉"), ("暂", "暫"), ("术", "術"), ("杀", "殺"),
    ("杂", "雜"), ("条", "條"), ("极", "極"), ("构", "構"), ("标", "標"),
    ("样", "樣"), ("档", "檔"), ("桥", "橋"), ("检", "檢"), ("欧", "歐"),
    ("欢", "歡"), ("毁", "毀"), ("毕", "畢"), ("气", "氣"), ("汇", "匯"),
    ("汉", "漢"), ("汤", "湯"), ("沟", "溝"), ("没", "沒"), ("泽", "澤"),
    ("洁", "潔"), ("测", "測"), ("济", "濟"), ("浏", "瀏"), ("涂", "塗"),
    ("消", "消"), ("涡", "渦"), ("润", "潤"), ("涨", "漲"), ("浅", "淺"),
    ("满", "滿"), ("演", "演"), ("漫", "漫"), ("潜", "潛"), ("灭", "滅"),
    ("灯", "燈"), ("灵", "靈"), ("灿", "燦"), ("点", "點"), ("热", "熱"),
    ("爱", "愛"), ("爷", "爺"), ("状", "狀"), ("犹", "猶"), ("独", "獨"),
    ("猎", "獵"), ("兽", "獸"), ("献", "獻"), ("现", "現"), ("环", "環"),
    ("电", "電"), ("画", "畫"), ("畅", "暢"), ("留", "留"), ("疯", "瘋"),
    ("痛", "痛"), ("监", "監"), ("盖", "蓋"), ("盘", "盤"), ("着", "著"),
    ("睁", "睜"), ("矿", "礦"), ("码", "碼"), ("确", "確"), ("礼", "禮"),
    ("离", "離"), ("种", "種"), ("积", "積"), ("称", "稱"), ("稳", "穩"),
    ("穷", "窮"), ("竞", "競"), ("笔", "筆"), ("筑", "築"), ("简", "簡"),
    ("签", "籤"), ("类", "類"), ("系", "係"), ("纠", "糾"), ("红", "紅"),
    ("约", "約"), ("级", "級"), ("纪", "紀"), ("纯", "純"), ("纸", "紙"),
    ("纷", "紛"), ("练", "練"), ("组", "組"), ("细", "細"), ("终", "終"),
    ("经", "經"), ("结", "結"), ("绕", "繞"), ("绘", "繪"), ("给", "給"),
    ("绝", "絕"), ("统", "統"), ("继", "繼"), ("续", "續"), ("维", "維"),
    ("综", "綜"), ("绿", "綠"), ("缓", "緩"), ("编", "編"), ("缘", "緣"),
    ("网", "網"), ("罗", "羅"), ("罚", "罰"), ("置", "置"), ("义", "義"),
    ("习", "習"), ("联", "聯"), ("聪", "聰"), ("肉", "肉"), ("肠", "腸"),
    ("肤", "膚"), ("胜", "勝"), ("脑", "腦"), ("脱", "脫"), ("脸", "臉"),
    ("临", "臨"), ("举", "舉"), ("与", "與"), ("兴", "興"), ("旧", "舊"),
    ("舱", "艙"), ("舰", "艦"), ("艰", "艱"), ("艳", "艷"), ("艺", "藝"),
    ("节", "節"), ("荣", "榮"), ("药", "藥"), ("获", "獲"), ("营", "營"),
    ("萧", "蕭"), ("萨", "薩"), ("虑", "慮"), ("虽", "雖"), ("虫", "蟲"),
    ("补", "補"), ("装", "裝"), ("裤", "褲"), ("观", "觀"), ("规", "規"),
    ("视", "視"), ("觉", "覺"), ("览", "覽"), ("亲", "親"), ("触", "觸"),
    ("计", "計"), ("订", "訂"), ("认", "認"), ("讨", "討"), ("让", "讓"),
    ("训", "訓"), ("议", "議"), ("记", "記"), ("讲", "講"), ("许", "許"),
    ("论", "論"), ("设", "設"), ("访", "訪"), ("证", "證"), ("评", "評"),
    ("识", "識"), ("诉", "訴"), ("词", "詞"), ("译", "譯"), ("试", "試"),
    ("诗", "詩"), ("话", "話"), ("该", "該"), ("详", "詳"), ("语", "語"),
    ("误", "誤"), ("说", "說"), ("请", "請"), ("诸", "諸"), ("读", "讀"),
    ("课", "課"), ("调", "調"), ("谁", "誰"), ("谈", "談"), ("谊", "誼"),
    ("谋", "謀"), ("谓", "謂"), ("谜", "謎"), ("谢", "謝"), ("谨", "謹"),
    ("贝", "貝"), ("贞", "貞"), ("负", "負"), ("财", "財"), ("贡", "貢"),
    ("贫", "貧"), ("货", "貨"), ("贪", "貪"), ("购", "購"), ("贯", "貫"),
    ("责", "責"), ("贵", "貴"), ("费", "費"), ("贴", "貼"), ("贸", "貿"),
    ("贺", "賀"), ("资", "資"), ("赋", "賦"), ("赌", "賭"), ("赏", "賞"),
    ("赔", "賠"), ("赖", "賴"), ("赚", "賺"), ("赛", "賽"), ("赞", "讚"),
    ("赠", "贈"), ("赢", "贏"), ("赶", "趕"), ("赵", "趙"), ("趋", "趨"),
    ("跃", "躍"), ("车", "車"), ("轨", "軌"), ("军", "軍"), ("轩", "軒"),
    ("软", "軟"), ("轰", "轟"), ("轻", "輕"), ("载", "載"), ("较", "較"),
    ("辅", "輔"), ("辆", "輛"), ("辈", "輩"), ("辉", "輝"), ("辑", "輯"),
    ("输", "輸"), ("辞", "辭"), ("辩", "辯"), ("达", "達"), ("迁", "遷"),
    ("过", "過"), ("迈", "邁"), ("迎", "迎"), ("运", "運"), ("近", "近"),
    ("还", "還"), ("这", "這"), ("进", "進"), ("远", "遠"), ("违", "違"),
    ("连", "連"), ("迟", "遲"), ("迹", "跡"), ("适", "適"), ("选", "選"),
    ("递", "遞"), ("遗", "遺"), ("遥", "遙"), ("邓", "鄧"), ("邮", "郵"),
    ("邻", "鄰"), ("郑", "鄭"), ("采", "採"), ("释", "釋"), ("鉴", "鑑"),
    ("针", "針"), ("钉", "釘"), ("钟", "鐘"), ("钢", "鋼"), ("钱", "錢"),
    ("钻", "鑽"), ("铁", "鐵"), ("铃", "鈴"), ("银", "銀"), ("锁", "鎖"),
    ("错", "錯"), ("镇", "鎮"), ("镜", "鏡"), ("长", "長"), ("门", "門"),
    ("闪", "閃"), ("闭", "閉"), ("问", "問"), ("闲", "閒"), ("间", "間"),
    ("闷", "悶"), ("闹", "鬧"), ("闻", "聞"), ("阅", "閱"), ("队", "隊"),
    ("阶", "階"), ("阳", "陽"), ("阴", "陰"), ("阵", "陣"), ("际", "際"),
    ("陆", "陸"), ("陈", "陳"), ("险", "險"), ("隐", "隱"), ("难", "難"),
    ("雾", "霧"), ("静", "靜"), ("韦", "韋"), ("韩", "韓"), ("音", "音"),
    ("页", "頁"), ("顶", "頂"), ("项", "項"), ("顺", "順"), ("须", "須"),
    ("顽", "頑"), ("顾", "顧"), ("顿", "頓"), ("颁", "頒"), ("预", "預"),
    ("领", "領"), ("颇", "頗"), ("频", "頻"), ("颗", "顆"), ("题", "題"),
    ("颜", "顏"), ("额", "額"), ("风", "風"), ("飘", "飄"), ("飞", "飛"),
    ("饭", "飯"), ("饮", "飲"), ("饰", "飾"), ("饱", "飽"), ("饼", "餅"),
    ("馆", "館"), ("首", "首"), ("香", "香"), ("马", "馬"), ("驱", "驅"),
    ("驳", "駁"), ("驾", "駕"), ("骂", "罵"), ("验", "驗"), ("骑", "騎"),
    ("骗", "騙"), ("骚", "騷"), ("骤", "驟"), ("鱼", "魚"), ("鲁", "魯"),
    ("鲜", "鮮"), ("鸟", "鳥"), ("鸡", "雞"), ("鸣", "鳴"), ("鸭", "鴨"),
    ("麦", "麥"), ("黄", "黃"), ("默", "默"), ("齐", "齊"), ("齿", "齒"),
    ("龄", "齡"), ("龙", "龍"), ("龟", "龜"),
)

_RAW_SIMP = {s for s, t in _SIMP_TO_TRAD_PAIRS if s != t}
_RAW_TRAD = {t for s, t in _SIMP_TO_TRAD_PAIRS if s != t}
# Guarantee strict disjointness
_OVERLAP = _RAW_SIMP & _RAW_TRAD
SIMPLIFIED_ONLY: frozenset[str] = frozenset(_RAW_SIMP - _OVERLAP)
TRADITIONAL_ONLY: frozenset[str] = frozenset(_RAW_TRAD - _OVERLAP)

_ASS_OVERRIDE_RE = re.compile(r"\{[^}]*\}")
_ASS_FX_TAG_RE = re.compile(r"\\(?:pos|move|org|clip|iclip|fr[xyz]?|fad|fade|p[1-9]|k[fo]?|t\()", re.I)
_ASS_DRAW_ON_RE = re.compile(r"\\p([1-9]\d*)")
_ASS_DRAW_OFF_RE = re.compile(r"\\p0\b")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SRT_TIME_RE = re.compile(
    r"^\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})"
)
_VTT_TIME_RE = re.compile(
    r"^\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})\.(\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})\.(\d{3})"
)
_IDX_LANG_RE = re.compile(r"^\s*id\s*:\s*([a-zA-Z_-]+)", re.M)
_SIGN_STYLE_RE = re.compile(r"(?:sign|title|op|ed|lyric|karaoke|fx|sfx|screen|staff|note|特效|屏幕|歌词)", re.I)

_CHINESE_FAMILY = frozenset({"zh-Hans", "zh-Hant", "zh"})
_TRAD_STEM_RE = re.compile(
    r"(?<![a-z0-9])(zh[-_]?hant|hant|cht|tc|tcjp|tcen|chtjp|jptc|big5)(?![a-z0-9])",
    re.I,
)


def _has_trad_stem_hint(stem: str) -> bool:
    if not stem:
        return False
    return bool(_TRAD_STEM_RE.search(stem)) or ("繁" in stem) or ("雙" in stem)


def _resolve_bilingual_codes(
    doc_simp: int,
    doc_trad: int,
    raw_stem: str,
) -> tuple[str, str]:
    if doc_trad > doc_simp or (
        doc_simp <= doc_trad and _has_trad_stem_hint(raw_stem)
    ):
        return ("zh-Hant", "chi")
    return ("zh-Hans", "chi")


class _DialogueEvent:
    __slots__ = ("start_ms", "end_ms", "style", "sub_lines", "has_fx_tags")

    def __init__(
        self,
        start_ms: int,
        end_ms: int,
        style: str,
        sub_lines: list[str],
        has_fx_tags: bool,
    ) -> None:
        self.start_ms = start_ms
        self.end_ms = end_ms
        self.style = style
        self.sub_lines = sub_lines
        self.has_fx_tags = has_fx_tags


def _ass_time_to_ms(ts: str) -> int:
    m = re.match(r"^\s*(\d+):(\d{2}):(\d{2})[.:](\d{2,3})\s*$", ts)
    if not m:
        return 0
    h, mn, sec, frac = m.groups()
    ms = int(frac) * 10 if len(frac) == 2 else int(frac)
    return ((int(h) * 3600) + (int(mn) * 60) + int(sec)) * 1000 + ms


def _strip_ass_drawings_and_tags(raw_text: str) -> tuple[list[str], bool]:
    """Remove ASS {override} blocks and \\p1...\\p0 vector drawing data, returning split lines."""
    has_fx = bool(_ASS_FX_TAG_RE.search(raw_text))
    # Walk override blocks to drop vector drawing payloads between \p1 and \p0
    out_parts: list[str] = []
    pos = 0
    drawing_mode = False
    for m in _ASS_OVERRIDE_RE.finditer(raw_text):
        if not drawing_mode and m.start() > pos:
            out_parts.append(raw_text[pos : m.start()])
        block = m.group(0)
        if _ASS_DRAW_ON_RE.search(block):
            drawing_mode = True
            has_fx = True
        if _ASS_DRAW_OFF_RE.search(block):
            drawing_mode = False
        pos = m.end()
    if not drawing_mode and pos < len(raw_text):
        out_parts.append(raw_text[pos:])

    stripped = "".join(out_parts)
    stripped = stripped.replace("\\h", " ")
    # Split on \N or \n
    raw_sublines = re.split(r"\\[Nn]", stripped)
    sub_lines = [re.sub(r"\s+", " ", s).strip() for s in raw_sublines]
    sub_lines = [s for s in sub_lines if s]
    return sub_lines, has_fx


def _parse_ass_events(text: str) -> list[_DialogueEvent]:
    section = ""
    event_fields: list[str] = []
    events: list[_DialogueEvent] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            continue
        if section != "events":
            continue
        if line.lower().startswith("format:"):
            event_fields = [f.strip().lower() for f in line[7:].split(",")]
            continue
        if not line.lower().startswith("dialogue:"):
            continue

        payload = line[9:].lstrip()
        max_split = (len(event_fields) - 1) if event_fields else 9
        parts = payload.split(",", max_split)
        start_idx = event_fields.index("start") if "start" in event_fields else 1
        end_idx = event_fields.index("end") if "end" in event_fields else 2
        style_idx = event_fields.index("style") if "style" in event_fields else 3
        if len(parts) <= max(start_idx, end_idx, style_idx):
            continue

        start_ms = _ass_time_to_ms(parts[start_idx])
        end_ms = _ass_time_to_ms(parts[end_idx])
        style = parts[style_idx].strip()
        raw_text = parts[-1] if parts else ""
        sub_lines, has_fx = _strip_ass_drawings_and_tags(raw_text)
        events.append(_DialogueEvent(start_ms, end_ms, style, sub_lines, has_fx))

    return events


def _parse_srt_events(text: str) -> list[_DialogueEvent]:
    events: list[_DialogueEvent] = []
    blocks = re.split(r"\r?\n\s*\r?\n", text.strip())
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        time_idx = -1
        m_time = None
        for idx, ln in enumerate(lines[:2]):
            m = _SRT_TIME_RE.match(ln)
            if m:
                time_idx = idx
                m_time = m
                break
        if m_time is None:
            continue
        sh, sm, ss, sms, eh, em, es, ems = (int(g) for g in m_time.groups())
        start_ms = ((sh * 3600) + (sm * 60) + ss) * 1000 + sms
        end_ms = ((eh * 3600) + (em * 60) + es) * 1000 + ems

        cue_lines: list[str] = []
        for ln in lines[time_idx + 1 :]:
            cleaned = _HTML_TAG_RE.sub("", ln)
            cleaned = _ASS_OVERRIDE_RE.sub("", cleaned)
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
            if cleaned:
                cue_lines.append(cleaned)
        if cue_lines:
            events.append(_DialogueEvent(start_ms, end_ms, "Default", cue_lines, False))
    return events


def _parse_vtt_events(text: str) -> list[_DialogueEvent]:
    events: list[_DialogueEvent] = []
    blocks = re.split(r"\r?\n\s*\r?\n", text.strip())
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        first = lines[0].upper()
        if first.startswith("WEBVTT") or first.startswith("NOTE") or first.startswith("STYLE") or first.startswith("REGION"):
            continue
        time_idx = -1
        m_time = None
        for idx, ln in enumerate(lines[:2]):
            m = _VTT_TIME_RE.match(ln)
            if m:
                time_idx = idx
                m_time = m
                break
        if m_time is None:
            continue
        sh, sm, ss, sms, eh, em, es, ems = m_time.groups()
        start_ms = ((int(sh or 0) * 3600) + (int(sm) * 60) + int(ss)) * 1000 + int(sms)
        end_ms = ((int(eh or 0) * 3600) + (int(em) * 60) + int(es)) * 1000 + int(ems)

        cue_lines: list[str] = []
        for ln in lines[time_idx + 1 :]:
            cleaned = _HTML_TAG_RE.sub("", ln)
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
            if cleaned:
                cue_lines.append(cleaned)
        if cue_lines:
            events.append(_DialogueEvent(start_ms, end_ms, "Default", cue_lines, False))
    return events


def _char_stats(text: str) -> dict[str, int]:
    hiragana = 0
    katakana = 0
    hangul = 0
    cjk = 0
    simp_diff = 0
    trad_diff = 0
    latin = 0

    for ch in text:
        if "\u3040" <= ch <= "\u309f":
            hiragana += 1
        elif ("\u30a0" <= ch <= "\u30ff") or ("\uff65" <= ch <= "\uff9f"):
            katakana += 1
        elif ("\uac00" <= ch <= "\ud7af") or ("\u1100" <= ch <= "\u11ff") or ("\u3130" <= ch <= "\u318f"):
            hangul += 1
        elif ("\u4e00" <= ch <= "\u9fff") or ("\u3400" <= ch <= "\u4dbf"):
            cjk += 1
            if ch in SIMPLIFIED_ONLY:
                simp_diff += 1
            elif ch in TRADITIONAL_ONLY:
                trad_diff += 1
        elif ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            latin += 1

    return {
        "kana": hiragana + katakana,
        "hangul": hangul,
        "cjk": cjk,
        "simp": simp_diff,
        "trad": trad_diff,
        "latin": latin,
    }


def _classify_segment(text: str) -> str | None:
    st = _char_stats(text)
    kana = st["kana"]
    hangul = st["hangul"]
    cjk = st["cjk"]
    latin = st["latin"]

    if hangul >= 2 and hangul >= cjk and hangul >= kana:
        return "ko"
    if kana >= 1 and (kana / max(1, kana + cjk)) >= 0.12:
        return "ja"
    if cjk >= 1:
        if st["simp"] > st["trad"]:
            return "zh-Hans"
        if st["trad"] > st["simp"]:
            return "zh-Hant"
        return "zh"
    if latin >= 2:
        return "en"
    return None


def _lang_family(lang: str | None) -> str | None:
    if lang is None:
        return None
    if lang in _CHINESE_FAMILY:
        return "zh"
    return lang


def _combine_bilingual_label(
    lang_a: str,
    lang_b: str,
    doc_simp: int,
    doc_trad: int,
    filename_hint: str | None,
) -> str:
    _ = (lang_a, lang_b, doc_simp, doc_trad, filename_hint)
    return "双语"


def _analyze_events(
    events: list[_DialogueEvent],
    ext: str,
    filename_hint: str | None,
    raw_stem: str = "",
) -> tuple[str, bool, bool, list[str], dict[str, int]]:
    """Return (language_label, is_bilingual, is_effects_only, warnings, doc_stats)."""
    warnings: list[str] = []
    empty_stats = {"kana": 0, "hangul": 0, "cjk": 0, "simp": 0, "trad": 0, "latin": 0}
    non_empty_events = [ev for ev in events if ev.sub_lines]

    # 1. Effects-only check
    if ext in (".ass", ".ssa") and len(events) > 0:
        if len(non_empty_events) == 0:
            return "特效", False, True, warnings, empty_stats
        fx_count = sum(1 for ev in non_empty_events if ev.has_fx_tags)
        sign_style_count = sum(1 for ev in non_empty_events if _SIGN_STYLE_RE.search(ev.style))
        fx_or_sign_count = sum(
            1 for ev in non_empty_events if ev.has_fx_tags or _SIGN_STYLE_RE.search(ev.style)
        )
        avg_len = sum(len(" ".join(ev.sub_lines)) for ev in non_empty_events) / len(non_empty_events)

        if filename_hint == "特效" and (
            len(non_empty_events) <= 80 or (fx_or_sign_count / len(non_empty_events)) >= 0.45
        ):
            return "特效", False, True, warnings, empty_stats

        if (
            len(non_empty_events) <= 60
            and (fx_or_sign_count / len(non_empty_events)) >= 0.85
            and avg_len <= 20
            and (fx_count > 0 or sign_style_count > 0)
        ):
            return "特效", False, True, warnings, empty_stats

    if not non_empty_events:
        lbl = filename_hint or "未知"
        return lbl, (lbl == "双语"), False, warnings, empty_stats

    # Document-wide character stats
    full_doc = "\n".join(line for ev in non_empty_events for line in ev.sub_lines)
    doc_stats = _char_stats(full_doc)

    # Event-level primary languages (ignoring empty/punctuation lines)
    event_langs: list[str | None] = []
    for ev in non_empty_events:
        joined = " ".join(ev.sub_lines)
        event_langs.append(_classify_segment(joined))

    # --- 3D Bilingual Detection ---
    pair_counter: Counter[tuple[str, str]] = Counter()

    # Dim (ii): In-line \N / newline bilingual
    dim2_count = 0
    for ev in non_empty_events:
        if len(ev.sub_lines) < 2:
            continue
        sub_langs = [_classify_segment(s) for s in ev.sub_lines]
        families = {_lang_family(lg) for lg in sub_langs if lg is not None}
        if len(families) >= 2:
            dim2_count += 1
            f_list = sorted(families)
            pair_counter[(f_list[0], f_list[1])] += 1

    dim2_ratio = dim2_count / len(non_empty_events)

    # Dim (i): Same-timestamp dual lines (<= 200ms tolerance)
    sorted_idx = sorted(
        range(len(non_empty_events)),
        key=lambda i: (non_empty_events[i].start_ms, non_empty_events[i].end_ms),
    )
    used_dim1: set[int] = set()
    dim1_pairs = 0
    for pos, idx_a in enumerate(sorted_idx):
        if idx_a in used_dim1:
            continue
        lang_a = _lang_family(event_langs[idx_a])
        if lang_a is None:
            continue
        ev_a = non_empty_events[idx_a]
        for idx_b in sorted_idx[pos + 1 :]:
            if idx_b in used_dim1:
                continue
            ev_b = non_empty_events[idx_b]
            if ev_b.start_ms - ev_a.start_ms > 200:
                break
            if abs(ev_b.end_ms - ev_a.end_ms) <= 200:
                lang_b = _lang_family(event_langs[idx_b])
                if lang_b is not None and lang_b != lang_a:
                    used_dim1.add(idx_a)
                    used_dim1.add(idx_b)
                    dim1_pairs += 1
                    f_list = sorted((lang_a, lang_b))
                    pair_counter[(f_list[0], f_list[1])] += 1
                    break

    dim1_ratio = (2 * dim1_pairs) / len(non_empty_events)

    # Dim (iii): Dual Style in ASS [Events]
    dim3_bilingual = False
    if ext in (".ass", ".ssa"):
        style_events: dict[str, list[str]] = {}
        for ev, lg in zip(non_empty_events, event_langs):
            if lg is None:
                continue
            style_events.setdefault(ev.style.casefold(), []).append(lg)

        min_style_lines = max(2, int(0.15 * len(non_empty_events))) if len(non_empty_events) >= 10 else 1
        major_style_langs: list[tuple[str, int]] = []
        for _style, langs in style_events.items():
            if len(langs) < min_style_lines:
                continue
            fam_counts = Counter(_lang_family(lg) for lg in langs if lg is not None)
            if fam_counts:
                top_fam, top_cnt = fam_counts.most_common(1)[0]
                if top_fam is not None:
                    major_style_langs.append((top_fam, top_cnt))

        distinct_fams = {fam for fam, _ in major_style_langs}
        if len(distinct_fams) >= 2:
            # Verify top two distinct families together cover substantial dialogue
            best_by_fam: dict[str, int] = {}
            for fam, cnt in major_style_langs:
                best_by_fam[fam] = best_by_fam.get(fam, 0) + cnt
            top_two = sorted(best_by_fam.items(), key=lambda x: x[1], reverse=True)[:2]
            if (top_two[0][1] + top_two[1][1]) >= 0.5 * len(non_empty_events):
                dim3_bilingual = True
                f_list = sorted((top_two[0][0], top_two[1][0]))
                pair_counter[(f_list[0], f_list[1])] += top_two[1][1]

    is_bilingual = (dim1_ratio >= 0.30) or (dim2_ratio >= 0.30) or dim3_bilingual

    if is_bilingual and pair_counter:
        (fam_a, fam_b), _ = pair_counter.most_common(1)[0]
        content_label = _combine_bilingual_label(
            fam_a, fam_b, doc_stats["simp"], doc_stats["trad"], filename_hint
        )
    else:
        is_bilingual = False
        content_label = _classify_monolingual(doc_stats, filename_hint, raw_stem)

    # Filename hint + content fusion
    final_label = content_label
    if content_label == "未知" and filename_hint:
        final_label = filename_hint
        if final_label == "双语":
            is_bilingual = True
    elif filename_hint and content_label != "未知":
        if _labels_conflict(filename_hint, content_label):
            warnings.append(f"语言标签与内容不一致: 文件名={filename_hint}, 内容={content_label}")
            final_label = content_label

    return final_label, is_bilingual, False, warnings, doc_stats


def _classify_monolingual(
    doc_stats: dict[str, int],
    filename_hint: str | None,
    raw_stem: str = "",
) -> str:
    kana = doc_stats["kana"]
    hangul = doc_stats["hangul"]
    cjk = doc_stats["cjk"]
    latin = doc_stats["latin"]
    simp = doc_stats["simp"]
    trad = doc_stats["trad"]

    if hangul >= 3 and hangul >= cjk and hangul >= kana:
        return "韩语"
    if kana >= 2 and (kana / max(1, kana + cjk)) >= 0.08:
        return "日语"
    if cjk >= 1:
        if simp > trad:
            return "简体"
        if trad > simp:
            return "繁体"
        if filename_hint == "粤语":
            return "粤语"
        if filename_hint == "繁体" or _has_trad_stem_hint(raw_stem):
            return "繁体"
        return "简体"
    if latin >= 3:
        if filename_hint in ("西班牙语", "法语", "德语", "俄语"):
            return filename_hint
        return "英语"
    return "未知"


def _labels_conflict(hint: str, content: str) -> bool:
    if hint == content:
        return False
    return True


def _analyze_idx(
    raw: bytes,
    encoding: str,
    filename_hint: str | None,
    raw_stem: str = "",
) -> tuple[str, list[str]]:
    text = raw.decode(encoding, errors="replace")
    warnings: list[str] = []
    langs = [m.group(1).lower() for m in _IDX_LANG_RE.finditer(text)]
    if not langs:
        return filename_hint or "未知", warnings

    first = langs[0].split("-")[0].split("_")[0]
    if first == "yue":
        return "粤语", warnings
    if first in ("zh", "zho", "chi", "cn", "chs", "cht"):
        if filename_hint == "粤语":
            return "粤语", warnings
        if first == "cht" or filename_hint == "繁体" or _has_trad_stem_hint(raw_stem):
            return "繁体", warnings
        return "简体", warnings
    if first in ("ja", "jpn", "jp"):
        return "日语", warnings
    if first in ("en", "eng"):
        return "英语", warnings
    if first in ("ko", "kor"):
        return "韩语", warnings
    if first in ("es", "spa", "esp"):
        return "西班牙语", warnings
    if first in ("fr", "fra", "fre"):
        return "法语", warnings
    if first in ("de", "deu", "ger"):
        return "德语", warnings
    if first in ("ru", "rus"):
        return "俄语", warnings
    return filename_hint or "未知", warnings


def analyze_subtitle(
    file_path: str, *, encoding: str | None = None
) -> SubtitleAnalysis:
    """Analyze subtitle encoding, language, bilingual status, effects, and ASS fonts."""
    path = Path(file_path)
    ext = path.suffix.lower()
    raw_stem = path.stem
    filename_hint = extract_filename_language_hint(path.name)

    try:
        raw = path.read_bytes()
    except OSError as exc:
        enc_res = EncodingResult(encoding="utf-8", has_bom=False, confidence=0.0, needs_transcode=False)
        fallback_lbl = filename_hint or "未知"
        if fallback_lbl == "双语":
            bcp47, iso639_2 = _resolve_bilingual_codes(0, 0, raw_stem)
        else:
            bcp47, iso639_2 = LANGUAGE_MAPPINGS.get(fallback_lbl, ("und", "und"))
        return SubtitleAnalysis(
            path=str(path),
            ext=ext,
            encoding=enc_res,
            language_label=fallback_lbl,
            bcp47=bcp47,
            iso639_2=iso639_2,
            is_bilingual=(fallback_lbl == "双语"),
            warnings=[f"无法读取文件: {exc}"],
        )

    if encoding is not None:
        needs_transcode = encoding.lower().replace("_", "-") not in ("utf-8", "utf-8-sig", "binary")
        enc_res = EncodingResult(
            encoding=encoding,
            has_bom=False,
            confidence=1.0,
            needs_transcode=needs_transcode,
        )
    else:
        enc_res = detect_encoding_bytes(raw, ext=ext)

    warnings: list[str] = []
    referenced_fonts: list[str] = []

    if ext == ".sup":
        if not raw.startswith(b"PG"):
            warnings.append("invalid_pgs_header")
        label = filename_hint or "未知"
        if label == "双语":
            bcp47, iso639_2 = _resolve_bilingual_codes(0, 0, raw_stem)
        else:
            bcp47, iso639_2 = LANGUAGE_MAPPINGS.get(label, ("und", "und"))
        return SubtitleAnalysis(
            path=str(path),
            ext=ext,
            encoding=enc_res,
            language_label=label,
            bcp47=bcp47,
            iso639_2=iso639_2,
            is_bilingual=(label == "双语"),
            is_effects_only=(label == "特效"),
            referenced_fonts=[],
            warnings=warnings,
        )

    if ext == ".idx":
        label, idx_warnings = _analyze_idx(raw, enc_res.encoding, filename_hint, raw_stem)
        warnings.extend(idx_warnings)
        if label == "双语":
            bcp47, iso639_2 = _resolve_bilingual_codes(0, 0, raw_stem)
        else:
            bcp47, iso639_2 = LANGUAGE_MAPPINGS.get(label, ("und", "und"))
        return SubtitleAnalysis(
            path=str(path),
            ext=ext,
            encoding=enc_res,
            language_label=label,
            bcp47=bcp47,
            iso639_2=iso639_2,
            is_bilingual=(label == "双语"),
            is_effects_only=(label == "特效"),
            referenced_fonts=[],
            warnings=warnings,
        )

    text = raw.decode(enc_res.encoding, errors="replace")

    if ext in (".ass", ".ssa"):
        referenced_fonts = extract_ass_referenced_fonts(text)
        events = _parse_ass_events(text)
    elif ext == ".srt":
        events = _parse_srt_events(text)
    elif ext == ".vtt":
        events = _parse_vtt_events(text)
    else:
        events = []

    label, is_bilingual, is_effects_only, ev_warnings, doc_stats = _analyze_events(
        events, ext, filename_hint, raw_stem
    )
    warnings.extend(ev_warnings)

    if label == "双语":
        is_bilingual = True
        bcp47, iso639_2 = _resolve_bilingual_codes(
            doc_stats["simp"], doc_stats["trad"], raw_stem
        )
    else:
        bcp47, iso639_2 = LANGUAGE_MAPPINGS.get(label, ("und", "und"))
    return SubtitleAnalysis(
        path=str(path),
        ext=ext,
        encoding=enc_res,
        language_label=label,
        bcp47=bcp47,
        iso639_2=iso639_2,
        is_bilingual=is_bilingual,
        is_effects_only=is_effects_only,
        referenced_fonts=referenced_fonts,
        warnings=warnings,
    )
