# SPDX-License-Identifier: GPL-3.0-only
"""Functions Excel stores with an ``_xlfn.`` prefix, from Microsoft's published list.

The list is the one in the support article "Issue: An _xlfn. prefix is
displayed in front of a formula", extended with the dynamic-array and
lambda-family functions Excel writes the same way. ``FILTER`` and ``SORT``
carry the additional ``_xlws.`` marker.
"""
import re

from .formulas.errors import FormulaError
from .formulas.parser import Parser

_PLAIN = """
ACOT ACOTH AGGREGATE ARABIC ARRAYTOTEXT BASE BETA.DIST BETA.INV BINOM.DIST BINOM.DIST.RANGE BINOM.INV
BITAND BITLSHIFT BITOR BITRSHIFT BITXOR BYCOL BYROW CEILING.MATH CEILING.PRECISE CHISQ.DIST CHISQ.DIST.RT
CHISQ.INV CHISQ.INV.RT CHISQ.TEST CHOOSECOLS CHOOSEROWS COMBINA CONCAT CONFIDENCE.NORM CONFIDENCE.T COT COTH
COVARIANCE.P COVARIANCE.S CSC CSCH DAYS DBCS DECIMAL DETECTLANGUAGE DROP ENCODEURL ERF.PRECISE ERFC.PRECISE EXPAND EXPON.DIST F.DIST
F.DIST.RT F.INV F.INV.RT F.TEST FILTERXML FLOOR.MATH FLOOR.PRECISE FORECAST.ETS FORECAST.ETS.CONFINT
FORECAST.ETS.SEASONALITY FORECAST.ETS.STAT FORECAST.LINEAR FORMULATEXT GAMMA GAMMA.DIST GAMMA.INV
GAMMALN.PRECISE GAUSS GROUPBY HSTACK HYPGEOM.DIST IFNA IFS IMAGE IMCOSH IMCOT IMCSCH IMCSC IMSEC IMSECH IMSINH IMTAN
ISFORMULA ISO.CEILING ISOMITTED ISOWEEKNUM LAMBDA LET LOGNORM.DIST LOGNORM.INV MAKEARRAY MAP MAXIFS MINIFS MODE.MULT
MODE.SNGL MUNIT NEGBINOM.DIST NETWORKDAYS.INTL NORM.DIST NORM.INV NORM.S.DIST NORM.S.INV NUMBERVALUE
PDURATION PERCENTILE.EXC PERCENTILE.INC PERCENTOF PERCENTRANK.EXC PERCENTRANK.INC PERMUTATIONA PHI PIVOTBY POISSON.DIST
QUARTILE.EXC QUARTILE.INC QUERYSTRING RANDARRAY RANK.AVG RANK.EQ REDUCE REGEXEXTRACT REGEXREPLACE REGEXTEST
RRI SCAN SEC SECH SEQUENCE SHEET SHEETS SKEW.P SORTBY STDEV.P STDEV.S SWITCH T.DIST T.DIST.2T T.DIST.RT
T.INV T.INV.2T T.TEST TAKE TEXTAFTER TEXTBEFORE TEXTJOIN TEXTSPLIT TOCOL TOROW TRANSLATE TRIMRANGE UNICHAR UNICODE UNIQUE
VALUETOTEXT VAR.P VAR.S VSTACK WEBSERVICE WEIBULL.DIST WORKDAY.INTL WRAPCOLS WRAPROWS XLOOKUP XMATCH XOR Z.TEST
""".split()
_WORKSHEET = ("FILTER", "SORT")

PREFIX = {name: "_xlfn." + name for name in _PLAIN}
PREFIX.update({name: "_xlfn._xlws." + name for name in _WORKSHEET})
FUTURE = frozenset(PREFIX)

# Skips string literals and quoted sheet names so a prefix inside them is left alone.
_FILE_PREFIX = re.compile(r'"(?:[^"]|"")*"|\'(?:[^\']|\'\')*\'|_xlfn\.(?:_xlws\.)?', re.IGNORECASE)


def _rewrite(source, *, importing):
    """Use parser spans so nested calls, strings, errors and table columns stay distinct."""
    prefix = "=" if source.startswith("=") else ""
    body = source[len(prefix):]
    try:
        parser = Parser(body, track_spans=True)
        parser.parse()
    except FormulaError:
        # Unreadable expressions retain the existing best-effort prefix handling.
        return None
    spans = parser.token_spans
    changes = []
    # Existing parentheses around an argument already preserve precedence.
    opens, pairs = [], {}
    for index, token in enumerate(parser.tokens):
        if token == ("op", "("):
            opens.append(index)
        elif token == ("op", ")"):
            pairs[opens.pop()] = index
    if importing:
        for index, (kind, value) in enumerate(parser.tokens):
            if kind == "name" and value.upper().startswith("_XLFN.") and parser.tokens[index + 1][1] != "(":
                changes.append((*spans[index], _FILE_PREFIX.sub("", value, count=1)))
    for node, start, end in parser.call_tokens:
        _, name, args = node
        first, last = spans[start]
        if not importing:
            if name in PREFIX:
                changes.append((first, last, PREFIX[name]))
            continue
        if not name.startswith("_XLFN."):
            continue
        if len(args) == 1 and args[0][0] != "missing":
            arg = args[0]
            wrapped = pairs.get(start + 2) == end - 1
            if name == "_XLFN.SINGLE":
                # @ binds more tightly than arithmetic, but less tightly than
                # ranges, intersections and spills. Retain grouping as needed.
                grouped = arg[0] == "binary" or (arg[0] == "unary" and arg[1] in ("+", "-", "%"))
                grouped = grouped and not wrapped
                outer = parser.tokens[end + 1][1] in (":", " ", "#", "(")
                changes.append((first, spans[start + 1][1], "(" * outer + "@" + "(" * grouped))
                changes.append((*spans[end], ")" * (outer + grouped)))
                continue
            if name == "_XLFN.ANCHORARRAY":
                grouped = not wrapped and arg[0] not in ("ref", "name", "structured_ref", "call", "call_expr")
                changes.append((first, spans[start + 1][1], "(" * grouped))
                changes.append((*spans[end], ")" * grouped + "#"))
                continue
        changes.append((first, last, _FILE_PREFIX.sub("", body[first:last], count=1)))

    if not importing:
        for op, start, end in parser.operator_tokens:
            if op == "@":
                changes.append((*spans[start], "_xlfn.SINGLE("))
                changes.append((spans[end][1], spans[end][1], ")"))
            else:
                changes.append((spans[start][0], spans[start][0], "_xlfn.ANCHORARRAY("))
                changes.append((*spans[end], ")"))
    parts = [prefix]
    pos = 0
    for start, end, replacement in sorted(changes):
        parts.extend((body[pos:start], replacement))
        pos = end
    parts.append(body[pos:])
    return "".join(parts)


def encode_operators(source):
    """Return mapped XLSX text, or None for the simple function-name path."""
    if "@" in source or "#" in source or "[" in source:
        return _rewrite(source, importing=False)
    return None


def strip_prefix(source):
    """Decode future functions, including the two dynamic array operators."""
    if "_xlfn." not in source.lower():
        return source
    translated = _rewrite(source, importing=True)
    if translated is not None:
        return translated
    return _FILE_PREFIX.sub(lambda match: match[0] if match[0][0] in "\"'" else "", source)
