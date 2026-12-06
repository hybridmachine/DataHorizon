# SPDX-License-Identifier: GPL-3.0-only
"""Phase 2C Excel Web & Add-in functions: ENCODEURL, FILTERXML, and EUROCONVERT."""

from decimal import Context, Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import math
import urllib.parse

from .coercion import NUMBER_TEXT, bounded_text, to_bool, to_number
from .errors import FormulaError
from .registry import register_function
from .xpath1 import XPathError, evaluate_xpath


# Official irrevocable EU Council conversion rates (1 EUR = rate national units)
# and EU Regulation 1103/97 calculation rounding decimal places (full_precision=FALSE).
_EURO_CURRENCIES: dict[str, tuple[Decimal, int]] = {
    "EUR": (Decimal("1"), 2),
    "ATS": (Decimal("13.7603"), 2),    # Austria (Schilling)
    "BEF": (Decimal("40.3399"), 0),    # Belgium (Franc)
    "CYP": (Decimal("0.585274"), 2),   # Cyprus (Pound)
    "DEM": (Decimal("1.95583"), 2),    # Germany (Deutsche Mark)
    "EEK": (Decimal("15.6466"), 2),    # Estonia (Kroon)
    "ESP": (Decimal("166.386"), 0),    # Spain (Peseta)
    "FIM": (Decimal("5.94573"), 2),    # Finland (Markka)
    "FRF": (Decimal("6.55957"), 2),    # France (Franc)
    "GRD": (Decimal("340.750"), 0),    # Greece (Drachma)
    "HRK": (Decimal("7.53450"), 2),    # Croatia (Kuna)
    "IEP": (Decimal("0.787564"), 2),   # Ireland (Pound)
    "ITL": (Decimal("1936.27"), 0),    # Italy (Lira)
    "LTL": (Decimal("3.45280"), 2),    # Lithuania (Litas)
    "LUF": (Decimal("40.3399"), 0),    # Luxembourg (Franc)
    "LVL": (Decimal("0.702804"), 2),   # Latvia (Lats)
    "MTL": (Decimal("0.429300"), 2),   # Malta (Lira)
    "NLG": (Decimal("2.20371"), 2),    # Netherlands (Guilder)
    "PTE": (Decimal("200.482"), 0),    # Portugal (Escudo)
    "SIT": (Decimal("239.640"), 2),    # Slovenia (Tolar)
    "SKK": (Decimal("30.1260"), 2),    # Slovakia (Koruna)
}


def _coerce_xml_text_result(text: str):
    stripped = text.strip()
    if stripped and NUMBER_TEXT.fullmatch(stripped):
        num = float(stripped)
        if math.isfinite(num):
            return 0.0 if num == 0 else num
    return bounded_text(text)


@register_function(
    "ENCODEURL",
    min_args=1,
    max_args=1,
    signature="ENCODEURL(text)",
    summary="Percent-encode text for use in URL query strings and paths.",
    rules="One scalar argument converted to Text. Leaves ASCII letters, digits, '-', '_', and '.' unencoded; UTF-8 percent-encodes all other characters including space ('%20') and '~' ('%7E') using uppercase hexadecimal. Output bounded to 32,767 characters / 64 KiB UTF-8.",
    category="Web",
    example=('=ENCODEURL("http://example.com/a b~c")', "http%3A%2F%2Fexample.com%2Fa%20b%7Ec"),
    ods_name="COM.MICROSOFT.ENCODEURL",
    xlfn="_xlfn.",
)
def fn_encodeurl(calc, args, sheet):
    text = calc.text_argument(args[0], sheet)
    encoded = urllib.parse.quote(text, safe="", encoding="utf-8").replace("~", "%7E")
    calc.check()
    return bounded_text(encoded)


