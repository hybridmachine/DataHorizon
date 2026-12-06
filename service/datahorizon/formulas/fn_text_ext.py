# SPDX-License-Identifier: GPL-3.0-only
"""Phase 2C extended Excel Text functions (21 functions)."""

from datetime import date, datetime, time
from decimal import Context, Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import math
import re

from ..temporal import Temporal, to_serial
from .coercion import (
    MAX_TEXT_BYTES,
    MAX_TEXT_CHARACTERS,
    NUMBER_TEXT,
    bounded_text,
    bounded_text_size,
    scalar_text,
    to_number,
)
from .arrays import ArrayValue
from .errors import CELL_ERRORS, FormulaError
from .evaluator import RangeValue
from .refs import ReferenceValue
from .registry import register_function


# ---------------------------------------------------------------------------
# ASC / DBCS character tables (full-width <-> half-width ASCII & Katakana)
# ---------------------------------------------------------------------------

_FW_TO_HW_SINGLE: dict[str, str] = {
    "\u3000": " ",
    "\u3002": "\uff61",  # 。 -> ｡
    "\u300c": "\uff62",  # 「 -> ｢
    "\u300d": "\uff63",  # 」 -> ｣
    "\u3001": "\uff64",  # 、 -> ､
    "\u30fb": "\uff65",  # ・ -> ･
    "\u30f2": "\uff66",  # ヲ -> ｦ
    "\u30a1": "\uff67",  # ァ -> ｧ
    "\u30a3": "\uff68",  # ィ -> ｨ
    "\u30a5": "\uff69",  # ゥ -> ｩ
    "\u30a7": "\uff6a",  # ェ -> ｪ
    "\u30a9": "\uff6b",  # ォ -> ｫ
    "\u30e3": "\uff6c",  # ャ -> ｬ
    "\u30e5": "\uff6d",  # ュ -> ｭ
    "\u30e7": "\uff6e",  # ョ -> ｮ
    "\u30c3": "\uff6f",  # ッ -> ｯ
    "\u30fc": "\uff70",  # ー -> ｰ
    "\u30a2": "\uff71",  # ア -> ｱ
    "\u30a4": "\uff72",  # イ -> ｲ
    "\u30a6": "\uff73",  # ウ -> ｳ
    "\u30a8": "\uff74",  # エ -> ｴ
    "\u30aa": "\uff75",  # オ -> ｵ
    "\u30ab": "\uff76",  # カ -> ｶ
    "\u30ad": "\uff77",  # キ -> ｷ
    "\u30af": "\uff78",  # ク -> ｸ
    "\u30b1": "\uff79",  # ケ -> ｹ
    "\u30b3": "\uff7a",  # コ -> ｺ
    "\u30b5": "\uff7b",  # サ -> ｻ
    "\u30b7": "\uff7c",  # シ -> ｼ
    "\u30b9": "\uff7d",  # ス -> ｽ
    "\u30bb": "\uff7e",  # セ -> ｾ
    "\u30bd": "\uff7f",  # ソ -> ｿ
    "\u30bf": "\uff80",  # タ -> ﾀ
    "\u30c1": "\uff81",  # チ -> ﾁ
    "\u30c4": "\uff82",  # ツ -> ﾂ
    "\u30c6": "\uff83",  # テ -> ﾃ
    "\u30c8": "\uff84",  # ト -> ﾄ
    "\u30ca": "\uff85",  # ナ -> ﾅ
    "\u30cb": "\uff86",  # ニ -> ﾆ
    "\u30cc": "\uff87",  # ヌ -> ﾇ
    "\u30cd": "\uff88",  # ネ -> ﾈ
    "\u30ce": "\uff89",  # ノ -> ﾉ
    "\u30cf": "\uff8a",  # ハ -> ﾊ
    "\u30d2": "\uff8b",  # ヒ -> ﾋ
    "\u30d5": "\uff8c",  # フ -> ﾌ
    "\u30d8": "\uff8d",  # ヘ -> ﾍ
    "\u30db": "\uff8e",  # ホ -> ﾎ
    "\u30de": "\uff8f",  # マ -> ﾏ
    "\u30df": "\uff90",  # ミ -> ﾐ
    "\u30e0": "\uff91",  # ム -> ﾑ
    "\u30e1": "\uff92",  # メ -> ﾒ
    "\u30e2": "\uff93",  # モ -> ﾓ
    "\u30e4": "\uff94",  # ヤ -> ﾔ
    "\u30e6": "\uff95",  # ユ -> ﾕ
    "\u30e8": "\uff96",  # ヨ -> ﾖ
    "\u30e9": "\uff97",  # ラ -> ﾗ
    "\u30ea": "\uff98",  # リ -> ﾘ
    "\u30eb": "\uff99",  # ル -> ﾙ
    "\u30ec": "\uff9a",  # レ -> ﾚ
    "\u30ed": "\uff9b",  # ロ -> ﾛ
    "\u30ef": "\uff9c",  # ワ -> ﾜ
    "\u30f3": "\uff9d",  # ン -> ﾝ
    "\u309b": "\uff9e",  # ゛ -> ﾞ
    "\u309c": "\uff9f",  # ゜ -> ﾟ
    "\uffe0": "\u00a2",  # ￠ -> ¢
    "\uffe1": "\u00a3",  # ￡ -> £
    "\uffe2": "\u00ac",  # ￢ -> ¬
    "\uffe3": "\u00af",  # ￣ -> ¯
    "\uffe4": "\u00a6",  # ￤ -> ¦
    "\uffe5": "\u00a5",  # ￥ -> ¥
    "\uffe6": "\u20a9",  # ￦ -> ₩
}

_FW_TO_HW_VOICED: dict[str, str] = {
    "\u30f4": "\uff73\uff9e",  # ヴ -> ｳﾞ
    "\u30ac": "\uff76\uff9e",  # ガ -> ｶﾞ
    "\u30ae": "\uff77\uff9e",  # ギ -> ｷﾞ
    "\u30b0": "\uff78\uff9e",  # グ -> ｸﾞ
    "\u30b2": "\uff79\uff9e",  # ゲ -> ｹﾞ
    "\u30b4": "\uff7a\uff9e",  # ゴ -> ｺﾞ
    "\u30b6": "\uff7b\uff9e",  # ザ -> ｻﾞ
    "\u30b8": "\uff7c\uff9e",  # ジ -> ｼﾞ
    "\u30ba": "\uff7d\uff9e",  # ズ -> ｽﾞ
    "\u30bc": "\uff7e\uff9e",  # ゼ -> ｾﾞ
    "\u30be": "\uff7f\uff9e",  # ゾ -> ｿﾞ
    "\u30c0": "\uff80\uff9e",  # ダ -> ﾀﾞ
    "\u30c2": "\uff81\uff9e",  # ヂ -> ﾁﾞ
    "\u30c5": "\uff82\uff9e",  # ヅ -> ﾂﾞ
    "\u30c7": "\uff83\uff9e",  # デ -> ﾃﾞ
    "\u30c9": "\uff84\uff9e",  # ド -> ﾄﾞ
    "\u30d0": "\uff8a\uff9e",  # バ -> ﾊﾞ
    "\u30d3": "\uff8b\uff9e",  # ビ -> ﾋﾞ
    "\u30d6": "\uff8c\uff9e",  # ブ -> ﾌﾞ
    "\u30d9": "\uff8d\uff9e",  # ベ -> ﾍﾞ
    "\u30dc": "\uff8e\uff9e",  # ボ -> ﾎﾞ
    "\u30d1": "\uff8a\uff9f",  # パ -> ﾊﾟ
    "\u30d4": "\uff8b\uff9f",  # ピ -> ﾋﾟ
    "\u30d7": "\uff8c\uff9f",  # プ -> ﾌﾟ
    "\u30da": "\uff8d\uff9f",  # ペ -> ﾍﾟ
    "\u30dd": "\uff8e\uff9f",  # ポ -> ﾎﾟ
}

