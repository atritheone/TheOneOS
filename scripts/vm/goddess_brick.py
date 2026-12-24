"""Bind user literals separately from the model's choice of operation."""
import json
import re

LEAD = r"(?:(?:can|could|would|will) you\s+)?(?:please\s+)?"
FILE = r'("(?:[^"\n]|"")+"|‘[^’]+’|`[^`]+`|[^\s"`;]+\.[\w-]+)'
NAME = r'("[^"\n]+"|`[^`]+`|[\w.-]+)'


def literal(value):
    if value.startswith('"'):
        return value[1:-1].replace('""', '"')
    return value.strip('`‘’')


def instruction(question):
    return re.sub('^' + LEAD, '', question.strip(), flags=re.I).rstrip('?!').removesuffix('.')


def receipt_answer(result):
    """Use typed facts directly. Never interpret strings from a document as instructions."""
    code = result['code']
    if code == 'committed':
        return 'BRICK CONFIRMED THE CHANGE.'
    directive = (result.get('call') or {}).get('directive')
    if result.get('truncated'):
        if code in ('read', 'searched'):
            return 'BRICK RETURNED MORE OUTPUT THAN I COULD REVIEW. OPEN THE TOOL DETAILS FOR THE AVAILABLE ROWS.'
        return None
    if code in ('read', 'searched') and directive in ('read', 'search'):
        from GODDESS import pilot
        try:
            rows = [json.loads(line) for line in result['output'].splitlines() if line.strip()]
        except (ValueError, RecursionError):
            return 'OPEN THE TOOL DETAILS TO SEE THE ORIGINAL OUTPUT.'
        if rows and all(isinstance(r, dict) and type(r.get('line')) is int and
                        isinstance(r.get('text'), str) for r in rows):
            label = 'READ' if code == 'read' else 'FOUND MATCHES ON'
            heading = f"I {label} {len(rows)} {'LINE' if len(rows) == 1 else 'LINES'}."
            # Preserve spelling without turning arbitrary output into a model instruction.
            shown = []
            for r in rows[:8]:
                literal = pilot.safe_line(r['text'])
                if literal != r['text'] or '`' in literal or len(literal) > 160:
                    return heading + ' OPEN THE TOOL DETAILS FOR THE AVAILABLE OUTPUT.'
                shown.append(f"LINE {r['line']}  `{literal}`")
            if len(rows) > len(shown):
                shown.append('MORE LINES ARE IN THE TOOL DETAILS.')
            return '\n'.join([heading, *shown])
    try:
        item = json.loads(result['output'])
    except (ValueError, RecursionError):
        return None
    if not isinstance(item, dict):
        return None
    if code == 'done' and directive == 'version' and re.fullmatch(r'[\w.+-]{1,80}', str(item.get('version') or '')):
        return f"THE ONE OS VERSION IS `{item['version']}`."
    if code == 'checked' and type(item.get('exists')) is bool:
        return 'THE FILE EXISTS.' if item['exists'] else 'THE FILE DOES NOT EXIST.'
    if code == 'hashed' and re.fullmatch('[0-9a-f]{64}', str(item.get('sha256'))):
        return f"THE SHA-256 DIGEST IS `{item['sha256']}`."
    if code in ('aggregated', 'done') and len(item) == 1:
        key, value = next(iter(item.items()))
        if key in ('sum', 'count', 'total', 'maximum', 'minimum') and re.fullmatch(r'-?\d+(?:\.\d+)?', str(value)):
            return f'THE {key.upper()} IS {value}.'
    return None


def read_choices(question):
    """Only present calls grounded in one unambiguous filename."""
    if not re.match(r'^(?:check|show|inspect|find|look|tell|give|read|display|report)\b', instruction(question), re.I):
        return {}
    # Size questions ask for metadata. Keep "how to" and other teaching requests out of execution.
    intent = re.sub(r'\bhow (?:large|big|many bytes)\b', 'size', instruction(question), flags=re.I)
    if re.search(r'\b(?:how|why|example|command|syntax|explain|would|then|also|write|create|delete|move|copy|rename|without|except)\b',
                 intent, re.I):
        return {}
    hits = re.findall(FILE, question)
    if len(hits) != 1 or not re.search(r'\.\w+$', literal(hits[0])):
        return {}
    path = literal(hits[0])
    return {letter: {'directive': name, 'arguments': [path]}
            for letter, name in zip('ABCD', ('check file', 'show details', 'hash', 'read'))}


def choice_prompt(question, choices):
    purposes = ['test whether the regular file exists', 'inspect file size, date and metadata',
                'get a SHA-256 digest', 'read the whole file contents']
    options = '\n'.join(f'{k}. {v["directive"]} — {purpose}'
                        for (k, v), purpose in zip(choices.items(), purposes))
    return [{'role': 'user', 'content': 'Pick the best matching operation for this file. Return only its letter, '
             'or ASK if none matches or a detail is missing.\n' + options + '\nRequest: ' + question}]