@register_function(
    "FILTERXML",
    min_args=2,
    max_args=2,
    signature="FILTERXML(xml, xpath)",
    summary="Extract data from XML text using an XPath 1.0 expression.",
    rules="Two scalar text arguments (xml <= 64 KiB; DOCTYPE and ENTITY declarations are rejected for XXE safety). Returns the first matching node's string value (converted to a number if it parses as a finite numeric literal) or scalar XPath result. Malformed XML, invalid XPath, or empty node-set matches return #VALUE!.",
    category="Web",
    example=('=FILTERXML("<items><item>42</item></items>","//item")', 42.0),
    ods_name="COM.MICROSOFT.FILTERXML",
    xlfn="_xlfn.",
)
def fn_filterxml(calc, args, sheet):
    xml_text = calc.text_argument(args[0], sheet)
    xpath_expr = calc.text_argument(args[1], sheet)
    try:
        result = evaluate_xpath(xml_text, xpath_expr, check=calc.check)
    except XPathError as error:
        raise FormulaError("#VALUE!", str(error)) from error

    if isinstance(result, list):
        if not result:
            raise FormulaError("#VALUE!", "FILTERXML XPath matched no nodes")
        return _coerce_xml_text_result(result[0])
    if type(result) is bool:
        return result
    if type(result) in (int, float):
        if not math.isfinite(result):
            raise FormulaError("#VALUE!", "FILTERXML numeric result is not finite")
        return 0.0 if result == 0 else float(result)
    if type(result) is str:
        return _coerce_xml_text_result(result)
    raise FormulaError("#VALUE!", "Unsupported FILTERXML result")


@register_function(
    "EUROCONVERT",
    min_args=3,
    max_args=5,
    signature="EUROCONVERT(number, source, target[, full_precision[, triangulation_precision]])",
    summary="Convert currency amounts between Eurozone member currencies and the Euro using fixed EU rates.",
    rules="3–5 scalar arguments. Supports EUR and all 20 EU Council fixed-rate currencies (ATS, BEF, CYP, DEM, EEK, ESP, FIM, FRF, GRD, HRK, IEP, ITL, LTL, LUF, LVL, MTL, NLG, PTE, SIT, SKK); invalid codes return #VALUE!. full_precision defaults to FALSE (rounding to target currency precision per EU Regulation 1103/97). triangulation_precision (integer >= 3, #VALUE! if < 3) rounds the intermediate EUR amount when converting between two non-EUR currencies.",
    category="Add-in",
    example=('=EUROCONVERT(1.2,"DEM","EUR")', 0.61),
)
def fn_euroconvert(calc, args, sheet):
    number = to_number(calc.scalar_value(args[0], sheet), allow_text=True)
    source = calc.text_argument(args[1], sheet).strip().upper()
    target = calc.text_argument(args[2], sheet).strip().upper()

    if source not in _EURO_CURRENCIES or target not in _EURO_CURRENCIES:
        raise FormulaError("#VALUE!", f"Unknown Eurozone currency code: {source!r} -> {target!r}")

    if len(args) >= 4 and args[3][0] != "missing":
        full_precision = to_bool(calc.scalar_value(args[3], sheet), allow_text=True)
    else:
        full_precision = False

    tri_prec: int | None = None
    if len(args) >= 5 and args[4][0] != "missing":
        tri_prec = math.trunc(to_number(calc.scalar_value(args[4], sheet), allow_text=True))
        if tri_prec < 3:
            raise FormulaError("#VALUE!", "EUROCONVERT triangulation_precision must be at least 3")

    if source == target:
        return 0.0 if number == 0 else float(number)

    src_rate, _ = _EURO_CURRENCIES[source]
    tgt_rate, tgt_dp = _EURO_CURRENCIES[target]
    ctx_prec = min(500, max(50, (tri_prec or 0) + 30))

    try:
        with localcontext(Context(prec=ctx_prec)):
            amount = Decimal(str(number))
            if source == "EUR":
                converted = amount * tgt_rate
            elif target == "EUR":
                converted = amount / src_rate
            else:
                eur_val = amount / src_rate
                if tri_prec is not None and tri_prec <= 400:
                    eur_val = eur_val.quantize(Decimal(1).scaleb(-tri_prec), rounding=ROUND_HALF_UP)
                converted = eur_val * tgt_rate

            if not full_precision:
                converted = converted.quantize(Decimal(1).scaleb(-tgt_dp), rounding=ROUND_HALF_UP)
            result = float(converted)
    except (InvalidOperation, OverflowError, ValueError) as error:
        raise FormulaError("#NUM!", "EUROCONVERT numeric overflow") from error

    if not math.isfinite(result):
        raise FormulaError("#NUM!", "EUROCONVERT numeric overflow")
    return 0.0 if result == 0 else result
