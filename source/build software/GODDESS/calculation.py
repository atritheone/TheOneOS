"""Bounded exact calculations for GODDESS. Inputs and receipts are data."""

import ast
import csv
import io
import operator
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
from math import comb


NUMBER = r'(?:[0-9]{1,18}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})'
EXPRESSION = re.compile(r'[0-9.()+*/^%\- \t]{1,180}\Z', re.ASCII)
OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
SMALL_NUMBERS = dict(zip('zero one two three four five six seven eight nine ten eleven twelve'.split(), range(13)))
COUNT = r'(?:\d{1,5}|' + '|'.join(SMALL_NUMBERS) + r')'
PERCENT = r'\s*(?:percent\b|%)'
ITEM = re.compile(rf'\b({COUNT})\s+(?:({NUMBER})\s*-\s*(credits?|dollars?)\s+items?|items?\s+at\s+({NUMBER})\s*(credits?|dollars?)\b)', re.I)
FEE = re.compile(rf'\b(?:fixed\s+)?fee\s+of\s+({NUMBER})\s*(credits?|dollars?)\b', re.I)
COIN_STREAK = re.compile(rf'\b(?:(?:land(?:ing)?\s+)?(?:heads|tails)\s+({COUNT})\s+times in a row'
                         rf'|({COUNT})\s+(?:consecutive\s+(?:heads|tails)|(?:heads|tails) (?:in a row|on consecutive flips)))\b', re.I)
DRAW_COUNTS = re.compile(rf'\b({COUNT})\s+([a-z]+)(?:\s+(?:tokens?|balls?|pieces?|cards?|beans?))?'
                         rf'\s+and\s+({COUNT})\s+([a-z]+)\b', re.I)
DRAW_REMOVAL = re.compile(rf'\b([a-z]+)\s+draw more likely after removing\s+({COUNT})\s+([a-z]+)\b', re.I)
DRAW_NUMBER = re.compile(rf'\bdraw\s+({COUNT})\b', re.I)
DRAW_ALL = re.compile(r'\b(?:probability|chance)\s+(?:that\s+)?(both|all)\s+(?:are|will be)\s+([a-z]+)\b', re.I)
LITRE_FRACTION = r'(?<![\d/-])(?P<amount>\d{1,18}/\d{1,18})\s+(?:of an?\s+)?(?:litres?|liters?|l)\b'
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
    if result.get('explanation'):
        return result['explanation']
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


def simple_probability(question):
    if re.search(r'\bfair coin\b', question) and re.search(r'\b(?:probability|chance)\b', question):
        if re.search(r'\b(?:at least|at most|exactly|among|within|either|then|followed|out of|not a fair|biased|weighted)\b', question):
            return None
        match = COIN_STREAK.search(question)
        if match:
            count = int(SMALL_NUMBERS.get(match[1] or match[2], match[1] or match[2]))
            if 0 < count <= 64:
                result = receipt(Fraction(1, 2 ** count), exact_fraction=True)
                flips = 'FLIP' if count == 1 else 'FLIPS'
                result['explanation'] = (f"THE PROBABILITY IS {result['value']}. THE REQUIRED OUTCOME HAS A "
                                         f"ONE-HALF CHANCE ON EACH OF {count} INDEPENDENT {flips}.")
                return result
    sizes = DRAW_COUNTS.search(question)
    if sizes and 'without replacement' in question:
        first, first_kind, second, second_kind = sizes.groups()
        counts = {first_kind: int(SMALL_NUMBERS.get(first, first)), second_kind: int(SMALL_NUMBERS.get(second, second))}
        total = sum(counts.values())
        if len(counts) != 2 or total <= 0:
            return None
        draw = DRAW_REMOVAL.search(question)
        if draw:
            target, number, removed = draw.groups()
            number = int(SMALL_NUMBERS.get(number, number))
            if target in counts and removed in counts and 0 < number < total and number <= counts[removed]:
                before = Fraction(counts[target], total)
                after = Fraction(counts[target] - (number if removed == target else 0), total - number)
                result = receipt(after, exact_fraction=True)
                judgement = 'YES.' if after > before else 'NO.'
                result['explanation'] = (f"{judgement} THE PROBABILITY GOES FROM {format_value(before, True)} "
                                         f"TO {result['value']} AFTER THE REMOVAL.")
                return result
        number, wanted = DRAW_NUMBER.search(question), DRAW_ALL.search(question)
        if number and wanted and wanted[2] in counts and not re.search(r'\b(?:at least|at most|unless|if first)\b', question):
            count = int(SMALL_NUMBERS.get(number[1], number[1]))
            if 0 < count <= min(total,64) and (wanted[1] == 'all' or count == 2):
                result = receipt(Fraction(comb(counts[wanted[2]],count),comb(total,count)),exact_fraction=True)
                result['explanation'] = f"THE PROBABILITY IS {result['value']}. I COUNTED THE POSSIBLE DRAWS WITHOUT REPLACEMENT."
                return result
    return None


