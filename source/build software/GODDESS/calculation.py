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
CURRENCY = r'(?:dollars?|credits?)'
CLOCK = r'(?:[01]\d|2[0-3]):[0-5]\d'
ISO_DATE = r'\d{4}-\d\d-\d\d'
ITEM = re.compile(rf'\b(?:(half) of )?({COUNT})\s+(?:({NUMBER})\s*-\s*(credits?|dollars?)\s+items?|items?\s+at\s+({NUMBER})\s*(credits?|dollars?)\b)', re.I)
FEE = re.compile(rf'\b(?:fixed\s+)?fee\s+of\s+({NUMBER})\s*(credits?|dollars?)\b', re.I)
LITRES = r'(?:litres?|liters?|l)'
LIQUID_AMOUNT = rf'(?:\d{{1,18}}/\d{{1,18}}|{NUMBER}|{COUNT})'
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
    question, waived = re.subn(r'[.?]\s+the fee is waived[.!?]?\s*$', '', question, count=1, flags=re.I)
    request = re.match(r'^\s*(?:please\s+)?(?:what is the total(?: cost| price)?|'
                       r'how much (?:will|do)|(?:calculate|compute) the total)\b', question, re.I)
    if not request or not re.search(r'\bitems?\b', question, re.I):
        return None
    items = list(ITEM.finditer(question))
    if len(items) != len(re.findall(r'\bitems?\b', question, re.I)):
        return 'WHAT IS THE PRICE PER ITEM FOR EACH GROUP?'
    fees = list(FEE.finditer(question))
    if len(fees) != len(re.findall(r'\bfees?\b', question, re.I)):
        return 'WHAT IS THE AMOUNT OF THE FEE?'
    rest = FEE.sub(' ', ITEM.sub(' ', question[request.end():]))
    if re.search(r'[^\s,.?!]', re.sub(
        r'\b(?:for|of|and|with|plus|including|a|an|the|please|i|we|pay|cost)\b', '', rest, flags=re.I,
    )):
        return 'HOW SHOULD I APPLY THE ADDITIONAL DETAILS TO THE ITEM COUNTS, PRICES, OR FEES?'
    parts, units = [], set()
    for item in items:
        half, count, price, unit, alt_price, alt_unit = item.groups()
        quantity = int(SMALL_NUMBERS.get(count.lower(), count))
        if half:
            if quantity % 2:
                return 'HOW MANY WHOLE ITEMS ARE BEING PURCHASED?'
            quantity //= 2
        parts.append(quantity * Fraction(price or alt_price))
        units.add((unit or alt_unit).lower().rstrip('s'))
    if waived and len(fees) != 1:
        return 'WHICH FEE IS WAIVED?'
    for fee in fees:
        if not waived:
            parts.append(Fraction(fee[1]))
        units.add(fee[2].lower().rstrip('s'))
    if len(units) != 1:
        return 'WHICH CURRENCY OR UNIT SHOULD I USE FOR THE TOTAL?'
    return receipt(sum(parts), units=next(iter(units)) + 's', parts=[format_value(part) for part in parts])


def purchase_total(question):
    item = rf'({COUNT}) (?:[a-z-]+ ){{1,4}}at ({NUMBER}) ({CURRENCY}) each'
    match = re.fullmatch(
        rf'i (?:bought|ordered|purchased) {item} and {item}\. '
        rf'(?:the seller|the shop|the store) (?:added|charged) a (?:fixed |flat )?fee of ({NUMBER}) ({CURRENCY})\. '
        r'(?:what did i pay in total|what is the total(?: cost| amount paid)?|how much did i pay)', question,
    )
    if not match:
        return None
    a, price, unit, b, second_price, second_unit, fee, fee_unit = match.groups()
    if len({value.rstrip('s') for value in (unit, second_unit, fee_unit)}) != 1:
        return 'WHICH CURRENCY OR UNIT SHOULD I USE FOR THE TOTAL?'
    parts = [int(SMALL_NUMBERS.get(a, a)) * Fraction(price), int(SMALL_NUMBERS.get(b, b)) * Fraction(second_price),
             Fraction(fee)]
    return receipt(sum(parts), units=unit.rstrip('s') + 's', parts=[format_value(part) for part in parts])