_ASC_MAP: dict[int, str] = {
    **{code: chr(code - 0xFEE0) for code in range(0xFF01, 0xFF5F)},
    **{ord(k): v for k, v in _FW_TO_HW_SINGLE.items()},
    **{ord(k): v for k, v in _FW_TO_HW_VOICED.items()},
}

_HW_TO_FW_SINGLE: dict[str, str] = {
    " ": "\u3000",
    **{chr(code): chr(code + 0xFEE0) for code in range(0x0021, 0x007F)},
    **{v: k for k, v in _FW_TO_HW_SINGLE.items() if len(v) == 1},
}

_HW_TO_FW_VOICED: dict[str, str] = {v: k for k, v in _FW_TO_HW_VOICED.items()}

# ---------------------------------------------------------------------------
# CLEAN / CHAR / CODE / BAHTTEXT constants
# ---------------------------------------------------------------------------

_CLEAN_TABLE = str.maketrans("", "", "".join(chr(i) for i in range(32)))
_CP1252_UNDEFINED = frozenset((129, 141, 143, 144, 157))

_THAI_DIGITS = ("", "หนึ่ง", "สอง", "สาม", "สี่", "ห้า", "หก", "เจ็ด", "แปด", "เก้า")
_THAI_POSITIONS = ("", "สิบ", "ร้อย", "พัน", "หมื่น", "แสน")

# ---------------------------------------------------------------------------
# Regex safety & VALUE parsing constants
# ---------------------------------------------------------------------------

_MAX_REGEX_PATTERN_LEN = 1_024

_MONTH_NAMES = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_ISO_DATETIME_RE = re.compile(
    r"^(\d{4})-(\d{1,2})-(\d{1,2})[T ](\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?$"
)
_TIME_RE = re.compile(
    r"^(\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?(?:\s*(AM|PM))?$",
    re.IGNORECASE,
)
_SLASH_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_D_MON_Y_RE = re.compile(r"^(\d{1,2})[- ]([A-Za-z]{3,9})[- ,]+(\d{4})$")
_MON_D_Y_RE = re.compile(r"^([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})$")
_GROUPED_NUM_RE = re.compile(
    r"^(?:\d{1,3}(?:,\d{3})*(?:\.\d*)?|\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$"
)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _is_missing(node) -> bool:
    return node[0] == "missing"


def _optional_int(calc, args, index: int, sheet: str, default: int) -> int:
    if len(args) <= index or _is_missing(args[index]):
        return default
    return math.trunc(to_number(calc.scalar_value(args[index], sheet)))


def _finite(value: float, message: str = "Non-finite numeric result") -> float:
    if not math.isfinite(value):
        raise FormulaError("#NUM!", message)
    return 0.0 if value == 0 else float(value)


def _thai_int_words(n: int) -> str:
    """Convert a positive integer into Thai currency wording (exact Excel BAHTTEXT rules)."""
    if n == 0:
        return ""
    digits = str(n)
    length = len(digits)
    parts: list[str] = []
    seen_nonzero = False
    for idx, ch in enumerate(digits):
        d = ord(ch) - 48
        rev_pos = length - 1 - idx
        pos_in_group = rev_pos % 6
        if d != 0:
            if pos_in_group == 0:
                if d == 1 and seen_nonzero:
                    parts.append("เอ็ด")
                else:
                    parts.append(_THAI_DIGITS[d])
            elif pos_in_group == 1:
                if d == 1:
                    parts.append("สิบ")
                elif d == 2:
                    parts.append("ยี่สิบ")
                else:
                    parts.append(_THAI_DIGITS[d] + "สิบ")
            else:
                parts.append(_THAI_DIGITS[d] + _THAI_POSITIONS[pos_in_group])
            seen_nonzero = True
        if pos_in_group == 0 and rev_pos > 0 and seen_nonzero:
            parts.append("ล้าน")
    return "".join(parts)


def _read_quantifier(pattern: str, pos: int) -> tuple[bool, bool, bool, int]:
    """Return (is_repeating_gt1, is_unbounded, is_optional, next_pos) for a quantifier at pos."""
    if pos >= len(pattern):
        return False, False, False, pos
    ch = pattern[pos]
    if ch == "*":
        nxt = pos + 1
        if nxt < len(pattern) and pattern[nxt] in ("?", "+"):
            nxt += 1
        return True, True, True, nxt
    if ch == "+":
        nxt = pos + 1
        if nxt < len(pattern) and pattern[nxt] in ("?", "+"):
            nxt += 1
        return True, True, False, nxt
    if ch == "?":
        nxt = pos + 1
        if nxt < len(pattern) and pattern[nxt] in ("?", "+"):
            nxt += 1
        return False, False, True, nxt
    if ch == "{":
        m = re.match(r"\{(\d*)(?:,(\d*))?\}([?+]?)", pattern[pos:])
        if m and (m.group(1) or m.group(2)):
            lo = int(m.group(1)) if m.group(1) else 0
            hi_raw = m.group(2)
            if hi_raw is None:
                is_rep = lo > 1
                is_unbounded = False
            elif hi_raw == "":
                is_rep = True
                is_unbounded = True
            else:
                is_rep = int(hi_raw) > 1
                is_unbounded = False
            return is_rep, is_unbounded, lo == 0, pos + m.end()
    return False, False, False, pos


def _read_quantifier_repeat(pattern: str, pos: int) -> tuple[bool, int]:
    """Return (is_repeating_gt1, next_pos) if pattern[pos] starts a quantifier."""
    is_rep, _, _, nxt = _read_quantifier(pattern, pos)
    return is_rep, nxt


class _RegexFrame:
    __slots__ = (
        "has_inner_rep",
        "has_backref",
        "has_alt",
        "has_unsafe_alt",
        "branch_tokens",
        "adj_run",
        "last_adj_kind",
        "first_adj_kind",
        "is_pure_adj",
        "is_lookaround",
    )

    def __init__(self, *, is_lookaround: bool = False) -> None:
        self.has_inner_rep = False
        self.has_backref = False
        self.has_alt = False
        self.has_unsafe_alt = False
        self.branch_tokens: list[list[str | None]] = [[]]
        self.adj_run = 0
        self.last_adj_kind: str | tuple[str, str] | None = None
        self.first_adj_kind: str | tuple[str, str] | None = None
        self.is_pure_adj = True
        self.is_lookaround = is_lookaround


def _regex_atoms_overlap(
    left: str | tuple[str, str] | None,
    right: str | tuple[str, str] | None,
) -> bool:
    if left is None or right is None:
        return False
    if left == "broad" or right == "broad":
        return True
    return left == right