def remaining_liquid(question):
    if not re.search(r'\b(?:how much|what)\s+(?:liquid\s+)?(?:remains|is left)\b',question):
        return None
    initial = re.search(r'\b(?:starts with|contains|holds)\s+'+LITRE_FRACTION,question)
    removed = re.search(LITRE_FRACTION+r'\s+(?:is|was)\s+(?:removed|taken out)\b',question)
    if initial is None or removed is None or len(re.findall(r'\b\d+/\d+\b',question)) != 2:
        return None
    value = Fraction(initial['amount']) - Fraction(removed['amount'])
    if value < 0:
        return 'THE REMOVED AMOUNT IS GREATER THAN THE STARTING AMOUNT. WHICH AMOUNT SHOULD I USE?'
    result = receipt(value,units='litres',expression=f"{initial['amount']} - {removed['amount']}",exact_fraction=True)
    result['explanation'] = f"{result['value']} {'LITRE REMAINS' if value == 1 else 'LITRES REMAIN'}."
    return result


def compare_increases(question):
    match = re.search(
        rf'\b(?:one|a single) increase of ({NUMBER}){PERCENT}\s+(?:or|with|versus)\s+'
        rf'({COUNT}) successive increases of ({NUMBER}){PERCENT}\s+on the current value\b', question,
    )
    if not match or re.search(r'\b(?:decrease|starting at|starts? (?:at|with)|round)\b', question):
        return None
    if re.search(r'\d', question[:match.start()] + question[match.end():]):
        return None
    single = Fraction(match[1])
    repeats = int(SMALL_NUMBERS.get(match[2], match[2]))
    if not 2 <= repeats <= 12:
        return None
    successive = ((1 + Fraction(match[3]) / 100) ** repeats - 1) * 100
    if single == successive:
        comparison = 'BOTH OPTIONS GIVE THE SAME INCREASE.'
    else:
        larger = 'THE SINGLE INCREASE' if single > successive else 'THE SUCCESSIVE INCREASES'
        comparison = f'{larger} GIVE{"S" if single > successive else ""} THE LARGER GAIN.'
    result = receipt(max(single, successive), units='percent')
    result['explanation'] = (f'THE SINGLE INCREASE IS {format_value(single)}%. THE SUCCESSIVE INCREASES '
                             f'ADD UP TO {format_value(successive)}% BECAUSE EACH APPLIES TO THE UPDATED VALUE. '
                             + comparison)
    return result


def grouped_remainder(question):
    groups = re.match(
        rf'({COUNT}) (?:[a-z-]+ ){{0,3}}?kits each (?:use|need) ({COUNT}) (?P<item>[a-z]+) and '
        rf'({COUNT}) (?:[a-z-]+ ){{0,3}}?kits each (?:use|need) ({COUNT}) (?P=item)\.', question,
    )
    if not groups:
        return None
    packing = re.fullmatch(
        rf'\s*(?:when|if) (?:the|those) {groups["item"]} (?:are divided into|go into|are packed into) '
        rf'(?:complete |full )?(?:bundles|groups|packs) of ({COUNT}), how many '
        rf'(?:{groups["item"]} )?(?:are left over|remain)(?:\? give (?:just )?the number)?', question[groups.end():],
    )
    if not packing:
        return None
    first, per_first, _, second, per_second = groups.groups()
    a, b, c, d, size = (int(SMALL_NUMBERS.get(number, number))
                         for number in (first, per_first, second, per_second, packing[1]))
    if not size:
        return None
    total = a * b + c * d
    answer = receipt(total % size, units=groups['item'])
    answer['explanation'] = (answer['value'] if 'give the number' in question else
                             f"{answer['value']} {'IS' if total % size == 1 else 'ARE'} LEFT OVER. "
                             f'THE TWO GROUPS USE {total} IN TOTAL.')
    return answer