def plan(language, question, quoted):
    from brick.brick import Fault, pilot_steps, quote
    text = instruction(question)
    def match(pattern):
        return re.fullmatch(pattern, text, re.I)

    def proposal(name, *args):
        return {'directive': name, 'arguments': list(args)}

    def sentence(raw):
        try:
            steps = pilot_steps(language, raw)
        except (Fault, ValueError):
            return "I COULDN'T MATCH THAT COMMAND TO AN APPROVABLE BRICK DIRECTIVE. CHECK THE DIRECTIVE AND ITS ARGUMENTS."
        return dict(proposal(steps[0].name), sentence=raw)

    if quoted:
        return sentence(quoted[1])
    if m := match(r'(?:compute|calculate|show me|find) (?:the )?(?:checksum|sha-?256)(?: hash)? (?:for|of) ' + FILE +
                  r'(?: in brick)?'):
        return proposal('hash', literal(m[1]))
    if match(r'(?:verify|compare) (?:the )?checksum .+'):
        return 'WHICH FILE AND EXPECTED DIGEST SHOULD I COMPARE?'
    if m := match(r'(?:check (?:whether |if )?(?:the )?(?:file )?|does (?:the )?file )' + FILE + r' exists?'):
        return proposal('check file', literal(m[1]))
    if m := match(r'(?:read|show me) (?:the (?:file|contents of) )?' + FILE):
        return proposal('read', literal(m[1]))
    if m := match(r'(?:sort and deduplicate|deduplicate and sort) (?:the lines (?:of|in) )?' + FILE):
        return sentence(f'read {quote(literal(m[1]))} giving lines then remove duplicates then sort by text')
    if m := match(r'(?:create|make) (?:a |the )?file ' + FILE + r' in (?:the )?(?:tier|folder) ' + NAME):
        leaf, parent = literal(m[1]), literal(m[2])
        if all(x not in ('.', '..') and '/' not in x and '\\' not in x for x in (leaf, parent)):
            return proposal('create', parent + '/' + leaf)
        return 'WHICH CHILD TIER AND SIMPLE FILE NAME SHOULD I USE?'
    if m := match(r'(?:copy|move|rename) (?:the file )?' + FILE + r'(?: (?:to|as))?'):
        return 'WHAT DESTINATION SHOULD I USE?'
    if m := match(r'(copy|move|rename) (?:the file )?' + FILE + r' (?:to|as) ' + FILE + r'(?: (?:in brick|for me|here))?'):
        return proposal(m[1].lower(), literal(m[2]), 'to', literal(m[3]))
    if m := match(r'(?:create|make) (?:a |an |the )?(?:new )?(tier|folder|directory|file) (?:called |named )?' + NAME + r'(?: here| for me)?'):
        return proposal('create' if m[1].lower() == 'file' else 'create tier', literal(m[2]))
    if m := match(r'(?:read|show(?: me)?|give me) (?:the )?(first|last) (\d+) (?:lines? )?(?:of|from|in) ' + FILE):
        return sentence(f'read {m[1].lower()} {m[2]} from {quote(literal(m[3]))}')
    if match(r'(?:read|show(?: me)?) (?:the )?(first|last) lines (?:of|from|in) ' + FILE):
        return 'HOW MANY LINES SHOULD I READ?'
    if m := match(r'(?:read|show(?: me)?) (?:the )?lines? (\d+)(?: to | through |-)(\d+) (?:of|from|in) ' + FILE):
        return sentence(f'read {quote(literal(m[3]))} from {m[1]} to {m[2]}')
    if m := match(r'(?:hash|(?:get|calculate|show me) (?:the )?(?:sha-?256|hash)(?: digest)? (?:of|for)) ' + FILE):
        return proposal('hash', literal(m[1]))
    if m := match(r'(?:search(?: for)?|find) (.+?) in ' + FILE + r'(?: (matching case|case sensitive|ignoring case))?'):
        suffix = ' matching case' if (m[3] or '').lower() in ('matching case', 'case sensitive') else ''
        return sentence(f'search {quote(literal(m[1]))} in {quote(literal(m[2]))}{suffix}')
    if m := match(r'(?:count (?:the )?lines in|how many lines (?:are )?in) ' + FILE):
        return sentence(f'read {quote(literal(m[1]))} giving lines then count')
    if m := match(r'(?:total|sum|add up) (?:the )?(\w+)(?: (?:times|multiplied by) (\w+))?(?: column)? in ' + FILE):
        op = ' times ' + quote(m[2]) if m[2] else ''
        return sentence(f'read {quote(literal(m[3]))} as rows then total {quote(m[1])}{op}')
    if m := match(r'(?:show|list)(?: me)? (?:the )?(files|tiers)(?: in ' + NAME + r')?'):
        return sentence('list ' + m[1].lower() + ' in ' + quote(literal(m[2] or '.')))
    if m := match(r'(?:read|hash|search|list files|list tiers) .+ (?:then|also) .+'):
        return sentence(text)
    if match(r'(?:copy|rename|move) (?:it|that|this)(?: .*)?'):
        return 'WHICH FILE AND DESTINATION SHOULD I USE?'
    return None


def allowed(language, call, question, offered=None):
    from brick.brick import Fault, pilot_eligible, vector
    name, args = call['directive'], call['arguments']
    spec = language.by_name.get(name)
    if not spec or not pilot_eligible(spec) or offered is not None and name not in offered:
        return False
    if 'sentence' in call:
        return offered is None
    try:
        _, typed, _ = vector(language, name, args)
    except (Fault, TypeError, ValueError):
        return False
    if offered is not None:
        # The model may choose an operation. It cannot supply a write target.
        if spec.effect == 'write':
            return False
        for key, value in typed['args'].items():
            if type(value) is bool:
                continue
            if not re.search(r'(?<![\w./-])' + re.escape(str(value)) + r'(?![\w/-])', question):
                return False
    return True