def _validate_regex_safety(pattern: str, *, case_insensitive: bool = False) -> None:
    """Guard against oversized patterns, nested quantifiers, repeated alternations, and ReDoS."""
    if len(pattern) > _MAX_REGEX_PATTERN_LEN:
        raise FormulaError("#LIMIT!", f"Regex pattern exceeds {_MAX_REGEX_PATTERN_LEN} characters")

    stack: list[_RegexFrame] = [_RegexFrame()]
    ignore_case = case_insensitive
    broad_unbounded = 0
    lit_unbounded: dict[str, int] = {}
    pos = 0
    n = len(pattern)

    def _record_atom(
        atom_kind: str | tuple[str, str],
        *,
        is_rep: bool,
        is_unbounded: bool,
        is_optional: bool,
        has_quant: bool,
        lit_char: str | None = None,
    ) -> None:
        nonlocal broad_unbounded
        frame = stack[-1]
        if lit_char is not None and not has_quant:
            frame.branch_tokens[-1].append(lit_char)
        else:
            frame.branch_tokens[-1].append(None)

        if is_rep:
            frame.has_inner_rep = True

        if is_unbounded:
            if atom_kind == "broad":
                broad_unbounded += 1
                if broad_unbounded >= 4:
                    raise FormulaError(
                        "#LIMIT!",
                        "Regex pattern contains excessive unbounded quantifiers",
                    )
                norm_kind: str | tuple[str, str] = "broad"
            else:
                ch = atom_kind[1]
                key = ch.casefold() if ignore_case else ch
                lit_unbounded[key] = lit_unbounded.get(key, 0) + 1
                if lit_unbounded[key] >= 4:
                    raise FormulaError(
                        "#LIMIT!",
                        "Regex pattern contains excessive unbounded quantifiers on overlapping atoms",
                    )
                norm_kind = ("lit", key)

            if frame.adj_run > 0 and _regex_atoms_overlap(frame.last_adj_kind, norm_kind):
                frame.adj_run += 1
            else:
                frame.adj_run = 1
                if frame.is_pure_adj and frame.first_adj_kind is None:
                    frame.first_adj_kind = norm_kind
            frame.last_adj_kind = norm_kind
            if frame.adj_run >= 3:
                raise FormulaError(
                    "#LIMIT!",
                    "Regex pattern contains excessive adjacent unbounded quantifiers",
                )
        elif not is_optional:
            frame.adj_run = 0
            frame.last_adj_kind = None
            frame.is_pure_adj = False

    while pos < n:
        ch = pattern[pos]
        if ch == "\\":
            if pos + 1 >= n:
                pos += 1
                continue
            esc = pattern[pos + 1]
            if esc.isdigit() and esc != "0":
                stack[-1].has_backref = True
                pos += 2
                q_start = pos
                is_rep, is_unbounded, is_optional, pos = _read_quantifier(pattern, pos)
                _record_atom(
                    "broad",
                    is_rep=is_rep,
                    is_unbounded=is_unbounded,
                    is_optional=is_optional,
                    has_quant=(pos > q_start),
                )
                continue
            if esc in ("b", "B", "A", "Z"):
                stack[-1].branch_tokens[-1].append(None)
                pos += 2
                continue
            if esc in ("d", "D", "w", "W", "s", "S"):
                pos += 2
                q_start = pos
                is_rep, is_unbounded, is_optional, pos = _read_quantifier(pattern, pos)
                _record_atom(
                    "broad",
                    is_rep=is_rep,
                    is_unbounded=is_unbounded,
                    is_optional=is_optional,
                    has_quant=(pos > q_start),
                )
                continue
            if esc == "x" and pos + 4 <= n:
                lit_tok = pattern[pos : pos + 4]
                pos += 4
            elif esc == "u" and pos + 6 <= n:
                lit_tok = pattern[pos : pos + 6]
                pos += 6
            elif esc == "U" and pos + 10 <= n:
                lit_tok = pattern[pos : pos + 10]
                pos += 10
            else:
                lit_tok = esc
                pos += 2
            q_start = pos
            is_rep, is_unbounded, is_optional, pos = _read_quantifier(pattern, pos)
            _record_atom(
                ("lit", lit_tok),
                is_rep=is_rep,
                is_unbounded=is_unbounded,
                is_optional=is_optional,
                has_quant=(pos > q_start),
                lit_char=lit_tok,
            )
            continue
        if ch == "[":
            pos += 1
            if pos < n and pattern[pos] == "^":
                pos += 1
            if pos < n and pattern[pos] == "]":
                pos += 1
            while pos < n and pattern[pos] != "]":
                if pattern[pos] == "\\":
                    pos += 2
                else:
                    pos += 1
            if pos < n:
                pos += 1
            q_start = pos
            is_rep, is_unbounded, is_optional, pos = _read_quantifier(pattern, pos)
            _record_atom(
                "broad",
                is_rep=is_rep,
                is_unbounded=is_unbounded,
                is_optional=is_optional,
                has_quant=(pos > q_start),
            )
            continue
        if ch == "(":
            pos += 1
            is_lookaround = False
            if pos < n and pattern[pos] == "?":
                pos += 1
                if pos < n and pattern[pos] == "#":
                    # Comment (?#...)
                    end = pattern.find(")", pos + 1)
                    if end == -1:
                        break
                    pos = end + 1
                    continue
                if pos < n and pattern[pos] == "P":
                    if pos + 1 < n and pattern[pos + 1] == "=":
                        # Named backreference (?P=name)
                        end = pattern.find(")", pos + 2)
                        if end == -1:
                            break
                        stack[-1].has_backref = True
                        pos = end + 1
                        q_start = pos
                        is_rep, is_unbounded, is_optional, pos = _read_quantifier(pattern, pos)
                        _record_atom(
                            "broad",
                            is_rep=is_rep,
                            is_unbounded=is_unbounded,
                            is_optional=is_optional,
                            has_quant=(pos > q_start),
                        )
                        continue
                    if pos + 1 < n and pattern[pos + 1] == "<":
                        end = pattern.find(">", pos + 2)
                        if end != -1:
                            pos = end + 1
                elif pos < n and pattern[pos] == ":":
                    pos += 1
                elif pos < n and pattern[pos] in ("=", "!"):
                    is_lookaround = True
                    pos += 1
                elif pos + 1 < n and pattern[pos] == "<" and pattern[pos + 1] in ("=", "!"):
                    is_lookaround = True
                    pos += 2
                elif pos < n and pattern[pos] in "aiLmsux-":
                    flag_start = pos
                    while pos < n and pattern[pos] in "aiLmsux-":
                        pos += 1
                    flags_part = pattern[flag_start:pos]
                    enabled_flags = flags_part.split("-", 1)[0]
                    if "i" in enabled_flags:
                        ignore_case = True
                    if pos < n and pattern[pos] == ")":
                        pos += 1
                        continue
                    if pos < n and pattern[pos] == ":":
                        pos += 1
            stack.append(_RegexFrame(is_lookaround=is_lookaround))
            continue
        if ch == "|":
            frame = stack[-1]
            frame.has_alt = True
            frame.branch_tokens.append([])
            frame.adj_run = 0
            frame.last_adj_kind = None
            frame.is_pure_adj = False
            pos += 1
            continue
        if ch == ")":
            pos += 1
            if len(stack) > 1:
                child = stack.pop()
            else:
                child = _RegexFrame()
            group_unsafe_alt = child.has_unsafe_alt
            if child.has_alt and not group_unsafe_alt:
                seen_chars: set[str] = set()
                for branch in child.branch_tokens:
                    if len(branch) != 1 or branch[0] is None:
                        group_unsafe_alt = True
                        break
                    key = branch[0].casefold() if ignore_case else branch[0]
                    if key in seen_chars:
                        group_unsafe_alt = True
                        break
                    seen_chars.add(key)

            q_start = pos
            is_rep, is_unbounded, is_optional, pos = _read_quantifier(pattern, pos)
            if is_rep:
                if child.has_inner_rep or child.has_backref:
                    raise FormulaError(
                        "#LIMIT!",
                        "Regex pattern rejected due to nested quantifiers or repeated backreferences",
                    )
                if group_unsafe_alt:
                    raise FormulaError(
                        "#LIMIT!",
                        "Regex pattern rejected due to repeated alternation",
                    )

            parent = stack[-1]
            parent.branch_tokens[-1].append(None)
            if is_rep or child.has_inner_rep:
                parent.has_inner_rep = True
            if child.has_backref:
                parent.has_backref = True
            if group_unsafe_alt:
                parent.has_unsafe_alt = True

            if is_unbounded:
                broad_unbounded += 1
                if broad_unbounded >= 4:
                    raise FormulaError(
                        "#LIMIT!",
                        "Regex pattern contains excessive unbounded quantifiers",
                    )
                if parent.adj_run > 0 and _regex_atoms_overlap(parent.last_adj_kind, "broad"):
                    parent.adj_run += 1
                else:
                    parent.adj_run = 1
                    if parent.is_pure_adj and parent.first_adj_kind is None:
                        parent.first_adj_kind = "broad"
                parent.last_adj_kind = "broad"
                if parent.adj_run >= 3:
                    raise FormulaError(
                        "#LIMIT!",
                        "Regex pattern contains excessive adjacent unbounded quantifiers",
                    )
            elif child.is_lookaround:
                pass
            elif child.is_pure_adj and child.adj_run > 0:
                if parent.adj_run > 0 and _regex_atoms_overlap(parent.last_adj_kind, child.first_adj_kind):
                    parent.adj_run += child.adj_run
                else:
                    parent.adj_run = child.adj_run
                    if parent.is_pure_adj and parent.first_adj_kind is None:
                        parent.first_adj_kind = child.first_adj_kind
                parent.last_adj_kind = child.last_adj_kind
                if parent.adj_run >= 3:
                    raise FormulaError(
                        "#LIMIT!",
                        "Regex pattern contains excessive adjacent unbounded quantifiers",
                    )
            elif not is_optional:
                parent.adj_run = child.adj_run
                parent.last_adj_kind = child.last_adj_kind if child.adj_run > 0 else None
                parent.is_pure_adj = False
            continue
        if ch == ".":
            pos += 1
            q_start = pos
            is_rep, is_unbounded, is_optional, pos = _read_quantifier(pattern, pos)
            _record_atom(
                "broad",
                is_rep=is_rep,
                is_unbounded=is_unbounded,
                is_optional=is_optional,
                has_quant=(pos > q_start),
            )
            continue
        if ch in ("^", "$"):
            stack[-1].branch_tokens[-1].append(None)
            pos += 1
            continue
        if ch in ("*", "+", "?", "{"):
            # Bare quantifier (syntax error will be caught by re.compile)
            pos += 1
            continue
        pos += 1
        q_start = pos
        is_rep, is_unbounded, is_optional, pos = _read_quantifier(pattern, pos)
        _record_atom(
            ("lit", ch),
            is_rep=is_rep,
            is_unbounded=is_unbounded,
            is_optional=is_optional,
            has_quant=(pos > q_start),
            lit_char=ch,
        )