def coin_streak_answer(count):
    if not 0 < count <= 64:
        return None
    result = receipt(Fraction(1, 2 ** count), exact_fraction=True)
    flips = 'FLIP' if count == 1 else 'FLIPS'
    result['explanation'] = (f"THE PROBABILITY IS {result['value']}. THE REQUIRED OUTCOME HAS A "
                             f"ONE-HALF CHANCE ON EACH OF {count} INDEPENDENT {flips}.")
    return result


def simple_probability(question):
    deliveries = re.fullmatch(
        rf'({COUNT}) deliveries are independent\. each delivery has a ({NUMBER}){PERCENT} chance of being late\. '
        rf'(?:for the ({COUNT}) deliveries, )?what is the probability (?:that )?at least one is late'
        r'(?:\? give the result as a percentage)?', question,
    )
    if deliveries:
        count, rate, repeated_count = deliveries.groups()
        count = int(SMALL_NUMBERS.get(count, count))
        if repeated_count and int(SMALL_NUMBERS.get(repeated_count, repeated_count)) != count:
            return 'HOW MANY DELIVERIES SHOULD I INCLUDE?'
        rate = Fraction(rate) / 100
        if rate > 1:
            return 'WHAT IS THE CHANCE OF ONE LATE DELIVERY? THE PERCENTAGE MUST BE BETWEEN 0 AND 100.'
        if count <= 64:
            probability = 1 - (1 - rate) ** count
            result = receipt(probability, exact_fraction=True)
            result['explanation'] = (f'THE PROBABILITY IS {format_value(probability * 100)}%. '
                                     'I SUBTRACTED THE CHANCE THAT ALL DELIVERIES ARE ON TIME FROM ONE.')
            return result
    occurrence = re.fullmatch(
        rf'an? ([a-z]+) or ([a-z]+) light turns on independently on each of ({COUNT}) trials '
        r'and both colou?rs are equally likely\. what is the probability of at least one ([a-z]+) light', question,
    )
    if occurrence and occurrence[1] != occurrence[2] and occurrence[4] in (occurrence[1], occurrence[2]):
        trials = int(SMALL_NUMBERS.get(occurrence[3], occurrence[3]))
        if trials <= 64:
            result = receipt(1 - Fraction(1, 2 ** trials), exact_fraction=True)
            result['explanation'] = (f"THE PROBABILITY IS {result['value']}. I SUBTRACTED THE CHANCE "
                                     f"OF NO {occurrence[4].upper()} LIGHT FROM ONE.")
            return result
    coin_count = re.fullmatch(
        rf'(?:for ({COUNT}) (?:independent )?(?:flips|tosses) of a fair coin, |'
        rf'a fair coin is (?:flipped|tossed) ({COUNT}) times(?: independently)?\. )'
        rf'what is the probability of exactly ({COUNT}) (?:heads|tails)', question,
    )
    if coin_count:
        flips, target = (int(SMALL_NUMBERS.get(n, n)) for n in (coin_count[1] or coin_count[2], coin_count[3]))
        if flips <= 64:
            result = receipt(Fraction(comb(flips, target), 2 ** flips), exact_fraction=True)
            result['explanation'] = (f"THE PROBABILITY IS {result['value']}. I COUNTED THE SEQUENCES WITH EXACTLY "
                                     f"{target} OF THE REQUESTED OUTCOME OUT OF THE {2 ** flips} EQUALLY LIKELY SEQUENCES.")
            return result
    sequence = re.fullmatch(
        rf'(?:i (?:make|perform) ({COUNT}) independent (?:tosses|flips) of a fair coin|'
        rf'i flip a fair coin independently ({COUNT}) times)\. '
        r'what fraction of (?:all )?outcomes consists (?:entirely of (?:heads|tails)|of (?:heads|tails) every time)', question,
    )
    if sequence:
        count = sequence[1] or sequence[2]
        return coin_streak_answer(int(SMALL_NUMBERS.get(count, count)))
    streak = re.fullmatch(
        r'(?:what is the (?:probability|chance)(?: that)? a fair coin|explain why a fair coin can) '
        rf'lands? (?:heads|tails) ({COUNT}) times in a row'
        rf'(?: and (?:then )?(?:heads|tails) (?:(?:({COUNT}) times)|(twice)) after that)?'
        r'(?:\. give the probability as a fraction)?', question,
    )
    if streak:
        first, following, twice = streak.groups()
        count = int(SMALL_NUMBERS.get(first, first))
        if following:
            count += int(SMALL_NUMBERS.get(following, following))
        return coin_streak_answer(count + (2 if twice else 0))
    consecutive = re.fullmatch(rf'(?:give|what is) the (?:chance|probability) of ({COUNT}) consecutive (?:heads|tails) on a fair coin', question)
    if consecutive:
        return coin_streak_answer(int(SMALL_NUMBERS.get(consecutive[1], consecutive[1])))
    population = re.fullmatch(r'(?:an?|the) (?:bag|box|jar|sample) (?:contains|holds|has) ([^.]+)\. (.+)', question)
    if not population:
        return None
    removal = re.fullmatch(rf'without replacement, is a ([a-z]+) draw more likely after removing ({COUNT}) ([a-z]+)', population[2])
    draw = re.fullmatch(
        rf'draw ({COUNT}) (?:uniformly )?(with|without) replacement\. what is the probability (?:that )?'
        r'(both|all) (?:are|will be) ([a-z]+)(?:\? give a reduced fraction)?', population[2],
    )
    put_back = re.fullmatch(
        r'i draw (?:one|an? [a-z]+)(?: at random)?,? (?:and )?put it back,? (?:and|then) draw '
        r'(?:again|a second [a-z]+)\. what is the probability (?:that )?both are ([a-z]+)', population[2],
    )
    repeat = re.fullmatch(
        rf'what is the probability of drawing ({COUNT}) ([a-z]+) [a-z]+ in a row with replacement', population[2],
    )
    mixed = re.fullmatch(
        rf'draw ({COUNT}) (?:uniformly )?without replacement\. what is the probability (?:of )?exactly '
        rf'({COUNT}) ([a-z]+) and ({COUNT}) ([a-z]+)(?:,? in (?:either|any) order)?', population[2],
    )
    if not (removal or draw or put_back or repeat or mixed):
        return None
    counts = {}
    missing = {}
    for group in re.split(r',\s*(?:and\s+)?|\s+and\s+', population[1]):
        match = re.fullmatch(
            rf'({COUNT}|(?:an? )?(?:unknown|unspecified) number of|some) '
            r'([a-z]+)(?: (tokens?|balls?|pieces?|cards?|beans?|beads?))?', group,
        )
        if not match or match[2] in counts or match[2] in missing:
            return None
        number = SMALL_NUMBERS.get(match[1], match[1])
        if isinstance(number, int) or number.isdecimal():
            counts[match[2]] = int(number)
        else:
            missing[match[2]] = match[3]
    if missing:
        if len(missing) == 1:
            colour, item = next(iter(missing.items()))
            items = item.rstrip('s') + 's' if item else 'ones'
            return f'HOW MANY {colour.upper()} {items.upper()} ARE IN THE CONTAINER?'
        return 'WHAT IS THE COUNT FOR EACH GROUP WITH AN UNSPECIFIED NUMBER?'
    total = sum(counts.values())
    if removal:
        target, number, removed = removal.groups()
        number = int(SMALL_NUMBERS.get(number, number))
        if target in counts and removed in counts and 0 < number < total and number <= counts[removed]:
            before = Fraction(counts[target], total)
            after = Fraction(counts[target] - (number if removed == target else 0), total - number)
            result = receipt(after, exact_fraction=True)
            judgement = 'YES.' if after > before else 'NO.'
            result['explanation'] = (f"{judgement} THE PROBABILITY GOES FROM {format_value(before, True)} "
                                     f"TO {result['value']} AFTER THE REMOVAL.")
            return result
    if mixed and mixed[3] in counts and mixed[5] in counts and mixed[3] != mixed[5]:
        draws, first, second = (int(SMALL_NUMBERS.get(mixed[i], mixed[i])) for i in (1, 2, 4))
        if 0 < draws <= min(total, 64) and first + second == draws:
            matching = comb(counts[mixed[3]], first) * comb(counts[mixed[5]], second)
            result = receipt(Fraction(matching, comb(total, draws)), exact_fraction=True)
            result['explanation'] = f"THE PROBABILITY IS {result['value']}. I COUNTED THE MATCHING DRAWS IN ANY ORDER."
            return result
    if draw:
        amount, replacement, group_size, target = draw.groups()
    elif put_back or repeat:
        amount, target = ('2', put_back[1]) if put_back else repeat.groups()
        replacement, group_size = 'with', 'all'
    else:
        return None
    count = int(SMALL_NUMBERS.get(amount, amount))
    if target in counts and 0 < count <= 64 and (group_size == 'all' or count == 2):
        if not total:
            return 'THERE ARE NO ITEMS IN THE CONTAINER. HOW MANY ARE AVAILABLE TO DRAW?'
        if replacement == 'with':
            result = receipt(Fraction(counts[target], total) ** count, exact_fraction=True)
            result['explanation'] = f"THE PROBABILITY IS {result['value']}. REPLACING EACH ITEM KEEPS THE CHANCE THE SAME ON EACH DRAW."
            return result
        if count > total:
            return f'THERE ARE ONLY {total} ITEMS IN THE CONTAINER. HOW MANY SHOULD I DRAW WITHOUT REPLACEMENT?'
        result = receipt(Fraction(comb(counts[target], count), comb(total, count)), exact_fraction=True)
        result['explanation'] = f"THE PROBABILITY IS {result['value']}. I COUNTED THE POSSIBLE DRAWS WITHOUT REPLACEMENT."
        return result
    return None


