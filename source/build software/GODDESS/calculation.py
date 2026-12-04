"""Bounded exact calculations for GODDESS. Inputs and receipts are data."""

import ast
import csv
import io
import operator
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction


NUMBER = r'(?:[0-9]{1,18}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})'
EXPRESSION = re.compile(r'[0-9.()+*/^%\- \t]{1,180}\Z', re.ASCII)
OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
SMALL_NUMBERS = dict(zip('zero one two three four five six seven eight nine ten eleven twelve'.split(), range(13)))
COUNT = r'(?:\d{1,5}|' + '|'.join(SMALL_NUMBERS) + r')'
ITEM = re.compile(rf'\b({COUNT})\s+(?:({NUMBER})\s*-\s*(credits?|dollars?)\s+items?|items?\s+at\s+({NUMBER})\s*(credits?|dollars?)\b)', re.I)
FEE = re.compile(rf'\b(?:fixed\s+)?fee\s+of\s+({NUMBER})\s*(credits?|dollars?)\b', re.I)
UNIT = {'mm': ('length', Fraction(1, 1000)), 'cm': ('length', Fraction(1, 100)),
        'm': ('length', Fraction(1)), 'km': ('length', Fraction(1000)),
        'g': ('mass', Fraction(1, 1000)), 'kg': ('mass', Fraction(1)),
        'ml': ('volume', Fraction(1, 1000)), 'l': ('volume', Fraction(1)),
        'seconds': ('time', Fraction(1)), 'minutes': ('time', Fraction(60)), 'hours': ('time', Fraction(3600))}