def _compile_regex(pattern: str, case_sensitivity: int) -> re.Pattern:
    if case_sensitivity not in (0, 1):
        raise FormulaError("#VALUE!", "case_sensitivity must be 0 (case-sensitive) or 1 (case-insensitive)")
    _validate_regex_safety(pattern, case_insensitive=(case_sensitivity == 1))
    flags = re.IGNORECASE if case_sensitivity == 1 else 0
    try:
        return re.compile(pattern, flags)
    except re.error as error:
        raise FormulaError("#VALUE!", f"Invalid regular expression: {error}") from error


def _expand_regex_replacement(match: re.Match, replacement: str) -> str:
    """Expand Excel/PCRE2 replacement tokens ($0, $&, $1..$99, ${n}, $$) safely."""
    if "$" not in replacement:
        return replacement
    out: list[str] = []
    pos = 0
    n = len(replacement)
    num_groups = match.re.groups
    while pos < n:
        ch = replacement[pos]
        if ch != "$" or pos + 1 >= n:
            out.append(ch)
            pos += 1
            continue
        nxt = replacement[pos + 1]
        if nxt == "$":
            out.append("$")
            pos += 2
            continue
        if nxt == "&":
            out.append(match.group(0))
            pos += 2
            continue
        if nxt == "{":
            end = replacement.find("}", pos + 2)
            if end != -1:
                token = replacement[pos + 2 : end]
                if token.isdigit():
                    idx = int(token)
                    if idx == 0:
                        out.append(match.group(0))
                    elif 1 <= idx <= num_groups:
                        out.append(match.group(idx) or "")
                    pos = end + 1
                    continue
                if token in match.re.groupindex:
                    out.append(match.group(token) or "")
                    pos = end + 1
                    continue
        if nxt.isdigit():
            if pos + 2 < n and replacement[pos + 2].isdigit():
                two = int(replacement[pos + 1 : pos + 3])
                if 1 <= two <= num_groups:
                    out.append(match.group(two) or "")
                    pos += 3
                    continue
            one = int(nxt)
            if one == 0:
                out.append(match.group(0))
                pos += 2
                continue
            if 1 <= one <= num_groups:
                out.append(match.group(one) or "")
                pos += 2
                continue
            # Unmatched group number expands to empty string in PCRE2
            pos += 2
            continue
        out.append("$")
        pos += 1
    return "".join(out)


def _find_delimiter_spans(calc, text: str, delimiter: str, match_mode: int, reverse: bool) -> list[tuple[int, int]]:
    """Find non-overlapping (orig_start, orig_end) delimiter spans in scan order."""
    if match_mode == 0:
        spans: list[tuple[int, int]] = []
        dlen = len(delimiter)
        if not reverse:
            pos = 0
            steps = 0
            while pos <= len(text):
                steps += 1
                if steps % 64 == 0:
                    calc.check()
                idx = text.find(delimiter, pos)
                if idx < 0:
                    break
                spans.append((idx, idx + dlen))
                pos = idx + dlen
        else:
            end = len(text)
            steps = 0
            while end >= dlen:
                steps += 1
                if steps % 64 == 0:
                    calc.check()
                idx = text.rfind(delimiter, 0, end)
                if idx < 0:
                    break
                spans.append((idx, idx + dlen))
                end = idx
        return spans

    # Case-insensitive matching with exact Unicode origin mapping
    parts: list[str] = []
    origins: list[int] = []
    for orig_idx, ch in enumerate(text):
        if orig_idx % 256 == 0:
            calc.check()
        folded = ch.casefold()
        parts.append(folded)
        origins.extend([orig_idx] * len(folded))
    origins.append(len(text))
    folded_text = "".join(parts)
    folded_delim = delimiter.casefold()
    calc.text_work(folded_text)
    dlen = len(folded_delim)
    spans = []
    if not reverse:
        pos = 0
        steps = 0
        while pos <= len(folded_text):
            steps += 1
            if steps % 64 == 0:
                calc.check()
            idx = folded_text.find(folded_delim, pos)
            if idx < 0:
                break
            spans.append((origins[idx], origins[idx + dlen]))
            pos = idx + dlen
    else:
        end = len(folded_text)
        steps = 0
        while end >= dlen:
            steps += 1
            if steps % 64 == 0:
                calc.check()
            idx = folded_text.rfind(folded_delim, 0, end)
            if idx < 0:
                break
            spans.append((origins[idx], origins[idx + dlen]))
            end = idx
    return spans


def _text_before_after(calc, args, sheet: str, *, after: bool):
    text = calc.text_argument(args[0], sheet)
    delimiter = calc.text_argument(args[1], sheet)
    instance_num = _optional_int(calc, args, 2, sheet, 1)
    match_mode = _optional_int(calc, args, 3, sheet, 0)
    match_end = _optional_int(calc, args, 4, sheet, 0)
    has_fallback = len(args) >= 6 and not _is_missing(args[5])

    if instance_num == 0:
        raise FormulaError("#VALUE!", "instance_num cannot be zero")
    if match_mode not in (0, 1):
        raise FormulaError("#VALUE!", "match_mode must be 0 or 1")
    if match_end not in (0, 1):
        raise FormulaError("#VALUE!", "match_end must be 0 or 1")

    if delimiter == "":
        if not after:
            return bounded_text("" if instance_num > 0 else text)
        return bounded_text(text if instance_num > 0 else "")

    reverse = instance_num < 0
    wanted = abs(instance_num)
    spans = _find_delimiter_spans(calc, text, delimiter, match_mode, reverse)

    if wanted <= len(spans):
        start, end = spans[wanted - 1]
        return bounded_text(text[end:] if after else text[:start])

    if match_end == 1 and wanted == len(spans) + 1:
        if not reverse:
            return bounded_text("" if after else text)
        return bounded_text(text if after else "")

    if has_fallback:
        fallback = calc.scalar_value(args[5], sheet)
        if type(fallback) is str:
            return bounded_text(fallback)
        return 0 if fallback is None else fallback
    raise FormulaError("#N/A", "Delimiter was not found")


