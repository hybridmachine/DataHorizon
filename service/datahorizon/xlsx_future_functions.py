# SPDX-License-Identifier: GPL-3.0-only
"""Functions Excel stores with an ``_xlfn.`` prefix, from Microsoft's published list.

The list is the one in the support article "Issue: An _xlfn. prefix is
displayed in front of a formula", extended with the dynamic-array and
lambda-family functions Excel writes the same way. ``FILTER`` and ``SORT``
carry the additional ``_xlws.`` marker.
"""
import re

from .formulas.errors import FormulaError
from .formulas.parser import Parser, TOKEN, scoped_identifiers

_PLAIN = """
ACOT ACOTH AGGREGATE ARABIC ARRAYTOTEXT BASE BETA.DIST BETA.INV BINOM.DIST BINOM.DIST.RANGE BINOM.INV
BITAND BITLSHIFT BITOR BITRSHIFT BITXOR BYCOL BYROW CEILING.MATH CEILING.PRECISE CHISQ.DIST CHISQ.DIST.RT
CHISQ.INV CHISQ.INV.RT CHISQ.TEST CHOOSECOLS CHOOSEROWS COMBINA CONCAT CONFIDENCE.NORM CONFIDENCE.T COT COTH
COVARIANCE.P COVARIANCE.S CSC CSCH DAYS DBCS DECIMAL DETECTLANGUAGE DROP ENCODEURL ERF.PRECISE ERFC.PRECISE EXPAND EXPON.DIST F.DIST
F.DIST.RT F.INV F.INV.RT F.TEST FILTERXML FLOOR.MATH FLOOR.PRECISE FORECAST.ETS FORECAST.ETS.CONFINT
FORECAST.ETS.SEASONALITY FORECAST.ETS.STAT FORECAST.LINEAR FORMULATEXT GAMMA GAMMA.DIST GAMMA.INV
GAMMALN.PRECISE GAUSS GROUPBY HSTACK HYPGEOM.DIST IFNA IFS IMAGE IMCOSH IMCOT IMCSCH IMCSC IMSEC IMSECH IMSINH IMTAN
ISFORMULA ISOMITTED ISOWEEKNUM LAMBDA LET LOGNORM.DIST LOGNORM.INV MAKEARRAY MAP MAXIFS MINIFS MODE.MULT
MODE.SNGL MUNIT NEGBINOM.DIST NORM.DIST NORM.INV NORM.S.DIST NORM.S.INV NUMBERVALUE
PDURATION PERCENTILE.EXC PERCENTILE.INC PERCENTOF PERCENTRANK.EXC PERCENTRANK.INC PERMUTATIONA PHI PIVOTBY POISSON.DIST
QUARTILE.EXC QUARTILE.INC QUERYSTRING RANDARRAY RANK.AVG RANK.EQ REDUCE REGEXEXTRACT REGEXREPLACE REGEXTEST
RRI SCAN SEC SECH SEQUENCE SHEET SHEETS SKEW.P SORTBY STDEV.P STDEV.S SWITCH T.DIST T.DIST.2T T.DIST.RT
T.INV T.INV.2T T.TEST TAKE TEXTAFTER TEXTBEFORE TEXTJOIN TEXTSPLIT TOCOL TOROW TRANSLATE TRIMRANGE UNICHAR UNICODE UNIQUE
VALUETOTEXT VAR.P VAR.S VSTACK WEBSERVICE WEIBULL.DIST WRAPCOLS WRAPROWS XLOOKUP XMATCH XOR Z.TEST
""".split()
_WORKSHEET = ("FILTER", "SORT")

PREFIX = {name: "_xlfn." + name for name in _PLAIN}
PREFIX.update({name: "_xlfn._xlws." + name for name in _WORKSHEET})
FUTURE = frozenset(PREFIX)
# MS-XLSX 2.2.2 lists these outside the _xlfn group. Accept prefixed
# spellings from older exports, but write the bare function identifiers.
_IMPORT_NAMES = FUTURE | {"ISO.CEILING", "WORKDAY.INTL", "NETWORKDAYS.INTL"}