def repeated_date(question):
    match = re.fullmatch(
        rf'the first of ({COUNT}) (?P<event>[a-z]+)s is on (\d{{4}}-\d\d-\d\d)\. '
        rf'(?:every|each) (?:next|following) (?P=event) is (?:exactly )?({COUNT}) days? after the previous one\. '
        rf'(?:on which date is|what date is) (?P=event) ({COUNT})'
        r'(?:\? (?:give|reply in) (?:iso )?yyyy-mm-dd)?', question,
    )
    if not match:
        return None
    total, interval, wanted = (int(SMALL_NUMBERS.get(match[i], match[i])) for i in (1, 4, 5))
    if not 1 <= wanted <= total or not interval:
        return None
    target = date.fromisoformat(match[3]) + timedelta(days=(wanted - 1) * interval)
    value = target.isoformat()
    return {'value': value, 'units': None, 'explanation': value if 'yyyy-mm-dd' in question else f'THE DATE IS {value}.'}


def discounted_subtotal(question):
    match = re.fullmatch(
        rf'(?:a cart|the|a) subtotal is ({NUMBER}) (dollars|credits)\. '
        rf'(?:a ({NUMBER}){PERCENT} voucher applies to the subtotal only\. there is then|'
        rf'apply a ({NUMBER}){PERCENT} discount to the subtotal only, then add) '
        rf'a flat ({NUMBER})[- ](dollars?|credits?) fee\. '
        r'(?:what amount is paid|what is the total amount paid|how much is the total)'
        r'(?:\? give the number in (dollars|credits))?', question,
    )
    if not match or match[2].rstrip('s') != match[6].rstrip('s') or match[7] not in (None, match[2]):
        return None
    subtotal, discount, fee = (Fraction(number) for number in (match[1], match[3] or match[4], match[5]))
    if discount > 100:
        return None
    return receipt(subtotal * (1 - discount / 100) + fee, units=match[2])


def finish_after_breaks(question):
    match = re.fullmatch(
        rf'(?:the|a|an) [a-z][a-z -]{{0,35}}? (?:begins|starts) at ([0-2]\d:[0-5]\d)\. '
        rf'it has ({COUNT}) minutes of (?:teaching|instruction) (?:plus|and) (?:exactly )?({COUNT}) '
        rf'breaks of ({COUNT}) minutes each(?:, in addition to the (?:teaching|instruction))?\. '
        r'(?:give|reply with) only the (?:end|finish) time (?:as|in) hh:mm(?: format)?', question,
    )
    if not match:
        return None
    instruction, breaks, minutes = (int(SMALL_NUMBERS.get(number, number)) for number in match.groups()[1:])
    end = datetime.strptime(match[1], '%H:%M') + timedelta(minutes=instruction + breaks * minutes)
    value = end.strftime('%H:%M')
    return {'value': value, 'units': None, 'explanation': value}


def calculate_request(question):
    """Return trusted data, a clarification, or None for another route."""
    text = question.lower().strip().rstrip('?.').strip()
    if re.match(r'^(?:please\s+)?(?:summari[sz]e|rewrite|translate|quote|proofread|compress|condense|shorten)\b', text):
        return None
    probability = simple_probability(text)
    if probability is not None:
        return probability
    liquid = remaining_liquid(text)
    if liquid is not None:
        return liquid
    for solve in (compare_increases, grouped_remainder, repeated_date, discounted_subtotal, finish_after_breaks):
        result = solve(text)
        if result is not None:
            return result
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
