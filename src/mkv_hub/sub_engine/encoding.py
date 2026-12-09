"""Pure-Python byte-level subtitle encoding detection."""

from __future__ import annotations

from pathlib import Path

from mkv_hub.contracts import EncodingResult

# High-frequency Simplified Chinese characters (modern common + distinct simplified forms)
_COMMON_SIMP_CHARS: frozenset[str] = frozenset(
    "的一是在不了有和人这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工也能下过子说产种面而方后多定行学法所民得经十三之进着等部度家电力里如水化高自二理起小物现实加量都两体制机当使点从业本去把性好应开它合还因由其些然前外天政四日那社义事平形相全表间样与关各重新线内数正心反你明看原又么利比或但质气第向道命此变条只没结解问意建月公无系军很情者最立代想已通并提直题党程展五果料象员革位入常文总次品式活设及管特件长求老头基资边流路级少图山统接知较将组见计别她手角期根论运农指几九区强放决西被干做必战先回则任取据处队南给色光门即保治北造百规热领七海口东导器压志世金增争济阶油思术极交受联什认六共权收证改清己美再采转更单风切打白教速花带安场身车例真务具万每目至达走积示议声报斗完类八离华名确才科张信马节话米整空元况今集温传土许步群广石记需段研界拉林律叫且究观越织装影算低持音众书布复容儿须际商非验连断深难近矿千周委素技备半办青省列习响约支般史感劳便团往酸历市克何除消构府称太准精值号率族维划选标写存候毛亲快效斯院查江型眼王按格养易置派层片始却专状育厂京识适属圆包火住调满县局照参红细引听该铁价严"
    "这们说为会还对过时进样动发头见经实长开问现点电机关话请谢爱听写读买卖车门马鸟鱼飞云龙国学体业东华亲欢乐声边远难错认识记觉应该么谁两万亿没让从给将与无当于并虽吗战击伤护卫军师领导统权规则计划选择变化转换联系结构筑设备装运输传递达离弃兴胜败优劣热湿净脏旧轻细软圆弯红蓝绿银铜铁钢钱财宝贵贱穷买价数单复杂简专独众群类种属层阶区处环境场馆厂楼房窗灯纸笔书画图影响歌戏诗词语节页题标签号码证据报信闻评议谈讲诉辩吵闹泪脑肠灵魔圣农医药酸辣咸汤茶酒岛桥街村镇乡县省岁纪历梦忆晓猜疑托付还获帮防破坏建修补改换替加减乘除算称测验检视观察顾盼待候迎陪伴随追赶逃躲藏露隐聚断绝连续停息忙累难简杂乱齐浑浊纯虚实满盈亏缺够余极甚挺蛮颇微渐猛剧烈惨哀怒喜忧烦闷惊吓惧慌张紧松稳静吵闹乱急缓迟"
)

# High-frequency Traditional Chinese characters (modern common + distinct traditional forms)
_COMMON_TRAD_CHARS: frozenset[str] = frozenset(
    "的一是在不了有和人這中大為上個國我以要他時來用們生到作地於出就分對成會可主發年動同工也能下過子說產種面而方後多定行學法所民得經十三之進著等部度家電力裡如水化高自二理起小物現實加量都兩體制機當使點從業本去把性好應開它合還因由其些然前外天政四日那社義事平形相全表間樣與關各重新線內數正心反你明看原又麼利比或但質氣第向道命此變條只沒結解問意建月公無系軍很情者最立代想已通並提直題黨程展五果料象員革位入常文總次品式活設及管特件長求老頭基資邊流路級少圖山統接知較將組見計別她手角期根論運農指幾九區強放決西被幹做必戰先回則任取據處隊南給色光門即保治北造百規熱領七海口東導器壓志世金增爭濟階油思術極交受聯什認六共權收證改清己美再採轉更單風切打白教速花帶安場身車例真務具萬每目至達走積示議聲報鬥完類八離華名確才科張信馬節話米整空元況今集溫傳土許步群廣石記需段研界拉林律叫且究觀越織裝影算低持音眾書布復容兒須際商非驗連斷深難近礦千周委素技備半辦青省列習響約支般史感勞便團往酸歷市克何除消構府稱太準精值號率族維劃選標寫存候毛親快效斯院查江型眼王按格養易置派層片始卻專狀育廠京識適屬圓包火住調滿縣局照參紅細引聽該鐵價嚴"
    "這們說為會還對過時進樣動發頭見經實長開問現點電機關話請謝愛聽寫讀買賣車門馬鳥魚飛雲龍國學體業東華親歡樂聲邊遠難錯認識記覺應該麼誰兩萬億沒讓從給將與無當於並雖嗎戰擊傷護衛軍師領導統權規則計畫選擇變化轉換聯繫結構築設備裝運輸傳遞達離棄興勝敗優劣熱濕淨髒舊輕細軟圓彎紅藍綠銀銅鐵鋼錢財寶貴賤窮買價數單複雜簡專獨眾群類種屬層階區處環境場館廠樓房窗燈紙筆書畫圖影響歌戲詩詞語節頁題標籤號碼證據報信聞評議談講訴辯吵鬧淚腦腸靈魔聖農醫藥酸辣鹹湯茶酒島橋街村鎮鄉縣省歲紀歷夢憶曉猜疑託付還獲幫防破壞建修補改換替加減乘除算稱測驗檢視觀察顧盼待候迎陪伴隨追趕逃躲藏露隱聚斷絕連續停息忙累難簡雜亂齊渾濁純虛實滿盈虧缺夠餘極甚挺蠻頗微漸猛劇烈慘哀怒喜憂煩悶驚嚇懼慌張緊鬆穩靜吵鬧亂急緩遲裏隻"
)