def _format_scalar_for_totext(value, strict: bool) -> str:
    if isinstance(value, FormulaError):
        if value.code not in CELL_ERRORS:
            raise value
        return value.code
    if value is None:
        return ""
    if isinstance(value, Temporal):
        return str(value)
    if type(value) is str:
        if strict:
            return '"' + value.replace('"', '""') + '"'
        return value
    if type(value) is bool:
        return "TRUE" if value else "FALSE"
    if type(value) in (int, float):
        return scalar_text(value)
    raise FormulaError("#VALUE!", "Unsupported value for text conversion")


def _parse_value_temporal(text: str) -> float | None:
    """Try parsing invariant ISO/US date, time, or datetime text into an Excel serial."""
    m = _ISO_DATE_RE.match(text)
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return float(to_serial(Temporal(d.isoformat(), "date")))
        except ValueError:
            return None

    m = _ISO_DATETIME_RE.match(text)
    if m:
        try:
            us = int(m.group(7).ljust(6, "0")) if m.group(7) else 0
            dt = datetime(
                int(m.group(1)),
                int(m.group(2)),
                int(m.group(3)),
                int(m.group(4)),
                int(m.group(5)),
                int(m.group(6) or 0),
                us,
            )
            return float(to_serial(Temporal(dt.isoformat(), "datetime")))
        except ValueError:
            return None

    m = _TIME_RE.match(text)
    if m:
        try:
            hour = int(m.group(1))
            minute = int(m.group(2))
            second = int(m.group(3) or 0)
            us = int(m.group(4).ljust(6, "0")) if m.group(4) else 0
            ampm = m.group(5)
            if ampm is not None:
                if not 1 <= hour <= 12:
                    return None
                ampm_u = ampm.upper()
                if ampm_u == "AM":
                    hour = 0 if hour == 12 else hour
                else:
                    hour = 12 if hour == 12 else hour + 12
            if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
                return None
            t = time(hour, minute, second, us)
            return float(to_serial(Temporal(t.isoformat(), "time")))
        except ValueError:
            return None

    m = _SLASH_DATE_RE.match(text)
    if m:
        try:
            d = date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
            return float(to_serial(Temporal(d.isoformat(), "date")))
        except ValueError:
            return None

    m = _D_MON_Y_RE.match(text)
    if m:
        month = _MONTH_NAMES.get(m.group(2).lower())
        if month is not None:
            try:
                d = date(int(m.group(3)), month, int(m.group(1)))
                return float(to_serial(Temporal(d.isoformat(), "date")))
            except ValueError:
                return None

    m = _MON_D_Y_RE.match(text)
    if m:
        month = _MONTH_NAMES.get(m.group(1).lower())
        if month is not None:
            try:
                d = date(int(m.group(3)), month, int(m.group(2)))
                return float(to_serial(Temporal(d.isoformat(), "date")))
            except ValueError:
                return None

    return None


def _parse_value_text(raw: str) -> float:
    text = raw.strip()
    if not text:
        raise FormulaError("#VALUE!", "VALUE cannot convert empty text")

    # Accounting parentheses: ($1,234.50) or (123)
    negative = False
    work = text
    if work.startswith("(") and work.endswith(")"):
        negative = True
        work = work[1:-1].strip()
        if not work or work[0] in ("+", "-"):
            raise FormulaError("#VALUE!", "Invalid signed accounting value")

    # Percent suffix
    is_percent = False
    if work.endswith("%"):
        is_percent = True
        work = work[:-1].strip()

    # Sign and invariant currency symbol ($)
    if not negative and work.startswith(("+", "-")):
        if work[0] == "-":
            negative = True
        work = work[1:].strip()
    if work.startswith("$"):
        work = work[1:].strip()
        if not negative and work.startswith(("+", "-")):
            if work[0] == "-":
                negative = True
            work = work[1:].strip()

    if _GROUPED_NUM_RE.fullmatch(work):
        clean = work.replace(",", "")
        try:
            with localcontext(Context(prec=50)):
                dec = Decimal(clean)
                if negative:
                    dec = -dec
                if is_percent:
                    dec = dec / Decimal(100)
                val = float(dec)
        except (InvalidOperation, OverflowError, ValueError) as error:
            raise FormulaError("#NUM!", "VALUE numeric overflow") from error
        return _finite(val, "VALUE numeric overflow")

    # Temporal fallback (only when no accounting/currency/percent decorators)
    if not negative and not is_percent and "$" not in text:
        serial = _parse_value_temporal(text)
        if serial is not None:
            return _finite(serial, "VALUE temporal serial overflow")

    raise FormulaError("#VALUE!", f"VALUE cannot parse {raw!r}")


# ---------------------------------------------------------------------------
# Registered Text functions (21 functions)
# ---------------------------------------------------------------------------


@register_function(
    "ASC",
    min_args=1,
    max_args=1,
    signature="ASC(text)",
    summary="Convert full-width (double-byte) ASCII and Katakana characters to half-width.",
    rules="One scalar argument converted via invariant Text spelling. Converts full-width ASCII (U+FF01–U+FF5E), ideographic space (U+3000), and full-width Katakana to half-width equivalents; other characters remain unchanged. Output bounded to 32,767 characters / 64 KiB UTF-8.",
    category="Text",
    example=('=ASC("\uff25\uff38\uff23\uff25\uff2c")', "EXCEL"),
)
def fn_asc(calc, args, sheet):
    text = calc.text_argument(args[0], sheet)
    result = text.translate(_ASC_MAP)
    calc.check()
    return bounded_text(result)


@register_function(
    "DBCS",
    min_args=1,
    max_args=1,
    signature="DBCS(text)",
    summary="Convert half-width (single-byte) ASCII and Katakana characters to full-width.",
    rules="One scalar argument converted via invariant Text spelling. Converts half-width ASCII (U+0020–U+007E) and half-width Katakana (U+FF61–U+FF9F, combining voiced/semi-voiced marks) to full-width equivalents. Output bounded to 32,767 characters / 64 KiB UTF-8.",
    category="Text",
    example=('=DBCS("EXCEL")', "\uff25\uff38\uff23\uff25\uff2c"),
    xlfn="_xlfn.",
)
def fn_dbcs(calc, args, sheet):
    text = calc.text_argument(args[0], sheet)
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if i % 256 == 0:
            calc.check()
        if i + 1 < n and text[i + 1] in ("\uff9e", "\uff9f"):
            pair = text[i : i + 2]
            if pair in _HW_TO_FW_VOICED:
                out.append(_HW_TO_FW_VOICED[pair])
                i += 2
                continue
        ch = text[i]
        out.append(_HW_TO_FW_SINGLE.get(ch, ch))
        i += 1
    return bounded_text("".join(out))