def remaining_liquid(question):
    match = re.fullmatch(
        rf'(?:the|an?) [a-z-]+ (?:starts with|contains|holds) ({LIQUID_AMOUNT}) (?:of an? )?{LITRES}\. '
        rf'(?:a sample of )?({LIQUID_AMOUNT}) (?:of an? )?{LITRES} (?:is|are|was|were) (?:removed|taken out)\. '
        rf'(?:then (another|{LIQUID_AMOUNT}) (?:of an? )?{LITRES} (?:is|are|was|were) added\. )?'
        r'(?:how much|what) (?:liquid )?(?:remains|is left)(?:\? give a reduced fraction(?: in litres)?)?', question,
    )
    if not match:
        return None
    amounts = (match[1], match[2], '1' if match[3] == 'another' else match[3] or '0')
    initial, removed, added = (Fraction(SMALL_NUMBERS.get(amount, amount)) for amount in amounts)
    if removed > initial:
        return 'THE REMOVED AMOUNT IS GREATER THAN THE STARTING AMOUNT. WHICH AMOUNT SHOULD I USE?'
    value = initial - removed + added
    expression = f'{initial} - {removed}' + (f' + {added}' if added else '')
    result = receipt(value, units='litres', expression=expression, exact_fraction=True)
    result['explanation'] = f"{result['value']} {'LITRE REMAINS' if value == 1 else 'LITRES REMAIN'}."
    return result