# Skips string literals and quoted sheet names so a prefix inside them is left alone.
_FILE_PREFIX = re.compile(r'"(?:[^"]|"")*"|\'(?:[^\']|\'\')*\'|_xlfn\.(?:_xlws\.)?', re.IGNORECASE)
_BINDER = re.compile(r"\b(?:LET|LAMBDA)\s*\(", re.IGNORECASE)
_PARAM = "_XLPM."


def _parameter_changes(parser, tree, body, importing):
    """Translate only declarations and their bound uses, including local calls."""
    if not _BINDER.search(body):
        return {}, []
    local = {}
    blocked = set()
    for node, env in scoped_identifiers(tree, xlsx=importing):
        name = node[1].upper()
        if name in env:
            local[parser.spans[id(node)]] = name
        # Preserve distinct names when changing the spelling would capture a
        # free reference or conflate two bindings in nested or mixed dialects.
        if name.startswith(_PARAM):
            short = name[len(_PARAM):]
            if short in env:
                blocked.add(short)
        else:
            short = _FILE_PREFIX.sub("", name, count=1) if name.startswith("_XLFN.") else name
            if _PARAM + short in env:
                blocked.add(short)

    changes = []
    for (start, end), name in local.items():
        spelling = body[start:end]
        if importing and name.startswith(_PARAM):
            short = name[len(_PARAM):]
            token = TOKEN.fullmatch(short)
            if (short not in blocked and short not in ("TRUE", "FALSE")
                    and not short.startswith((_PARAM, "_XLFN."))
                    and token and token.lastgroup == "name"):
                changes.append((start, end, spelling[len(_PARAM):]))
        elif not importing and name not in blocked and not name.startswith((_PARAM, "_XLFN.")):
            changes.append((start, end, "_xlpm." + spelling))
    return local, changes


def _rewrite(source, *, importing):
    """Use parser spans so nested calls, strings, errors and table columns stay distinct."""
    prefix = "=" if source.startswith("=") else ""
    body = source[len(prefix):]
    try:
        parser = Parser(body, track_spans=True)
        tree = parser.parse()
    except FormulaError:
        # Unreadable expressions retain the existing best-effort prefix handling.
        return None
    spans = parser.token_spans
    local, changes = _parameter_changes(parser, tree, body, importing)
    # Existing parentheses around an argument already preserve precedence.
    opens, pairs = [], {}
    for index, token in enumerate(parser.tokens):
        if token == ("op", "("):
            opens.append(index)
        elif token == ("op", ")"):
            pairs[opens.pop()] = index
    if importing:
        for index, (kind, value) in enumerate(parser.tokens):
            if (kind == "name" and value.upper().startswith("_XLFN.")
                    and spans[index] not in local and parser.tokens[index + 1][1] != "("):
                changes.append((*spans[index], _FILE_PREFIX.sub("", value, count=1)))
    for node, start, end in parser.call_tokens:
        _, name, args = node
        if spans[start] in local:
            continue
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
                outer = (parser.tokens[end + 1][1] in (":", " ", "#", "(")
                         or (start > 0 and parser.tokens[start - 1] == ("op", " ")))
                changes.append((first, spans[start + 1][1], "(" * outer + "@" + "(" * grouped))
                changes.append((*spans[end], ")" * (outer + grouped)))
                continue
            if name == "_XLFN.ANCHORARRAY":
                single = arg[0] == "call" and arg[1] == "_XLFN.SINGLE" and len(arg[2]) == 1
                grouped = not wrapped and (single or arg[0] not in ("ref", "name", "structured_ref", "call", "call_expr"))
                changes.append((first, spans[start + 1][1], "(" * grouped))
                changes.append((*spans[end], ")" * grouped + "#"))
                continue
        # Calc also writes lower-case future functions. Use the export
        # spelling on first import so a round trip keeps the editable source.
        short = _FILE_PREFIX.sub("", body[first:last], count=1)
        changes.append((first, last, short.upper() if short.upper() in _IMPORT_NAMES else short))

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
    if "@" in source or "#" in source or "[" in source or _BINDER.search(source):
        return _rewrite(source, importing=False)
    return None


def strip_prefix(source):
    """Decode future functions, including the two dynamic array operators."""
    if "_xlfn." not in source.lower() and "_xlpm." not in source.lower():
        return source
    translated = _rewrite(source, importing=True)
    if translated is not None:
        return translated
    return _FILE_PREFIX.sub(lambda match: match[0] if match[0][0] in "\"'" else "", source)