_CJK_PUNCTUATION: frozenset[str] = frozenset(
    "，。！？；：「」『』（）【】《》、…—～·　"
)

_CANDIDATE_ENCODINGS: tuple[str, ...] = ("gb18030", "big5", "shift_jis")


def _is_hiragana(ch: str) -> bool:
    return "\u3040" <= ch <= "\u309f"


def _is_katakana(ch: str) -> bool:
    return "\u30a0" <= ch <= "\u30ff"


def _is_halfwidth_katakana(ch: str) -> bool:
    return "\uff65" <= ch <= "\uff9f"


def _is_pua_or_rare_ext(ch: str) -> bool:
    cp = ord(ch)
    return (
        0xE000 <= cp <= 0xF8FF
        or 0x3400 <= cp <= 0x4DBF
        or 0x20000 <= cp <= 0x2FA1F
        or (0x0080 <= cp <= 0x009F)
    )


def _score_decoded_text(text: str, enc: str) -> float:
    """Score decoded text for plausibility under candidate encoding `enc`."""
    non_ascii = [ch for ch in text if ord(ch) >= 0x80]
    if not non_ascii:
        return 0.0

    total = len(non_ascii)
    repl_count = sum(1 for ch in non_ascii if ch == "\ufffd")
    valid_count = total - repl_count

    pua_count = sum(1 for ch in non_ascii if _is_pua_or_rare_ext(ch))
    punct_count = sum(1 for ch in non_ascii if ch in _CJK_PUNCTUATION)

    kana_count = sum(1 for ch in non_ascii if _is_hiragana(ch) or _is_katakana(ch))
    hw_kana_count = sum(1 for ch in non_ascii if _is_halfwidth_katakana(ch))
    simp_hit = sum(1 for ch in non_ascii if ch in _COMMON_SIMP_CHARS)
    trad_hit = sum(1 for ch in non_ascii if ch in _COMMON_TRAD_CHARS)

    invalid_ratio = repl_count / total
    pua_ratio = pua_count / total
    punct_ratio = punct_count / total

    if enc == "shift_jis":
        # Shift_JIS text strongly exhibits fullwidth hiragana/katakana + common kanji.
        # Halfwidth katakana (0xA1-0xDF) spikes artificially when GB18030/Big5 bytes are misread as Shift_JIS.
        kana_ratio = kana_count / total
        hw_ratio = hw_kana_count / total
        common_kanji = sum(
            1 for ch in non_ascii if (ch in _COMMON_SIMP_CHARS or ch in _COMMON_TRAD_CHARS)
        )
        hit_ratio = (kana_count * 1.4 + common_kanji * 0.7) / total
        no_kana_penalty = 0.25 if (total >= 20 and kana_ratio < 0.05) else 0.0
        hw_penalty = 2.0 * hw_ratio if hw_ratio > 0.10 else 0.0
        score = (
            1.2 * (valid_count / total)
            + 2.5 * hit_ratio
            + 0.4 * punct_ratio
            - 5.0 * invalid_ratio
            - 2.5 * pua_ratio
            - no_kana_penalty
            - hw_penalty
        )
        return score

    if enc == "gb18030":
        hit_ratio = simp_hit / total
        # Japanese Shift_JIS decoded as GB18030 yields almost zero common Chinese chars and zero kana
        score = (
            1.0 * (valid_count / total)
            + 2.8 * hit_ratio
            + 0.5 * punct_ratio
            - 5.0 * invalid_ratio
            - 2.5 * pua_ratio
        )
        return score

    # big5
    hit_ratio = trad_hit / total
    score = (
        1.0 * (valid_count / total)
        + 2.8 * hit_ratio
        + 0.5 * punct_ratio
        - 5.0 * invalid_ratio
        - 2.5 * pua_ratio
    )
    return score


