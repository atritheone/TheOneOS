"""Small, closed expression grammar. Expressions cannot invoke Python or commands."""
import operator
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import PurePosixPath

import windows_brick as brick
from windows_brick import Fault
from .bpl import NAME


class Secret:
    __slots__ = ("data",)

    def __init__(self, answer):
        self.data = answer

    def __str__(self):
        raise Fault("private_value")


def scalar(value):
    if type(value) is str:
        return value
    if type(value) is datetime:
        return value.isoformat().replace("+00:00", "Z")
    if type(value) is timedelta:
        return str(value)
    if isinstance(value, (bool, int, float, Decimal)):
        return brick.json_text(value)
    raise Fault("scalar_required", "Select a field or use json of value NAME.")


def truth(value):
    if type(value) is not bool:
        raise Fault("boolean_required")
    return value


def lookup(values, path):
    name = re.match(NAME, path)[0]
    if name not in values:
        raise Fault("unknown_value", name)
    value = values[name]
    for attr, index in re.findall(r"\.(\w+)|\[(-?\d+)\]", path):
        if attr and isinstance(value, dict) and attr in value:
            value = value[attr]
        elif index and isinstance(value, (list, tuple, str)) and -len(value) <= int(index) < len(value):
            value = value[int(index)]
        else:
            raise Fault("missing_field", path)
    if isinstance(value, Secret):
        raise Fault("private_value")
    return value


def instant(value):
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise Fault("timezone_required")
    return result.astimezone(timezone.utc)


def duration(value):
    if type(value) is not int:
        raise Fault("integer_seconds_required")
    return timedelta(seconds=value)


def matches(text, pattern):
    from fnmatch import fnmatchcase
    if type(text) is not str or type(pattern) is not str or len(pattern) > 256:
        raise Fault("invalid_pattern")
    return fnmatchcase(text, pattern)


def encode_text(value, encoding, decode=False):
    import base64
    if type(value) is not str or len(value) > brick.LIMITS["values"]:
        raise Fault("invalid_text")
    if decode:
        return base64.b64decode(value, validate=True).decode(encoding)
    return base64.b64encode(value.encode(encoding)).decode("ascii")


OPS = {"or": (1, None), "and": (2, None), "matches": (3, matches),
       "equals": (3, operator.eq), "differs": (3, operator.ne),
       ">": (3, operator.gt), "<": (3, operator.lt), ">=": (3, operator.ge), "<=": (3, operator.le),
       "plus": (4, operator.add), "minus": (4, operator.sub), "times": (5, operator.mul),
       "divided": (5, operator.truediv), "modulo": (5, operator.mod)}


def binary(op, left, right):
    if op == "and":
        return lambda values: truth(left(values)) and truth(right(values))
    if op == "or":
        return lambda values: truth(left(values)) or truth(right(values))

    def apply(values):
        a, b = left(values), right(values)
        if op == "path":
            joined = str(PurePosixPath(scalar(a).replace("\\", "/")) / scalar(b).replace("\\", "/"))
            if len(joined) > brick.LIMITS["text_characters"]:
                raise Fault("argument_limit")
            return joined
        priority, fn = OPS[op]
        if priority > 3:
            if op == "plus" and type(a) is type(b) is str:
                if len(a) + len(b) > brick.LIMITS["text_characters"]:
                    raise Fault("argument_limit")
            elif op in ("plus", "minus") and isinstance(a, (datetime, timedelta)) and isinstance(b, (datetime, timedelta)):
                pass
            elif type(a) not in (int, Decimal) or type(b) not in (int, Decimal):
                raise Fault("number_required")
            if op == "divided":
                a = Decimal(a)
        try:
            result = fn(a, b)
        except (ArithmeticError, TypeError):
            raise Fault("invalid_calculation", op) from None
        if type(result) is int and result.bit_length() > 256:
            raise Fault("number_limit")
        return result
    return apply


class Expression:
    def __init__(self, words, names):
        if len(words) > 128:
            raise Fault("expression_limit")
        self.words, self.names, self.i = words, names, 0

    def take(self, expected=None):
        if self.i == len(self.words) or expected and self.words[self.i].key != expected:
            raise Fault("invalid_expression", "Expected " + (expected or "a value"))
        self.i += 1
        return self.words[self.i-1]

    def atom(self):
        token = self.take()
        key, text = token.key, token.text
        if token.quoted:
            return lambda values: text
        if key == "value":
            path = self.take().text
            if not re.fullmatch(NAME + r"(?:\.\w+|\[-?\d{1,9}\])*", path):
                raise Fault("invalid_reference", path)
            if re.match(NAME, path)[0] not in self.names:
                raise Fault("unknown_value", path, span=(token.start, token.end))
            return lambda values: lookup(values, path)
        if key in ("true", "false", "null"):
            return lambda values: dict(true=True, false=False, null=None)[key]
        if re.fullmatch(r"-?\d{1,38}(?:\.\d{1,28})?", text):
            number = Decimal(text) if "." in text else int(text)
            return lambda values: number
        if key == "not":
            expr = self.atom()
            return lambda values: not truth(expr(values))
        if key == "(":
            expr = self.parse()
            self.take(")")
            return expr
        if key in ("encode", "decode"):
            encoding = self.take().key
            if encoding not in ("utf-8", "utf-16le", "ascii", "cp1252"):
                raise Fault("invalid_encoding")
            operand = self.atom()
            return lambda values: encode_text(operand(values), encoding, key == "decode")
        if key in ("count", "text", "json", "trim", "lower", "upper", "number", "parse", "instant", "duration"):
            self.take("of")
            operand = self.atom()
            fn = dict(count=len, text=scalar, json=brick.json_text, trim=str.strip,
                      lower=str.lower, upper=str.upper, number=int, parse=brick.parse_json,
                      instant=instant, duration=duration)[key]
            return lambda values: fn(operand(values))
        if key == "join":
            self.take("path")
            first = self.atom()
            self.take("and")
            return binary("path", first, self.atom())
        raise Fault("invalid_expression", "Use a quoted literal or value NAME.", span=(token.start, token.end))

    def parse(self, minimum=1):
        result = self.atom()
        while self.i < len(self.words):
            op = self.words[self.i].key
            if op not in OPS or OPS[op][0] < minimum:
                break
            self.take()
            if op in ("differs", "divided"):
                self.take("from" if op == "differs" else "by")
            result = binary(op, result, self.parse(OPS[op][0]+1))
        return result

    def complete(self):
        result = self.parse()
        if self.i != len(self.words):
            raise Fault("invalid_expression", "Unexpected expression operand.")
        return result
