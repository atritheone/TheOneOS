"""Keep explicit writing and answer constraints through generation."""

from dataclasses import dataclass
import re


HEADINGS = re.compile(
    r'\b(?:headings|section titles)(?:\s+in order)?\s*(?::|\bare\b)\s*([^.!?;\n]{3,240})', re.I,
)
ENDING = re.compile(r'\bend (?:the (?:guide|answer) )?(?:on (?:a separate|its own) line )?with\s+([^.!?;\n]{2,80})', re.I)
LABEL = re.compile(r"[\w][\w &'’()/+–—:-]{0,49}\Z")
DECORATION = re.compile(r'^(?:#{1,6}\s+|\d+[.)]\s+|[-•]\s+)')
ASSISTANT_INTRO = re.compile(r"(?:^|(?<=[.!?])\s+)i (?:am|'m) goddess\b[^.!?\n]*[.!?]?\s*", re.I)
WORDS = re.compile(r"[^\W\d_]+(?:[-’'][^\W\d_]+)*")
TOKEN_STOPS = {'limit', 'length'}
NAME = r"[A-Z][^\W\d_]*(?:[-'’][A-Z][^\W\d_]*)?"
NAMED_PERSON = re.compile(rf'(?i:\bnamed\s+)({NAME}(?: +{NAME}){{0,2}})')
RECIPIENT = re.compile(
    rf'(?i:\b(?:email|message|reply|reminder|memo|note|letter|apology|confirmation|invitation)\b[^.!?\n]{{0,24}}?'
    rf'\b(?:to|for)\s+)({NAME}(?: +{NAME}){{0,2}})'
    rf'(?!,\s+{NAME})(?=\s+(?i:about|for|regarding|to|on|asking)\b|[,.!?]|$)',
)
TRANSFORM = re.compile(
    r'^(?:(?:can|could|would) you\s+)?(?:please\s+)?'
    r'(rewrite|summari[sz]e|translate|proofread|compress|condense|shorten)\b([^:\n]{0,140}):\s*(.+)\Z',
    re.I | re.S,
)
NUMBER_WORDS = ('zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve')
NUMERAL = re.compile(r'(?<![\w\d])(?:\d+(?:[.,]\d+)*|' + '|'.join(NUMBER_WORDS) + r')(?![\w\d])', re.I)
COUNTED_POINTS = re.compile(
    r'\b(?:give|find|list|name|provide|tell me)\s+(?:me\s+)?(two|three|four|five|six|[2-6])\s+'
    r'(?:[\w-]+\s+){0,2}(?:things|ways|points|reasons|examples|benefits|drawbacks|uses|similarities|differences)\b', re.I,
)
OMIT_ADDRESS = re.compile(
    r'\b(?:(?:no|without|omit|skip) (?:a |any |the )?(?:greeting|salutation|names?|addressee)'
    r'|(?:do not|don[’\']t|never) (?:greet|address|name|mention))\b', re.I,
)


def includes_detail(answer, detail):
    return re.search(r'(?<!\w)' + re.escape(detail) + r'(?!\w)', answer, re.I) is not None