def compare_increases(question):
    match = re.search(
        rf'\b(?:one|a single) increase of ({NUMBER}){PERCENT}\s+(?:or|with|versus)\s+'
        rf'({COUNT}) successive increases of ({NUMBER}){PERCENT}\s+on the current value\b', question,
    )
    if not match or re.search(r'\b(?:decrease|starting at|starts? (?:at|with)|round)\b', question):
        return None
    if not re.fullmatch(r'(?:which (?:raises a value by a larger amount|is larger), |compare )', question[:match.start()]):
        return None
    tail = question[match.end():]
    if not re.fullmatch(r'[?.]?(?: which (?:gives the larger gain|is larger)\??)?'
                        r'(?: give (?:the total increase for each option|both gains(?: and say whether they are equal)?))?', tail):
        return 'HOW SHOULD I APPLY THE ADDITIONAL CHANGES BEFORE COMPARING THE TWO INCREASES?'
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
    loose = re.fullmatch(
        rf'i have ({COUNT}) (?P<item>[a-z]+)\. i put them in (?:sealed |full )?packs of ({COUNT}), '
        r'using as many full packs as possible\. how many (?:loose )?(?P=item) remain', question,
    )
    if loose:
        total, size = (int(SMALL_NUMBERS.get(loose[i], loose[i])) for i in (1, 3))
        if not size:
            return 'HOW MANY ITEMS GO IN EACH PACK? THE PACK SIZE MUST BE GREATER THAN ZERO.'
        return receipt(total % size, units=loose['item'])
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