def evaluate(expression):
    expression = expression.strip().translate(str.maketrans({'×': '*', '÷': '/', '−': '-'}))
    if not EXPRESSION.fullmatch(expression) or '//' in expression or '%' in expression:
        raise ValueError('Unsupported arithmetic expression')
    expression = expression.replace('^', '**')
    tree = ast.parse(expression, mode='eval')
    if sum(1 for _ in ast.walk(tree)) > 80:
        raise ValueError('Too many operations')

    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            literal = ast.get_source_segment(expression, node)
            if len(literal) > 32 or not re.fullmatch(NUMBER, literal):
                raise ValueError('Unsupported numeric literal')
            return Fraction(literal)
        if isinstance(node, ast.UnaryOp) and type(node.op) in (ast.UAdd, ast.USub):
            value = visit(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        if not isinstance(node, ast.BinOp):
            raise ValueError('Unsupported operand')
        left, right = visit(node.left), visit(node.right)
        if isinstance(node.op, ast.Pow) and right.denominator == 1 and abs(right) <= 12:
            if max(left.numerator.bit_length(), left.denominator.bit_length()) * abs(right) > 4096:
                raise ValueError('Exponent is too large')
            value = left ** int(right)
        elif type(node.op) in OPERATORS:
            value = OPERATORS[type(node.op)](left, right)
        else:
            raise ValueError('Unsupported operation')
        if max(value.numerator.bit_length(), value.denominator.bit_length()) > 4096:
            raise ValueError('Result is too large')
        return value

    return visit(tree.body)


def format_value(value, exact_fraction=False):
    if value.denominator == 1:
        return str(value.numerator)
    denominator = value.denominator
    for factor in (2, 5):
        while denominator % factor == 0:
            denominator //= factor
    if denominator == 1 and not exact_fraction:
        with localcontext() as context:
            context.prec = value.numerator.bit_length() + value.denominator.bit_length() + 1
            return format(Decimal(value.numerator) / Decimal(value.denominator), 'f')
    return str(value)


def receipt(value, *, units=None, expression=None, parts=None, exact_fraction=False):
    result = {'value': format_value(Fraction(value), exact_fraction), 'units': units}
    if expression:
        result['expression'] = expression
    if parts:
        result['parts'] = parts
    return result


def answer_for(result):
    value = result['value']
    suffix = f" {result['units'].upper()}" if result.get('units') else ''
    if result.get('parts'):
        return f"THE TOTAL IS {value}{suffix}. I ADDED {' + '.join(result['parts'])}."
    return f'THE RESULT IS {value}{suffix}.'


def shopping(question):
    if (not re.search(r'\b(?:what is the total|how much (?:will|do)|calculate the total|compute the total)\b', question, re.I)
            or not re.search(r'\bitems?\b', question, re.I)):
        return None
    items = list(ITEM.finditer(question))
    if len(items) != len(re.findall(r'\bitems?\b', question, re.I)):
        return 'WHAT IS THE PRICE PER ITEM FOR EACH GROUP?'
    fees = list(FEE.finditer(question))
    if len(fees) != len(re.findall(r'\bfees?\b', question, re.I)):
        return 'WHAT IS THE AMOUNT OF THE FEE?'
    rest = FEE.sub(' ', ITEM.sub(' ', question))
    if re.search(r'\d|\b(?:discount(?:ed)?|tax(?:es)?|refund|excluding|minus|off|charge|shipping|tip|rebate)\b', rest, re.I):
        return 'WHICH ADDITIONAL CHARGES OR DISCOUNTS SHOULD I INCLUDE?'
    parts, units = [], set()
    for item in items:
        count, price, unit, alt_price, alt_unit = item.groups()
        parts.append(Fraction(SMALL_NUMBERS.get(count.lower(), count)) * Fraction(price or alt_price))
        units.add((unit or alt_unit).lower().rstrip('s'))
    for fee in fees:
        parts.append(Fraction(fee[1]))
        units.add(fee[2].lower().rstrip('s'))
    if len(units) != 1:
        return 'WHICH CURRENCY OR UNIT SHOULD I USE FOR THE TOTAL?'
    return receipt(sum(parts), units=next(iter(units)) + 's', parts=[format_value(part) for part in parts])


def calculate_request(question):
    """Return trusted data, a clarification, or None for another route."""
    text = question.lower().strip().rstrip('?.').strip()
    if re.match(r'^(?:summari[sz]e|rewrite|translate|quote|proofread)\b', text):
        return None
    calendar = re.fullmatch(r'add (\d{1,5}) days? to (\d{4}-\d\d-\d\d)', text)
    if calendar:
        result = date.fromisoformat(calendar[2]) + timedelta(days=int(calendar[1]))
        return {'value': result.isoformat(), 'units': None}
    expression = re.sub(r"^(?:please |can you )?(?:calculate|evaluate|compute|what is|what's|how much is)\s+", '', text)
    expression = re.sub(r'\s*(?:multiplied by|times)\s*', '*', expression)
    expression = re.sub(r'\s*divided by\s*', '/', expression)
    expression = re.sub(r'(?<=\d)\s+(plus|minus)\s+(?=\d)', lambda m: '+' if m[1] == 'plus' else '-', expression)
    if (not re.fullmatch(r'\d{4}-\d{2}-\d{2}', expression)
            and EXPRESSION.fullmatch(expression.translate(str.maketrans({'×': '*', '÷': '/', '−': '-'})))
            and re.search(r'[+*/^\-]', expression.translate(str.maketrans({'×': '*', '÷': '/', '−': '-'})))):
        return receipt(evaluate(expression), expression=expression)
    match = re.fullmatch(rf'(?:what is )?({NUMBER})\s*(?:percent|%)\s+of\s+({NUMBER})', text)
    if match:
        return receipt(Fraction(match[1]) * Fraction(match[2]) / 100)
    for verb, separator, sign in (('add', 'and', '+'), ('subtract', 'from', '-'), ('multiply', 'by', '*')):
        match = re.fullmatch(rf'{verb} ({NUMBER}) {separator} ({NUMBER})', text)
        if match:
            left, right = match.groups()[::-1] if verb == 'subtract' else match.groups()
            return receipt(evaluate(f'{left} {sign} {right}'))
    match = re.fullmatch(rf'add\s+({NUMBER}/{NUMBER})\s+and\s+({NUMBER}/{NUMBER})(?:\.\s*give the reduced exact fraction)?', text)
    if match:
        return receipt(evaluate(f'{match[1]} + {match[2]}'), exact_fraction=True)
    match = re.search(rf'\bcosts\s+({NUMBER})\s+(dollars?|credits?)\s+and is discounted by\s+({NUMBER})\s*(?:percent|%)', text)
    if match and 'final price' in text:
        discount = Fraction(match[3])
        if discount > 100:
            return 'WHAT DISCOUNT SHOULD I APPLY? THE PERCENTAGE MUST BE BETWEEN 0 AND 100.'
        return receipt(Fraction(match[1]) * (1 - discount / 100), units=match[2].rstrip('s') + 's')
    match = re.fullmatch(rf'(?:convert\s+)?({NUMBER})\s*([a-z]+)\s+(?:to|in)\s+([a-z]+)', text)
    if match and match[2] in UNIT and match[3] in UNIT:
        source, destination = UNIT[match[2]], UNIT[match[3]]
        if source[0] != destination[0]:
            return 'THOSE UNITS MEASURE DIFFERENT THINGS. WHICH CONVERSION DID YOU INTEND?'
        return receipt(Fraction(match[1]) * source[1] / destination[1], units=match[3])
    match = re.search(r'\bstarts at ([0-2]\d:[0-5]\d) and lasts (\d{1,5}) minutes\b', text)
    if match and re.search(r'\b(?:finish|end)\b', text):
        end = datetime.strptime(match[1], '%H:%M') + timedelta(minutes=int(match[2]))
        days = (end.date() - datetime(1900, 1, 1).date()).days
        result = end.strftime('%H:%M')
        return {'value': f'{result} ({days} DAYS LATER)' if days else result, 'units': None}
    result = shopping(question)
    if result is None and re.match(r'^(?:please |can you )?(?:calculate|compute|evaluate)\s', text) and re.search(r'\d', text):
        return 'GIVE ME A COMPLETE ARITHMETIC EXPRESSION OR THE QUANTITIES AND UNITS YOU WANT ME TO USE.'
    return result


def calculate_table(question, document):
    match = re.fullmatch(r'(?:what is the )?(sum|total|average) of (?:the )?([\w -]+?)(?: column)?[?.]?', question, re.I)
    if not match or not document['label'].lower().endswith(('.csv', '.tsv')):
        return None
    dialect = 'excel-tab' if document['label'].lower().endswith('.tsv') else 'excel'
    reader = csv.DictReader(io.StringIO(document['text']), dialect=dialect, strict=True)
    columns = [field for field in (reader.fieldnames or ()) if field.strip().casefold() == match[2].strip().casefold()]
    if len(columns) != 1:
        return 'WHICH NUMERIC COLUMN SHOULD I USE?'
    values = []
    for row in reader:
        value = row.get(columns[0])
        if None in row or value is None or not re.fullmatch(r'-?' + NUMBER, value.strip()):
            return "I CAN'T TOTAL THAT COLUMN BECAUSE AT LEAST ONE VALUE IS MISSING OR INVALID."
        values.append(Fraction(value.strip()))
    if not values:
        return 'THE COLUMN HAS NO VALUES TO CALCULATE.'
    total = sum(values)
    return receipt(total / len(values) if match[1].lower() == 'average' else total)