def explicit_constraints(question, *, writing, transform):
    instructions = []
    required = []
    recipient = None
    if writing:
        recipients = tuple(dict.fromkeys(match[1] for match in RECIPIENT.finditer(question)))
        if len(recipients) == 1 and not OMIT_ADDRESS.search(question):
            recipient = recipients[0]
            instructions.append(f'ADDRESS THE MESSAGE TO {recipient} BY NAME. '
                                'WHEN ASKING THE RECIPIENT TO DO SOMETHING, ASK THEM DIRECTLY.')
        names = tuple(dict.fromkeys(match[1] for match in NAMED_PERSON.finditer(question)))
        if names:
            instructions.append('USE THESE NAMES IN THE TEXT ITSELF: ' + ', '.join(names) + '.')
            required.extend((name, (name,)) for name in names)
    if transform and transform[1].lower() in ('compress', 'condense', 'shorten'):
        qualifier = transform[2]
        if re.search(r'\b(?:preserve|keep|retain)\b[^.]{0,55}\b(?:counts?|numbers?|quantities)\b', qualifier, re.I):
            for count in dict.fromkeys(value.lower() for value in NUMERAL.findall(transform[3])):
                alternatives = (count,)
                if count in NUMBER_WORDS:
                    alternatives += (str(NUMBER_WORDS.index(count)),)
                elif count.isascii() and count.isdecimal() and len(count) <= 2 and int(count) < len(NUMBER_WORDS):
                    alternatives += (NUMBER_WORDS[int(count)],)
                required.append((count, alternatives))
            instructions.append('KEEP EVERY COUNT ATTACHED TO THE THING IT MEASURES.')
        elif re.search(r'\b(?:one|single) sentence\b', qualifier, re.I):
            instructions.append('FIT THE SUPPLIED FACTS, QUANTITIES, AND WHAT HAPPENED TO EACH GROUP INTO ONE SENTENCE.')
    if not writing and not transform:
        if match := COUNTED_POINTS.search(question):
            instructions.append(f'INCLUDE {match[1].upper()} POINTS FOR THE COUNTED PART OF THE REQUEST. '
                                'EACH POINT MUST ADD A DIFFERENT IDEA. '
                                'IF THE USER ASKS FOR ONE SENTENCE, JOIN THE POINTS IN THAT SENTENCE. '
                                'WHEN GIVING ADVICE, ADDRESS THE READER DIRECTLY.')
            if match[0].lower().endswith(('differences', 'similarities')):
                instructions.append('COMPARE BOTH SUBJECTS ON A SEPARATE ASPECT IN EACH POINT.')
            if match[0].lower().endswith(('benefits', 'drawbacks')):
                instructions.append('USE A DIFFERENT PRACTICAL OUTCOME FOR EACH POINT. '
                                    'A FEATURE AND ITS IMMEDIATE EFFECT COUNT AS ONE POINT.')
        if re.search(r'\blabel (?:each|every|the|all)\b[^.!?\n]{0,30}\b(?:points?|items?|benefits?|drawbacks?)\b',
                     question, re.I):
            instructions.append('LABEL EACH INDIVIDUAL POINT SEPARATELY, INCLUDING POINTS OF THE SAME TYPE.')
        if re.search(r'\bwhy\b', question, re.I):
            instructions.append('STATE THE SPECIFIC CAUSE OR MECHANISM. INCLUDE ANY EXAMPLE OR OTHER PART REQUESTED.')
        if re.search(r'\b(?:does (?:it|that|this) (?:automatically|necessarily|follow|mean)|must (?:it|that|this) also)\b',
                     question, re.I):
            instructions.append('STATE THE EXACT CONCLUSION THAT FOLLOWS OR DOES NOT FOLLOW. '
                                'USE THE SAME ENTITIES, ORDER, AND DIRECTION AS THE QUESTION.')
    return instructions, required, recipient


def retry_missing_details(response, generate, turns, budget, required):
    def missing(answer):
        return [label for label, alternatives in required if not any(
            includes_detail(answer, value) for value in alternatives
        )]

    omitted = missing(response['content'])
    if not omitted:
        return response, False
    retry_turns = [dict(turn) for turn in turns]
    retry_turns[-1]['content'] += (
        '\n\nInclude these required details explicitly in the result: '
        + ', '.join(omitted) + '. KEEP THE REQUESTED FORMAT.'
    )
    retry = generate(retry_turns, budget)
    if retry.get('stop_type') not in TOKEN_STOPS and not missing(retry['content']):
        return retry, True
    return response, True


def label_key(line):
    line = DECORATION.sub('', line.strip()).strip(' `*_:#.').casefold()
    return line


def count_words(text):
    return len(WORDS.findall(text))


def without_intro(text):
    opening, separator, remainder = text.partition('\n\n')
    opening = ASSISTANT_INTRO.sub(' ', opening).strip()
    return (opening + separator + remainder).lstrip()