def minimum_packs(question):
    match = re.fullmatch(
        rf'(?:an?|the) [a-z][a-z -]{{0,34}}? needs ({COUNT}) (?P<item>[a-z]+)\. '
        rf'it (?:already has|has) ({COUNT}) (?:usable )?(?P=item)(?: already)? and buys only '
        rf'(?:sealed |full )?packs of ({COUNT})\. what is the minimum number of packs to buy(?:\? give the number)?',
        question,
    )
    if not match:
        return None
    needed, have, size = (int(SMALL_NUMBERS.get(match[i], match[i])) for i in (1, 3, 4))
    if not size:
        return 'HOW MANY ITEMS GO IN EACH PACK? THE PACK SIZE MUST BE GREATER THAN ZERO.'
    packs = (max(0, needed - have) + size - 1) // size
    return receipt(packs, units='pack' if packs == 1 else 'packs')


def weighted_sample(question):
    match = re.fullmatch(
        rf'there are ({COUNT}) equally weighted sample slots\. the first ({COUNT}) contain ({NUMBER}) each\. '
        rf'the last ({COUNT}) contain ({NUMBER}) each\. what is the (?:mean|average)'
        r'(?:\? give a number or exact reduced fraction)?', question,
    )
    if not match:
        return None
    total, first, last = (int(SMALL_NUMBERS.get(match[i], match[i])) for i in (1, 2, 4))
    if not total:
        return 'HOW MANY SLOTS ARE IN THE SAMPLE? I NEED AT LEAST ONE TO FIND THE AVERAGE.'
    if first + last < total:
        return 'WHAT VALUES ARE IN THE SLOTS BETWEEN THE FIRST AND LAST GROUPS?'
    if first + last > total:
        return 'THE GROUP COUNTS EXCEED THE TOTAL. DO THE GROUPS OVERLAP?'
    return receipt((first * Fraction(match[3]) + last * Fraction(match[5])) / total, exact_fraction=True)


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


def discounted_purchase(question):
    quote = re.fullmatch(
        rf'(?:a store|a shop|the store|the shop) quotes ({NUMBER}) ({CURRENCY})\. '
        rf'it first takes ({NUMBER}){PERCENT} off (?:that|the) quote and then charges ({NUMBER}) ({CURRENCY}) '
        r'for delivery\. what is the final (?:amount paid|price|total)', question,
    )
    if quote:
        price, currency, discount, fee, fee_currency = quote.groups()
    else:
        listed = re.fullmatch(
            rf'(?:the|an?) [a-z][a-z -]{{0,34}}? costs ({NUMBER}) ({CURRENCY}) and is discounted by ({NUMBER}){PERCENT}\. '
            rf'(?:(?:add (?:an? )?({NUMBER})[- ]({CURRENCY}) (?:delivery |shipping )?fee after the discount\. )|'
            rf'(?:(?:an? )?(?:mandatory )?(?:additional |delivery |shipping )?charge of ({NUMBER}) ({CURRENCY}) '
            r'is added after the discount\. ))?what is the final price(?: before tax)?', question,
        )
        if not listed:
            if re.search(r'\bcosts\b', question) and 'discounted by' in question and 'final price' in question:
                return 'WHICH FEES, TAXES, OR OTHER PRICE CHANGES SHOULD I INCLUDE IN THE FINAL PRICE?'
            return None
        price, currency, discount, add_fee, add_unit, charged_fee, charged_unit = listed.groups()
        fee, fee_currency = add_fee or charged_fee or '0', add_unit or charged_unit or currency
    if currency.rstrip('s') != fee_currency.rstrip('s'):
        return 'WHICH CURRENCY SHOULD I USE FOR THE FINAL PRICE?'
    if Fraction(discount) > 100:
        return 'WHAT DISCOUNT SHOULD I APPLY? THE PERCENTAGE MUST BE BETWEEN 0 AND 100.'
    return receipt(Fraction(price) * (1 - Fraction(discount) / 100) + Fraction(fee), units=currency.rstrip('s') + 's')