def _detect_bomless_utf16(raw: bytes) -> str | None:
    if len(raw) < 8 or len(raw) % 2 != 0:
        return None
    sample = raw[:4096]
    even_zeros = sum(1 for i in range(0, len(sample), 2) if sample[i] == 0)
    odd_zeros = sum(1 for i in range(1, len(sample), 2) if sample[i] == 0)
    half = len(sample) // 2
    if odd_zeros > half * 0.4 and even_zeros < half * 0.05:
        return "utf-16-le"
    if even_zeros > half * 0.4 and odd_zeros < half * 0.05:
        return "utf-16-be"
    return None


def detect_encoding_bytes(raw: bytes, ext: str = "") -> EncodingResult:
    """Detect encoding from raw bytes."""
    ext_low = ext.lower()
    if ext_low == ".sup":
        return EncodingResult(
            encoding="binary",
            has_bom=False,
            confidence=1.0,
            needs_transcode=False,
        )

    if not raw:
        return EncodingResult(
            encoding="utf-8",
            has_bom=False,
            confidence=1.0,
            needs_transcode=False,
        )

    # 1. BOM checks (longest first)
    if raw.startswith(b"\xff\xfe\x00\x00"):
        return EncodingResult("utf-32-le", has_bom=True, confidence=1.0, needs_transcode=True)
    if raw.startswith(b"\x00\x00\xfe\xff"):
        return EncodingResult("utf-32-be", has_bom=True, confidence=1.0, needs_transcode=True)
    if raw.startswith(b"\xef\xbb\xbf"):
        return EncodingResult("utf-8-sig", has_bom=True, confidence=1.0, needs_transcode=False)
    if raw.startswith(b"\xff\xfe"):
        return EncodingResult("utf-16-le", has_bom=True, confidence=1.0, needs_transcode=True)
    if raw.startswith(b"\xfe\xff"):
        return EncodingResult("utf-16-be", has_bom=True, confidence=1.0, needs_transcode=True)

    # 2. BOM-less UTF-16 heuristic
    utf16_guess = _detect_bomless_utf16(raw)
    if utf16_guess:
        try:
            raw.decode(utf16_guess, errors="strict")
            return EncodingResult(utf16_guess, has_bom=False, confidence=0.92, needs_transcode=True)
        except UnicodeDecodeError:
            pass

    # 3. Strict UTF-8 check
    try:
        decoded_utf8 = raw.decode("utf-8", errors="strict")
        has_non_ascii = any(ord(ch) >= 0x80 for ch in decoded_utf8)
        return EncodingResult(
            encoding="utf-8",
            has_bom=False,
            confidence=1.0 if has_non_ascii else 0.98,
            needs_transcode=False,
        )
    except UnicodeDecodeError:
        pass

    # 4. Competitive scoring: GB18030 vs Big5 vs Shift_JIS
    sample = raw[:262_144]
    scores: list[tuple[float, str]] = []
    for enc in _CANDIDATE_ENCODINGS:
        decoded = sample.decode(enc, errors="replace")
        sc = _score_decoded_text(decoded, enc)
        scores.append((sc, enc))

    scores.sort(key=lambda item: item[0], reverse=True)
    best_score, best_enc = scores[0]
    second_score = scores[1][0] if len(scores) > 1 else 0.0
    margin = max(0.0, best_score - second_score)
    confidence = min(0.99, max(0.35, 0.55 + margin * 0.25))

    return EncodingResult(
        encoding=best_enc,
        has_bom=False,
        confidence=round(confidence, 4),
        needs_transcode=True,
    )


def detect_encoding(file_path: str) -> EncodingResult:
    """Detect character encoding of a subtitle file."""
    path = Path(file_path)
    raw = path.read_bytes()
    return detect_encoding_bytes(raw, ext=path.suffix)