@dataclass(frozen=True)
class Guide:
    headings: tuple[str, ...]
    ending: str | None = None

    @classmethod
    def from_question(cls, question):
        match = HEADINGS.search(question)
        if match is None:
            return None
        text = match[1]
        separators = r',\s*(?:and\s+)?' if ',' in text else r'\s+and\s+'
        headings = tuple(part.strip(' `"*') for part in re.split(separators, text, flags=re.I))
        if (not 2 <= len(headings) <= 8 or any(not LABEL.fullmatch(title) for title in headings) or
                len({title.casefold() for title in headings}) != len(headings)):
            return None
        marker = ENDING.search(question)
        ending = marker[1].strip(' `"*') if marker else None
        return cls(headings, ending)

    def canonical(self, line):
        key = label_key(line)
        for title in self.headings:
            if key in {title.casefold(), 'the ' + title.casefold()}:
                return title
        if self.ending and key == label_key(self.ending):
            return self.ending
        return None

    def normalize(self, answer):
        answer = without_intro(answer)
        return '\n'.join(self.canonical(line) or line for line in answer.splitlines())

    def complete(self, answer):
        lines = [line.strip() for line in answer.splitlines() if line.strip()]
        seen = [line for line in lines if line in self.headings]
        return seen == list(self.headings) and (self.ending is None or lines[-1] == self.ending)

    def recover(self, generate, turns, words):
        per_section = max(55, round(words / len(self.headings)))
        sections = []
        outputs = []
        for title in self.headings:
            messages = [dict(turn) for turn in turns]
            messages[0]['content'] = (
                'WRITE ONE SECTION OF A GUIDE IN NATURAL, COMPLETE UPPERCASE SENTENCES. '
                'THE ASSIGNMENT SETS THE TOPIC AND AUDIENCE. THE CURRENT SECTION REQUEST SETS THE LENGTH AND SCOPE. '
                'RETURN ONLY THE BODY OF THAT SECTION, WITH NO SECTION HEADING, GREETING, OR FINAL MARKER.'
            )
            messages[-1]['content'] = (
                f"Full assignment for context:\n{turns[-1]['content']}\n\n"
                f'Current section to write: {title}. Write only its body, about {per_section} words in developed '
                'paragraphs. Include specific examples relevant to this section.'
            )
            reply = generate(messages, per_section * 2 + 180)
            if reply.get('stop_type') in TOKEN_STOPS:
                return None
            lines = without_intro(reply['content'].strip()).splitlines()
            if lines and self.canonical(lines[0]) == title:
                lines.pop(0)
            if self.ending and lines and self.canonical(lines[-1]) == self.ending:
                lines.pop()
            body = '\n'.join(lines).strip()
            if count_words(body) < per_section * .55 or any(self.canonical(line) for line in lines):
                return None
            outputs.append(reply)
            sections.extend((title, body))
        if self.ending:
            sections.append(self.ending)
        timings = {}
        for key in ('predicted_n', 'predicted_ms', 'prompt_n', 'prompt_ms', 'draft_n', 'draft_n_accepted'):
            timings[key] = sum((reply.get('timings') or {}).get(key, 0) for reply in outputs)
        return dict(content='\n\n'.join(sections), stop_type='eos', timings=timings)


def finish_long_reply(response, generate, turns, budget, words, guide):
    answer = response['content'].strip()
    if guide:
        answer = guide.normalize(answer)
        response = dict(response, content=answer)
    truncated = response.get('stop_type') in TOKEN_STOPS
    short = count_words(answer) < words * .75
    if not (truncated or short or guide and not guide.complete(answer)):
        return response, False, False
    if guide:
        recovered = guide.recover(generate, turns, words)
        if recovered and count_words(recovered['content']) >= words * .75:
            return recovered, True, True
        return response, True, False
    retry_turns = [dict(turn) for turn in turns]
    target = round(words * (.86 if truncated else .98))
    retry_turns[0]['content'] += (
        f'\nAIM FOR {target} WORDS. PLAN YOUR PARAGRAPH LENGTHS AND FINISH THE WHOLE RESPONSE CLEANLY. '
        'USE THE AVAILABLE SPACE FOR EXAMPLES AND THE REQUESTED DETAILS.'
    )
    retry = generate(retry_turns, budget)
    retry_words = count_words(retry['content'])
    enough = retry_words >= words * .7
    longer = retry_words > count_words(answer)
    use_retry = retry.get('stop_type') not in TOKEN_STOPS and (truncated and enough or short and longer)
    return (retry if use_retry else response), True, False