def taxed_purchase(question):
    match = re.fullmatch(
        rf'(?:an?|the) [a-z][a-z -]{{0,34}}? costs ({NUMBER}) dollars? before tax\. '
        rf'(?:the )?(?:sales )?tax is ({NUMBER}){PERCENT}\. '
        r'(?:what is the (?:final|total) (?:price|cost)|how much is the total), rounded to the nearest cent',
        question,
    )
    if not match:
        return None
    price, rate = map(Fraction, match.groups())
    cents, remainder = divmod(price * (100 + rate), 1)
    cents += remainder >= Fraction(1, 2)
    result = receipt(Fraction(cents, 100), units='dollars')
    result['explanation'] = f'THE FINAL PRICE IS {cents // 100}.{cents % 100:02d} DOLLARS.'
    return result


def finish_after_breaks(question):
    match = re.fullmatch(
        rf'(?:the|a|an) [a-z][a-z -]{{0,35}}? (?:begins|starts) at ({CLOCK})\. '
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


def elapsed_finish(question):
    travel = re.fullmatch(
        rf'i (?:set off|leave|start) at ({CLOCK}) and the (?:walk|journey|trip) takes ({COUNT}) minutes\. '
        r'(?:at what time do i arrive|what time do i arrive)(?:\? give the time as hh:mm)?', question,
    )
    if travel:
        start, minutes = travel.groups()
        extra = '0'
    else:
        scheduled = re.fullmatch(
            rf'(?:an?|the) [a-z][a-z -]{{0,34}}? (?:starts|begins) at ({CLOCK}) and lasts ({COUNT}) minutes'
            rf'(?:, (?P<relation>followed by|including) (?:an? )?(?:mandatory |required )?'
            rf'({COUNT})-minute (?P<activity>[a-z][a-z& -]{{0,35}})|'
            rf'\. afterwards there is (?:an? )?({COUNT})-minute (?P<later>[a-z][a-z& -]{{0,35}}?) '
            r'which is part of the [a-z -]+)?'
            r'\. (?:what time|when) (?:does|will) (?:it|the [a-z -]+?) (?:finish|end)(?: in total)?', question,
        )
        if not scheduled:
            if (re.search(rf'\b(?:starts|begins) at {CLOCK} and lasts\b', question)
                    and re.search(r'\b(?:what time|when)\b', question)):
                return 'WHICH DURATIONS SHOULD I INCLUDE IN THE FINISH TIME?'
            return None
        start, minutes, relation, following, activity, afterwards, later = scheduled.groups()
        qualifier = r'\b(?:if|unless|depending|optional|included|overlaps?|before|only|already|cancell?ed|postponed)\b'
        if re.search(qualifier, activity or later or ''):
            return 'IS THE ADDITIONAL ACTIVITY REQUIRED, AND IS ITS DURATION ALREADY INCLUDED IN THE MAIN TIME?'
        extra = '0' if relation == 'including' else following or afterwards or '0'
    total = int(SMALL_NUMBERS.get(minutes, minutes)) + int(SMALL_NUMBERS.get(extra, extra))
    origin = datetime.strptime(start, '%H:%M')
    end = origin + timedelta(minutes=total)
    days = (end.date() - origin.date()).days
    value = end.strftime('%H:%M')
    if days:
        value += f" ({days} {'DAY' if days == 1 else 'DAYS'} LATER)"
    return {'value': value, 'units': None}


def calendar_offset(question):
    match = re.fullmatch(rf'add ({COUNT}) days? to ({ISO_DATE})', question)
    if not match:
        match = re.fullmatch(rf'what date is (?:exactly )?({COUNT}) (?:calendar )?days? after ({ISO_DATE})', question)
    if not match:
        match = re.fullmatch(
            rf'(?:an?|the) [a-z][a-z -]{{0,34}}? is due (?:exactly )?({COUNT}) (?:calendar )?days? after ({ISO_DATE})\. '
            r'what is (?:its|the) due date(?: in yyyy-mm-dd)?', question,
        )
    if not match:
        return None
    count, start = match.groups()
    try:
        origin = date.fromisoformat(start)
    except ValueError:
        return f'{start} IS NOT A VALID CALENDAR DATE. WHAT START DATE SHOULD I USE?'
    return {'value': (origin + timedelta(days=int(SMALL_NUMBERS.get(count, count)))).isoformat(), 'units': None}


def counting_balance(question):
    match = re.fullmatch(
        rf'i (?:put|placed) ({COUNT}) (?P<item>[a-z]+) (?:in|into) (?:an?|the) [a-z][a-z -]{{0,28}}?\. '
        rf'i (?:take out|remove) ({COUNT}) and add ({COUNT}) more\. how many (?P=item) are in the [a-z -]+ now', question,
    )
    if not match:
        return None
    initial, removed, added = (int(SMALL_NUMBERS.get(match[i], match[i])) for i in (1, 3, 4))
    if removed > initial:
        return 'MORE ITEMS WERE REMOVED THAN WERE THERE INITIALLY. WHICH COUNT SHOULD I USE?'
    return receipt(initial - removed + added, units=match['item'])


def python_float_comparison(question):
    match = re.fullmatch(
        rf'what happens if i (?:compare|add) `?({NUMBER})\s*\+\s*({NUMBER})`? '
        rf'(?:to|and compare it to) `?({NUMBER})`? using python floats(?:\? explain(?: why)?)?', question,
    )
    if match:
        first, second, target = match.groups()
    else:
        example = re.fullmatch(
            rf'what is the consequence of using `?==`? with floating[- ]point approximations such as '
            rf'`?({NUMBER})\s*\+\s*({NUMBER})`? in python', question,
        )
        if not example:
            return None
        first, second = example.groups()
        target = format_value(Fraction(first) + Fraction(second))
    result = float(first) + float(second)
    equal = result == float(target)
    exact_equal = Fraction(first) + Fraction(second) == Fraction(target)
    if equal == exact_equal:
        explanation = ('BOTH SIDES HAVE THE SAME BINARY FLOAT VALUE.' if equal else
                       'THE VALUES ON THE TWO SIDES ARE DIFFERENT EVEN BEFORE ROUNDING.')
    elif equal:
        explanation = 'BINARY ROUNDING MAPS BOTH SIDES TO THE SAME FLOAT VALUE.'
    else:
        explanation = 'BINARY ROUNDING GIVES THE TWO SIDES DIFFERENT FLOAT VALUES.'
    return (f'IN PYTHON, `{first} + {second}` EVALUATES TO `{result!r}`. '
            f'COMPARING IT TO `{target}` WITH `==` RETURNS `{equal}`. {explanation} '
            'FOR APPROXIMATE EQUALITY, USE `math.isclose`.')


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
    for solve in (compare_increases, grouped_remainder, minimum_packs, weighted_sample, repeated_date, calendar_offset, discounted_subtotal,
                  discounted_purchase, taxed_purchase, purchase_total, finish_after_breaks, elapsed_finish,
                  counting_balance, python_float_comparison):
        result = solve(text)
        if result is not None:
            return result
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
    match = re.fullmatch(rf'(?:convert\s+)?({NUMBER})\s*([a-z]+)\s+(?:to|in)\s+([a-z]+)', text)
    if match and match[2] in UNIT and match[3] in UNIT:
        source, destination = UNIT[match[2]], UNIT[match[3]]
        if source[0] != destination[0]:
            return 'THOSE UNITS MEASURE DIFFERENT THINGS. WHICH CONVERSION DID YOU INTEND?'
        return receipt(Fraction(match[1]) * source[1] / destination[1], units=match[3])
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
