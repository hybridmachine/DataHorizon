# SPDX-License-Identifier: GPL-3.0-only
"""Pure-Python Excel number, date, time, elapsed, and text format-code engine.

Parses and renders Microsoft Excel custom format codes using Python stdlib only
(no host OS locale sniffing; invariant English month/weekday names and '.'/' ,'
separators). Designed for direct use by the ``TEXT`` worksheet function and for
reuse by spreadsheet cell display rendering.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Context, Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from fractions import Fraction
from functools import lru_cache
import math
import re
from typing import Any

from .temporal import DAY_US, Temporal, from_serial, to_serial

# ---------------------------------------------------------------------------
# Constants & Exceptions
# ---------------------------------------------------------------------------

NAMED_COLORS: dict[str, str] = {
    "black": "Black",
    "blue": "Blue",
    "cyan": "Cyan",
    "green": "Green",
    "magenta": "Magenta",
    "red": "Red",
    "white": "White",
    "yellow": "Yellow",
}

# Standard Excel 8 named format-section colors mapped to 1-based Color1..Color8 indices.
_NAMED_COLOR_INDEX: dict[str, int] = {
    "Black": 1,
    "White": 2,
    "Red": 3,
    "Green": 4,
    "Blue": 5,
    "Yellow": 6,
    "Magenta": 7,
    "Cyan": 8,
}

# ECMA-376 Part 1 §18.8.30 built-in numFmtId catalog (0–49, plus CJK locale fallbacks).
BUILTIN_NUM_FMTS: dict[int, str] = {
    0: "General",
    1: "0",
    2: "0.00",
    3: "#,##0",
    4: "#,##0.00",
    5: "$#,##0;($#,##0)",
    6: "$#,##0;[Red]($#,##0)",
    7: "$#,##0.00;($#,##0.00)",
    8: "$#,##0.00;[Red]($#,##0.00)",
    9: "0%",
    10: "0.00%",
    11: "0.00E+00",
    12: "# ?/?",
    13: "# ??/??",
    14: "mm-dd-yy",
    15: "d-mmm-yy",
    16: "d-mmm",
    17: "mmm-yy",
    18: "h:mm AM/PM",
    19: "h:mm:ss AM/PM",
    20: "h:mm",
    21: "h:mm:ss",
    22: "m/d/yy h:mm",
    # CJK locale-dependent built-ins (27–36, 50–58): invariant date/time fallback patterns.
    27: "yyyy-mm-dd",
    28: "yyyy-mm-dd",
    29: "yyyy-mm-dd",
    30: "m/d/yy",
    31: "yyyy-mm-dd",
    32: "h:mm",
    33: "h:mm:ss",
    34: "h:mm AM/PM",
    35: "h:mm:ss AM/PM",
    36: "yyyy-mm-dd",
    37: "#,##0 ;(#,##0)",
    38: "#,##0 ;[Red](#,##0)",
    39: "#,##0.00;(#,##0.00)",
    40: "#,##0.00;[Red](#,##0.00)",
    41: '_(* #,##0_);_(* (#,##0);_(* "-"_);_(@_)',
    42: '_($* #,##0_);_($* (#,##0);_($* "-"_);_(@_)',
    43: '_(* #,##0.00_);_(* (#,##0.00);_(* "-"??_);_(@_)',
    44: '_($* #,##0.00_);_($* (#,##0.00);_($* "-"??_);_(@_)',
    45: "mm:ss",
    46: "[h]:mm:ss",
    47: "mmss.0",
    48: "##0.0E+0",
    49: "@",
    50: "yyyy-mm-dd",
    51: "yyyy-mm-dd",
    52: "yyyy-mm",
    53: "m-d",
    54: "yyyy-mm-dd",
    55: "h:mm AM/PM",
    56: "h:mm:ss AM/PM",
    57: "yyyy-mm-dd",
    58: "m-d",
}

LOCALE_DEPENDENT_BUILTIN_IDS: frozenset[int] = frozenset(range(27, 37)) | frozenset(range(50, 59))

# Canonical reverse map (excludes locale-dependent CJK IDs so export always picks standard IDs).
BUILTIN_CODE_TO_ID: dict[str, int] = {
    code: num_id
    for num_id, code in BUILTIN_NUM_FMTS.items()
    if num_id not in LOCALE_DEPENDENT_BUILTIN_IDS
}


def resolve_section_color(color_name: str | None) -> str | None:
    """Resolve a format-section color name ('Red', 'Color1'..'Color56') to lowercase '#rrggbb'."""
    if not color_name:
        return None
    idx = _NAMED_COLOR_INDEX.get(color_name)
    if idx is None and color_name.startswith("Color"):
        try:
            idx = int(color_name[5:])
        except ValueError:
            return None
    if idx is None or not (1 <= idx <= 56):
        return None
    from .xlsx_colors import INDEXED_PALETTE
    return INDEXED_PALETTE[idx + 7].lower()

MONTH_SHORT: tuple[str, ...] = (
    "", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)
MONTH_FULL: tuple[str, ...] = (
    "", "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
MONTH_NARROW: tuple[str, ...] = (
    "", "J", "F", "M", "A", "M", "J", "J", "A", "S", "O", "N", "D",
)

# Python datetime.weekday(): Monday=0 .. Sunday=6
WEEKDAY_SHORT: tuple[str, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
WEEKDAY_FULL: tuple[str, ...] = (
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
)

# Characters permitted unquoted as literal output in Excel format codes.
_UNQUOTED_LITERALS = frozenset("$+-/():!^&'~{}<>= €£¥¢")
_COLOR_INDEX_RE = re.compile(r"(?i)^color\s*([0-9]+)$")
_CONDITION_RE = re.compile(r"^(<=|>=|<>|=|<|>)\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)$")
_DBNUM_RE = re.compile(r"(?i)^(?:dbnum[1-4]|natnum(?:[1-9]|1[0-2]))$")
_ELAPSED_RE = re.compile(r"(?i)^(h+|m+|s+)$")

_DATE_TOKEN_KINDS = frozenset({"year", "month", "day"})
_TIME_TOKEN_KINDS = frozenset({"hour", "minute", "second", "ampm", "subsec"})
_ELAPSED_TOKEN_KINDS = frozenset({"elapsed_h", "elapsed_m", "elapsed_s"})
_DATETIME_TOKEN_KINDS = _DATE_TOKEN_KINDS | _TIME_TOKEN_KINDS | _ELAPSED_TOKEN_KINDS
_NUMERIC_TOKEN_KINDS = frozenset({"digit", "decimal", "comma", "percent", "exp", "slash"})

# Resource / precision caps for custom numeric, scientific, fraction, and elapsed formats.
_MAX_DIGIT_PLACEHOLDERS = 2_000
_MAX_PERCENT_SCALE = 1_000
_MAX_COMMA_SCALE = 1_000
_MAX_FIXED_DEN_DIGITS = 1_000
_MAX_DECIMAL_PREC = 4_000


class FormatCodeError(ValueError):
    """Raised when an Excel format code is syntactically invalid."""


class FormatValueError(ValueError):
    """Raised when a value cannot be formatted with the selected format (e.g. negative date)."""


class FormatRangeError(ValueError):
    """Raised when a numeric/date serial is out of range (e.g. non-finite or Excel serial 60)."""


# ---------------------------------------------------------------------------
# Public & Internal Data Structures
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FormatResult:
    """Result of formatting one value against an Excel format code."""

    text: str
    color: str | None = None
    kind: str = "general"  # "general" | "number" | "date" | "time" | "datetime" | "elapsed" | "text"


@dataclass(frozen=True)
class Condition:
    """Conditional bracket predicate such as ``[>100]`` or ``[<=0]``."""

    op: str
    threshold: float

    def matches(self, value: float) -> bool:
        if self.op == "=":
            return value == self.threshold
        if self.op == "<>":
            return value != self.threshold
        if self.op == "<":
            return value < self.threshold
        if self.op == ">":
            return value > self.threshold
        if self.op == "<=":
            return value <= self.threshold
        if self.op == ">=":
            return value >= self.threshold
        return False


@dataclass(frozen=True)
class Token:
    """One parsed token inside a format section."""

    kind: str
    value: str = ""
    width: int = 0


@dataclass(frozen=True)
class ParsedSection:
    """Parsed structure of a single ``;``-delimited section."""

    raw: str
    tokens: tuple[Token, ...]
    color: str | None
    condition: Condition | None
    kind: str  # "general" | "number" | "date" | "time" | "datetime" | "elapsed" | "text"
    mode: str  # "empty" | "literal" | "general" | "text" | "datetime" | "number" | "scientific" | "fraction"
    has_general: bool = False
    has_at: bool = False
    has_date: bool = False
    has_time: bool = False
    has_elapsed: bool = False
    has_ampm: bool = False
    has_seconds: bool = False
    subsec_digits: int = 0
    has_locale_tag: bool = False
    has_dbnum: bool = False


@dataclass(frozen=True)
class ParsedFormat:
    """Parsed Excel format code consisting of 1 to 4 sections."""

    code: str
    sections: tuple[ParsedSection, ...]
    kind: str  # "general" | "number" | "date" | "time" | "datetime" | "elapsed" | "text"
    has_conditions: bool
    has_locale_tag: bool = False
    has_dbnum: bool = False


# ---------------------------------------------------------------------------
# Lexer & Parser
# ---------------------------------------------------------------------------

def _split_sections(code: str) -> list[str]:
    """Split a format code into up to 4 sections, respecting quotes, escapes, and brackets."""
    sections: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(code)
    in_quotes = False
    in_brackets = False
    while i < n:
        ch = code[i]
        if in_quotes:
            buf.append(ch)
            if ch == '"':
                in_quotes = False
            i += 1
        elif in_brackets:
            buf.append(ch)
            if ch == "]":
                in_brackets = False
            i += 1
        elif ch == '"':
            in_quotes = True
            buf.append(ch)
            i += 1
        elif ch == "[":
            in_brackets = True
            buf.append(ch)
            i += 1
        elif ch in ("\\", "_", "*"):
            if i + 1 >= n:
                raise FormatCodeError(f"Incomplete escape or modifier {ch!r} at end of format code")
            buf.append(ch)
            buf.append(code[i + 1])
            i += 2
        elif ch == ";":
            sections.append("".join(buf))
            buf = []
            i += 1
            if len(sections) >= 4:
                raise FormatCodeError("Excel format codes support at most 4 sections")
        else:
            buf.append(ch)
            i += 1
    if in_quotes:
        raise FormatCodeError("Unterminated quoted string in format code")
    if in_brackets:
        raise FormatCodeError("Unterminated bracket token in format code")
    sections.append("".join(buf))
    return sections


def _parse_bracket(body: str) -> tuple[str, Any]:
    """Classify the content inside ``[...]``."""
    if not body:
        raise FormatCodeError("Empty bracket token [] in format code")

    lower = body.lower()
    if lower in NAMED_COLORS:
        return ("color", NAMED_COLORS[lower])

    color_match = _COLOR_INDEX_RE.fullmatch(body)
    if color_match:
        idx = int(color_match.group(1))
        if 1 <= idx <= 56:
            return ("color", f"Color{idx}")
        raise FormatCodeError(f"Color index must be between 1 and 56, got {idx}")

    if body[0] == "$":
        # Currency / locale tag: [$<currency>-<locale>] or [$<currency>] or [$-<locale>]
        rest = body[1:]
        if "-" in rest:
            currency, locale_code = rest.split("-", 1)
            has_locale = bool(locale_code.strip())
        else:
            currency = rest
            has_locale = False
        return ("currency", (currency, has_locale))

    cond_match = _CONDITION_RE.fullmatch(body.strip())
    if cond_match:
        op, num_str = cond_match.group(1), cond_match.group(2)
        val = float(num_str)
        if not math.isfinite(val):
            raise FormatCodeError(f"Non-finite condition threshold: {num_str!r}")
        return ("condition", Condition(op, 0.0 if val == 0 else val))

    elapsed_match = _ELAPSED_RE.fullmatch(body)
    if elapsed_match:
        unit = body[0].lower()
        return (f"elapsed_{unit}", len(body))

    if _DBNUM_RE.fullmatch(body):
        return ("dbnum", None)

    raise FormatCodeError(f"Unsupported bracket token [{body}] in format code")


def _tokenize_section(raw: str) -> tuple[list[Token], str | None, Condition | None, bool, bool]:
    """Tokenize one section into raw tokens plus optional color, condition, locale & dbnum flags."""
    tokens: list[Token] = []
    color: str | None = None
    condition: Condition | None = None
    has_locale_tag = False
    has_dbnum = False

    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]

        if ch == '"':
            end = raw.find('"', i + 1)
            if end < 0:
                raise FormatCodeError("Unterminated quoted string in format code")
            literal = raw[i + 1 : end]
            if literal:
                tokens.append(Token("literal", literal))
            i = end + 1
            continue

        if ch == "\\":
            if i + 1 >= n:
                raise FormatCodeError("Trailing backslash in format code")
            tokens.append(Token("literal", raw[i + 1]))
            i += 2
            continue

        if ch == "_":
            if i + 1 >= n:
                raise FormatCodeError("Trailing underscore modifier in format code")
            tokens.append(Token("space", raw[i + 1]))
            i += 2
            continue

        if ch == "*":
            if i + 1 >= n:
                raise FormatCodeError("Trailing asterisk repeat modifier in format code")
            tokens.append(Token("repeat", raw[i + 1]))
            i += 2
            continue

        if ch == "[":
            end = raw.find("]", i + 1)
            if end < 0:
                raise FormatCodeError("Unterminated bracket token in format code")
            bkind, bval = _parse_bracket(raw[i + 1 : end])
            if bkind == "color":
                if color is not None:
                    raise FormatCodeError("Multiple color tokens in one format section")
                color = bval
            elif bkind == "condition":
                if condition is not None:
                    raise FormatCodeError("Multiple condition tokens in one format section")
                condition = bval
            elif bkind == "currency":
                cur_text, cur_has_locale = bval
                if cur_has_locale:
                    has_locale_tag = True
                if cur_text:
                    tokens.append(Token("literal", cur_text))
            elif bkind == "dbnum":
                has_dbnum = True
            elif bkind.startswith("elapsed_"):
                tokens.append(Token(bkind, raw[i + 1 : end], bval))
            # "ignore" emits no token
            i = end + 1
            continue

        # General keyword (case-insensitive)
        if raw[i : i + 7].lower() == "general":
            tokens.append(Token("general", raw[i : i + 7]))
            i += 7
            continue

        if ch == "@":
            tokens.append(Token("at", "@"))
            i += 1
            continue

        # AM/PM and A/P tokens (case-preserving)
        if raw[i : i + 5].lower() == "am/pm":
            tokens.append(Token("ampm", raw[i : i + 5]))
            i += 5
            continue
        if raw[i : i + 3].lower() == "a/p":
            tokens.append(Token("ampm", raw[i : i + 3]))
            i += 3
            continue

        # Scientific exponent marker E+, E-, e+, e-
        if ch in ("E", "e") and i + 1 < n and raw[i + 1] in ("+", "-"):
            tokens.append(Token("exp", raw[i : i + 2]))
            i += 2
            continue

        # Date/time letter runs: y, m, d, h, s
        low = ch.lower()
        if low in ("y", "m", "d", "h", "s"):
            j = i + 1
            while j < n and raw[j].lower() == low:
                j += 1
            run = raw[i:j]
            count = j - i
            if low == "y":
                tokens.append(Token("year", run, count))
            elif low == "m":
                # Initially tagged "m_ambig"; disambiguated to month vs minute below.
                tokens.append(Token("m_ambig", run, count))
            elif low == "d":
                tokens.append(Token("day", run, count))
            elif low == "h":
                tokens.append(Token("hour", run, count))
            else:
                tokens.append(Token("second", run, count))
            i = j
            continue

        # Numeric placeholders
        if ch in ("0", "#", "?"):
            tokens.append(Token("digit", ch))
            i += 1
            continue

        if ch == ".":
            tokens.append(Token("decimal", "."))
            i += 1
            continue

        if ch == ",":
            tokens.append(Token("comma", ","))
            i += 1
            continue

        if ch == "%":
            tokens.append(Token("percent", "%"))
            i += 1
            continue

        if ch == "/":
            tokens.append(Token("slash", "/"))
            i += 1
            continue

        # Literal digits 1-9 (allowed for fixed fraction denominators like ?/8 or literal numbers)
        if ch in "123456789":
            tokens.append(Token("const_digit", ch))
            i += 1
            continue

        if ch in _UNQUOTED_LITERALS:
            tokens.append(Token("literal", ch))
            i += 1
            continue

        raise FormatCodeError(f"Unexpected character {ch!r} in format code")

    return tokens, color, condition, has_locale_tag, has_dbnum


def _disambiguate_datetime_tokens(tokens: list[Token]) -> list[Token]:
    """Resolve ``m``/``mm`` minute-vs-month and ``.0+`` subsecond tokens."""
    # First pass: collect indices of date/time tokens (including m_ambig).
    dt_indices = [
        idx
        for idx, tok in enumerate(tokens)
        if tok.kind in ("year", "m_ambig", "day", "hour", "second", "ampm", "elapsed_h", "elapsed_m", "elapsed_s")
    ]
    resolved = list(tokens)

    for pos, idx in enumerate(dt_indices):
        tok = resolved[idx]
        if tok.kind != "m_ambig":
            continue
        if tok.width >= 3:
            resolved[idx] = Token("month", tok.value, tok.width)
            continue
        prev_kind = resolved[dt_indices[pos - 1]].kind if pos > 0 else None
        next_kind = resolved[dt_indices[pos + 1]].kind if pos + 1 < len(dt_indices) else None
        if prev_kind in ("hour", "elapsed_h") or next_kind in ("second", "elapsed_s"):
            resolved[idx] = Token("minute", tok.value, tok.width)
        else:
            resolved[idx] = Token("month", tok.value, tok.width)

    # Second pass: if this section has date/time tokens, fold `.0+` immediately after
    # a second or elapsed_s token into a `subsec` token, and turn date separators
    # (`/`, `,`, `.`) into literals.
    has_dt = any(tok.kind in _DATETIME_TOKEN_KINDS for tok in resolved)
    if not has_dt:
        return resolved

    out: list[Token] = []
    i = 0
    n = len(resolved)
    last_dt_kind: str | None = None
    while i < n:
        tok = resolved[i]
        if tok.kind == "decimal" and last_dt_kind in ("second", "elapsed_s"):
            j = i + 1
            while j < n and resolved[j].kind == "digit" and resolved[j].value == "0":
                j += 1
            zeros = j - (i + 1)
            if zeros >= 1:
                if zeros > 6:
                    raise FormatCodeError("Subsecond precision supports at most 6 decimal places")
                out.append(Token("subsec", "." + "0" * zeros, zeros))
                last_dt_kind = "subsec"
                i = j
                continue
            out.append(Token("literal", "."))
            i += 1
            continue
        if tok.kind in ("slash", "comma", "decimal"):
            out.append(Token("literal", tok.value))
            i += 1
            continue
        if tok.kind in ("digit", "percent", "exp"):
            raise FormatCodeError(f"Cannot combine numeric placeholder {tok.value!r} with date/time tokens")
        if tok.kind == "const_digit":
            out.append(Token("literal", tok.value))
            i += 1
            continue
        if tok.kind in _DATETIME_TOKEN_KINDS:
            last_dt_kind = tok.kind
        out.append(tok)
        i += 1

    return out


def _is_fraction_section(tokens: list[Token]) -> bool:
    """Return True if a numeric section represents a fraction (has `/` with placeholders/digits)."""
    slash_indices = [i for i, tok in enumerate(tokens) if tok.kind == "slash"]
    if len(slash_indices) != 1:
        return False
    s_idx = slash_indices[0]
    has_before = any(tok.kind == "digit" for tok in tokens[:s_idx])
    has_after = any(tok.kind in ("digit", "const_digit") for tok in tokens[s_idx + 1 :])
    return has_before and has_after


def _parse_section(raw: str) -> ParsedSection:
    raw_tokens, color, condition, has_locale_tag, has_dbnum = _tokenize_section(raw)
    tokens = _disambiguate_datetime_tokens(raw_tokens)

    has_general = any(tok.kind == "general" for tok in tokens)
    has_at = any(tok.kind == "at" for tok in tokens)
    has_date = any(tok.kind in _DATE_TOKEN_KINDS for tok in tokens)
    has_time = any(tok.kind in _TIME_TOKEN_KINDS for tok in tokens)
    has_elapsed = any(tok.kind in _ELAPSED_TOKEN_KINDS for tok in tokens)
    has_ampm = any(tok.kind == "ampm" for tok in tokens)
    has_seconds = any(tok.kind in ("second", "elapsed_s") for tok in tokens)
    subsec_digits = max((tok.width for tok in tokens if tok.kind == "subsec"), default=0)

    has_dt = has_date or has_time or has_elapsed
    has_exp = any(tok.kind == "exp" for tok in tokens)
    digit_count = sum(1 for tok in tokens if tok.kind == "digit")
    percent_count = sum(1 for tok in tokens if tok.kind == "percent")
    has_digit = digit_count > 0
    has_percent = percent_count > 0
    has_fraction = (not has_dt) and _is_fraction_section(tokens)

    if digit_count > _MAX_DIGIT_PLACEHOLDERS:
        raise FormatCodeError(f"Format section exceeds {_MAX_DIGIT_PLACEHOLDERS} digit placeholders")
    if percent_count > _MAX_PERCENT_SCALE:
        raise FormatCodeError(f"Format section exceeds {_MAX_PERCENT_SCALE} percentage scaling tokens")

    if has_dt and has_general:
        raise FormatCodeError("Cannot combine General with date/time tokens")
    if has_general and (has_digit or has_exp):
        raise FormatCodeError("Cannot combine General with numeric placeholders")
    if has_exp and has_fraction:
        raise FormatCodeError("Cannot combine scientific notation and fraction formatting")

    # Determine section mode and kind
    if not tokens:
        mode = "empty"
        kind = "general"
    elif has_dt:
        mode = "datetime"
        if has_elapsed:
            kind = "elapsed"
        elif has_date and has_time:
            kind = "datetime"
        elif has_date:
            kind = "date"
        else:
            kind = "time"
    elif has_exp:
        _validate_scientific(tokens)
        mode = "scientific"
        kind = "number"
    elif has_fraction:
        _validate_fraction(tokens)
        mode = "fraction"
        kind = "number"
    elif has_digit or has_percent:
        # Convert standalone const_digit or slash into literals in ordinary numeric sections
        tokens = [
            Token("literal", tok.value) if tok.kind in ("const_digit", "slash") else tok
            for tok in tokens
        ]
        mode = "number"
        kind = "number"
    elif has_at:
        tokens = [
            Token("literal", tok.value) if tok.kind in ("const_digit", "slash", "comma", "decimal") else tok
            for tok in tokens
        ]
        mode = "text"
        kind = "text"
    elif has_general:
        tokens = [
            Token("literal", tok.value) if tok.kind in ("const_digit", "slash", "comma", "decimal") else tok
            for tok in tokens
        ]
        mode = "general"
        kind = "general"
    else:
        # Literal-only section (e.g. `"-"`, `"N/A"`, `"--"`).
        tokens = [
            Token("literal", tok.value) if tok.kind in ("const_digit", "slash", "comma", "decimal") else tok
            for tok in tokens
        ]
        mode = "literal"
        kind = "general"

    return ParsedSection(
        raw=raw,
        tokens=tuple(tokens),
        color=color,
        condition=condition,
        kind=kind,
        mode=mode,
        has_general=has_general,
        has_at=has_at,
        has_date=has_date,
        has_time=has_time,
        has_elapsed=has_elapsed,
        has_ampm=has_ampm,
        has_seconds=has_seconds,
        subsec_digits=subsec_digits,
        has_locale_tag=has_locale_tag,
        has_dbnum=has_dbnum,
    )


def _validate_scientific(tokens: list[Token]) -> None:
    exp_indices = [i for i, tok in enumerate(tokens) if tok.kind == "exp"]
    if len(exp_indices) != 1:
        raise FormatCodeError("Scientific format must have exactly one exponent token")
    idx = exp_indices[0]
    if not any(tok.kind == "digit" for tok in tokens[:idx]):
        raise FormatCodeError("Scientific format requires digit placeholders before exponent")
    if not any(tok.kind == "digit" for tok in tokens[idx + 1 :]):
        raise FormatCodeError("Scientific format requires digit placeholders after exponent")


def _validate_fraction(tokens: list[Token]) -> None:
    slash_idx = next(i for i, tok in enumerate(tokens) if tok.kind == "slash")
    if any(tok.kind == "decimal" for tok in tokens):
        raise FormatCodeError("Fraction format cannot also contain a decimal point")
    after = tokens[slash_idx + 1 :]
    # A fixed denominator like `?/10` or `?/100` starts with const_digit ('1'-'9')
    # followed by zero or more const_digit or '0' digit tokens.
    first_after = next((i for i, t in enumerate(after) if t.kind in ("digit", "const_digit")), None)
    if first_after is not None and after[first_after].kind == "const_digit":
        fixed_str = []
        for tok in after[first_after:]:
            if tok.kind == "const_digit" or (tok.kind == "digit" and tok.value == "0"):
                fixed_str.append(tok.value)
            else:
                break
        if len(fixed_str) > _MAX_FIXED_DEN_DIGITS:
            raise FormatCodeError(f"Fixed fraction denominator exceeds {_MAX_FIXED_DEN_DIGITS} digits")
        if int("".join(fixed_str)) <= 0:
            raise FormatCodeError("Fixed fraction denominator must be positive")


@lru_cache(maxsize=4096)
def parse_format_code(code: str) -> ParsedFormat:
    """Parse an Excel format code string into a reusable ``ParsedFormat``."""
    if not isinstance(code, str):
        raise FormatCodeError("Format code must be a string")
    raw_sections = _split_sections(code)
    sections = tuple(_parse_section(raw) for raw in raw_sections)

    cond_indices = [i for i, sec in enumerate(sections) if sec.condition is not None]
    if len(cond_indices) > 2:
        raise FormatCodeError("Excel format codes allow at most 2 conditional sections")
    if any(idx >= 2 for idx in cond_indices):
        raise FormatCodeError("Conditional brackets are only allowed in the first two sections")
    if cond_indices == [1]:
        raise FormatCodeError("Second section cannot be conditional unless first section is conditional")

    # Classify overall format kind.
    overall_kind = "general"
    for sec in sections:
        if sec.mode != "empty":
            overall_kind = sec.kind
            break
    if overall_kind == "general":
        # Check if any non-empty section gives a specific kind (e.g. `;;;@` -> "text").
        for sec in sections:
            if sec.kind != "general":
                overall_kind = sec.kind
                break

    return ParsedFormat(
        code=code,
        sections=sections,
        kind=overall_kind,
        has_conditions=bool(cond_indices),
        has_locale_tag=any(sec.has_locale_tag for sec in sections),
        has_dbnum=any(sec.has_dbnum for sec in sections),
    )


def classify_format_code(code: str) -> str:
    """Classify a format code as general/number/date/time/datetime/elapsed/text."""
    return parse_format_code(code).kind


def safe_classify_format_code(code: str) -> str:
    """Classify a format code, returning 'uninterpreted' when the code cannot be parsed."""
    try:
        return parse_format_code(code).kind
    except FormatCodeError:
        return "uninterpreted"


# ---------------------------------------------------------------------------
# Rendering Helpers
# ---------------------------------------------------------------------------

def _format_general_number(value: float) -> str:
    """Invariant Excel General formatting for a finite number."""
    if value == 0:
        return "0"
    formatted = format(value, ".15g")
    if "e" in formatted:
        formatted = formatted.replace("e", "E")
    return formatted


def _render_literal_tokens(
    tokens: tuple[Token, ...],
    *,
    repeat_char: bool = False,
    repeat_space: bool = False,
) -> str:
    parts: list[str] = []
    for tok in tokens:
        if tok.kind == "literal":
            parts.append(tok.value)
        elif tok.kind == "space":
            parts.append(" ")
        elif tok.kind == "percent":
            parts.append("%")
        elif tok.kind == "repeat":
            if repeat_char:
                parts.append(tok.value)
            elif repeat_space and tok.value == " ":
                parts.append(" ")
    return "".join(parts)


_MAX_TEXT_OUTPUT = 65_536


def _render_text_section(section: ParsedSection, text: str, *, repeat_space: bool = False) -> str:
    parts: list[str] = []
    total_len = 0
    for tok in section.tokens:
        if tok.kind == "at" or tok.kind == "general":
            chunk = text
        elif tok.kind == "literal":
            chunk = tok.value
        elif tok.kind == "space":
            chunk = " "
        elif tok.kind == "repeat" and repeat_space and tok.value == " ":
            chunk = " "
        else:
            continue
        total_len += len(chunk)
        if total_len > _MAX_TEXT_OUTPUT:
            raise FormatRangeError("Formatted text exceeds maximum length")
        parts.append(chunk)
    return "".join(parts)


def _render_general_section(
    section: ParsedSection,
    value: float,
    negative_sign: bool,
    *,
    repeat_space: bool = False,
) -> str:
    num_str = _format_general_number(abs(value))
    parts: list[str] = []
    for tok in section.tokens:
        if tok.kind == "general":
            parts.append(num_str)
        elif tok.kind == "literal":
            parts.append(tok.value)
        elif tok.kind == "space":
            parts.append(" ")
        elif tok.kind == "repeat":
            if repeat_space and tok.value == " ":
                parts.append(" ")
    body = "".join(parts)
    return ("-" + body) if negative_sign else body


def _group_digits(digits: str) -> str:
    """Insert commas every 3 digits from the right in an all-digit string."""
    n = len(digits)
    if n <= 3:
        return digits
    rem = n % 3
    chunks = [digits[:rem]] if rem else []
    for i in range(rem, n, 3):
        chunks.append(digits[i : i + 3])
    return ",".join(chunks)


def _analyze_commas(tokens: list[Token]) -> tuple[list[Token], bool, int]:
    """Classify comma tokens in a digit-placeholder segment as grouping, scaling, or literal.

    Returns ``(cleaned_tokens, grouping_enabled, scale_comma_count)``.
    """
    digit_positions = [i for i, t in enumerate(tokens) if t.kind == "digit"]
    if not digit_positions:
        cleaned = [Token("literal", ",") if t.kind == "comma" else t for t in tokens]
        return cleaned, False, 0

    first_digit = digit_positions[0]
    last_digit = digit_positions[-1]
    grouping = False
    scale_count = 0

    # Trailing run of commas immediately after last_digit
    trailing_start = last_digit + 1
    trailing_end = trailing_start
    while trailing_end < len(tokens) and tokens[trailing_end].kind == "comma":
        trailing_end += 1
    scale_indices = set(range(trailing_start, trailing_end))
    scale_count = len(scale_indices)

    cleaned: list[Token] = []
    for idx, tok in enumerate(tokens):
        if tok.kind != "comma":
            cleaned.append(tok)
            continue
        if idx in scale_indices:
            continue
        if first_digit < idx < last_digit:
            grouping = True
            continue
        # Comma before first digit or separated from last digit by literals -> literal comma
        cleaned.append(Token("literal", ","))
    return cleaned, grouping, scale_count


def _fill_integer_tokens(
    int_tokens: list[Token],
    int_digits: str,
    grouping: bool,
    *,
    repeat_space: bool = False,
) -> str:
    """Render the integer part of a numeric format, supporting `#`, `0`, `?`, grouping, and embedded literals."""
    slot_indices = [i for i, t in enumerate(int_tokens) if t.kind == "digit"]
    num_slots = len(slot_indices)
    if num_slots == 0:
        return _render_literal_tokens(tuple(int_tokens), repeat_space=repeat_space)

    # Effective digits: "0" is suppressed unless a `0` placeholder exists.
    digits = "" if int_digits == "0" else int_digits

    # Determine leftmost `0` placeholder index (within slot_indices)
    first_zero_slot: int | None = None
    for s_idx, tok_idx in enumerate(slot_indices):
        if int_tokens[tok_idx].value == "0":
            first_zero_slot = s_idx
            break

    # Build per-slot output strings
    slot_out = [""] * num_slots
    if len(digits) > num_slots:
        overflow = len(digits) - num_slots + 1
        slot_out[0] = digits[:overflow]
        for s_idx in range(1, num_slots):
            slot_out[s_idx] = digits[overflow + s_idx - 1]
    else:
        offset = num_slots - len(digits)
        for j, dch in enumerate(digits):
            slot_out[offset + j] = dch
        for s_idx in range(offset):
            if first_zero_slot is not None and s_idx >= first_zero_slot:
                slot_out[s_idx] = "0"
            elif int_tokens[slot_indices[s_idx]].value == "?":
                slot_out[s_idx] = " "
            else:
                slot_out[s_idx] = ""

    if grouping:
        # Check if all digit slots are contiguous (only non-literal/empty between them)
        # In standard grouped formats (like `#,##0`, `0,000`, `???,??0`), collect all
        # digit characters across slots, group them, and place leading spaces before them.
        has_embedded_literals = any(
            int_tokens[i].kind in ("literal", "space", "percent")
            for i in range(slot_indices[0], slot_indices[-1] + 1)
        )
        if not has_embedded_literals:
            prefix = _render_literal_tokens(tuple(int_tokens[: slot_indices[0]]), repeat_space=repeat_space)
            suffix = _render_literal_tokens(tuple(int_tokens[slot_indices[-1] + 1 :]), repeat_space=repeat_space)
            raw_slots = "".join(slot_out)
            leading_spaces = len(raw_slots) - len(raw_slots.lstrip(" "))
            digit_body = raw_slots[leading_spaces:]
            grouped_body = _group_digits(digit_body) if digit_body else ""
            return prefix + (" " * leading_spaces) + grouped_body + suffix
        # Embedded literals inside grouped digits: insert commas by digit position from right
        total_digits = sum(len(s) for s in slot_out if s.isdigit())
        pos_from_left = 0
        for s_idx, text in enumerate(slot_out):
            if not text or not text.isdigit():
                continue
            buf: list[str] = []
            for dch in text:
                pos_from_left += 1
                buf.append(dch)
                remaining = total_digits - pos_from_left
                if remaining > 0 and remaining % 3 == 0:
                    buf.append(",")
            slot_out[s_idx] = "".join(buf)

    slot_map = {tok_idx: slot_out[s_idx] for s_idx, tok_idx in enumerate(slot_indices)}
    parts: list[str] = []
    for i, tok in enumerate(int_tokens):
        if i in slot_map:
            parts.append(slot_map[i])
        elif tok.kind == "literal":
            parts.append(tok.value)
        elif tok.kind == "space":
            parts.append(" ")
        elif tok.kind == "percent":
            parts.append("%")
        elif tok.kind == "repeat":
            if repeat_space and tok.value == " ":
                parts.append(" ")
    return "".join(parts)


def _fill_fractional_tokens(
    frac_tokens: list[Token],
    frac_digits: str,
    *,
    repeat_space: bool = False,
) -> str:
    """Render the fractional part right of `.`, preserving `#`, `0`, `?`, and literals."""
    slot_indices = [i for i, t in enumerate(frac_tokens) if t.kind == "digit"]
    num_slots = len(slot_indices)
    if num_slots == 0:
        return _render_literal_tokens(tuple(frac_tokens), repeat_space=repeat_space)

    last_nonzero = -1
    for i in range(len(frac_digits) - 1, -1, -1):
        if frac_digits[i] != "0":
            last_nonzero = i
            break

    last_zero_slot = -1
    for s_idx, tok_idx in enumerate(slot_indices):
        if frac_tokens[tok_idx].value == "0":
            last_zero_slot = s_idx

    sig_end = max(last_nonzero, last_zero_slot)

    slot_map: dict[int, str] = {}
    for s_idx, tok_idx in enumerate(slot_indices):
        if s_idx <= sig_end:
            slot_map[tok_idx] = frac_digits[s_idx]
        elif frac_tokens[tok_idx].value == "?":
            slot_map[tok_idx] = " "
        else:
            slot_map[tok_idx] = ""

    parts: list[str] = []
    for i, tok in enumerate(frac_tokens):
        if i in slot_map:
            parts.append(slot_map[i])
        elif tok.kind == "literal":
            parts.append(tok.value)
        elif tok.kind == "space":
            parts.append(" ")
        elif tok.kind == "percent":
            parts.append("%")
        elif tok.kind == "repeat":
            if repeat_space and tok.value == " ":
                parts.append(" ")
    return "".join(parts)


def _render_number_section(
    section: ParsedSection,
    value: float,
    negative_sign: bool,
    *,
    repeat_space: bool = False,
) -> str:
    tokens = list(section.tokens)
    pct_count = sum(1 for t in tokens if t.kind == "percent")

    # Split at the first decimal point (if any)
    dec_idx = next((i for i, t in enumerate(tokens) if t.kind == "decimal"), None)
    if dec_idx is None:
        raw_int = tokens
        raw_frac: list[Token] = []
        has_decimal = False
    else:
        raw_int = tokens[:dec_idx]
        # Any additional decimal points after the first become literals
        raw_frac = [
            Token("literal", ".") if t.kind == "decimal" else t
            for t in tokens[dec_idx + 1 :]
        ]
        has_decimal = True

    int_tokens, grouping, int_scale = _analyze_commas(raw_int)
    # Trailing commas after fractional placeholders also scale by 1000^k in Excel
    frac_tokens, _, frac_scale = _analyze_commas(raw_frac)
    scale_commas = int_scale + frac_scale

    frac_len = sum(1 for t in frac_tokens if t.kind == "digit")
    if pct_count > _MAX_PERCENT_SCALE:
        raise FormatRangeError(f"Format exceeds {_MAX_PERCENT_SCALE} percentage scaling tokens")
    if scale_commas > _MAX_COMMA_SCALE:
        raise FormatRangeError(f"Format exceeds {_MAX_COMMA_SCALE} comma scaling tokens")
    if frac_len > _MAX_DIGIT_PLACEHOLDERS:
        raise FormatRangeError(f"Format exceeds {_MAX_DIGIT_PLACEHOLDERS} fractional placeholders")

    try:
        dec = Decimal(str(abs(value)))
        exp_shift = 2 * pct_count - 3 * scale_commas
        int_digits_est = max(0, dec.adjusted() + exp_shift) + 2 if dec != 0 else 2
        prec = max(400, int_digits_est + frac_len + 60)
        if prec > _MAX_DECIMAL_PREC:
            raise FormatRangeError("Formatted number exceeds supported decimal precision")
        with localcontext(Context(prec=prec)):
            if exp_shift:
                dec = dec.scaleb(exp_shift)
            quant = Decimal(1).scaleb(-frac_len) if frac_len > 0 else Decimal(1)
            rounded = dec.quantize(quant, rounding=ROUND_HALF_UP)
            if rounded == 0:
                rounded = Decimal(0)
            fixed_str = f"{rounded:.{frac_len}f}"
    except (InvalidOperation, OverflowError, ValueError) as error:
        raise FormatRangeError(f"Formatted number exceeded supported range: {error}") from error

    if frac_len > 0:
        int_digits, frac_digits = fixed_str.split(".", 1)
    else:
        int_digits, frac_digits = fixed_str, ""

    int_text = _fill_integer_tokens(int_tokens, int_digits, grouping, repeat_space=repeat_space)
    if has_decimal:
        frac_text = _fill_fractional_tokens(frac_tokens, frac_digits, repeat_space=repeat_space)
        body = int_text + "." + frac_text
    else:
        body = int_text

    return ("-" + body) if negative_sign else body


def _render_scientific_section(
    section: ParsedSection,
    value: float,
    negative_sign: bool,
    *,
    repeat_space: bool = False,
) -> str:
    tokens = list(section.tokens)
    exp_idx = next(i for i, t in enumerate(tokens) if t.kind == "exp")
    exp_tok = tokens[exp_idx]
    exp_letter = exp_tok.value[0]  # 'E' or 'e'
    exp_show_plus = exp_tok.value[1] == "+"

    mantissa_tokens = tokens[:exp_idx]
    exp_tokens = tokens[exp_idx + 1 :]

    dec_idx = next((i for i, t in enumerate(mantissa_tokens) if t.kind == "decimal"), None)
    if dec_idx is None:
        raw_int = mantissa_tokens
        raw_frac: list[Token] = []
        has_decimal = False
    else:
        raw_int = mantissa_tokens[:dec_idx]
        raw_frac = [
            Token("literal", ".") if t.kind == "decimal" else t
            for t in mantissa_tokens[dec_idx + 1 :]
        ]
        has_decimal = True

    int_tokens, grouping, _ = _analyze_commas(raw_int)
    frac_tokens, _, _ = _analyze_commas(raw_frac)
    exp_clean, _, _ = _analyze_commas(exp_tokens)

    int_placeholders = [t.value for t in int_tokens if t.kind == "digit"]
    int_ph_count = len(int_placeholders)
    frac_len = sum(1 for t in frac_tokens if t.kind == "digit")

    # Engineering notation when >1 integer placeholders and at least one is '#' or '?'
    engineering = int_ph_count > 1 and any(ch in ("#", "?") for ch in int_placeholders)
    if int_ph_count + frac_len > _MAX_DIGIT_PLACEHOLDERS:
        raise FormatRangeError(f"Scientific format exceeds {_MAX_DIGIT_PLACEHOLDERS} digit placeholders")

    try:
        prec = max(400, int_ph_count + frac_len + 60)
        if prec > _MAX_DECIMAL_PREC:
            raise FormatRangeError("Scientific format exceeds supported decimal precision")
        with localcontext(Context(prec=prec)):
            dec = Decimal(str(abs(value)))
            if dec == 0:
                exponent = 0
                mantissa = Decimal(0)
            else:
                raw_exp = dec.adjusted()  # floor(log10(dec))
                if int_ph_count == 0:
                    exponent = raw_exp + 1
                elif engineering:
                    exponent = (raw_exp // int_ph_count) * int_ph_count
                else:
                    exponent = raw_exp - (int_ph_count - 1)

                mantissa = dec.scaleb(-exponent)
                quant = Decimal(1).scaleb(-frac_len) if frac_len > 0 else Decimal(1)
                mantissa = mantissa.quantize(quant, rounding=ROUND_HALF_UP)

                # Handle carry across boundary after rounding (e.g. 9.999 -> 10.00 -> 1.00E+01)
                if int_ph_count == 0:
                    limit = Decimal(1)
                    step = 1
                elif engineering:
                    limit = Decimal(1).scaleb(int_ph_count)
                    step = int_ph_count
                else:
                    limit = Decimal(1).scaleb(int_ph_count)
                    step = 1

                if mantissa >= limit:
                    mantissa = (mantissa.scaleb(-step)).quantize(quant, rounding=ROUND_HALF_UP)
                    exponent += step

            fixed_str = f"{mantissa:.{frac_len}f}"
    except (InvalidOperation, OverflowError, ValueError) as error:
        raise FormatRangeError(f"Scientific formatting exceeded supported range: {error}") from error

    if frac_len > 0:
        int_digits, frac_digits = fixed_str.split(".", 1)
    else:
        int_digits, frac_digits = fixed_str, ""

    int_text = _fill_integer_tokens(int_tokens, int_digits, grouping, repeat_space=repeat_space)
    if has_decimal:
        mantissa_text = int_text + "." + _fill_fractional_tokens(frac_tokens, frac_digits, repeat_space=repeat_space)
    else:
        mantissa_text = int_text

    # Format exponent
    if exponent < 0:
        exp_sign = "-"
        exp_abs = -exponent
    else:
        exp_sign = "+" if exp_show_plus else ""
        exp_abs = exponent

    exp_text = _fill_integer_tokens(exp_clean, str(exp_abs), grouping=False, repeat_space=repeat_space)
    body = f"{mantissa_text}{exp_letter}{exp_sign}{exp_text}"
    return ("-" + body) if negative_sign else body


def _render_fraction_section(
    section: ParsedSection,
    value: float,
    negative_sign: bool,
    *,
    repeat_space: bool = False,
) -> str:
    tokens = list(section.tokens)
    slash_idx = next(i for i, t in enumerate(tokens) if t.kind == "slash")
    before_slash = tokens[:slash_idx]
    after_slash = tokens[slash_idx + 1 :]

    # Split before_slash into optional integer part + separator + numerator part.
    # Find contiguous placeholder runs (allowing commas inside the integer run).
    digit_indices = [i for i, t in enumerate(before_slash) if t.kind == "digit"]
    # Walk backwards from the last digit placeholder to locate the numerator group.
    num_start = digit_indices[-1]
    while num_start > 0 and before_slash[num_start - 1].kind == "digit":
        num_start -= 1

    has_int_part = any(t.kind == "digit" for t in before_slash[:num_start])
    if has_int_part:
        last_int_digit = max(i for i, t in enumerate(before_slash[:num_start]) if t.kind == "digit")
        # Include any trailing commas right after last_int_digit as part of int_tokens
        int_end = last_int_digit + 1
        while int_end < num_start and before_slash[int_end].kind == "comma":
            int_end += 1
        raw_int = before_slash[:int_end]
        sep_tokens = before_slash[int_end:num_start]
        num_tokens = before_slash[num_start:]
    else:
        raw_int = []
        sep_tokens = before_slash[:num_start]
        num_tokens = before_slash[num_start:]

    int_tokens, int_grouping, int_scale = _analyze_commas(raw_int) if has_int_part else ([], False, 0)

    # Parse denominator: either fixed integer (starts with const_digit) or placeholders.
    first_den = next((i for i, t in enumerate(after_slash) if t.kind in ("digit", "const_digit")), None)
    assert first_den is not None
    den_prefix = after_slash[:first_den]
    fixed_den: int | None = None
    fixed_den_digits = 0
    if after_slash[first_den].kind == "const_digit":
        end_den = first_den
        fixed_chars: list[str] = []
        while end_den < len(after_slash) and (
            after_slash[end_den].kind == "const_digit"
            or (after_slash[end_den].kind == "digit" and after_slash[end_den].value == "0")
        ):
            fixed_chars.append(after_slash[end_den].value)
            end_den += 1
        if len(fixed_chars) > _MAX_FIXED_DEN_DIGITS:
            raise FormatRangeError(f"Fixed fraction denominator exceeds {_MAX_FIXED_DEN_DIGITS} digits")
        fixed_den_digits = len(fixed_chars)
        fixed_den = int("".join(fixed_chars))
        den_tokens: list[Token] = []
        den_suffix = after_slash[end_den:]
    else:
        end_den = first_den
        while end_den < len(after_slash) and after_slash[end_den].kind == "digit":
            end_den += 1
        den_tokens = after_slash[first_den:end_den]
        den_suffix = after_slash[end_den:]

    num_phs = [t.value for t in num_tokens if t.kind == "digit"]
    den_phs = [t.value for t in den_tokens if t.kind == "digit"]
    if int_scale > _MAX_COMMA_SCALE:
        raise FormatRangeError(f"Fraction format exceeds {_MAX_COMMA_SCALE} comma scaling tokens")

    try:
        dec_raw = Decimal(str(abs(value)))
        exp_shift = -3 * int_scale
        val_int_digits = max(0, dec_raw.adjusted() + exp_shift) + 2 if dec_raw != 0 else 2
        den_digits = fixed_den_digits if fixed_den is not None else min(len(den_phs), 9)
        prec = max(400, val_int_digits + den_digits + 60)
        if prec > _MAX_DECIMAL_PREC:
            raise FormatRangeError("Fraction formatting exceeds supported decimal precision")
        with localcontext(Context(prec=prec)):
            dec_val = dec_raw.scaleb(exp_shift) if exp_shift else dec_raw

            if has_int_part:
                whole = int(dec_val)  # floor since dec_val >= 0
                frac_dec = dec_val - whole
                if fixed_den is not None:
                    num = int((frac_dec * fixed_den).quantize(Decimal(1), rounding=ROUND_HALF_UP))
                    den = fixed_den
                    if num >= den:
                        whole += 1
                        num = 0
                else:
                    max_den = 10 ** min(len(den_phs), 9) - 1
                    approx = Fraction(frac_dec).limit_denominator(max_den)
                    num, den = approx.numerator, approx.denominator
                    if num >= den:
                        whole += 1
                        num = 0
                        den = 1
            else:
                whole = None
                if fixed_den is not None:
                    num = int((dec_val * fixed_den).quantize(Decimal(1), rounding=ROUND_HALF_UP))
                    den = fixed_den
                else:
                    max_den = 10 ** min(len(den_phs), 9) - 1
                    approx = Fraction(dec_val).limit_denominator(max_den)
                    num, den = approx.numerator, approx.denominator
    except (InvalidOperation, OverflowError, ValueError) as error:
        raise FormatRangeError(f"Fraction formatting exceeded supported range: {error}") from error

    # Render integer part (if mixed)
    sep_text = _render_literal_tokens(tuple(sep_tokens), repeat_space=repeat_space)
    den_pre_text = _render_literal_tokens(tuple(den_prefix), repeat_space=repeat_space)
    den_suf_text = _render_literal_tokens(tuple(den_suffix), repeat_space=repeat_space)

    if has_int_part:
        assert whole is not None
        int_text = _fill_integer_tokens(int_tokens, str(whole), int_grouping, repeat_space=repeat_space)
        if num == 0 and "0" not in num_phs and "0" not in den_phs:
            has_q = "?" in num_phs or "?" in den_phs
            if has_q:
                # Pad with spaces matching separator + numerator + '/' + denominator width
                den_width = len(str(fixed_den)) if fixed_den is not None else len(den_phs)
                blank_width = len(sep_text) + len(num_phs) + 1 + len(den_pre_text) + den_width
                body = int_text + (" " * blank_width) + den_suf_text
            else:
                body = int_text + den_suf_text
            return ("-" + body) if negative_sign else body

        # Numerator (right-aligned)
        num_text = _fill_integer_tokens(num_tokens, str(num), grouping=False)
        # Denominator (left-aligned for `?` padding in Excel!)
        den_text = _format_denominator(den, fixed_den, den_phs)
        body = int_text + sep_text + num_text + "/" + den_pre_text + den_text + den_suf_text
        return ("-" + body) if negative_sign else body

    # Improper fraction (always show num/den, even if num == 0)
    num_str = str(num)
    if num == 0 and "0" not in num_phs:
        # Still display "0" for numerator in improper fraction `?/8` or `?/?`
        num_text = _format_improper_numerator(num_str, num_tokens)
    else:
        num_text = _fill_integer_tokens(num_tokens, num_str, grouping=False)
    den_text = _format_denominator(den, fixed_den, den_phs)
    body = sep_text + num_text + "/" + den_pre_text + den_text + den_suf_text
    return ("-" + body) if negative_sign else body


def _format_improper_numerator(num_str: str, num_tokens: list[Token]) -> str:
    """Format numerator `0` in an improper fraction like `?/?` -> `0/1`."""
    slot_indices = [i for i, t in enumerate(num_tokens) if t.kind == "digit"]
    num_slots = len(slot_indices)
    slot_out = [""] * num_slots
    slot_out[-1] = num_str
    for s_idx in range(num_slots - 1):
        ph = num_tokens[slot_indices[s_idx]].value
        slot_out[s_idx] = "0" if ph == "0" else (" " if ph == "?" else "")
    slot_map = {tok_idx: slot_out[s_idx] for s_idx, tok_idx in enumerate(slot_indices)}
    parts: list[str] = []
    for i, tok in enumerate(num_tokens):
        if i in slot_map:
            parts.append(slot_map[i])
        elif tok.kind == "literal":
            parts.append(tok.value)
        elif tok.kind == "space":
            parts.append(" ")
    return "".join(parts)


def _format_denominator(den: int, fixed_den: int | None, den_phs: list[str]) -> str:
    """Format fraction denominator (left-aligned space padding for `?` per Excel)."""
    den_str = str(den)
    if fixed_den is not None:
        return den_str
    width = len(den_phs)
    if len(den_str) >= width:
        return den_str
    pad_len = width - len(den_str)
    # Count leading `0` requirements vs trailing `?` spaces
    if "0" in den_phs:
        return den_str.zfill(width)
    trailing_q = sum(1 for ch in den_phs[len(den_str) :] if ch == "?")
    return den_str + (" " * min(pad_len, trailing_q))


def _render_datetime_section(section: ParsedSection, value: Any, *, repeat_space: bool = False) -> str:
    """Render date, time, datetime, or elapsed time from a numeric serial or Temporal."""
    subsec_digits = section.subsec_digits

    if section.has_elapsed:
        return _render_elapsed_section(section, value, repeat_space=repeat_space)

    # Non-elapsed calendar / clock rendering
    if isinstance(value, Temporal):
        parsed = value.parsed()
        if value.kind == "date":
            day_date = parsed
            hour = minute = second = 0
            subsec_str = "0" * subsec_digits
        else:
            clock = parsed if value.kind == "time" else parsed.time()
            base_day = date(1899, 12, 31) if value.kind == "time" else parsed.date()
            raw_sec = Decimal(clock.hour * 3600 + clock.minute * 60 + clock.second) + (
                Decimal(clock.microsecond) / Decimal(1_000_000)
            )
            if section.has_seconds:
                try:
                    with localcontext(Context(prec=50)):
                        quant = Decimal(1).scaleb(-subsec_digits) if subsec_digits > 0 else Decimal(1)
                        rounded = raw_sec.quantize(quant, rounding=ROUND_HALF_UP)
                        sec_int = int(rounded)
                        frac_sec = rounded - sec_int
                        carry_days, sec_int = divmod(sec_int, 86400)
                        day_date = base_day + timedelta(days=carry_days)
                        subsec_str = f"{frac_sec:.{subsec_digits}f}"[2:] if subsec_digits > 0 else ""
                except (InvalidOperation, OverflowError, ValueError) as error:
                    raise FormatRangeError(f"Date/time formatting exceeded supported range: {error}") from error
            else:
                sec_int = int(raw_sec)
                day_date = base_day
                subsec_str = ""
            hour = sec_int // 3600
            minute = (sec_int // 60) % 60
            second = sec_int % 60
    else:
        serial = float(value)
        if not math.isfinite(serial):
            raise FormatRangeError("Non-finite date/time serial")
        if serial < 0:
            raise FormatValueError("Negative date/time serial cannot be formatted as date or time")
        day_num = math.floor(serial)
        frac_days = serial - day_num

        if section.has_seconds:
            try:
                with localcontext(Context(prec=50)):
                    raw_sec = Decimal(str(frac_days)) * Decimal(86400)
                    quant = Decimal(1).scaleb(-subsec_digits) if subsec_digits > 0 else Decimal(1)
                    rounded = raw_sec.quantize(quant, rounding=ROUND_HALF_UP)
                    sec_int = int(rounded)
                    frac_sec = rounded - sec_int
                    carry_days, sec_int = divmod(sec_int, 86400)
                    day_num += carry_days
                    subsec_str = f"{frac_sec:.{subsec_digits}f}"[2:] if subsec_digits > 0 else ""
            except (InvalidOperation, OverflowError, ValueError) as error:
                raise FormatRangeError(f"Time formatting exceeded supported range: {error}") from error
        else:
            total_us = round(frac_days * DAY_US)
            carry_days, rem_us = divmod(total_us, DAY_US)
            day_num += carry_days
            sec_int = rem_us // 1_000_000
            subsec_str = ""

        hour = sec_int // 3600
        minute = (sec_int // 60) % 60
        second = sec_int % 60

        if section.has_date:
            try:
                day_date = from_serial(day_num, "date").parsed()
            except (ValueError, OverflowError) as error:
                raise FormatRangeError(str(error)) from error
        else:
            day_date = date(1899, 12, 31)

    return _emit_datetime_tokens(
        section,
        day_date=day_date,
        hour=hour,
        minute=minute,
        second=second,
        subsec_str=subsec_str,
        repeat_space=repeat_space,
    )


def _render_elapsed_section(section: ParsedSection, value: Any, *, repeat_space: bool = False) -> str:
    """Render elapsed time (`[h]`, `[m]`, `[s]`) from a numeric serial or Temporal."""
    subsec_digits = section.subsec_digits
    if isinstance(value, Temporal):
        serial = to_serial(value)
    else:
        serial = float(value)
    if not math.isfinite(serial):
        raise FormatRangeError("Non-finite elapsed time serial")
    if serial < 0:
        raise FormatValueError("Negative elapsed time cannot be formatted without a negative section")

    try:
        dec_serial = Decimal(str(serial))
        int_digits_est = max(0, dec_serial.adjusted() + 12) + 2 if dec_serial != 0 else 14
        prec = max(80, int_digits_est + subsec_digits + 30)
        if prec > _MAX_DECIMAL_PREC:
            raise FormatRangeError("Elapsed time serial exceeds supported decimal precision")
        with localcontext(Context(prec=prec)):
            if section.has_seconds:
                raw_sec = dec_serial * Decimal(86400)
                quant = Decimal(1).scaleb(-subsec_digits) if subsec_digits > 0 else Decimal(1)
                rounded = raw_sec.quantize(quant, rounding=ROUND_HALF_UP)
                total_sec = int(rounded)
                frac_sec = rounded - total_sec
                subsec_str = f"{frac_sec:.{subsec_digits}f}"[2:] if subsec_digits > 0 else ""
            else:
                total_us = int((dec_serial * Decimal(DAY_US)).to_integral_value())
                total_sec = total_us // 1_000_000
                subsec_str = ""
    except (InvalidOperation, OverflowError, ValueError) as error:
        raise FormatRangeError(f"Elapsed time formatting exceeded supported range: {error}") from error

    elapsed_h = total_sec // 3600
    elapsed_m = total_sec // 60
    elapsed_s = total_sec
    clock_h = (total_sec // 3600) % 24
    clock_m = (total_sec // 60) % 60
    clock_s = total_sec % 60

    day_date = date(1899, 12, 31)
    if section.has_date:
        try:
            day_date = from_serial(total_sec // 86400, "date").parsed()
        except (ValueError, OverflowError) as error:
            raise FormatRangeError(str(error)) from error

    return _emit_datetime_tokens(
        section,
        day_date=day_date,
        hour=clock_h,
        minute=clock_m,
        second=clock_s,
        subsec_str=subsec_str,
        elapsed_h=elapsed_h,
        elapsed_m=elapsed_m,
        elapsed_s=elapsed_s,
        repeat_space=repeat_space,
    )


def _emit_datetime_tokens(
    section: ParsedSection,
    *,
    day_date: date,
    hour: int,
    minute: int,
    second: int,
    subsec_str: str,
    elapsed_h: int = 0,
    elapsed_m: int = 0,
    elapsed_s: int = 0,
    repeat_space: bool = False,
) -> str:
    is_pm = hour >= 12
    display_hour = (hour % 12 or 12) if section.has_ampm else hour
    parts: list[str] = []

    for tok in section.tokens:
        k = tok.kind
        if k == "literal":
            parts.append(tok.value)
        elif k == "space":
            parts.append(" ")
        elif k == "repeat":
            if repeat_space and tok.value == " ":
                parts.append(" ")
        elif k == "year":
            if tok.width <= 2:
                parts.append(f"{day_date.year % 100:02d}")
            else:
                parts.append(f"{day_date.year:04d}")
        elif k == "month":
            if tok.width == 1:
                parts.append(str(day_date.month))
            elif tok.width == 2:
                parts.append(f"{day_date.month:02d}")
            elif tok.width == 3:
                parts.append(MONTH_SHORT[day_date.month])
            elif tok.width == 4:
                parts.append(MONTH_FULL[day_date.month])
            else:
                parts.append(MONTH_NARROW[day_date.month])
        elif k == "day":
            if tok.width == 1:
                parts.append(str(day_date.day))
            elif tok.width == 2:
                parts.append(f"{day_date.day:02d}")
            elif tok.width == 3:
                parts.append(WEEKDAY_SHORT[day_date.weekday()])
            else:
                parts.append(WEEKDAY_FULL[day_date.weekday()])
        elif k == "hour":
            if tok.width == 1:
                parts.append(str(display_hour))
            else:
                parts.append(f"{display_hour:02d}")
        elif k == "minute":
            if tok.width == 1:
                parts.append(str(minute))
            else:
                parts.append(f"{minute:02d}")
        elif k == "second":
            if tok.width == 1:
                parts.append(str(second))
            else:
                parts.append(f"{second:02d}")
        elif k == "subsec":
            parts.append("." + subsec_str[: tok.width])
        elif k == "ampm":
            am_str, pm_str = tok.value.split("/", 1)
            parts.append(pm_str if is_pm else am_str)
        elif k == "elapsed_h":
            parts.append(str(elapsed_h).zfill(tok.width))
        elif k == "elapsed_m":
            parts.append(str(elapsed_m).zfill(tok.width))
        elif k == "elapsed_s":
            parts.append(str(elapsed_s).zfill(tok.width))

    return "".join(parts)


# ---------------------------------------------------------------------------
# Section Selection & Public Entry Point
# ---------------------------------------------------------------------------

def _select_numeric_section(
    parsed: ParsedFormat,
    num_value: float,
) -> tuple[ParsedSection | None, bool, bool]:
    """Select the section for a numeric value.

    Returns ``(section_or_none_for_general_fallback, use_abs, prepend_minus)``.
    """
    sections = parsed.sections
    count = len(sections)

    if parsed.has_conditions:
        # Evaluate conditional sections in order (index 0, then index 1 if conditional).
        for idx in (0, 1):
            if idx < count and sections[idx].condition is not None:
                if sections[idx].condition.matches(num_value):
                    sec = sections[idx]
                    # Conditional sections retain negative sign for numeric/general templates.
                    return sec, False, (num_value < 0)
        # Fallback "else" section: index 1 if only index 0 was conditional, else index 2.
        fallback_idx = 2 if (count >= 2 and sections[1].condition is not None) else 1
        if fallback_idx < count:
            sec = sections[fallback_idx]
            return sec, False, (num_value < 0)
        # No conditional section matched and no fallback section was supplied -> General.
        return None, False, False

    if count == 1:
        return sections[0], False, (num_value < 0)

    if count == 2:
        if num_value >= 0:
            return sections[0], False, False
        return sections[1], True, False

    # 3 or 4 sections: positive ; negative ; zero [; text]
    if num_value > 0:
        return sections[0], False, False
    if num_value < 0:
        return sections[1], True, False
    return sections[2], False, False


def _render_section_numeric(
    section: ParsedSection,
    raw_value: Any,
    num_value: float,
    use_abs: bool,
    prepend_minus: bool,
    *,
    repeat_space: bool = False,
) -> FormatResult:
    effective_num = abs(num_value) if use_abs else num_value
    effective_raw = effective_num if (use_abs or not isinstance(raw_value, Temporal)) else raw_value

    if section.mode == "empty":
        return FormatResult(text="", color=section.color, kind=section.kind)
    if section.mode == "literal":
        return FormatResult(
            text=_render_literal_tokens(section.tokens, repeat_space=repeat_space),
            color=section.color,
            kind=section.kind,
        )
    if section.mode == "general":
        text = _render_general_section(section, effective_num, prepend_minus, repeat_space=repeat_space)
        return FormatResult(text=text, color=section.color, kind="general")
    if section.mode == "text":
        # 1-section `@` format applied to a number formats it via General and inserts at `@`.
        text = _render_text_section(section, _format_general_number(num_value), repeat_space=repeat_space)
        return FormatResult(text=text, color=section.color, kind="text")
    if section.mode == "datetime":
        text = _render_datetime_section(section, effective_raw, repeat_space=repeat_space)
        return FormatResult(text=text, color=section.color, kind=section.kind)
    if section.mode == "number":
        text = _render_number_section(section, effective_num, prepend_minus, repeat_space=repeat_space)
        return FormatResult(text=text, color=section.color, kind="number")
    if section.mode == "scientific":
        text = _render_scientific_section(section, effective_num, prepend_minus, repeat_space=repeat_space)
        return FormatResult(text=text, color=section.color, kind="number")
    if section.mode == "fraction":
        text = _render_fraction_section(section, effective_num, prepend_minus, repeat_space=repeat_space)
        return FormatResult(text=text, color=section.color, kind="number")

    raise FormatCodeError(f"Unsupported format section mode: {section.mode!r}")


def format_value(value: Any, code: str, *, cell_display: bool = False) -> FormatResult:
    """Format a scalar value (number, Temporal, bool, str, or None) using an Excel format code."""
    parsed = parse_format_code(code)

    # Booleans render as invariant TRUE/FALSE in Excel formatting.
    if type(value) is bool:
        return FormatResult(text="TRUE" if value else "FALSE", color=None, kind="general")

    # Blank / None
    if value is None:
        if parsed.kind == "text":
            sec = parsed.sections[3] if len(parsed.sections) == 4 else parsed.sections[0]
            return FormatResult(text=_render_text_section(sec, "", repeat_space=cell_display), color=sec.color, kind="text")
        if parsed.code == "" or (len(parsed.sections) == 1 and parsed.sections[0].mode == "general"):
            return FormatResult(text="", color=parsed.sections[0].color, kind="general")
        # Treat blank as numeric zero for explicit numeric/date formats
        value = 0.0

    # Plain Text (excluding Temporal, which subclasses str!)
    if type(value) is str:
        if len(parsed.sections) == 4:
            sec = parsed.sections[3]
            if sec.mode == "empty":
                return FormatResult(text="", color=sec.color, kind="text")
            if sec.mode == "text" or sec.has_at:
                return FormatResult(text=_render_text_section(sec, value, repeat_space=cell_display), color=sec.color, kind="text")
            if sec.mode == "literal":
                return FormatResult(text=_render_literal_tokens(sec.tokens, repeat_space=cell_display), color=sec.color, kind="text")
            if sec.mode == "general":
                return FormatResult(text=_render_text_section(sec, value, repeat_space=cell_display), color=sec.color, kind="text")
            return FormatResult(text=value, color=sec.color, kind="text")
        # 1 to 3 sections: if section 0 has `@` (text section), apply it; otherwise pass text through.
        sec0 = parsed.sections[0]
        if sec0.has_at:
            return FormatResult(text=_render_text_section(sec0, value, repeat_space=cell_display), color=sec0.color, kind="text")
        if parsed.code == "":
            return FormatResult(text="", color=None, kind="general")
        return FormatResult(text=value, color=None, kind="text")

    # Temporal (date / time / datetime)
    if isinstance(value, Temporal):
        try:
            num_value = float(to_serial(value))
        except (ValueError, OverflowError) as error:
            raise FormatRangeError(str(error)) from error
        if num_value == 0:
            num_value = 0.0
        sec, use_abs, prepend_minus = _select_numeric_section(parsed, num_value)
        if sec is None:
            return FormatResult(text=_format_general_number(num_value), color=None, kind="general")
        return _render_section_numeric(sec, value, num_value, use_abs, prepend_minus, repeat_space=cell_display)

    # Numeric (int / float)
    if type(value) in (int, float):
        num_value = float(value)
        if not math.isfinite(num_value):
            raise FormatRangeError("Cannot format non-finite number")
        if num_value == 0:
            num_value = 0.0
        sec, use_abs, prepend_minus = _select_numeric_section(parsed, num_value)
        if sec is None:
            return FormatResult(text=_format_general_number(num_value), color=None, kind="general")
        return _render_section_numeric(sec, num_value, num_value, use_abs, prepend_minus, repeat_space=cell_display)

    raise FormatValueError(f"Unsupported value type for formatting: {type(value).__name__}")


def _general_fallback_display(value: Any) -> str:
    if value is None:
        return ""
    if type(value) is bool:
        return "TRUE" if value else "FALSE"
    if isinstance(value, Temporal):
        return str(value)
    if type(value) in (int, float):
        fval = float(value)
        return _format_general_number(fval) if math.isfinite(fval) else str(value)
    return str(value)


def format_cell_display(value: Any, code: str) -> tuple[str, str | None]:
    """Safe cell-display entry point returning ``(display_text, section_color_hex_or_none)``.

    Never raises on uninterpreted format codes (falls back to General) or out-of-range
    date/time serials (returns ``'####'``). Preserves blank cells as empty string.
    """
    if value is None:
        return "", None
    if type(value) is bool:
        return ("TRUE" if value else "FALSE"), None
    try:
        parsed = parse_format_code(code)
    except FormatCodeError:
        return _general_fallback_display(value), None

    # Pre-1900 native ISO Temporal values cannot convert to non-negative 1900 Excel serials,
    # but can still render cleanly through non-elapsed calendar/clock sections.
    if isinstance(value, Temporal) and not parsed.has_conditions and value.kind in ("date", "datetime"):
        if to_serial(value) < 0:
            sec0 = parsed.sections[0]
            if sec0.mode == "datetime" and not sec0.has_elapsed:
                try:
                    text = _render_datetime_section(sec0, value, repeat_space=True)
                    return text, resolve_section_color(sec0.color)
                except (FormatValueError, FormatRangeError):
                    return "####", resolve_section_color(sec0.color)

    try:
        res = format_value(value, code, cell_display=True)
        return res.text, resolve_section_color(res.color)
    except (FormatValueError, FormatRangeError):
        color = None
        if isinstance(value, Temporal):
            sec, _, _ = _select_numeric_section(parsed, to_serial(value))
            if sec is not None:
                color = resolve_section_color(sec.color)
        elif type(value) in (int, float) and math.isfinite(float(value)):
            sec, _, _ = _select_numeric_section(parsed, float(value))
            if sec is not None:
                color = resolve_section_color(sec.color)
        return "####", color