@register_function(
    "BAHTTEXT",
    min_args=1,
    max_args=1,
    signature="BAHTTEXT(number)",
    summary="Convert a number to Thai Baht currency text.",
    rules="One scalar numeric argument (coercing numeric Text and Booleans), rounded half away from zero to 2 decimal places (satang). Uses exact Thai Baht wording (ศูนย์, เอ็ด, ยี่สิบ, ล้าน, บาทถ้วน, สตางค์, ลบ prefix for negatives). Magnitudes >= 10^15 return #NUM!.",
    category="Text",
    example=("=BAHTTEXT(1234)", "หนึ่งพันสองร้อยสามสิบสี่บาทถ้วน"),
)
def fn_bahttext(calc, args, sheet):
    num = to_number(calc.scalar_value(args[0], sheet), allow_text=True)
    if abs(num) >= 1e15:
        raise FormulaError("#NUM!", "BAHTTEXT magnitude exceeds supported range")
    try:
        with localcontext(Context(prec=40)):
            dec = Decimal(str(num)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as error:
        raise FormulaError("#NUM!", "BAHTTEXT conversion failed") from error
    negative = dec < 0
    total_satang = int((abs(dec) * 100).to_integral_value())
    if total_satang == 0:
        return "ศูนย์บาทถ้วน"
    baht, satang = divmod(total_satang, 100)
    prefix = "ลบ" if negative else ""
    if baht > 0 and satang == 0:
        result = f"{prefix}{_thai_int_words(baht)}บาทถ้วน"
    elif baht > 0:
        result = f"{prefix}{_thai_int_words(baht)}บาท{_thai_int_words(satang)}สตางค์"
    else:
        result = f"{prefix}{_thai_int_words(satang)}สตางค์"
    return bounded_text(result)


@register_function(
    "CHAR",
    min_args=1,
    max_args=1,
    signature="CHAR(number)",
    summary="Return the Windows-1252 character for a code from 1 to 255.",
    rules="One scalar numeric argument truncated toward zero. Valid range is 1–255 (#VALUE! outside). Decodes using Windows-1252 (cp1252) with Latin-1 fallback for undefined C1 bytes 129, 141, 143, 144, and 157.",
    category="Text",
    example=("=CHAR(65)", "A"),
)
def fn_char(calc, args, sheet):
    code = math.trunc(to_number(calc.scalar_value(args[0], sheet), allow_text=True))
    if not 1 <= code <= 255:
        raise FormulaError("#VALUE!", "CHAR requires an integer from 1 to 255")
    if code in _CP1252_UNDEFINED:
        return chr(code)
    return bytes([code]).decode("cp1252")


@register_function(
    "CODE",
    min_args=1,
    max_args=1,
    signature="CODE(text)",
    summary="Return the Windows-1252 numeric code for the first character of text.",
    rules="One scalar argument converted to Text; empty Text returns #VALUE!. Encodes the first character with Windows-1252 (preserving C1 fallback codes 129, 141, 143, 144, 157; unmappable Unicode characters map to 63 '?').",
    category="Text",
    example=('=CODE("A")', 65),
)
def fn_code(calc, args, sheet):
    text = calc.text_argument(args[0], sheet)
    if not text:
        raise FormulaError("#VALUE!", "CODE requires non-empty text")
    ch = text[0]
    code_point = ord(ch)
    if code_point in _CP1252_UNDEFINED:
        return code_point
    try:
        return ch.encode("cp1252")[0]
    except UnicodeEncodeError:
        return 63


@register_function(
    "UNICHAR",
    min_args=1,
    max_args=1,
    signature="UNICHAR(number)",
    summary="Return the Unicode character for a code point from 1 to 1,114,111.",
    rules="One scalar numeric argument truncated toward zero. Valid range is 1–0x10FFFF (#VALUE! outside); UTF-16 surrogate code points 0xD800–0xDFFF return #N/A.",
    category="Text",
    example=("=UNICHAR(9650)", "\u25b2"),
    xlfn="_xlfn.",
)
def fn_unichar(calc, args, sheet):
    code = math.trunc(to_number(calc.scalar_value(args[0], sheet), allow_text=True))
    if not 1 <= code <= 0x10FFFF:
        raise FormulaError("#VALUE!", "UNICHAR requires an integer from 1 to 1114111")
    if 0xD800 <= code <= 0xDFFF:
        raise FormulaError("#N/A", "UNICHAR rejects UTF-16 surrogate code points")
    return chr(code)


@register_function(
    "UNICODE",
    min_args=1,
    max_args=1,
    signature="UNICODE(text)",
    summary="Return the Unicode code point of the first character of text.",
    rules="One scalar argument converted to Text; empty Text returns #VALUE!. Returns the integer Unicode scalar value of the first character.",
    category="Text",
    example=('=UNICODE("\u25b2")', 9650),
    xlfn="_xlfn.",
)
def fn_unicode(calc, args, sheet):
    text = calc.text_argument(args[0], sheet)
    if not text:
        raise FormulaError("#VALUE!", "UNICODE requires non-empty text")
    return ord(text[0])


@register_function(
    "CLEAN",
    min_args=1,
    max_args=1,
    signature="CLEAN(text)",
    summary="Remove ASCII nonprintable control characters (codes 0–31) from text.",
    rules="One scalar argument converted to Text. Strips code points U+0000 through U+001F only; characters >= 32 remain intact. Output bounded to 32,767 characters / 64 KiB UTF-8.",
    category="Text",
    example=('=CLEAN("A"&CHAR(7)&"B")', "AB"),
)
def fn_clean(calc, args, sheet):
    text = calc.text_argument(args[0], sheet)
    result = text.translate(_CLEAN_TABLE)
    calc.check()
    return bounded_text(result)


@register_function(
    "CONCATENATE",
    min_args=1,
    max_args=255,
    signature="CONCATENATE(text1[, text2, …])",
    summary="Join 1 to 255 scalar text arguments into one text string.",
    rules="1–255 scalar arguments (multi-cell ranges are rejected with #VALUE!). Omitted or blank arguments contribute empty Text. Errors propagate; output bounded incrementally to 32,767 characters / 64 KiB UTF-8.",
    category="Text",
    example=('=CONCATENATE("Data"," ","Horizon")', "Data Horizon"),
)
def fn_concatenate(calc, args, sheet):
    values = []
    for arg in args:
        calc.check()
        if _is_missing(arg):
            values.append("")
        else:
            values.append(calc.scalar_value(arg, sheet))
    return calc.concatenate_values(values)


@register_function(
    "NUMBERVALUE",
    min_args=1,
    max_args=3,
    signature="NUMBERVALUE(text[, decimal_separator[, group_separator]])",
    summary="Convert text to a number using explicit decimal and group separators.",
    rules="1–3 scalar arguments. Whitespace anywhere in text is ignored; empty text returns 0. Only the first character of decimal_separator (default '.') and group_separator (default ',' when decimal != ',') is used. Group separators after the decimal separator, multiple decimal separators, or equal separators return #VALUE!. Trailing '%' signs divide by 100 each.",
    category="Text",
    example=('=NUMBERVALUE("2.500,50",",",".")', 2500.5),
    xlfn="_xlfn.",
)
def fn_numbervalue(calc, args, sheet):
    raw_text = calc.text_argument(args[0], sheet)

    if len(args) >= 2 and not _is_missing(args[1]):
        dec_arg = calc.text_argument(args[1], sheet)
        if not dec_arg:
            raise FormulaError("#VALUE!", "decimal_separator cannot be empty")
        dec_sep = dec_arg[0]
    else:
        dec_sep = "."

    if len(args) >= 3 and not _is_missing(args[2]):
        grp_arg = calc.text_argument(args[2], sheet)
        if not grp_arg:
            raise FormulaError("#VALUE!", "group_separator cannot be empty")
        grp_sep: str | None = grp_arg[0]
        if grp_sep == dec_sep:
            raise FormulaError("#VALUE!", "decimal_separator and group_separator cannot be equal")
    else:
        grp_sep = "," if dec_sep != "," else None

    # Remove all whitespace anywhere in text (per Excel spec)
    compact = "".join(ch for ch in raw_text if not ch.isspace())
    if not compact:
        return 0.0

    # Trailing percent signs are additive (e.g. "9%%" -> 9 / 10000)
    pct_count = 0
    while compact.endswith("%"):
        pct_count += 1
        compact = compact[:-1]
    if not compact:
        raise FormulaError("#VALUE!", "NUMBERVALUE text contains no digits")

    # Validate decimal and group separator placement
    dec_count = compact.count(dec_sep)
    if dec_count > 1:
        raise FormulaError("#VALUE!", "Multiple decimal separators in NUMBERVALUE")
    dec_idx = compact.find(dec_sep) if dec_count == 1 else -1

    if grp_sep is not None:
        if dec_idx != -1 and grp_sep in compact[dec_idx + 1 :]:
            raise FormulaError("#VALUE!", "Group separator cannot appear after decimal separator")
        compact = compact.replace(grp_sep, "")

    if dec_sep != ".":
        if "." in compact:
            raise FormulaError("#VALUE!", "Unexpected '.' in NUMBERVALUE")
        compact = compact.replace(dec_sep, ".", 1)

    if not NUMBER_TEXT.fullmatch(compact):
        raise FormulaError("#VALUE!", f"NUMBERVALUE cannot parse {raw_text!r}")

    try:
        with localcontext(Context(prec=50)):
            dec = Decimal(compact)
            if pct_count:
                dec = dec / (Decimal(100) ** pct_count)
            result = float(dec)
    except (InvalidOperation, OverflowError, ValueError) as error:
        raise FormulaError("#NUM!", "NUMBERVALUE numeric overflow") from error
    return _finite(result, "NUMBERVALUE numeric overflow")


@register_function(
    "PROPER",
    min_args=1,
    max_args=1,
    signature="PROPER(text)",
    summary="Capitalize the first letter after any non-letter character and lowercase all other letters.",
    rules="One scalar argument converted to Text. Uses Unicode letter classification (isalpha): every letter not immediately preceded by a letter is uppercased and every other letter is lowercased (e.g. \"2-cent's worth\" -> \"2-Cent'S Worth\"). Output bounded to 32,767 characters / 64 KiB UTF-8.",
    category="Text",
    example=('=PROPER("2-cent\'s worth")', "2-Cent'S Worth"),
)
def fn_proper(calc, args, sheet):
    text = calc.text_argument(args[0], sheet)
    out: list[str] = []
    prev_alpha = False
    for idx, ch in enumerate(text):
        if idx % 256 == 0:
            calc.check()
        if ch.isalpha():
            out.append(ch.lower() if prev_alpha else ch.upper())
            prev_alpha = True
        else:
            out.append(ch)
            prev_alpha = False
    return bounded_text("".join(out))


@register_function(
    "REGEXTEST",
    min_args=2,
    max_args=3,
    signature="REGEXTEST(text, pattern[, case_sensitivity])",
    summary="Return TRUE if any part of text matches a regular expression pattern.",
    rules="2–3 scalar arguments. case_sensitivity defaults to 0 (case-sensitive); 1 enables case-insensitive matching. Pattern is capped at 1,024 characters and checked against nested-quantifier backtracking (#LIMIT!); invalid regex syntax returns #VALUE!.",
    category="Text",
    example=('=REGEXTEST("Order-2026","[0-9]{4}")', True),
    xlfn="_xlfn.",
)
def fn_regextest(calc, args, sheet):
    text = calc.text_argument(args[0], sheet)
    pattern = calc.text_argument(args[1], sheet)
    case_sens = _optional_int(calc, args, 2, sheet, 0)
    compiled = _compile_regex(pattern, case_sens)
    calc.check()
    return compiled.search(text) is not None


@register_function(
    "REGEXEXTRACT",
    min_args=2,
    max_args=4,
    signature="REGEXEXTRACT(text, pattern[, return_mode[, case_sensitivity]])",
    summary="Extract the first substring matching a regular expression pattern.",
    rules="2–4 scalar arguments. return_mode=0 (default) returns the first full match (#N/A if unmatched); array modes 1 and 2 return #VALUE! until dynamic arrays are enabled. case_sensitivity is 0 (case-sensitive, default) or 1 (case-insensitive). Pattern length and nested-quantifier safety limits apply.",
    category="Text",
    example=('=REGEXEXTRACT("Order-2026-AB","[0-9]+")', "2026"),
    xlfn="_xlfn.",
)
def fn_regexextract(calc, args, sheet):
    text = calc.text_argument(args[0], sheet)
    pattern = calc.text_argument(args[1], sheet)
    return_mode = _optional_int(calc, args, 2, sheet, 0)
    case_sens = _optional_int(calc, args, 3, sheet, 0)
    if return_mode in (1, 2):
        raise FormulaError("#VALUE!", "REGEXEXTRACT array return_mode 1 and 2 require dynamic arrays")
    if return_mode != 0:
        raise FormulaError("#VALUE!", "REGEXEXTRACT return_mode must be 0, 1, or 2")
    compiled = _compile_regex(pattern, case_sens)
    calc.check()
    match = compiled.search(text)
    if match is None:
        raise FormulaError("#N/A", "No regex match found")
    return bounded_text(match.group(0))


@register_function(
    "REGEXREPLACE",
    min_args=3,
    max_args=5,
    signature="REGEXREPLACE(text, pattern, replacement[, occurrence[, case_sensitivity]])",
    summary="Replace regular expression matches in text with a replacement template.",
    rules="3–5 scalar arguments. occurrence defaults to 0 (replace all); >0 replaces the Nth match from the start, <0 replaces the Nth match from the end. Supports $0/$&/$1–$99/${n}/$$ backreferences. case_sensitivity is 0 (case-sensitive, default) or 1 (case-insensitive). Pattern safety and 32,767-char / 64 KiB output bounds apply.",
    category="Text",
    example=('=REGEXREPLACE("John Doe","(\\w+) (\\w+)","$2, $1")', "Doe, John"),
    xlfn="_xlfn.",
)
def fn_regexreplace(calc, args, sheet):
    text = calc.text_argument(args[0], sheet)
    pattern = calc.text_argument(args[1], sheet)
    replacement = calc.text_argument(args[2], sheet)
    occurrence = _optional_int(calc, args, 3, sheet, 0)
    case_sens = _optional_int(calc, args, 4, sheet, 0)
    compiled = _compile_regex(pattern, case_sens)
    calc.check()

    if occurrence == 0:
        parts: list[str] = []
        chars = 0
        byte_count = 0
        last_end = 0
        steps = 0
        for match in compiled.finditer(text):
            steps += 1
            if steps % 64 == 0:
                calc.check()
            prefix = text[last_end : match.start()]
            expanded = _expand_regex_replacement(match, replacement)
            chars += len(prefix) + len(expanded)
            byte_count += len(prefix.encode()) + len(expanded.encode())
            bounded_text_size(chars, byte_count)
            parts.append(prefix)
            parts.append(expanded)
            last_end = match.end()
        tail = text[last_end:]
        bounded_text_size(chars + len(tail), byte_count + len(tail.encode()))
        parts.append(tail)
        return "".join(parts)

    if occurrence > 0:
        target_match = None
        for idx, match in enumerate(compiled.finditer(text), 1):
            if idx % 64 == 0:
                calc.check()
            if idx == occurrence:
                target_match = match
                break
        if target_match is None:
            return bounded_text(text)
    else:
        matches: list[re.Match] = []
        for idx, match in enumerate(compiled.finditer(text), 1):
            if idx % 64 == 0:
                calc.check()
            matches.append(match)
        if abs(occurrence) > len(matches):
            return bounded_text(text)
        target_match = matches[occurrence]

    expanded = _expand_regex_replacement(target_match, replacement)
    return calc.concatenate_values((text[: target_match.start()], expanded, text[target_match.end() :]))


@register_function(
    "REPT",
    min_args=2,
    max_args=2,
    signature="REPT(text, number_times)",
    summary="Repeat text a specified nonnegative integer number of times.",
    rules="Two scalar arguments. number_times is truncated toward zero; negative values return #VALUE!. Result length is checked against 32,767 characters and 64 KiB UTF-8 before allocation (#LIMIT!).",
    category="Text",
    example=('=REPT("*-",3)', "*-*-*-"),
)
def fn_rept(calc, args, sheet):
    text = calc.text_argument(args[0], sheet)
    times = math.trunc(to_number(calc.scalar_value(args[1], sheet), allow_text=True))
    if times < 0:
        raise FormulaError("#VALUE!", "REPT number_times must be nonnegative")
    if times == 0 or not text:
        return ""
    bounded_text_size(len(text) * times, len(text.encode()) * times)
    calc.check()
    return text * times


@register_function(
    "T",
    min_args=1,
    max_args=1,
    signature="T(value)",
    summary="Return value if it is Text, otherwise return empty Text.",
    rules="One scalar argument. Returns Text values unchanged (within 32,767-char / 64 KiB bounds); numbers, Booleans, Temporal values, and blanks return empty Text \"\". Errors propagate.",
    category="Text",
    example=('=T("DataHorizon")', "DataHorizon"),
)
def fn_t(calc, args, sheet):
    value = calc.scalar_value(args[0], sheet)
    if type(value) is str:
        calc.text_work(value)
        return bounded_text(value)
    return ""


@register_function(
    "TEXTBEFORE",
    min_args=2,
    max_args=6,
    signature="TEXTBEFORE(text, delimiter[, instance_num[, match_mode[, match_end[, if_not_found]]]])",
    summary="Return text occurring before a given delimiter occurrence.",
    rules="2–6 scalar arguments. instance_num defaults to 1 (negative searches from the end; 0 returns #VALUE!). match_mode is 0 (case-sensitive, default) or 1 (case-insensitive). match_end=1 treats the end (or start for negative instance_num) as an extra delimiter. if_not_found is lazily evaluated on missing matches; otherwise #N/A.",
    category="Text",
    example=('=TEXTBEFORE("Red-Blue-Green","-",2)', "Red-Blue"),
    xlfn="_xlfn.",
)
def fn_textbefore(calc, args, sheet):
    return _text_before_after(calc, args, sheet, after=False)


@register_function(
    "TEXTAFTER",
    min_args=2,
    max_args=6,
    signature="TEXTAFTER(text, delimiter[, instance_num[, match_mode[, match_end[, if_not_found]]]])",
    summary="Return text occurring after a given delimiter occurrence.",
    rules="2–6 scalar arguments. instance_num defaults to 1 (negative searches from the end; 0 returns #VALUE!). match_mode is 0 (case-sensitive, default) or 1 (case-insensitive). match_end=1 treats the end (or start for negative instance_num) as an extra delimiter. if_not_found is lazily evaluated on missing matches; otherwise #N/A.",
    category="Text",
    example=('=TEXTAFTER("Red-Blue-Green","-",1)', "Blue-Green"),
    xlfn="_xlfn.",
)
def fn_textafter(calc, args, sheet):
    return _text_before_after(calc, args, sheet, after=True)


@register_function(
    "VALUE",
    min_args=1,
    max_args=1,
    signature="VALUE(text)",
    summary="Convert a text representation of a number, percentage, currency, or date/time to a number.",
    rules="One scalar argument. Numbers pass through, blanks return 0, Temporal values return Excel serials, and Booleans return #VALUE!. Parses invariant numeric text including thousands commas, leading '$', accounting parentheses '(...)', trailing '%', scientific notation, ISO dates/datetimes, and clock times.",
    category="Text",
    example=('=VALUE("$1,250.50")', 1250.5),
)
def fn_value(calc, args, sheet):
    value = calc.scalar_value(args[0], sheet)
    if value is None:
        return 0.0
    if type(value) is bool:
        raise FormulaError("#VALUE!", "VALUE does not accept Boolean arguments")
    if isinstance(value, Temporal):
        try:
            return _finite(float(to_serial(value)), "VALUE temporal serial overflow")
        except (ValueError, OverflowError) as error:
            raise FormulaError("#NUM!", str(error)) from error
    if type(value) in (int, float):
        return _finite(float(value), "VALUE requires a finite number")
    if type(value) is str:
        calc.text_work(value)
        return _parse_value_text(value)
    raise FormulaError("#VALUE!", "VALUE requires scalar text or numeric input")


@register_function(
    "VALUETOTEXT",
    min_args=1,
    max_args=2,
    signature="VALUETOTEXT(value[, format])",
    summary="Return text representing any scalar value in concise (0) or strict (1) format.",
    rules="1–2 scalar arguments. format defaults to 0 (concise: unquoted text) or 1 (strict: text quoted with doubled internal quotes). Spreadsheet cell errors render as their error code string; #CYCLE! and #LIMIT! always propagate.",
    category="Text",
    example=('=VALUETOTEXT("Hello",1)', '"Hello"'),
    xlfn="_xlfn.",
)
def fn_valuetotext(calc, args, sheet):
    fmt = _optional_int(calc, args, 1, sheet, 0)
    if fmt not in (0, 1):
        raise FormulaError("#VALUE!", "VALUETOTEXT format must be 0 or 1")
    if args[0][0] in ("range", "union"):
        raise FormulaError("#VALUE!", "VALUETOTEXT requires a scalar value")
    try:
        value = calc.deref_scalar(calc.evaluate(args[0], sheet))
    except FormulaError as error:
        if error.code not in CELL_ERRORS:
            raise
        value = error
    if isinstance(value, list):
        raise FormulaError("#VALUE!", "VALUETOTEXT requires a scalar value")
    text = _format_scalar_for_totext(value, strict=(fmt == 1))
    calc.text_work(text)
    return bounded_text(text)


@register_function(
    "ARRAYTOTEXT",
    min_args=1,
    max_args=2,
    signature="ARRAYTOTEXT(array[, format])",
    summary="Return text representing an array or range in concise (0) or strict (1) format.",
    rules="1–2 arguments. format=0 (default, concise) joins row-major cell text with ', '; format=1 (strict) wraps rows in '{...}' with ',' between columns, ';' between rows, and quotes Text values. Cell errors render as their code string; #CYCLE! and #LIMIT! propagate. Output bounded incrementally to 32,767 characters / 64 KiB UTF-8.",
    category="Text",
    example=(
        "=ARRAYTOTEXT(B1:C2,1)",
        '{1,"a";2,"b"}',
        [
            {"row": 1, "col": 2, "source": "1"},
            {"row": 1, "col": 3, "source": "a"},
            {"row": 2, "col": 2, "source": "2"},
            {"row": 2, "col": 3, "source": "b"},
        ],
    ),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_arraytotext(calc, args, sheet):
    fmt = _optional_int(calc, args, 1, sheet, 0)
    if fmt not in (0, 1):
        raise FormulaError("#VALUE!", "ARRAYTOTEXT format must be 0 or 1")
    strict = fmt == 1

    arg = args[0]
    scope = None
    array_val: ArrayValue | None = None
    if arg[0] in ("range", "union", "intersect"):
        scope = calc.range_geometry(arg, sheet)
    else:
        try:
            evaluated = calc.evaluate(arg, sheet)
        except FormulaError as error:
            if error.code not in CELL_ERRORS:
                raise
            evaluated = error
        if isinstance(evaluated, RangeValue):
            scope = evaluated.scope
        elif isinstance(evaluated, ReferenceValue):
            if len(evaluated.areas) != 1:
                raise FormulaError("#VALUE!", "ARRAYTOTEXT requires a single rectangular range or scalar")
            scope = evaluated.areas[0]
        elif isinstance(evaluated, ArrayValue):
            array_val = evaluated
        else:
            item = _format_scalar_for_totext(evaluated, strict=strict)
            result = "{" + item + "}" if strict else item
            calc.text_work(result)
            return bounded_text(result)

    if array_val is not None:
        width = array_val.width
        cell_iter = array_val.iter_flat()
    else:
        assert scope is not None
        _, r1, c1, r2, c2 = scope
        width = c2 - c1 + 1
        cell_iter = calc.range_values(scope, empty=True)

    parts: list[str] = ["{"] if strict else []
    chars = 1 if strict else 0
    byte_count = 1 if strict else 0
    col_sep = "," if strict else ", "
    row_sep = ";" if strict else ", "
    col_sep_len = len(col_sep)
    row_sep_len = len(row_sep)

    col_idx = 0
    row_idx = 0
    for cell_val in cell_iter:
        calc.check()
        if col_idx > 0:
            parts.append(col_sep)
            chars += col_sep_len
            byte_count += col_sep_len
        elif row_idx > 0:
            parts.append(row_sep)
            chars += row_sep_len
            byte_count += row_sep_len
        piece = _format_scalar_for_totext(cell_val, strict=strict)
        calc.text_work(piece)
        chars += len(piece)
        byte_count += len(piece.encode())
        bounded_text_size(chars + (1 if strict else 0), byte_count + (1 if strict else 0))
        parts.append(piece)
        col_idx += 1
        if col_idx == width:
            col_idx = 0
            row_idx += 1

    if strict:
        parts.append("}")
    return "".join(parts)
